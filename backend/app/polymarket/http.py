"""Resilient async HTTP client shared by the Polymarket REST clients.

* Retries network errors, timeouts, HTTP 429 and 5xx with exponential backoff + jitter.
* Honours `Retry-After` on 429 (Polymarket throttles via Cloudflare; see docs "Rate Limits").
* Bounds concurrency so bulk refreshes cannot trip the per-endpoint limits.
* Never retries other 4xx: those are caller errors and are raised as ApiError.
"""
import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

RETRY_STATUS = {429, 500, 502, 503, 504}


class ApiError(Exception):
    def __init__(self, status: int, message: str, url: str = ""):
        super().__init__(f"HTTP {status} from {url}: {message}"[:400])
        self.status, self.message, self.url = status, message, url


class NotFound(ApiError):
    pass


@dataclass
class Stats:
    requests: int = 0
    retries: int = 0
    rate_limited: int = 0
    failures: int = 0
    last_error: str | None = None


@dataclass
class ApiClient:
    base_url: str
    transport: httpx.AsyncBaseTransport | None = None
    max_retries: int = 4
    backoff_base: float = 0.5
    backoff_max: float = 20.0
    timeout: float = 20.0
    concurrency: int = 8
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    stats: Stats = field(default_factory=Stats)

    def __post_init__(self):
        self._sem = asyncio.Semaphore(self.concurrency)
        self._client = httpx.AsyncClient(
            base_url=self.base_url, transport=self.transport, timeout=self.timeout,
            # /events and /events/keyset with limit>50 are served gzip-only (verified live).
            headers={"Accept": "application/json", "Accept-Encoding": "gzip", "User-Agent": "cryptoscope-ai/1.0"},
        )

    async def aclose(self):
        await self._client.aclose()

    def _delay(self, attempt: int, resp: httpx.Response | None) -> float:
        if resp is not None and (ra := resp.headers.get("retry-after")):
            try:
                return min(float(ra), self.backoff_max)
            except ValueError:
                pass
        return min(self.backoff_max, self.backoff_base * 2**attempt) * (0.5 + random.random() / 2)

    async def request(self, method: str, path: str, *, params=None, json=None, headers=None, raw: bool = False):
        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            resp = None
            try:
                async with self._sem:
                    self.stats.requests += 1
                    resp = await self._client.request(method, path, params=params, json=json, headers=headers)
            except (httpx.TransportError, httpx.TimeoutException) as e:
                last = e
            else:
                if resp.status_code < 400:
                    if raw:
                        return resp.text
                    try:
                        return resp.json()
                    except ValueError as e:
                        raise ApiError(resp.status_code, f"invalid JSON: {e}", str(resp.url)) from e
                msg = resp.text[:300]
                if resp.status_code == 404:
                    raise NotFound(404, msg, str(resp.url))
                if resp.status_code not in RETRY_STATUS:
                    raise ApiError(resp.status_code, msg, str(resp.url))
                if resp.status_code == 429:
                    self.stats.rate_limited += 1
                last = ApiError(resp.status_code, msg, str(resp.url))
            if attempt < self.max_retries:
                self.stats.retries += 1
                await self.sleep(self._delay(attempt, resp))
        self.stats.failures += 1
        self.stats.last_error = f"{type(last).__name__}: {last}"[:300]
        raise last  # type: ignore[misc]

    async def get(self, path, params=None):
        return await self.request("GET", path, params=params)

    async def get_text(self, path, params=None):
        return await self.request("GET", path, params=params, raw=True)

    async def post(self, path, json=None, headers=None):
        return await self.request("POST", path, json=json, headers=headers)
