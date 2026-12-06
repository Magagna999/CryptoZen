"""Gamma API (https://gamma-api.polymarket.com): market & event discovery. Read-only, no auth."""
import logging
from collections.abc import AsyncIterator

from .http import ApiClient, NotFound
from .models import Market

log = logging.getLogger(__name__)


class GammaClient:
    def __init__(self, http: ApiClient):
        self.http = http
        self.skipped_invalid = 0  # records dropped by validation in the last crawl

    async def iter_events(self, *, tag_slug: str | None = "crypto", closed: bool = False, page_size: int = 100,
                          max_pages: int = 5, order: str = "volume24hr") -> AsyncIterator[dict]:
        """GET /events/keyset — cursor paging via next_cursor/after_cursor (offset is rejected by the API)."""
        cursor = None
        for _ in range(max_pages):
            params = {"limit": page_size, "closed": str(closed).lower(), "order": order, "ascending": "false"}
            if tag_slug:
                params["tag_slug"] = tag_slug
            if cursor:
                params["after_cursor"] = cursor
            page = await self.http.get("/events/keyset", params)
            for ev in page.get("events") or []:
                yield ev
            cursor = page.get("next_cursor")
            if not cursor:
                return

    async def crypto_markets(self, max_pages: int = 5) -> list[Market]:
        """All open binary crypto markets, normalised, de-duplicated and validated."""
        found: dict[str, Market] = {}
        skipped = 0
        async for ev in self.iter_events(max_pages=max_pages):
            for raw in ev.get("markets") or []:
                m = Market.from_gamma(raw, ev)
                if m is None:
                    skipped += 1
                elif m.active and m.is_crypto:
                    found[m.id] = m
        self.skipped_invalid = skipped
        return list(found.values())

    async def market(self, market_id: str) -> Market | None:
        """GET /markets/{id} — works for open and closed markets (used for resolution checks)."""
        try:
            return Market.from_gamma(await self.http.get(f"/markets/{market_id}"))
        except NotFound:
            return None

    async def account_wallet(self, address: str) -> str | None:
        """GET /public-profile?address= -> `proxyWallet`, the Polymarket ACCOUNT wallet (deposit/proxy/safe) that holds the funds
        and positions of a signer address. Verified live: for an address with no linked wallet the API still answers with a
        profile whose proxyWallet equals the queried address, so equality means 'no separate account wallet known'."""
        try:
            d = await self.http.get("/public-profile", {"address": address})
        except NotFound:
            return None
        w = d.get("proxyWallet") if isinstance(d, dict) else None
        return w.lower() if isinstance(w, str) and w.startswith("0x") else None

    async def search(self, query: str, limit: int = 20) -> list[dict]:
        """GET /public-search — raw passthrough, used only for discovery."""
        return (await self.http.get("/public-search", {"q": query, "limit_per_type": limit})).get("events", [])
