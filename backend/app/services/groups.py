"""Correlation groups: bets on the same asset that resolve on the same day move together (BTC>90k, >95k, >100k ...),
so for risk purposes they are ONE bet. Markets without a recognised asset are their own group."""


def group_key(market: dict) -> str:
    asset = (market.get("assets") or [None])[0]
    end = (market.get("end_date") or "")[:10]
    return f"{asset}|{end}" if asset and end else f"m:{market['id']}"
