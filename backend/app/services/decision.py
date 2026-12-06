"""Pure decision logic: market + estimate + settings -> action. No I/O, fully unit-testable."""
from datetime import datetime, timezone

from ..settings_store import AppSettings
from ..marketdata.question import market_kind
from . import fees


def passes_filters(m: dict, cfg: AppSettings) -> tuple[bool, str]:
    """Is this market tradable and inside an enabled strategy profile's horizon?  (profile `use_llm` is checked separately)"""
    f = cfg.filters
    if not m["active"] or not m["accepting_orders"] or not m["enable_order_book"]:
        return False, "market not tradable"
    if m["liquidity"] < f.min_liquidity:
        return False, f"liquidity {m['liquidity']:.0f} < {f.min_liquidity:.0f}"
    if m["volume"] < f.min_volume:
        return False, f"volume {m['volume']:.0f} < {f.min_volume:.0f}"
    if m["spread"] > f.max_spread:
        return False, f"spread {m['spread']:.3f} > {f.max_spread:.3f}"
    kind = market_kind(m)
    prof = getattr(cfg.profiles, {"event": "events", "price": "price", "updown": "updown"}[kind])
    if not prof.enabled:
        return False, f"profile '{kind}' is off"
    if m["end_date"]:
        days = (datetime.fromisoformat(m["end_date"]) - datetime.now(timezone.utc)).total_seconds() / 86400
        if days < prof.min_days or days > prof.max_days:
            return False, f"resolves in {days:.1f}d (profile '{kind}' allows {prof.min_days:g}-{prof.max_days:g}d)"
    kws = [k.strip().lower() for k in f.keywords.split(",") if k.strip()]
    if kws and not any(k in m["question"].lower() for k in kws):
        return False, "no keyword match"
    return True, ""


def uses_llm(m: dict, cfg: AppSettings) -> bool:
    return getattr(cfg.profiles, {"event": "events", "price": "price", "updown": "updown"}[market_kind(m)]).use_llm


def evaluate(m: dict, p_model: float, confidence: float, cfg: AppSettings, cash: float) -> dict:
    """Edge per side vs. the ALL-IN price actually paid (ask + taker fee), then sizing.

    Sizing is a fixed stake by default: Kelly needs a calibrated edge and none has been demonstrated out-of-sample.
    """
    rate, exp = m.get("fee_rate", 0.0), m.get("fee_exponent", 1.0)
    cost_yes, cost_no = fees.all_in_cost(m["yes_ask"], rate, exp), fees.all_in_cost(m["no_ask"], rate, exp)
    edge_yes, edge_no = p_model - cost_yes, (1 - p_model) - cost_no
    side, price, cost, edge = ("YES", m["yes_ask"], cost_yes, edge_yes) if edge_yes >= edge_no else ("NO", m["no_ask"], cost_no, edge_no)
    a = cfg.agent
    base = {"side": side, "edge": edge, "price": price, "fee_per_share": fees.fee_per_share(price, rate, exp)}
    if edge < a.min_edge:
        return {**base, "action": "HOLD", "size_usd": 0.0, "reason": f"net edge {edge:+.3f} (after fees) below minimum {a.min_edge:.3f}"}
    if confidence < a.min_confidence:
        return {**base, "action": "HOLD", "size_usd": 0.0, "reason": f"confidence {confidence:.2f} below minimum {a.min_confidence:.2f}"}
    if a.sizing_mode == "fixed":
        size = a.fixed_stake_usd
    else:
        p_win = p_model if side == "YES" else 1 - p_model
        kelly = max(0.0, (p_win - cost) / (1 - cost)) if cost < 1 else 0.0
        size = cash * kelly * a.kelly_fraction * confidence
    size = round(min(size, cfg.risk.max_position_usd, cash), 2)
    if size < 1.0:
        return {**base, "action": "HOLD", "size_usd": 0.0, "reason": "stake below $1"}
    return {**base, "action": f"BUY_{side}", "size_usd": size, "reason": ""}
