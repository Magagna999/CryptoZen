"""Pre-trade risk checks. Pure functions over a ledger summary + settings."""
from sqlalchemy.orm import Session

from .. import settings_store
from . import portfolio


def check(db: Session, market_id: str, size_usd: float, market: dict | None, edge_ok: bool = True) -> list[dict]:
    cfg = settings_store.load(db)
    r = cfg.risk
    s = portfolio.summary(db)
    exp = portfolio.exposure(db)
    equity = max(s["equity"], 1e-9)
    in_market = next((m["value"] for m in exp["by_market"] if m["market_id"] == market_id), 0.0)
    checks = []

    def add(name, passed, detail):
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    add("Emergency stop", not r.emergency_stop, "Emergency stop is ACTIVE — all trading halted" if r.emergency_stop else "Not engaged")
    add("Position size", size_usd <= r.max_position_usd + 1e-9, f"${size_usd:,.2f} vs limit ${r.max_position_usd:,.2f}")
    add("Available cash", size_usd <= s["cash"] + 1e-9, f"${size_usd:,.2f} vs cash ${s['cash']:,.2f}")
    total_after = (exp["total"] + size_usd) / equity * 100
    add("Total exposure", total_after <= r.max_exposure_pct + 1e-9, f"{total_after:.1f}% after trade vs limit {r.max_exposure_pct:.0f}%")
    conc = (in_market + size_usd) / equity * 100
    add("Market concentration", conc <= r.max_market_concentration_pct + 1e-9, f"{conc:.1f}% in this market vs limit {r.max_market_concentration_pct:.0f}%")
    add("Open positions", s["open_positions"] < r.max_open_positions, f"{s['open_positions']} open vs limit {r.max_open_positions}")
    loss = max(0.0, -s["daily_pnl"])
    add("Daily loss limit", loss < r.max_daily_loss_usd, f"${loss:,.2f} lost in 24h vs limit ${r.max_daily_loss_usd:,.2f}")
    if market is not None:
        add("Market tradable", market.get("active") and market.get("accepting_orders", True), "Market is open for orders" if market.get("active") else "Market is closed")
        f = cfg.filters
        add("Spread", market["spread"] <= f.max_spread + 1e-9, f"{market['spread']:.3f} vs max {f.max_spread:.3f}")
    return checks


def passed(checks: list[dict]) -> bool:
    return all(c["passed"] for c in checks)
