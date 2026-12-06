"""Ledger maths: cash, marks, equity, P&L. All derived from persisted positions."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import settings_store
from ..models import EquitySnapshot, Position
from ..polymarket.service import markets
from ..timeutil import as_utc
from .groups import group_key


def mark_price(pos: Position, market: dict | None) -> float:
    if market:
        return market["yes_price"] if pos.outcome == "YES" else market["no_price"]
    return pos.last_price if pos.last_price is not None else pos.avg_price


def position_view(pos: Position) -> dict:
    market = markets.cache.markets.get(pos.market_id)
    if pos.status == "open":
        price = mark_price(pos, market)
        value = pos.shares * price
        pnl = value - pos.cost
    else:
        price = pos.close_price or 0.0
        value = pos.shares * price
        pnl = pos.realized_pnl or 0.0
    return {
        "id": pos.id, "market_id": pos.market_id, "question": pos.question, "outcome": pos.outcome,
        "shares": pos.shares, "avg_price": pos.avg_price, "cost": pos.cost, "price": price, "value": value,
        "pnl": pnl, "pnl_pct": (pnl / pos.cost * 100) if pos.cost else 0.0, "status": pos.status,
        "opened_at": pos.opened_at.isoformat(), "closed_at": pos.closed_at.isoformat() if pos.closed_at else None,
        "market_end": pos.market_end.isoformat() if pos.market_end else None, "mode": pos.mode,
        "stale": market is None and pos.status == "open", "exit_reason": pos.exit_reason,
    }


def summary(db: Session) -> dict:
    cfg = settings_store.load(db)
    start = cfg.risk.starting_capital
    open_pos = db.query(Position).filter(Position.status == "open").all()
    closed = db.query(Position).filter(Position.status == "closed").all()
    views = [position_view(p) for p in open_pos]
    invested = sum(p.cost for p in open_pos)
    positions_value = sum(v["value"] for v in views)
    realized = sum(p.realized_pnl or 0 for p in closed)
    cash = start + realized - invested
    equity = cash + positions_value
    unrealized = positions_value - invested

    day_ago = datetime.now(timezone.utc) - timedelta(hours=24)
    snap = (
        db.query(EquitySnapshot).filter(EquitySnapshot.ts <= day_ago).order_by(EquitySnapshot.ts.desc()).first()
        or db.query(EquitySnapshot).order_by(EquitySnapshot.ts.asc()).first()
    )
    base = snap.equity if snap else start
    daily = equity - base
    realized_today = sum(
        p.realized_pnl or 0 for p in closed if p.closed_at and as_utc(p.closed_at) >= day_ago
    )
    return {
        "starting_capital": start, "cash": cash, "positions_value": positions_value, "equity": equity,
        "invested": invested, "realized_pnl": realized, "unrealized_pnl": unrealized,
        "total_pnl": equity - start, "total_pnl_pct": (equity - start) / start * 100,
        "daily_pnl": daily, "daily_pnl_pct": (daily / base * 100) if base else 0.0,
        "realized_today": realized_today,
        "open_positions": len(open_pos), "closed_positions": len(closed),
        "mode": cfg.wallet.execution_mode,
    }


def take_snapshot(db: Session, min_gap_seconds: int = 240):
    last = db.query(EquitySnapshot).order_by(EquitySnapshot.ts.desc()).first()
    if last and (datetime.now(timezone.utc) - as_utc(last.ts)).total_seconds() < min_gap_seconds:
        return
    s = summary(db)
    db.add(EquitySnapshot(equity=s["equity"], cash=s["cash"], positions_value=s["positions_value"]))
    db.commit()


def position_group(pos: Position) -> str:
    if pos.group_key:
        return pos.group_key
    m = markets.cache.markets.get(pos.market_id)
    return group_key(m) if m else f"m:{pos.market_id}"


def drawdown(db: Session) -> dict:
    """Peak-to-current equity drop. Peak = highest of starting capital, recorded snapshots and now - unless the user
    released an emergency stop, which starts a NEW baseline (otherwise the old peak would re-trigger the stop forever)."""
    s = summary(db)
    base = settings_store.get_flag(db, "dd_baseline")
    q = db.query(func.max(EquitySnapshot.equity))
    if base:
        since = as_utc(datetime.fromisoformat(base))
        peak = max(s["equity"], q.filter(EquitySnapshot.ts >= since).scalar() or 0.0)
    else:
        peak = max(s["starting_capital"], s["equity"], q.scalar() or 0.0)
    return {"peak": peak, "equity": s["equity"], "pct": (peak - s["equity"]) / peak * 100 if peak else 0.0}


def exposure(db: Session) -> dict:
    open_pos = db.query(Position).filter(Position.status == "open").all()
    views = [position_view(p) for p in open_pos]
    groups: dict[str, float] = {}
    assets: dict[str, float] = {}
    for p_, v in zip(open_pos, views):
        gk = position_group(p_)
        groups[gk] = groups.get(gk, 0.0) + v["value"]
        if not gk.startswith(("m:", "ev:")):
            assets[gk.split("|")[0]] = assets.get(gk.split("|")[0], 0.0) + v["value"]
    total = sum(v["value"] for v in views)
    by_market: dict[str, dict] = {}
    for v in views:
        e = by_market.setdefault(v["market_id"], {"market_id": v["market_id"], "question": v["question"], "value": 0.0})
        e["value"] += v["value"]
    return {"total": total, "by_asset": sorted(({"asset": k, "value": v} for k, v in assets.items()), key=lambda x: -x["value"]),
            "by_group": sorted(({"group": k, "value": v} for k, v in groups.items()), key=lambda x: -x["value"]),
            "by_market": sorted(by_market.values(), key=lambda x: -x["value"]),
            "by_side": {"YES": sum(v["value"] for v in views if v["outcome"] == "YES"),
                        "NO": sum(v["value"] for v in views if v["outcome"] == "NO")}}


def realized_today(db: Session) -> float:
    day_ago = datetime.now(timezone.utc) - timedelta(hours=24)
    return float(
        db.query(func.coalesce(func.sum(Position.realized_pnl), 0.0))
        .filter(Position.status == "closed", Position.closed_at >= day_ago).scalar()
    )
