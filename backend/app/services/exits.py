"""Exit rules and the single place where a paper position is closed at the market.

Triggers use the MID price of the outcome held; execution is at the BID (what a taker can really get) minus the
taker exit fee. In a binary market the price can gap to 0 or 1, so stops cannot guarantee a maximum loss.
"""
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from .. import settings_store
from ..models import Position
from . import alerts, fees, portfolio


def _mid_and_bid(pos: Position, m: dict) -> tuple[float, float]:
    if pos.outcome == "YES":
        return m["yes_price"], m["yes_bid"]
    return m["no_price"], max(0.0, 1 - m["yes_ask"])


def exit_reason(pos: Position, m: dict, cfg: settings_store.ExitSettings, now: datetime | None = None) -> str | None:
    if not cfg.enabled or not m.get("active", True) or pos.cost <= 0:
        return None
    mid, _ = _mid_and_bid(pos, m)
    pnl_pct = (pos.shares * mid - pos.cost) / pos.cost * 100
    if cfg.stop_loss_pct > 0 and pnl_pct <= -cfg.stop_loss_pct:
        return f"Stop-loss: {pnl_pct:.0f}% (limit -{cfg.stop_loss_pct:g}%)"
    if cfg.take_profit_pct > 0 and pnl_pct >= cfg.take_profit_pct:
        return f"Take-profit: +{pnl_pct:.0f}% (target +{cfg.take_profit_pct:g}%)"
    if cfg.pre_resolution_hours > 0 and m.get("end_date") and pnl_pct < 0:
        left = (datetime.fromisoformat(m["end_date"]) - (now or datetime.now(timezone.utc))).total_seconds() / 3600
        if 0 < left <= cfg.pre_resolution_hours:
            return f"Pre-resolution exit: losing ({pnl_pct:.0f}%) with {left:.1f}h left (window {cfg.pre_resolution_hours:g}h)"
    return None


def close_at_market(db: Session, pos: Position, m: dict, reason: str) -> Position:
    _, bid = _mid_and_bid(pos, m)
    exit_fee = fees.fee_usd(pos.shares, bid, m.get("fee_rate", 0.0), m.get("fee_exponent", 1.0))  # selling is a taker trade too
    pos.status, pos.closed_at, pos.close_price, pos.exit_reason = "closed", datetime.now(timezone.utc), bid, reason
    pos.realized_pnl = pos.shares * bid - exit_fee - pos.cost
    db.commit()
    portfolio.take_snapshot(db, 0)
    return pos


def run_exits(db: Session, markets_cache: dict[str, dict]) -> list[Position]:
    cfg = settings_store.load(db).exits
    closed = []
    if not cfg.enabled:
        return closed
    for pos in db.query(Position).filter(Position.status == "open").all():
        m = markets_cache.get(pos.market_id)
        reason = exit_reason(pos, m, cfg) if m else None
        if reason:
            close_at_market(db, pos, m, reason)
            alerts.notify(db, "warning", "transaction", f"Position closed automatically: {reason.split(':')[0]}",
                          f"{pos.question[:80]} - realized {pos.realized_pnl:+.2f} USD ({reason})")
            closed.append(pos)
    return closed
