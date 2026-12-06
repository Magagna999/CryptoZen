"""Façade used by the application: owns the clients, a last-good market cache and the live stream."""
import time
from dataclasses import dataclass, field

import httpx

from ..config import env
from .clob import ClobClient
from .data_api import DataClient
from .gamma import GammaClient
from .http import ApiClient
from .models import Market
from .stream import MarketStream

CLOB_URL = "https://clob.polymarket.com"
DATA_URL = "https://data-api.polymarket.com"
STREAM_ASSETS = 120  # YES tokens of the most-traded markets pushed over WebSocket


@dataclass
class Cache:
    markets: dict[str, dict] = field(default_factory=dict)  # id -> Market.model_dump(mode="json")
    fetched_at: float = 0.0
    last_ok: float = 0.0
    error: str | None = None
    skipped_invalid: int = 0


class PolymarketService:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, enable_stream: bool = True):
        kw = {"transport": transport}
        self.http_gamma = ApiClient(env.gamma_api_url, **kw)
        self.http_clob = ApiClient(CLOB_URL, **kw)
        self.http_data = ApiClient(DATA_URL, **kw)
        self.gamma, self.clob, self.data = GammaClient(self.http_gamma), ClobClient(self.http_clob), DataClient(self.http_data)
        self.cache = Cache()
        self.enable_stream = enable_stream
        self.stream = MarketStream(self._on_stream_event)
        self._token_to_market: dict[str, str] = {}

    async def aclose(self):
        await self.stream.stop()
        for c in (self.http_gamma, self.http_clob, self.http_data):
            await c.aclose()

    async def refresh(self, force: bool = False) -> Cache:
        c = self.cache
        if not force and c.markets and time.time() - c.fetched_at < env.market_cache_seconds:
            return c
        try:
            found = await self.gamma.crypto_markets()
            if not found:
                raise RuntimeError("Gamma API returned no crypto markets")
            c.markets = {m.id: m.model_dump(mode="json") for m in found}
            c.skipped_invalid = self.gamma.skipped_invalid
            c.last_ok = c.fetched_at = time.time()
            c.error = None
            await self._sync_stream()
        except Exception as e:  # keep last good snapshot; surface the error to the UI
            c.fetched_at = time.time() - env.market_cache_seconds + 10  # retry in ~10s
            c.error = f"{type(e).__name__}: {e}"[:300]
        return c

    async def get_market(self, market_id: str) -> dict | None:
        """Fresh single-market lookup (resolution checks, execution pricing)."""
        try:
            m = await self.gamma.market(market_id)
        except Exception as e:
            self.cache.error = f"{type(e).__name__}: {e}"[:300]
            return self.cache.markets.get(market_id)
        if m is None:
            return self.cache.markets.get(market_id)
        d = m.model_dump(mode="json")
        self.cache.markets[m.id] = d
        return d

    async def _sync_stream(self):
        if not self.enable_stream:
            return
        top = sorted(self.cache.markets.values(), key=lambda m: -m["volume_24h"])[:STREAM_ASSETS]
        self._token_to_market = {m["yes_token_id"]: m["id"] for m in top}
        self.stream.start()
        await self.stream.set_assets(set(self._token_to_market))

    def _apply_quote(self, token_id, bid, ask):
        mid = self._token_to_market.get(token_id)
        m = self.cache.markets.get(mid) if mid else None
        if not m or bid is None or ask is None or ask < bid:
            return
        m["yes_bid"], m["yes_ask"], m["spread"] = bid, ask, round(ask - bid, 6)
        m["no_ask"] = max(0.0, min(1.0, 1 - bid))
        m["yes_price"] = (bid + ask) / 2  # midpoint, as Polymarket displays it for tight books
        m["no_price"] = 1 - m["yes_price"]

    def _on_stream_event(self, ev: dict):
        t = ev["type"]
        if t in ("book", "best_bid_ask"):
            self._apply_quote(ev.get("token_id"), ev.get("best_bid"), ev.get("best_ask"))
        elif t == "price_change":
            for c in ev["changes"]:
                self._apply_quote(c["token_id"], c["best_bid"], c["best_ask"])

    def status(self) -> dict:
        c, s = self.cache, self.stream
        return {
            "markets": len(c.markets), "error": c.error, "skipped_invalid": c.skipped_invalid,
            "last_ok": c.last_ok or None, "age_seconds": round(time.time() - c.last_ok, 1) if c.last_ok else None,
            "stale": bool(c.error and c.markets),
            "stream": {"enabled": self.enable_stream, "connected": s.connected, "assets": len(s.assets),
                       "messages": s.messages, "reconnects": s.reconnects, "last_error": s.last_error,
                       "last_message_at": s.last_message_at},
            "http": {n: vars(h.stats) for n, h in (("gamma", self.http_gamma), ("clob", self.http_clob), ("data", self.http_data))},
        }


markets = PolymarketService()
