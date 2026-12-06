"""Correlation groups for risk and for choosing what to analyse.

* price markets: same asset resolving the same day move together (BTC>90k, >95k, >100k ...) -> "BTC|2026-12-31"
* event markets: strikes/variants of the same Polymarket event (FDV ladders, "by June"/"by December") -> "ev:<event title>"
* anything else is its own group.
"""
from ..marketdata.question import market_kind


def group_key(market: dict) -> str:
    if market_kind(market) == "event" and market.get("event_title"):
        return f"ev:{market['event_title']}"
    asset = (market.get("assets") or [None])[0]
    end = (market.get("end_date") or "")[:10]
    return f"{asset}|{end}" if asset and end else f"m:{market['id']}"
