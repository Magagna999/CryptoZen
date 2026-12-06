"""Depth of the order book on the side an order would take (USD within 5c of the touch)."""
from ..polymarket.service import markets
from .snapshots import book_metrics


async def side_depth_usd(market: dict, outcome: str) -> float | None:
    """BUY YES lifts the asks of the YES book; BUY NO is equivalent to selling YES into its bids. None if unavailable."""
    try:
        m = book_metrics(await markets.clob.order_book(market["yes_token_id"]))
    except Exception:
        return None
    if not m:
        return None
    return m["ask_depth_5c_usd"] if outcome == "YES" else m["bid_depth_5c_usd"]
