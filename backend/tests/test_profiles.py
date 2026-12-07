"""Strategy profiles and token saving: the plan must skip everything that cannot become a trade BEFORE any LLM call."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import settings_store
from app.db import SessionLocal, init_db
from app.main import app
from app.marketdata.question import market_kind
from app.models import Decision, EquitySnapshot, LlmCall, MarketSnapshot, Position, Transaction
from app.polymarket.models import Market
from app.polymarket.service import markets
from app.services import agent, decision, estimator
from app.services.groups import group_key

from .fixtures import gamma_event, gamma_market

init_db()


def iso(days):
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:00:00Z")


def mk(id, q, days=30, vol=500000, **o):
    raw = gamma_market(id, q, endDate=iso(days), liquidityNum=90000, volumeNum=vol, volume24hr=vol / 10, **o)
    return Market.from_gamma(raw, gamma_event([raw], title=q)).model_dump(mode="json")


def cfg_update(**kw):
    with SessionLocal() as db:
        s = settings_store.load(db)
        for k, v in kw.items():
            *path, name = k.split("__")
            obj = s
            for part in path:
                obj = getattr(obj, part)
            setattr(obj, name, v)
        settings_store.save(db, s)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    with SessionLocal() as db:
        for t in ("positions", "transactions", "decisions", "alerts", "equity_snapshots", "settings", "agent_logs", "market_snapshots", "llm_calls"):
            db.execute(text(f"DELETE FROM {t}"))
        db.commit()
    ms = [mk("e1", "Will the Clarity Act be signed into law in 2026?", 40, vol=900000), mk("e2", "Will Coinbase list the XYZ token by March?", 60, vol=400000),
          mk("p1", "Will Bitcoin dip to $40,000 by December 31, 2026?", 20, vol=800000), mk("p2", "Will Bitcoin dip to $35,000 by December 31, 2026?", 20, vol=700000),
          mk("p3", "Will Ethereum dip to $1,000 by December 31, 2026?", 20, vol=600000), mk("u1", "Bitcoin Up or Down - December 7, 3:00PM-3:05PM ET", 0.4, vol=300000),
          mk("f1", "Lighter FDV above $2B one day after launch?", 10, vol=200000)]
    markets.cache.markets = {m["id"]: m for m in ms}
    markets.cache.fetched_at = 1e12


def plan():
    with SessionLocal() as db:
        return agent.plan_cycle(db)


def ids(p):
    return [m["id"] for m in p["picks"]]


def add_decision(db, mid, p_market, minutes_ago):
    db.add(Decision(market_id=mid, question="q", p_model=0.5, p_market=p_market, edge=0, confidence=0.5, p_low=0.4, p_high=0.6, action="HOLD", status="no_edge",
                    created_at=datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)))
    db.commit()


# ------------------------------------------------------------------ classification
@pytest.mark.parametrize("id,kind", [("e1", "event"), ("e2", "event"), ("p1", "price"), ("p3", "price"), ("u1", "updown"), ("f1", "event")])
def test_market_kinds(id, kind):
    assert market_kind(markets.cache.markets[id]) == kind  # FDV/launch markets mention $ but are events, not spot price


# ------------------------------------------------------------------ profiles
def test_default_profiles_send_only_events_to_the_llm():
    p = plan()
    assert set(ids(p)) <= {"e1", "e2", "f1"} and "p1" not in ids(p) and "u1" not in ids(p)
    assert p["skipped"]["record-only profile"] == 4                      # p1 p2 p3 u1
    assert p["eligible_by_kind"] == {"event": 3, "price": 3, "updown": 1}
    with SessionLocal() as db:
        cfg = settings_store.load(db)
        assert not decision.uses_llm(markets.cache.markets["p1"], cfg) and decision.uses_llm(markets.cache.markets["e1"], cfg)


def test_profile_can_be_turned_on_or_off_and_respects_its_horizon():
    cfg_update(profiles__price__use_llm=True)
    assert {"p1", "p3"} <= set(ids(plan()))
    cfg_update(profiles__events__enabled=False)
    p = plan()
    assert not {"e1", "e2", "f1"} & set(ids(p)) and p["eligible_by_kind"].get("event", 0) == 0     # disabled => not even eligible
    cfg_update(profiles__events__enabled=True, profiles__events__max_days=45)
    assert "e2" not in ids(plan())                                          # 60d > 45d window
    with SessionLocal() as db:
        ok, why = decision.passes_filters(markets.cache.markets["e2"], settings_store.load(db))
        assert not ok and "profile 'event' allows" in why


# ------------------------------------------------------------------ token saving
def test_skips_markets_already_held_or_pending():
    with SessionLocal() as db:
        m = markets.cache.markets["e1"]
        db.add(Position(market_id="e1", question="q", outcome="YES", shares=10, avg_price=0.3, cost=3, group_key=group_key(m), market_end=datetime.now(timezone.utc)))
        db.add(Transaction(market_id="e2", question="q", outcome="YES", price=0.3, size_usd=15, shares=50, status="proposed"))
        db.commit()
    p = plan()
    assert "e1" not in ids(p) and "e2" not in ids(p) and p["skipped"]["already held/pending"] == 2 and ids(p) == ["f1"]


def test_skips_unchanged_but_reanalyses_when_price_moved():
    with SessionLocal() as db:
        add_decision(db, "e1", markets.cache.markets["e1"]["yes_price"], 120)     # same price 2h ago
        add_decision(db, "e2", markets.cache.markets["e2"]["yes_price"] + 0.12, 120)  # market moved 12pp since
        add_decision(db, "f1", markets.cache.markets["f1"]["yes_price"] + 0.12, 5)    # moved but analysed only 5 min ago
    p = plan()
    assert ids(p) == ["e2"] and p["skipped"]["unchanged since last analysis"] == 2
    cfg_update(agent__reanalyze_after_minutes=60)                              # e1/e2 (2h old) now exceed the max age => re-asked regardless;
    assert set(ids(plan())) == {"e1", "e2"}                                    # f1 (5 min old, moved) is still inside the 30 min minimum gap


def test_reanalysis_after_max_age_even_if_nothing_moved():
    with SessionLocal() as db:
        add_decision(db, "e1", markets.cache.markets["e1"]["yes_price"], 60 * 30)  # 30h ago, default max age is 24h
    assert "e1" in ids(plan())


def test_one_pick_per_correlated_group_and_no_room_is_skipped_before_the_llm():
    cfg_update(profiles__price__use_llm=True)
    p = plan()
    assert [i for i in ids(p) if i in ("p1", "p2")] == ["p1"] and p["skipped"]["same correlated group as a pick"] == 1  # one strike per day/asset
    with SessionLocal() as db:  # fill the BTC asset cap (25% of $1000) with positions on OTHER markets
        for mid, usd in (("x1", 140), ("x2", 125)):
            db.add(Position(market_id=mid, question="q", outcome="YES", shares=usd / 0.31, avg_price=0.31, cost=usd, last_price=0.31, group_key=f"BTC|2027-0{1 if mid == 'x1' else 2}-01"))
        db.commit()
    cfg_update(risk__max_group_pct=100, risk__max_market_concentration_pct=100, risk__max_exposure_pct=100)
    p = plan()
    assert "p1" not in ids(p) and any(k.startswith("no room (Asset exposure)") for k in p["skipped"])
    assert "p3" in ids(p)  # ETH still has room


def test_idle_reasons_cost_zero_calls():
    assert plan()["idle_reason"] is None
    cfg_update(risk__emergency_stop=True)
    assert "emergency stop" in plan()["idle_reason"] and plan()["picks"] == []
    cfg_update(risk__emergency_stop=False, risk__max_open_positions=1)
    with SessionLocal() as db:
        db.add(Position(market_id="z", question="q", outcome="YES", shares=1, avg_price=.3, cost=1, last_price=.3)); db.commit()
    assert "open positions" in plan()["idle_reason"]
    cfg_update(risk__max_open_positions=10)
    with SessionLocal() as db:
        db.add(EquitySnapshot(ts=datetime.now(timezone.utc) - timedelta(hours=30), equity=1300.0, cash=1300.0, positions_value=0.0)); db.commit()
    assert "drawdown" in plan()["idle_reason"]


def test_daily_budget_limits_picks_and_then_idles():
    cfg_update(agent__daily_call_budget=2, agent__markets_per_cycle=5)
    assert len(plan()["picks"]) == 2                      # 3 eligible events, budget allows 2
    with SessionLocal() as db:
        db.add_all([LlmCall(market_id="a", provider="x", source="agent"), LlmCall(market_id="b", provider="x", source="agent")]); db.commit()
    p = plan()
    assert p["picks"] == [] and "daily budget" in p["idle_reason"] and p["calls_24h"] == 2
    with SessionLocal() as db:  # calls older than 24h do not count
        db.execute(text("UPDATE llm_calls SET ts = :t"), {"t": datetime.now(timezone.utc) - timedelta(hours=25)}); db.commit()
    assert len(plan()["picks"]) == 2
    cfg_update(agent__daily_call_budget=0)
    assert len(plan()["picks"]) == 3                      # 0 = unlimited


def test_idle_cycle_never_calls_the_llm(monkeypatch):
    called = []

    async def boom(*a, **k):
        called.append(1)
        raise AssertionError("LLM must not be called")

    monkeypatch.setattr(estimator, "estimate", boom)
    monkeypatch.setattr(agent, "provider_cfg", lambda db: {"provider": "anthropic", "model": "", "thinking": False, "key": "k"})
    cfg_update(risk__emergency_stop=True)
    r = agent.AgentRunner()
    r.running = True
    asyncio.run(r.cycle())
    assert called == [] and "emergency stop" in r.idle_reason and r.cycles == 1


def test_cycle_calls_llm_only_for_picks_and_records_every_call(monkeypatch):
    calls = []

    async def est(m, key, *a, **k):
        calls.append(m["id"])
        if m["id"] == "e2":
            raise RuntimeError("boom")
        return {"probability": 0.5, "confidence": 0.5, "low": 0.4, "high": 0.6, "rationale": "r", "factors": [], "model": "t"}

    async def nosnap(*a, **k):
        return None

    async def nodepth(*a, **k):
        return 5000.0

    monkeypatch.setattr(estimator, "estimate", est)
    monkeypatch.setattr(agent, "provider_cfg", lambda db: {"provider": "anthropic", "model": "", "thinking": False, "key": "k"})
    monkeypatch.setattr(agent.snapshots, "capture", nosnap)
    monkeypatch.setattr(agent.liquidity, "side_depth_usd", nodepth)
    r = agent.AgentRunner()
    r.running = True
    asyncio.run(r.cycle())
    assert sorted(calls) == ["e1", "e2", "f1"]            # only event-profile markets, price/updown never sent
    with SessionLocal() as db:
        rows = db.query(LlmCall).all()
        assert len(rows) == 3 and sum(1 for c in rows if not c.ok) == 1 and {c.source for c in rows} == {"agent"}   # the failed call is counted too
        assert agent.calls_24h(db) == 3
    asyncio.run(r.cycle())                                 # immediately again: nothing changed, and the failed market backs off
    assert len(calls) == 3                                 # zero new LLM calls
    assert r.last_skips["already held/pending"] == 2 and r.last_skips["recent failed call (backing off)"] == 1  # e1,f1 now have proposals; e2 failed


# ------------------------------------------------------------------ recording covers every kind + API
def test_sweep_records_every_kind_even_if_events_are_rare(monkeypatch):
    async def fake_capture(db, m, trigger, decision_id=None):
        s = MarketSnapshot(market_id=m["id"], question=m["question"], trigger=trigger, kind=market_kind(m))
        db.add(s); db.commit()
        return s

    monkeypatch.setattr(agent.snapshots, "capture", fake_capture)
    monkeypatch.setattr(agent, "_last_sweep", 0.0)
    cfg_update(recording__top_n=4)
    assert asyncio.run(agent.sweep_once(force=True)) == 4
    with SessionLocal() as db:
        kinds = {s.kind for s in db.query(MarketSnapshot).all()}
        assert kinds == {"event", "price", "updown"}


def test_plan_and_usage_endpoints():
    with TestClient(app) as c:
        j = c.get("/api/agent/plan").json()
        assert j["idle_reason"] is None and {m["kind"] for m in j["picks"]} == {"event"} and j["eligible_by_kind"]["price"] == 3
        a = c.get("/api/agent").json()
        assert a["usage"] == {"calls_24h": 0, "budget": 100} and "idle_reason" in a
        st = c.get("/api/settings").json()
        assert st["profiles"]["price"]["use_llm"] is False and st["agent"]["daily_call_budget"] == 100 and st["agent"]["reanalyze_min_move"] == 0.05


def test_event_variants_share_a_group_and_only_one_is_analysed():
    a = mk("f2", "Lighter FDV above $4B one day after launch?", 10)
    b = mk("f3", "Lighter FDV above $6B one day after launch?", 10)
    for m in (a, b):
        m["event_title"] = "Lighter FDV after launch"          # same Polymarket event, different strikes
    markets.cache.markets.update({"f2": a, "f3": b})
    assert group_key(a) == group_key(b) == "ev:Lighter FDV after launch"
    assert group_key(markets.cache.markets["e1"]) != group_key(markets.cache.markets["e2"])   # different events stay separate
    p = plan()
    assert len([i for i in ids(p) if i in ("f2", "f3")]) == 1 and p["skipped"]["same correlated group as a pick"] >= 1
    # event groups do not count as an "asset" for the per-asset cap
    from app.services import portfolio
    with SessionLocal() as db:
        db.add(Position(market_id="f2", question="q", outcome="YES", shares=10, avg_price=.3, cost=3, last_price=.3, group_key=group_key(a)))
        db.commit()
        e = portfolio.exposure(db)
        assert e["by_asset"] == [] and e["by_group"][0]["group"] == "ev:Lighter FDV after launch"
