"""Forward ("prospective") recording of everything a decision could have used, at the moment it is made.

Historical order books do not exist in Polymarket's API, so the only way to test executable prices, spreads and
money flow honestly is to record them as they happen. Every snapshot is later labelled with the real outcome.
Every component is optional: a failure is stored in `errors` instead of blocking the caller.
"""
import time
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..marketdata.question import market_kind
from ..marketdata.spot import SpotClient
from ..models import MarketSnapshot
from ..polymarket.service import markets

spot_client = SpotClient()
BIG_USD = 1000.0


def book_metrics(book) -> dict:
    if book is None or book.best_bid is None or book.best_ask is None:
        return {}
    bid_d = sum(l.price * l.size for l in book.bids if l.price >= book.best_bid - 0.05)
    ask_d = sum(l.price * l.size for l in book.asks if l.price <= book.best_ask + 0.05)
    return {"yes_bid": book.best_bid, "yes_ask": book.best_ask, "yes_mid": book.midpoint, "spread": book.spread,
            "bid_depth_5c_usd": bid_d, "ask_depth_5c_usd": ask_d,
            "imbalance": (bid_d - ask_d) / (bid_d + ask_d) if bid_d + ask_d else 0.0, "last_trade_price": book.last_trade_price}


def flow_metrics(trades, yes_token: str, now_ts: float) -> dict:
    """Signed YES-equivalent USD flow: BUY yes / SELL no = +, SELL yes / BUY no = -."""
    out = {"n_1h": 0, "signed_usd_1h": 0.0, "gross_usd_1h": 0.0, "n_24h": 0, "signed_usd_24h": 0.0, "gross_usd_24h": 0.0, "big_usd_24h": 0.0}
    for t in trades:
        age = now_ts - t.timestamp
        if age > 86400:
            continue
        usd = t.size * t.price
        sign = 1 if (t.side == "BUY") == (str(t.token_id) == yes_token) else -1
        for w, key in ((3600, "1h"), (86400, "24h")):
            if age <= w:
                out[f"n_{key}"] += 1
                out[f"gross_usd_{key}"] += usd
                out[f"signed_usd_{key}"] += sign * usd
        if usd >= BIG_USD:
            out["big_usd_24h"] += usd
    oldest = min((t.timestamp for t in trades), default=now_ts)
    out["truncated"] = bool(trades) and now_ts - oldest < 86400  # fewer than 24h of trades were fetched
    return out


async def capture(db: Session, market: dict, trigger: str, decision_id: int | None = None) -> MarketSnapshot:
    errors: list[str] = []
    snap = MarketSnapshot(market_id=market["id"], question=market["question"], trigger=trigger, decision_id=decision_id,
                          asset=(market.get("assets") or [None])[0], kind=market_kind(market), volume_24h=market["volume_24h"], liquidity=market["liquidity"],
                          end_date=datetime.fromisoformat(market["end_date"]) if market.get("end_date") else None,
                          yes_bid=market["yes_bid"], yes_ask=market["yes_ask"], yes_mid=market["yes_price"], spread=market["spread"])
    try:
        for k, v in book_metrics(await markets.clob.order_book(market["yes_token_id"])).items():
            setattr(snap, k, v)
    except Exception as e:
        errors.append(f"book: {str(e)[:120]}")
    try:
        trades, cur = [], None
        for _ in range(3):  # up to 300 most recent trades
            rows, cur = await markets.data.trades(condition=market["condition_id"], limit=100, cursor=cur)
            trades += rows
            if not cur or (rows and time.time() - rows[-1].timestamp > 86400):
                break
        snap.flow = flow_metrics(trades, market["yes_token_id"], time.time())
    except Exception as e:
        errors.append(f"flow: {str(e)[:120]}")
    if snap.asset:
        try:
            snap.spot = await spot_client.snapshot(snap.asset)
        except Exception as e:
            errors.append(f"spot: {str(e)[:120]}")
    snap.errors = errors
    db.add(snap)
    db.commit()
    return snap


def view(s: MarketSnapshot) -> dict:
    return {c.name: (getattr(s, c.name).isoformat() if isinstance(getattr(s, c.name), datetime) else getattr(s, c.name)) for c in s.__table__.columns}
