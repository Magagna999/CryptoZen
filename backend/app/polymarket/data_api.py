"""Data API v2 (https://data-api.polymarket.com/v2): public positions and trades. No auth.

v1 routes are being retired in favour of /v2 (see docs "Migrate from Data API v1 to v2"),
so only /v2 routes are used. Responses are `{data: [...], pagination: {has_more, next_cursor}}`.
"""
import re

from .http import ApiClient
from .models import PublicPosition, PublicTrade

_ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")


def _check_addr(a: str) -> str:
    if not _ADDR.match(a):
        raise ValueError("invalid wallet address")
    return a.lower()


class DataClient:
    def __init__(self, http: ApiClient):
        self.http = http

    async def positions(self, user: str | None = None, condition: str | None = None, status: str = "OPEN",
                        limit: int = 50, cursor: str | None = None) -> tuple[list[PublicPosition], str | None]:
        """GET /v2/positions — requires `user` and/or `condition` (a market's holders when only condition)."""
        if not user and not condition:
            raise ValueError("user or condition is required")
        params: dict = {"status": status, "limit": limit}
        if user:
            params["user"] = _check_addr(user)
        if condition:
            params["condition"] = condition
        if cursor:
            params["cursor"] = cursor
        page = await self.http.get("/v2/positions", params)
        rows = [p for r in page.get("data") or [] if (p := PublicPosition.from_data(r))]
        pg = page.get("pagination") or {}
        return rows, pg.get("next_cursor") if pg.get("has_more") else None

    async def value(self, user: str) -> float | None:
        """GET /v2/value?user= -> {data: {proxy_wallet, value}}: mark-to-market value of the wallet's positions (cash NOT included)."""
        d = await self.http.get("/v2/value", {"user": _check_addr(user)})
        v = (d.get("data") or {}).get("value") if isinstance(d, dict) else None
        return float(v) if isinstance(v, (int, float)) else None

    async def trades(self, user: str | None = None, condition: str | None = None, limit: int = 50,
                     cursor: str | None = None) -> tuple[list[PublicTrade], str | None]:
        """GET /v2/trades — global feed, or filtered by user / condition id."""
        params: dict = {"limit": limit}
        if user:
            params["user"] = _check_addr(user)
        if condition:
            params["condition"] = condition
        if cursor:
            params["cursor"] = cursor
        page = await self.http.get("/v2/trades", params)
        rows = [t for r in page.get("data") or [] if (t := PublicTrade.from_data(r))]
        pg = page.get("pagination") or {}
        return rows, pg.get("next_cursor") if pg.get("has_more") else None
