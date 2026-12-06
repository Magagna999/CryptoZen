"""Pure decision logic: market + estimate + settings -> action. No I/O, fully unit-testable."""
from datetime import datetime, timezone

from ..settings_store import AppSettings


def passes_filters(m: dict, cfg: AppSettings) -> tuple[bool, str]:
    f = cfg.filters
    if not m["active"] or not m["accepting_orders"] or not m["enable_order_book"]:
        return False, "market not tradable"
    if m["liquidity"] < f.min_liquidity:
        return False, f"liquidity {m['liquidity']:.0f} < {f.min_liquidity:.0f}"
    if m["volume"] < f.min_volume:
        return False, f"volume {m['volume']:.0f} < {f.min_volume:.0f}"
    if m["spread"] > f.max_spread:
        return False, f"spread {m['spread']:.3f} > {f.max_spread:.3f}"
    if m["end_date"]:
        days = (datetime.fromisoformat(m["end_date"]) - datetime.now(timezone.utc)).total_seconds() / 86400
        if days < f.min_days_to_resolution or days > f.max_days_to_resolution:
            return False, f"resolves in {days:.1f}d (allowed {f.min_days_to_resolution:g}-{f.max_days_to_resolution:g}d)"
    kws = [k.strip().lower() for k in f.keywords.split(",") if k.strip()]
    if kws and not any(k in m["question"].lower() for k in kws):
        return False, "no keyword match"
    return True, ""


def evaluate(m: dict, p_model: float, confidence: float, cfg: AppSettings, cash: float) -> dict:
    """Edge per side vs. the price we would actually pay (ask), fractional-Kelly sizing."""
    edge_yes = p_model - m["yes_ask"]
    edge_no = (1 - p_model) - m["no_ask"]
    side, price, edge = ("YES", m["yes_ask"], edge_yes) if edge_yes >= edge_no else ("NO", m["no_ask"], edge_no)
    a = cfg.agent
    if edge < a.min_edge:
        return {"action": "HOLD", "side": side, "edge": edge, "price": price, "size_usd": 0.0, "reason": f"edge {edge:+.3f} below minimum {a.min_edge:.3f}"}
    if confidence < a.min_confidence:
        return {"action": "HOLD", "side": side, "edge": edge, "price": price, "size_usd": 0.0, "reason": f"confidence {confidence:.2f} below minimum {a.min_confidence:.2f}"}
    p_win = p_model if side == "YES" else 1 - p_model
    kelly = max(0.0, (p_win - price) / (1 - price)) if price < 1 else 0.0
    size = min(cash * kelly * a.kelly_fraction * confidence, cfg.risk.max_position_usd, cash)
    size = round(size, 2)
    if size < 1.0:
        return {"action": "HOLD", "side": side, "edge": edge, "price": price, "size_usd": 0.0, "reason": "Kelly size below $1"}
    return {"action": f"BUY_{side}", "side": side, "edge": edge, "price": price, "size_usd": size, "reason": ""}
