"""Understand what a market is about: price thresholds vs. events. Shared by the app and the research scripts."""
import re

_VALUATION = re.compile(r"\b(fdv|market ?cap|valuation|tvl|ipo|airdrop|tge|launch|listing|committed|raise[sd]?)\b", re.I)
_STRIKE = re.compile(r"\$\s*([\d\.]+)\s*([km]?)\b")
# newer questions drop the "$": "Bitcoin above 60,000 on November 28, 9AM ET?"  (a % is a rate, not a price)
_BARE_STRIKE = re.compile(r"\b(?:above|below|over|under|reach|hit|dip to|fall to|drop to|greater than|less than|higher than|lower than)\s+(\d[\d\.]*)\s*([km]?)\b(?!\s*%)")


def parse_question(q: str):
    """-> (kind, strike) for spot-price threshold markets ('above','below','touch_up','touch_down'), else (None, None)."""
    ql = q.lower().replace(",", "")
    m = _STRIKE.search(ql) or _BARE_STRIKE.search(ql)
    if not m or "between" in ql or "up or down" in ql:
        return None, None
    try:
        k = float(m.group(1).rstrip("."))
    except ValueError:
        return None, None
    k *= {"k": 1e3, "m": 1e6}.get(m.group(2), 1)
    if re.search(r"\b(above|greater than|over|higher than)\b", ql):
        return "above", k
    if re.search(r"\b(below|less than|under|lower than)\b", ql):
        return "below", k
    if re.search(r"\b(reach|hit)\b", ql):
        return "touch_up", k
    if re.search(r"\b(dip|fall|drop)\b", ql):
        return "touch_down", k
    return None, None


def market_kind(m: dict) -> str:
    """'updown' (short up/down candles), 'price' (spot-price thresholds / ranges of a listed asset), else 'event'
    (regulation, launches, valuations, company actions...). Valuation/launch markets mention $ but are NOT spot price."""
    text = f"{m.get('question', '')} {m.get('event_title') or ''}"
    low = text.lower()
    if "up or down" in low:
        return "updown"
    if _VALUATION.search(low):
        return "event"
    if m.get("assets"):
        kind, _ = parse_question(m.get("question", ""))
        if kind or ("between" in low and "$" in low):
            return "price"
    return "event"
