"""CLOB API (https://clob.polymarket.com) public market-data endpoints. No auth needed for these.

Order placement endpoints require L1/L2 authentication and are intentionally NOT implemented here:
wallet / trading code lives outside this package.
"""
from .http import ApiClient, ApiError, NotFound
from .models import OrderBook, PricePoint, _num

INTERVALS = {"max", "all", "1m", "1w", "1d", "6h", "1h"}  # per OpenAPI spec for /prices-history


class ClobClient:
    def __init__(self, http: ApiClient):
        self.http = http

    async def time(self) -> int:
        return int(await self.http.get("/time"))

    async def order_book(self, token_id: str) -> OrderBook | None:
        """GET /book?token_id= . Returns None when the token has no order book (API answers 404)."""
        try:
            return OrderBook.from_clob(await self.http.get("/book", {"token_id": token_id}))
        except NotFound:
            return None

    async def order_books(self, token_ids: list[str]) -> list[OrderBook]:
        """POST /books with body [{"token_id": ...}] (documented batch form)."""
        out: list[OrderBook] = []
        for i in range(0, len(token_ids), 100):
            rows = await self.http.post("/books", [{"token_id": t} for t in token_ids[i : i + 100]])
            out += [OrderBook.from_clob(r) for r in rows or []]
        return out

    async def spread(self, token_id: str) -> float | None:
        return _num((await self.http.get("/spread", {"token_id": token_id})).get("spread"))

    async def midpoint(self, token_id: str) -> float | None:
        return _num((await self.http.get("/midpoint", {"token_id": token_id})).get("mid"))

    async def price_history(self, token_id: str, interval: str = "1w", fidelity: int | None = None,
                            start_ts: int | None = None, end_ts: int | None = None) -> list[PricePoint]:
        """GET /prices-history?market=<token_id>. NB: the `market` param takes the TOKEN id (verified live)."""
        if interval not in INTERVALS:
            raise ValueError(f"interval must be one of {sorted(INTERVALS)}")
        params = {"market": token_id}
        if start_ts is not None or end_ts is not None:
            params.update({k: v for k, v in (("startTs", start_ts), ("endTs", end_ts)) if v is not None})
        else:
            params["interval"] = interval
        if fidelity:
            params["fidelity"] = fidelity
        try:
            data = await self.http.get("/prices-history", params)
        except NotFound:
            return []
        pts = []
        for r in data.get("history") or []:
            if isinstance(r.get("t"), int) and (p := _num(r.get("p"))) is not None and 0 <= p <= 1:
                pts.append(PricePoint(t=r["t"], p=p))
        return pts
