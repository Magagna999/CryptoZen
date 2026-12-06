"""AI agent: periodically analyses markets, records decisions and PROPOSES transactions.

The agent never executes anything by itself: every proposal needs a human review plus a wallet signature.
"""
import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from .. import settings_store
from ..config import env
from ..db import SessionLocal
from ..models import AgentLog, Decision, MarketSnapshot, Position
from ..polymarket.service import markets
from . import alerts, decision, estimator, exits, liquidity, portfolio, risk, snapshots, transactions

log = logging.getLogger(__name__)


def provider_cfg(db: Session) -> dict:
    a = settings_store.load(db).agent
    key = settings_store.get_secret(db, a.provider) or (env.deepseek_api_key if a.provider == "deepseek" else env.anthropic_api_key)
    return {"provider": a.provider, "model": a.model, "thinking": a.thinking, "key": key}


def api_key(db: Session) -> str:
    return provider_cfg(db)["key"]


def estimator_status(db: Session) -> dict:
    c = provider_cfg(db)
    return estimator.status(c["provider"], c["key"], c["model"])


def agent_log(db: Session, msg: str, level="info"):
    db.add(AgentLog(message=msg, level=level))
    db.commit()


async def analyze_market(db: Session, m: dict) -> Decision:
    """Estimate, evaluate, risk-check and (if warranted) propose a transaction for one market."""
    cfg = settings_store.load(db)
    c = provider_cfg(db)
    est = await estimator.estimate(m, c["key"], c["provider"], c["model"], c["thinking"])
    cash = portfolio.summary(db)["cash"]
    ev = decision.evaluate(m, est["probability"], est["confidence"], cfg, cash)
    d = Decision(market_id=m["id"], question=m["question"], p_model=est["probability"], p_market=m["yes_price"],
                 edge=ev["edge"], confidence=est["confidence"], p_low=est["low"], p_high=est["high"],
                 action=ev["action"], size_usd=ev["size_usd"], rationale=est["rationale"], factors=est["factors"],
                 model=est.get("model", ""), status="no_edge", market_end=datetime.fromisoformat(m["end_date"]) if m["end_date"] else None)
    if ev["action"] != "HOLD":  # clamp the stake to what every size-based rule still allows (instead of just rejecting)
        depth = await liquidity.side_depth_usd(m, ev["side"])
        room = risk.size_room(db, m["id"], m, depth)
        limiting = min(room, key=room.get)
        clamped = round(min(ev["size_usd"], room[limiting]), 2)
        if clamped < 1.0:
            ev = {**ev, "action": "HOLD", "size_usd": 0.0, "reason": f"no room: {limiting} allows only ${max(room[limiting], 0):.2f}"}
        elif clamped < ev["size_usd"]:
            ev = {**ev, "size_usd": clamped, "reason": f"stake reduced to ${clamped:.2f} by {limiting}"}
        d.size_usd = ev["size_usd"]
    d.action = ev["action"]
    if ev["action"] == "HOLD":
        d.risk_checks = [{"name": "Decision", "passed": True, "detail": ev["reason"]}]
    else:
        checks = risk.check(db, m["id"], ev["size_usd"], m, depth)
        d.risk_checks = checks + ([{"name": "Sizing", "passed": True, "detail": ev["reason"]}] if ev["reason"] else [])
        if risk.passed(checks):
            tx = await transactions.create(db, m, ev["side"], ev["size_usd"], ev["price"], "agent", est["probability"], None, depth)
            d.status, d.tx_id = "proposed", tx.id
        else:
            d.status = "blocked"
            alerts.notify(db, "warning", "risk", "Trade blocked by risk checks",
                          f"{m['question'][:80]}: " + "; ".join(c["name"] for c in checks if not c["passed"]))
    db.add(d)
    db.commit()
    try:  # forward-record the exact market context this decision was made in
        await snapshots.capture(db, m, "decision", d.id)
    except Exception as e:
        log.warning("snapshot failed: %s", e)
    if d.tx_id:
        tx = db.get(transactions.Transaction, d.tx_id)
        tx.decision_id = d.id
        db.commit()
        alerts.notify(db, "info", "agent", f"New proposal: {ev['action'].replace('_', ' ')}",
                      f"{m['question'][:90]} — edge {ev['edge']:+.1%}, ${ev['size_usd']:.2f}")
    return d


class AgentRunner:
    def __init__(self):
        self.running = False
        self.current: dict | None = None
        self.last_cycle_at: float | None = None
        self.next_cycle_at: float | None = None
        self.cycles = 0
        self.last_error: str | None = None
        self._task: asyncio.Task | None = None

    def state(self) -> dict:
        return {"running": self.running, "current": self.current, "last_cycle_at": self.last_cycle_at,
                "next_cycle_at": self.next_cycle_at, "cycles": self.cycles, "last_error": self.last_error}

    def start(self):
        if self.running:
            return
        self.running = True
        self._task = asyncio.create_task(self._loop())
        with SessionLocal() as db:
            settings_store.set_flag(db, "agent_running", True)
            agent_log(db, "Agent started")

    async def stop(self, reason="Agent stopped"):
        self.running, self.current, self.next_cycle_at = False, None, None
        if self._task:
            self._task.cancel()
            self._task = None
        with SessionLocal() as db:
            settings_store.set_flag(db, "agent_running", False)
            agent_log(db, reason)

    async def _loop(self):
        while self.running:
            try:
                await self.cycle()
                self.last_error = None
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.last_error = f"{type(e).__name__}: {e}"[:300]
                with SessionLocal() as db:
                    agent_log(db, f"Cycle error: {self.last_error}", "error")
            with SessionLocal() as db:
                interval = settings_store.load(db).agent.interval_minutes
            self.next_cycle_at = time.time() + interval * 60
            await asyncio.sleep(interval * 60)

    async def cycle(self):
        with SessionLocal() as db:
            cfg = settings_store.load(db)
            if cfg.risk.emergency_stop:
                agent_log(db, "Cycle skipped: emergency stop active", "warning")
                return
            if not estimator_status(db)["available"]:
                agent_log(db, "Cycle skipped: no Anthropic API key configured", "warning")
                raise RuntimeError("Estimator unavailable: add an API key in Settings → Agent")
            cache = await markets.refresh()
            if not cache.markets:
                raise RuntimeError(f"No market data: {cache.error}")
            recent = {d.market_id for d in db.query(Decision).filter(
                Decision.created_at >= datetime.now(timezone.utc) - timedelta(minutes=cfg.agent.reanalyze_after_minutes)).all()}
            cands = [m for m in sorted(cache.markets.values(), key=lambda x: -x["volume_24h"])
                     if m["id"] not in recent and decision.passes_filters(m, cfg)[0]][: cfg.agent.markets_per_cycle]
            agent_log(db, f"Cycle {self.cycles + 1}: {len(cands)} markets to analyse (of {len(cache.markets)} crypto markets)")
            for m in cands:
                if not self.running:
                    break
                self.current = {"market_id": m["id"], "question": m["question"], "since": time.time()}
                try:
                    d = await analyze_market(db, m)
                    agent_log(db, f"{m['question'][:70]} → p={d.p_model:.2f} vs market {d.p_market:.2f}, {d.action} ({d.status})")
                except Exception as e:
                    agent_log(db, f"Analysis failed for {m['question'][:60]}: {e}", "error")
            self.current, self.last_cycle_at = None, time.time()
            self.cycles += 1


runner = AgentRunner()


async def sync_once():
    """Refresh markets, settle resolved positions, record equity snapshot."""
    await markets.refresh()
    await sweep_once()
    with SessionLocal() as db:
        ids = {p.market_id for p in db.query(Position).filter(Position.status == "open").all()}
        ids |= {d.market_id for d in db.query(Decision).filter(Decision.resolved_outcome.is_(None)).all()
                if d.market_end and d.market_end <= datetime.now(timezone.utc).replace(tzinfo=d.market_end.tzinfo)}
        ids |= {r[0] for r in db.query(MarketSnapshot.market_id).filter(MarketSnapshot.resolved_yes.is_(None)).distinct().limit(400).all()
                if r[0] not in markets.cache.markets}  # snapshot markets that left the open-market list: check how they ended
        for mid in list(ids)[:40]:
            m = await markets.get_market(mid)
            if m and m["closed"] and m["resolved_yes"] is not None:
                settle(db, mid, m["resolved_yes"])
        # mark open positions
        for p in db.query(Position).filter(Position.status == "open").all():
            m = markets.cache.markets.get(p.market_id)
            if m:
                p.last_price = m["yes_price"] if p.outcome == "YES" else m["no_price"]
        db.commit()
        exits.run_exits(db, markets.cache.markets)  # risk-reducing, so it also runs during an emergency stop
        portfolio.take_snapshot(db)
        s = portfolio.summary(db)
        cfg = settings_store.load(db)
        dd = portfolio.drawdown(db)
        if dd["pct"] >= cfg.risk.max_drawdown_pct and not cfg.risk.emergency_stop:
            cfg.risk.emergency_stop = True
            settings_store.save(db, cfg)
            alerts.notify(db, "critical", "risk", "EMERGENCY STOP engaged automatically",
                          f"Drawdown {dd['pct']:.1f}% from peak ${dd['peak']:,.2f} reached the {cfg.risk.max_drawdown_pct:.0f}% limit. "
                          "The agent is stopped and no trade can be authorized until you release it (Risk Management).")
            await runner.stop("Agent stopped: drawdown limit reached")
        if s["daily_pnl"] <= -cfg.risk.max_daily_loss_usd and not cfg.risk.emergency_stop:
            alerts.notify(db, "critical", "risk", "Daily loss limit reached",
                          f"24h P&L {s['daily_pnl']:.2f} USD vs limit {cfg.risk.max_daily_loss_usd:.2f}. New trades are blocked.")


def settle(db: Session, market_id: str, resolved_yes: int):
    db.query(MarketSnapshot).filter(MarketSnapshot.market_id == market_id, MarketSnapshot.resolved_yes.is_(None)).update({"resolved_yes": resolved_yes})
    for d in db.query(Decision).filter(Decision.market_id == market_id, Decision.resolved_outcome.is_(None)).all():
        d.resolved_outcome = resolved_yes
    for p in db.query(Position).filter(Position.market_id == market_id, Position.status == "open").all():
        win = (p.outcome == "YES") == bool(resolved_yes)
        p.status, p.closed_at, p.close_price = "closed", datetime.now(timezone.utc), 1.0 if win else 0.0
        p.realized_pnl = p.shares * p.close_price - p.cost
        alerts.notify(db, "info", "transaction", f"Position settled: {'WON' if win else 'LOST'}",
                      f"{p.question[:80]} — P&L {p.realized_pnl:+.2f} USD")
    db.commit()


_last_sweep = 0.0


async def sweep_once(force: bool = False) -> int:
    """Record snapshots of the most-traded markets (independent of the AI agent / API key)."""
    global _last_sweep
    with SessionLocal() as db:
        cfg = settings_store.load(db).recording
        if not cfg.enabled or (not force and time.time() - _last_sweep < cfg.interval_minutes * 60):
            return 0
        _last_sweep = time.time()
        top = [m for m in sorted(markets.cache.markets.values(), key=lambda x: -x["volume_24h"])
               if m["active"] and m["liquidity"] >= cfg.min_liquidity][: cfg.top_n]
        n = 0
        for m in top:
            try:
                await snapshots.capture(db, m, "sweep")
                n += 1
            except Exception as e:
                log.warning("sweep snapshot failed: %s", e)
        return n


async def sync_loop():
    while True:
        try:
            await sync_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("sync failed")
        await asyncio.sleep(60)
