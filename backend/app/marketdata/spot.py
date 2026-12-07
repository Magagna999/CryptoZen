"""Spot crypto prices from Binance's public market-data mirror (no key). Separate from the Polymarket package."""
import math

from ..polymarket.http import ApiClient

SYMBOL = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "XRP": "XRPUSDT", "DOGE": "DOGEUSDT", "BNB": "BNBUSDT"}


class SpotClient:
    def __init__(self, http: ApiClient | None = None):
        self.http = http or ApiClient("https://data-api.binance.vision", timeout=15, max_retries=2)

    async def snapshot(self, asset: str) -> dict | None:
        """GET /api/v3/klines (1h, last ~8.5 days). Returns price, 24h/7d return and annualised realised vol."""
        sym = SYMBOL.get(asset)
        if not sym:
            return None
        k = await self.http.get("/api/v3/klines", {"symbol": sym, "interval": "1h", "limit": 205})
        closes = [float(r[4]) for r in k]
        if len(closes) < 30:
            return None
        rets = [math.log(b / a) for a, b in zip(closes[-170:-1], closes[-169:])]
        mean = sum(rets) / len(rets)
        vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)) * math.sqrt(8760)
        return {"symbol": sym, "price": closes[-1], "ret_24h": math.log(closes[-1] / closes[-25]),
                "ret_7d": math.log(closes[-1] / closes[-169]) if len(closes) >= 169 else None, "vol_ann": vol}
