"""Pre-trade risk checks and the maximum size each rule allows. Pure functions over a ledger summary + settings."""
from sqlalchemy.orm import Session

from .. import settings_store
from . import portfolio
from .groups import group_key


def _context(db: Session, market_id: str, market: dict | None):
    cfg = settings_store.load(db)
    s, exp = portfolio.summary(db), portfolio.exposure(db)
    equity = max(s["equity"], 1e-9)
    in_market = next((m["value"] for m in exp["by_market"] if m["market_id"] == market_id), 0.0)
    gk = group_key(market) if market else f"m:{market_id}"
    in_group = next((g["value"] for g in exp["by_group"] if g["group"] == gk), 0.0)
    return cfg, s, exp, equity, in_market, gk, in_group


def _asset_of(market: dict | None) -> str | None:
    return (market.get("assets") or [None])[0] if market else None


def _in_asset(exp: dict, asset: str | None) -> float:
    return next((a["value"] for a in exp["by_asset"] if a["asset"] == asset), 0.0) if asset else 0.0


def size_room(db: Session, market_id: str, market: dict | None, depth_usd: float | None) -> dict[str, float]:
    """USD still allowed by each size-based rule (used to clamp an agent proposal instead of just rejecting it)."""
    cfg, s, exp, equity, in_market, _, in_group = _context(db, market_id, market)
    r = cfg.risk
    return {"Position size": r.max_position_usd, "Available cash": s["cash"],
            "Total exposure": r.max_exposure_pct / 100 * equity - exp["total"],
            "Market concentration": r.max_market_concentration_pct / 100 * equity - in_market,
            "Correlated group": r.max_group_pct / 100 * equity - in_group,
            "Asset exposure": (r.max_asset_pct / 100 * equity - _in_asset(exp, _asset_of(market))) if _asset_of(market) else float("inf"),
            "Book depth": (r.max_depth_pct / 100 * depth_usd) if depth_usd is not None else 0.0}


def check(db: Session, market_id: str, size_usd: float, market: dict | None, depth_usd: float | None = None, check_depth: bool = True) -> list[dict]:
    cfg, s, exp, equity, in_market, gk, in_group = _context(db, market_id, market)
    r = cfg.risk
    dd = portfolio.drawdown(db)
    checks = []

    def add(name, passed, detail):
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    add("Emergency stop", not r.emergency_stop, "Emergency stop is ACTIVE — all trading halted" if r.emergency_stop else "Not engaged")
    add("Drawdown", dd["pct"] < r.max_drawdown_pct, f"{dd['pct']:.1f}% below peak ${dd['peak']:,.2f} vs limit {r.max_drawdown_pct:.0f}%")
    add("Position size", size_usd <= r.max_position_usd + 1e-9, f"${size_usd:,.2f} vs limit ${r.max_position_usd:,.2f}")
    add("Available cash", size_usd <= s["cash"] + 1e-9, f"${size_usd:,.2f} vs cash ${s['cash']:,.2f}")
    total_after = (exp["total"] + size_usd) / equity * 100
    add("Total exposure", total_after <= r.max_exposure_pct + 1e-9, f"{total_after:.1f}% after trade vs limit {r.max_exposure_pct:.0f}%")
    conc = (in_market + size_usd) / equity * 100
    add("Market concentration", conc <= r.max_market_concentration_pct + 1e-9, f"{conc:.1f}% in this market vs limit {r.max_market_concentration_pct:.0f}%")
    grp = (in_group + size_usd) / equity * 100
    label = "this market only" if gk.startswith("m:") else (gk[3:] if gk.startswith("ev:") else gk.replace("|", " resolving "))
    add("Correlated group", grp <= r.max_group_pct + 1e-9, f"{grp:.1f}% in {label} vs limit {r.max_group_pct:.0f}%")
    asset = _asset_of(market)
    if asset:
        a_pct = (_in_asset(exp, asset) + size_usd) / equity * 100
        add("Asset exposure", a_pct <= r.max_asset_pct + 1e-9, f"{a_pct:.1f}% in {asset} (all dates) vs limit {r.max_asset_pct:.0f}%")
    if check_depth:
        if depth_usd is None:
            add("Book depth", False, "Order book unavailable — cannot verify liquidity")
        else:
            pct = size_usd / depth_usd * 100 if depth_usd else 100.0
            add("Book depth", pct <= r.max_depth_pct + 1e-9, f"{pct:.1f}% of ${depth_usd:,.0f} depth within 5¢ vs limit {r.max_depth_pct:.0f}%")
    add("Open positions", s["open_positions"] < r.max_open_positions, f"{s['open_positions']} open vs limit {r.max_open_positions}")
    loss = max(0.0, -s["daily_pnl"])
    add("Daily loss limit", loss < r.max_daily_loss_usd, f"${loss:,.2f} lost in 24h vs limit ${r.max_daily_loss_usd:,.2f}")
    if market is not None:
        add("Market tradable", market.get("active") and market.get("accepting_orders", True), "Market is open for orders" if market.get("active") else "Market is closed")
        add("Spread", market["spread"] <= cfg.filters.max_spread + 1e-9, f"{market['spread']:.3f} vs max {cfg.filters.max_spread:.3f}")
    return checks


def passed(checks: list[dict]) -> bool:
    return all(c["passed"] for c in checks)


def can_open_any(db: Session) -> tuple[bool, str | None]:
    """Cheap pre-check done BEFORE spending LLM tokens: is there any way a new position could be opened right now?"""
    cfg = settings_store.load(db)
    r = cfg.risk
    s = portfolio.summary(db)
    dd = portfolio.drawdown(db)
    if r.emergency_stop:
        return False, "emergency stop is active"
    if dd["pct"] >= r.max_drawdown_pct:
        return False, f"drawdown {dd['pct']:.1f}% reached the {r.max_drawdown_pct:.0f}% limit"
    if s["open_positions"] >= r.max_open_positions:
        return False, f"{s['open_positions']} open positions (limit {r.max_open_positions})"
    if max(0.0, -s["daily_pnl"]) >= r.max_daily_loss_usd:
        return False, "daily loss limit reached"
    min_stake = cfg.agent.fixed_stake_usd if cfg.agent.sizing_mode == "fixed" else 1.0
    if s["cash"] < min(min_stake, 1.0) or s["cash"] < 1.0:
        return False, f"cash ${s['cash']:.2f} is below the minimum stake"
    return True, None
