"""AI agent: periodically analyses markets, records decisions and PROPOSES transactions.

The agent never executes anything by itself: every proposal needs a human review plus a wallet signature.
"""
import asyncio
import logging
import random
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from .. import settings_store
from ..config import env
from ..db import SessionLocal
from collections import Counter

from ..marketdata.question import market_kind
from ..models import AgentLog, Decision, LadderScan, LlmCall, MarketSnapshot, Position, Transaction
from ..polymarket.service import markets
from ..marketdata.news import dumps as news_dumps
from . import alerts, decision, estimator, exits, ladders, liquidity, portfolio, risk, snapshots, transactions
from . import news as news_svc
from ..timeutil import as_utc
from .groups import group_key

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


def calls_24h(db: Session) -> int:
    return db.query(LlmCall).filter(LlmCall.ts >= datetime.now(timezone.utc) - timedelta(hours=24)).count()


rng = random.Random()


async def _llm(db: Session, m: dict, source: str, news=None):
    """One LLM call, always logged (also when it fails: it may still have cost tokens)."""
    c = provider_cfg(db)
    call = LlmCall(market_id=m["id"], provider=c["provider"], model=c["model"] or estimator.model_for(c["provider"]), source=source, ok=False)
    db.add(call)
    db.commit()
    est = await estimator.estimate(m, c["key"], c["provider"], c["model"], c["thinking"], news=news)  # raises -> call stays ok=False
    call.ok = True
    db.commit()
    return est


async def analyze_market(db: Session, m: dict, source: str = "manual") -> Decision:
    """Estimate, evaluate, risk-check and (if warranted) propose a transaction for one market.

    Event markets get recent headlines first. For a share of agent analyses a CONTROL run (same question, no news) is also stored, never
    traded, so Analytics can measure whether the news actually improve the forecasts once markets resolve."""
    cfg = settings_store.load(db)
    use_news = cfg.news.enabled and market_kind(m) == "event"
    items, news_errors = [], []
    if use_news:
        try:
            items, news_errors, _ = await news_svc.get_news(db, m, cfg.news)
        except Exception as e:  # news must never block an analysis
            news_errors = [f"{type(e).__name__}: {str(e)[:100]}"]
        if news_errors and not items:
            log.warning("no news for %s: %s", m["id"], news_errors)
    est = await _llm(db, m, source, items or None)
    cash = portfolio.summary(db)["cash"]
    ev = decision.evaluate(m, est["probability"], est["confidence"], cfg, cash)
    d = Decision(market_id=m["id"], question=m["question"], p_model=est["probability"], p_market=m["yes_price"],
                 edge=ev["edge"], confidence=est["confidence"], p_low=est["low"], p_high=est["high"],
                 action=ev["action"], size_usd=ev["size_usd"], rationale=est["rationale"], factors=est["factors"],
                 model=est.get("model", ""), status="no_edge", market_end=datetime.fromisoformat(m["end_date"]) if m["end_date"] else None,
                 news=news_dumps(items) if items else None, arm=("news" if items else "no_news") if use_news else None)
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
    if source == "agent" and items and cfg.news.control_share > 0 and rng.random() < cfg.news.control_share:
        try:  # paired control: identical question WITHOUT the headlines; stored for measurement only
            ce = await _llm(db, m, "agent")
            db.add(Decision(market_id=m["id"], question=m["question"], p_model=ce["probability"], p_market=m["yes_price"], edge=0.0, confidence=ce["confidence"],
                            p_low=ce["low"], p_high=ce["high"], action="HOLD", size_usd=0.0, status="control", rationale=ce["rationale"], factors=ce["factors"],
                            model=ce.get("model", ""), arm="control", pair_of=d.id, market_end=d.market_end, risk_checks=[]))
            db.commit()
        except Exception as e:
            log.warning("control run failed: %s", e)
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
        self.idle_reason: str | None = None
        self.last_skips: dict = {}
        self._task: asyncio.Task | None = None

    def state(self) -> dict:
        return {"running": self.running, "current": self.current, "last_cycle_at": self.last_cycle_at,
                "next_cycle_at": self.next_cycle_at, "cycles": self.cycles, "last_error": self.last_error,
                "idle_reason": self.idle_reason, "last_skips": self.last_skips}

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
            cache = await markets.refresh()
            if not cache.markets:
                raise RuntimeError(f"No market data: {cache.error}")
            if not estimator_status(db)["available"]:
                agent_log(db, "Cycle skipped: no API key configured for the selected AI provider", "warning")
                raise RuntimeError("Estimator unavailable: add an API key in Settings → Agent")
            plan = plan_cycle(db)
            self.idle_reason, self.last_skips = plan["idle_reason"], plan["skipped"]
            self.last_cycle_at = time.time()
            self.cycles += 1
            if plan["idle_reason"]:
                agent_log(db, f"Cycle {self.cycles}: no LLM calls - {plan['idle_reason']}")
                return
            sk = ", ".join(f"{v} {k}" for k, v in plan["skipped"].items() if v)
            agent_log(db, f"Cycle {self.cycles}: analysing {len(plan['picks'])} of {plan['eligible']} eligible markets"
                          f"{' (skipped: ' + sk + ')' if sk else ''}; calls 24h {plan['calls_24h']}/{plan['budget'] or '∞'}")
            for m in plan["picks"]:
                if not self.running:
                    break
                self.current = {"market_id": m["id"], "question": m["question"], "since": time.time()}
                try:
                    d = await analyze_market(db, m, "agent")
                    agent_log(db, f"{m['question'][:70]} → p={d.p_model:.2f} vs market {d.p_market:.2f}, {d.action} ({d.status})")
                except Exception as e:
                    agent_log(db, f"Analysis failed for {m['question'][:60]}: {e}", "error")
            self.current = None


def plan_cycle(db: Session) -> dict:
    """Decide WHICH markets the next cycle would send to the LLM - without calling it. Every skip saves tokens.

    Skips: profiles with use_llm off, markets we already hold or have a pending proposal on, markets whose risk room
    is already used up (asset / group / exposure ... caps), markets unchanged since their last analysis, further
    strikes of an already-picked correlated group, and everything beyond the daily call budget.
    """
    cfg = settings_store.load(db)
    a = cfg.agent
    out = {"idle_reason": None, "picks": [], "skipped": Counter(), "eligible": 0, "eligible_by_kind": Counter(), "calls_24h": calls_24h(db),
           "budget": a.daily_call_budget, "budget_left": None}
    ok, why = risk.can_open_any(db)
    if not ok:
        out["idle_reason"] = why
        return out
    limit = a.markets_per_cycle
    if a.daily_call_budget:
        out["budget_left"] = max(0, a.daily_call_budget - out["calls_24h"])
        if out["budget_left"] == 0:
            out["idle_reason"] = f"daily budget of {a.daily_call_budget} LLM calls used up"
            return out
        limit = min(limit, out["budget_left"])
    held = {p.market_id for p in db.query(Position).filter(Position.status == "open").all()}
    held |= {t.market_id for t in db.query(Transaction).filter(Transaction.status.in_(("proposed", "awaiting_signature"))).all()}
    last: dict[str, Decision] = {}
    for d in db.query(Decision).filter(Decision.created_at >= datetime.now(timezone.utc) - timedelta(minutes=a.reanalyze_after_minutes)).order_by(Decision.created_at):
        last[d.market_id] = d
    now = datetime.now(timezone.utc)
    # a call that FAILED stored no decision, so without this the same market would be retried (and billed) every cycle
    failed = {c.market_id for c in db.query(LlmCall).filter(LlmCall.ok.is_(False), LlmCall.ts >= now - timedelta(minutes=max(a.reanalyze_min_gap_minutes, 60))).all()}
    groups: set[str] = set()
    for m in sorted(markets.cache.markets.values(), key=lambda x: -x["volume_24h"]):
        ok, _ = decision.passes_filters(m, cfg)
        if not ok:
            continue
        kind = market_kind(m)
        out["eligible_by_kind"][kind] += 1
        if not decision.uses_llm(m, cfg):
            out["skipped"]["record-only profile"] += 1
            continue
        out["eligible"] += 1
        if len(out["picks"]) >= limit:
            continue
        if m["id"] in held:
            out["skipped"]["already held/pending"] += 1
            continue
        if m["id"] in failed:
            out["skipped"]["recent failed call (backing off)"] += 1
            continue
        prev = last.get(m["id"])
        if prev is not None:
            age_min = (now - as_utc(prev.created_at)).total_seconds() / 60
            moved = abs(m["yes_price"] - prev.p_market) >= a.reanalyze_min_move and age_min >= a.reanalyze_min_gap_minutes
            if not moved:  # within reanalyze_after_minutes (the query window) and the price has not moved enough
                out["skipped"]["unchanged since last analysis"] += 1
                continue
        g = group_key(m)
        if g in groups:
            out["skipped"]["same correlated group as a pick"] += 1
            continue
        room = risk.size_room(db, m["id"], m, None)
        room.pop("Book depth", None)  # depth is checked later (needs the order book)
        limiting = min(room, key=room.get)
        if room[limiting] < 1.0:
            out["skipped"][f"no room ({limiting})"] += 1
            continue
        groups.add(g)
        out["picks"].append(m)
    out["skipped"] = dict(out["skipped"])
    out["eligible_by_kind"] = dict(out["eligible_by_kind"])
    return out


runner = AgentRunner()


async def sync_once():
    """Refresh markets, settle resolved positions, record equity snapshot."""
    await markets.refresh()
    await sweep_once()
    with SessionLocal() as db:
        ids = {p.market_id for p in db.query(Position).filter(Position.status == "open").all()}
        ids |= {d.market_id for d in db.query(Decision).filter(Decision.resolved_outcome.is_(None)).all()
                if d.market_end and as_utc(d.market_end) <= datetime.now(timezone.utc)}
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
        age = markets.status()["age_seconds"]
        if age is not None and age <= 300:  # never sell on stale prices (API outage): the paper fill would be fiction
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
                          f"24h P&L {s['daily_pnl']:.2f} USD vs limit {cfg.risk.max_daily_loss_usd:.2f}. New trades are blocked.", dedupe_minutes=360)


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
        by_kind: dict[str, list] = {"event": [], "price": [], "updown": []}
        for m in sorted(markets.cache.markets.values(), key=lambda x: -x["volume_24h"]):
            if m["active"] and m["liquidity"] >= cfg.min_liquidity:
                by_kind[market_kind(m)].append(m)
        top = []  # round-robin so rarely traded kinds (events) are recorded too, not drowned by price ladders
        while len(top) < cfg.top_n and any(by_kind.values()):
            for k in by_kind:
                if by_kind[k] and len(top) < cfg.top_n:
                    top.append(by_kind[k].pop(0))
        n = 0
        for m in top:
            try:
                await snapshots.capture(db, m, "sweep")
                n += 1
            except Exception as e:
                log.warning("sweep snapshot failed: %s", e)
        record_ladder_scan(db)
        return n


def record_ladder_scan(db: Session) -> dict:
    """Scan all strike ladders at the current executable prices, keep the summary, and flag any guaranteed-profit pair (once an hour)."""
    r = ladders.scan(list(markets.cache.markets.values()))
    db.add(LadderScan(markets=r["markets"], ladders=r["ladders"], pairs=r["pairs"], mid_violations=r["mid_violations"],
                      touch_violations=r["touch_violations"], profitable=r["profitable"], best_net=r["best_net"], best=r["best"]))
    db.commit()
    if r["profitable"]:
        b = r["best"][0]
        alerts.notify(db, "info", "agent", "Ladder candidate: guaranteed profit after fees",
                      f"{b['event'][:60]} ({b['kind']}, {b['end']}): buy YES '{b['easy']['question'][-40:]}' @ {b['easy']['ask']:.3f} + NO '{b['hard']['question'][-40:]}' "
                      f"(bid {b['hard']['bid']:.3f}) = {b['net']:+.4f}/unit net. Verify depth before trusting: quotes may be stale.", dedupe_minutes=60)
    return r


async def sync_loop():
    while True:
        try:
            await sync_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("sync failed")
        await asyncio.sleep(60)
