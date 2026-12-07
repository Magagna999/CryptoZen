"""Performance analytics from persisted decisions, positions and equity snapshots."""
import math
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..models import Decision, EquitySnapshot, Position


def brier(pairs):  # [(p, outcome)]
    return sum((p - o) ** 2 for p, o in pairs) / len(pairs) if pairs else None


def log_loss(pairs):
    e = 1e-6
    return -sum(o * math.log(min(1 - e, max(e, p))) + (1 - o) * math.log(min(1 - e, max(e, 1 - p))) for p, o in pairs) / len(pairs) if pairs else None


def max_drawdown(equities: list[float]) -> dict:
    peak, mdd, mdd_pct = (equities[0] if equities else 0), 0.0, 0.0
    for e in equities:
        peak = max(peak, e)
        mdd = max(mdd, peak - e)
        mdd_pct = max(mdd_pct, (peak - e) / peak * 100 if peak else 0)
    return {"usd": mdd, "pct": mdd_pct}


def compute(db: Session) -> dict:
    resolved = db.query(Decision).filter(Decision.resolved_outcome.isnot(None), or_(Decision.arm.is_(None), Decision.arm != "control")).all()
    model_pairs = [(d.p_model, d.resolved_outcome) for d in resolved]
    market_pairs = [(d.p_market, d.resolved_outcome) for d in resolved]
    bins = []
    for lo in [i / 10 for i in range(10)]:
        rows = [(p, o) for p, o in model_pairs if lo <= p < lo + 0.1 or (lo == 0.9 and p == 1.0)]
        if rows:
            bins.append({"bin": f"{lo:.1f}-{lo + 0.1:.1f}", "predicted": sum(p for p, _ in rows) / len(rows),
                         "observed": sum(o for _, o in rows) / len(rows), "n": len(rows)})
    closed = db.query(Position).filter(Position.status == "closed").all()
    wins = [p for p in closed if (p.realized_pnl or 0) > 0]
    snaps = db.query(EquitySnapshot).order_by(EquitySnapshot.ts).all()
    cum, series = 0.0, []
    for p in sorted(closed, key=lambda p: p.closed_at):
        cum += p.realized_pnl or 0
        series.append({"ts": p.closed_at.isoformat(), "cumulative_pnl": cum})
    return {
        "resolved_predictions": len(resolved),
        "brier_model": brier(model_pairs), "brier_market": brier(market_pairs),
        "log_loss_model": log_loss(model_pairs), "log_loss_market": log_loss(market_pairs),
        "calibration": bins,
        "closed_trades": len(closed), "win_rate": (len(wins) / len(closed) * 100) if closed else None,
        "avg_win": sum(p.realized_pnl for p in wins) / len(wins) if wins else None,
        "avg_loss": (sum(p.realized_pnl for p in closed if (p.realized_pnl or 0) <= 0) / max(1, len(closed) - len(wins))) if closed else None,
        "realized_pnl": sum(p.realized_pnl or 0 for p in closed),
        "max_drawdown": max_drawdown([s.equity for s in snaps]) if snaps else None,
        "equity_points": len(snaps), "pnl_series": series,
        "models": [{"model": m, "n": sum(1 for d in resolved if d.model == m),
                    "brier": brier([(d.p_model, d.resolved_outcome) for d in resolved if d.model == m])}
                   for m in sorted({d.model for d in resolved})],
    }


def news_ab(db: Session, boot: int = 2000) -> dict:
    """Do headlines improve the forecast? Paired comparison on the SAME markets: news run vs no-news control vs the market price.
    Pure Python on purpose: the app must not depend on the optional research libraries (numpy/pandas)."""
    import random

    ctrl = {c.pair_of: c for c in db.query(Decision).filter(Decision.arm == "control").all() if c.pair_of}
    news = {d.id: d for d in db.query(Decision).filter(Decision.arm == "news").all()}
    pairs = [(news[i], c) for i, c in ctrl.items() if i in news]
    done = [(n, c) for n, c in pairs if n.resolved_outcome is not None]
    out = {"pairs": len(pairs), "resolved": len(done), "pending": len(pairs) - len(done), "news_runs": len(news),
           "no_news_runs": db.query(Decision).filter(Decision.arm == "no_news").count(), "min_for_conclusion": 30}
    if not done:
        return out
    mean = lambda xs: sum(xs) / len(xs)  # noqa: E731
    bn = [(n.p_model - n.resolved_outcome) ** 2 for n, _ in done]
    bc = [(c.p_model - n.resolved_outcome) ** 2 for n, c in done]
    bm = [(n.p_market - n.resolved_outcome) ** 2 for n, _ in done]
    gain = [c_ - n_ for n_, c_ in zip(bn, bc)]  # >0: the news run was closer to the truth than the control
    groups: dict[str, list[int]] = {}
    for i, (n, _) in enumerate(done):
        groups.setdefault(n.market_id, []).append(i)  # several analyses of one market are ONE cluster
    keys, rng, means = list(groups), random.Random(7), []
    for _ in range(boot):
        pick = [i for k in (rng.choice(keys) for _ in keys) for i in groups[k]]
        means.append(mean([gain[i] for i in pick]))
    means.sort()
    out.update({"brier_news": mean(bn), "brier_control": mean(bc), "brier_market": mean(bm), "gain_vs_control": mean(gain),
                "gain_ci": [means[int(0.025 * boot)], means[int(0.975 * boot) - 1]], "news_vs_market": mean(bm) - mean(bn),
                "markets": len(keys), "conclusive": len(done) >= 30 and len(keys) >= 15})
    return out
