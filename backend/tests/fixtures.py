"""Payloads shaped like real responses captured from the live APIs (trimmed)."""
import json

YES_TOK = "11" * 30
NO_TOK = "22" * 30
COND = "0x" + "ab" * 32


def gamma_market(id="1", question="Will Bitcoin reach $150,000 by December 31, 2026?", **over):
    m = {
        "id": id, "question": question, "conditionId": COND, "slug": "btc-150k", "endDate": "2026-12-31T00:00:00Z",
        "liquidity": "52000.5", "volume": "910000.1", "liquidityNum": 52000.5, "volumeNum": 910000.1, "volume24hr": 12000.0,
        "outcomes": json.dumps(["Yes", "No"]), "outcomePrices": json.dumps(["0.30", "0.70"]),
        "clobTokenIds": json.dumps([YES_TOK, NO_TOK]), "active": True, "closed": False, "acceptingOrders": True,
        "enableOrderBook": True, "negRisk": False, "orderPriceMinTickSize": 0.01, "orderMinSize": 5,
        "bestBid": 0.29, "bestAsk": 0.31, "spread": 0.02, "lastTradePrice": 0.30, "umaResolutionStatus": None,
        "description": "Resolves YES if BTC trades at or above $150,000.",
    }
    m.update(over)
    return m


def gamma_event(markets, id="10", slug="btc-150k-event", tags=("crypto", "bitcoin"), title="Bitcoin price"):
    return {"id": id, "slug": slug, "title": title, "markets": markets, "tags": [{"id": str(i), "slug": t, "label": t.title()} for i, t in enumerate(tags)]}


BOOK = {
    "market": COND, "asset_id": YES_TOK, "timestamp": "1796576947356", "hash": "x",
    # real API returns ASCENDING price order for both sides
    "bids": [{"price": "0.01", "size": "100"}, {"price": "0.28", "size": "50"}, {"price": "0.29", "size": "20"}],
    "asks": [{"price": "0.99", "size": "10"}, {"price": "0.32", "size": "40"}, {"price": "0.31", "size": "30"}],
    "min_order_size": "5", "tick_size": "0.01", "neg_risk": False, "last_trade_price": "0.30",
}
