"""The five money-management rules: fees, fixed sizing, correlated-group cap, book-depth cap, drawdown halt."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, inspect, text

from app import settings_store
from app.db import Base, SessionLocal, add_missing_columns, init_db
from app.models import Alert, EquitySnapshot, Position
from app.polymarket.models import Market
from app.polymarket.service import markets
from app.services import agent, decision, estimator, fees, liquidity, portfolio, risk, transactions
from app.services.groups import group_key

from .fixtures import gamma_event, gamma_market

init_db()
FEE_SCHED = {"feesEnabled": True, "feeSchedule": {"rate": 0.05, "exponent": 1, "takerOnly": True, "rebateRate": 0.2}}


def mk(id, q="Will Bitcoin be above $90,000 on December 31, 2026?", end="2026-12-31T00:00:00Z", **over):
    raw = gamma_market(id, q, endDate=end, liquidityNum=90000, volumeNum=500000, **over)
    return Market.from_gamma(raw, gamma_event([raw], title=q)).model_dump(mode="json")


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    with SessionLocal() as db:
        for t in ("positions", "transactions", "decisions", "alerts", "equity_snapshots", "settings", "agent_logs", "market_snapshots"):
            db.execute(text(f"DELETE FROM {t}"))
        db.commit()
    markets.cache.markets = {m["id"]: m for m in (mk("1"), mk("2", "Will Bitcoin be above $95,000 on December 31, 2026?"),
                                                  mk("3", "Will Ethereum be above $4,000 on December 31, 2026?"),
                                                  mk("4", "Will Bitcoin be above $90,000 on January 15, 2027?", end="2027-01-15T00:00:00Z"))}
    markets.cache.fetched_at = 1e12
    state = {"depth": 5000.0}

    async def depth(market, outcome):
        return state["depth"]

    monkeypatch.setattr(liquidity, "side_depth_usd", depth)
    return state


def settle_cfg(**kw):
    with SessionLocal() as db:
        s = settings_store.load(db)
        for k, v in kw.items():
            sec, name = k.split("__")
            setattr(getattr(s, sec), name, v)
        settings_store.save(db, s)


# ------------------------------------------------------------------ 1. fees
def test_fee_formula_matches_official_tables():
    assert fees.fee_usd(100, 0.30, 0.05) == pytest.approx(1.05) and fees.fee_usd(100, 0.50, 0.05) == pytest.approx(1.25)
    assert fees.fee_usd(100, 0.30, 0.01) == pytest.approx(0.21) and fees.fee_usd(100, 0.50, 0.01) == pytest.approx(0.25)
    assert fees.fee_usd(100, 0.30, 0.05) == fees.fee_usd(100, 0.70, 0.05)  # symmetric around 50%
    assert fees.fee_usd(100, 0.4, 0.0) == 0.0
    sh, fee = fees.shares_for_budget(50, 0.31, 0.05)
    assert sh * fees.all_in_cost(0.31, 0.05) == pytest.approx(50) and fee == pytest.approx(sh * 0.05 * 0.31 * 0.69, abs=1e-4)


def test_market_parses_fee_schedule():
    m = Market.from_gamma(gamma_market(**FEE_SCHED))
    assert m.fees_enabled and m.fee_rate == 0.05 and m.fee_exponent == 1
    assert Market.from_gamma(gamma_market(feesEnabled=False, feeSchedule={"rate": 0.05})).fee_rate == 0.0  # disabled => no fee
    assert Market.from_gamma(gamma_market()).fee_rate == 0.0


def test_edge_is_net_of_fees_and_can_turn_into_hold():
    cfg = settings_store.AppSettings()
    free = mk("1")                       # ask .31, no fees
    fee5 = {**free, "fee_rate": 0.05}    # same market, 5% schedule
    a, b = decision.evaluate(free, 0.38, 0.9, cfg, 1000), decision.evaluate(fee5, 0.38, 0.9, cfg, 1000)
    assert a["edge"] == pytest.approx(0.07) and a["action"] == "BUY_YES"          # 0.38 - 0.31
    assert b["edge"] == pytest.approx(0.07 - 0.05 * 0.31 * 0.69) and b["fee_per_share"] == pytest.approx(0.05 * 0.31 * 0.69)
    assert decision.evaluate({**free, "fee_rate": 0.4}, 0.38, 0.9, cfg, 1000)["action"] == "HOLD"  # fee eats the edge


def test_paper_fill_charges_the_fee_and_pnl_reflects_it():
    m = mk("1", **FEE_SCHED)
    markets.cache.markets["1"] = m
    with SessionLocal() as db:
        tx = asyncio.run(transactions.create(db, m, "YES", 50, 0.31, "manual"))
        assert tx.fee_usd == pytest.approx(tx.shares * 0.05 * 0.31 * 0.69, abs=1e-4)
        tx.status = "awaiting_signature"
        tx = transactions.execute_paper(db, tx)
        p = db.query(Position).one()
        assert tx.status == "confirmed" and p.cost == 50 and p.fee_usd == pytest.approx(tx.fee_usd)
        assert p.shares == pytest.approx(50 / (0.31 + 0.05 * 0.31 * 0.69)) and p.shares < 50 / 0.31  # fewer shares than a fee-free fill
        agent.settle(db, "1", 1)
        assert db.query(Position).one().realized_pnl == pytest.approx(p.shares - 50)


# ------------------------------------------------------------------ 2. fixed sizing
def test_fixed_stake_is_default_and_kelly_is_opt_in():
    cfg = settings_store.AppSettings()
    m = mk("1")
    fixed = decision.evaluate(m, 0.60, 0.9, cfg, 1000)
    assert cfg.agent.sizing_mode == "fixed" and fixed["size_usd"] == 15.0
    cfg.agent.sizing_mode = "kelly"
    kelly = decision.evaluate(m, 0.60, 0.9, cfg, 1000)
    assert kelly["size_usd"] == pytest.approx(min(1000 * ((0.60 - 0.31) / 0.69) * 0.25 * 0.9, 100), abs=0.01) and kelly["size_usd"] > 15
    cfg.agent.sizing_mode, cfg.agent.fixed_stake_usd = "fixed", 500
    assert decision.evaluate(m, 0.60, 0.9, cfg, 1000)["size_usd"] == 100.0  # still capped by max position


# ------------------------------------------------------------------ 3. correlated group
def test_group_key_groups_same_asset_same_day():
    ms = markets.cache.markets
    assert group_key(ms["1"]) == group_key(ms["2"]) == "BTC|2026-12-31"
    assert group_key(ms["3"]) == "ETH|2026-12-31" and group_key(ms["4"]) == "BTC|2027-01-15"
    assert group_key({"id": "9", "assets": [], "end_date": None}) == "m:9"


def open_position(db, market_id, usd):
    m = markets.cache.markets[market_id]
    db.add(Position(market_id=market_id, question=m["question"], outcome="YES", shares=usd / 0.31, avg_price=0.31, cost=usd,
                    last_price=0.31, group_key=group_key(m), market_end=datetime.now(timezone.utc)))
    db.commit()


def test_group_cap_counts_correlated_bets_as_one(fresh):
    with SessionLocal() as db:
        open_position(db, "1", 80)  # 8% of $1000 in BTC|Dec-31 already
        # a DIFFERENT strike, same asset+day: its own market concentration is fine, the group is not
        ok_other_day = {c["name"]: c for c in risk.check(db, "4", 50, markets.cache.markets["4"], 5000)}
        bad = {c["name"]: c for c in risk.check(db, "2", 50, markets.cache.markets["2"], 5000)}
        eth = {c["name"]: c for c in risk.check(db, "3", 50, markets.cache.markets["3"], 5000)}
        assert not bad["Correlated group"]["passed"] and "BTC resolving 2026-12-31" in bad["Correlated group"]["detail"] and bad["Market concentration"]["passed"]
        assert ok_other_day["Correlated group"]["passed"] and eth["Correlated group"]["passed"]
        room = risk.size_room(db, "2", markets.cache.markets["2"], 5000)
        assert 10 < room["Correlated group"] < 30  # ~10% of equity minus the $80 already in the group (marked to market)
        assert portfolio.exposure(db)["by_group"][0]["group"] == "BTC|2026-12-31"


def test_agent_clamps_stake_to_remaining_group_room(monkeypatch):
    async def est(m, key, *a, **k):
        return {"probability": 0.60, "confidence": 0.9, "low": 0.5, "high": 0.7, "rationale": "r", "factors": [], "model": "t"}

    monkeypatch.setattr(estimator, "estimate", est)
    monkeypatch.setattr(agent, "provider_cfg", lambda db: {"provider": "anthropic", "model": "", "thinking": False, "key": "k"})

    async def nosnap(*a, **k):
        return None

    monkeypatch.setattr(agent.snapshots, "capture", nosnap)
    with SessionLocal() as db:
        open_position(db, "1", 90)  # group is nearly full (positions are valued at market, so a bit under $10 + mark-to-market slack)
        room = risk.size_room(db, "2", markets.cache.markets["2"], 5000)["Correlated group"]
        assert 5 < room < 15
        d = asyncio.run(agent.analyze_market(db, markets.cache.markets["2"]))
        assert d.status == "proposed" and d.size_usd == pytest.approx(round(room, 2)) and d.size_usd < 15  # fixed stake was $15
        assert any(c["name"] == "Sizing" and "Correlated group" in c["detail"] for c in d.risk_checks)
        open_position(db, "2", d.size_usd)  # now the group is full
        d2 = asyncio.run(agent.analyze_market(db, markets.cache.markets["1"]))
        assert d2.action == "HOLD" and d2.status == "no_edge" and d2.tx_id is None and "no room" in d2.risk_checks[0]["detail"]


# ------------------------------------------------------------------ 4. book depth
def test_depth_cap_and_fail_closed(fresh):
    with SessionLocal() as db:
        m = markets.cache.markets["1"]
        c = {x["name"]: x for x in risk.check(db, "1", 20, m, depth_usd=150)}   # 13% of depth > 10%
        assert not c["Book depth"]["passed"] and "13.3%" in c["Book depth"]["detail"]
        assert {x["name"]: x for x in risk.check(db, "1", 20, m, depth_usd=1000)}["Book depth"]["passed"]
        none = {x["name"]: x for x in risk.check(db, "1", 20, m, depth_usd=None)}["Book depth"]
        assert not none["passed"] and "unavailable" in none["detail"]  # unknown liquidity => do not trade
        assert risk.size_room(db, "1", m, 150)["Book depth"] == pytest.approx(15.0)
        assert risk.size_room(db, "1", m, None)["Book depth"] == 0.0


def test_manual_proposal_stores_depth_and_fails_when_too_big(fresh):
    fresh["depth"] = 100.0
    with SessionLocal() as db:
        tx = asyncio.run(transactions.create(db, markets.cache.markets["1"], "YES", 30, 0.31, "manual"))
        assert tx.depth_usd == 100.0 and not all(c["passed"] for c in tx.risk_checks if c["name"] == "Book depth")


# ------------------------------------------------------------------ 5. drawdown
def test_drawdown_blocks_and_triggers_automatic_emergency_stop():
    settle_cfg(recording__enabled=False)  # keep the sync from recording snapshots over the network
    with SessionLocal() as db:
        db.add(EquitySnapshot(ts=datetime.now(timezone.utc) - timedelta(hours=30), equity=1250.0, cash=1250.0, positions_value=0.0))
        db.commit()
        dd = portfolio.drawdown(db)
        assert dd["peak"] == 1250 and dd["pct"] == pytest.approx(20.0)  # equity is 1000 (no positions)
        c = {x["name"]: x for x in risk.check(db, "1", 10, markets.cache.markets["1"], 5000)}
        assert not c["Drawdown"]["passed"] and "20.0%" in c["Drawdown"]["detail"]
    asyncio.run(agent.sync_once())
    with SessionLocal() as db:
        assert settings_store.load(db).risk.emergency_stop is True
        assert any("EMERGENCY STOP engaged automatically" in a.title for a in db.query(Alert).all())
        c = {x["name"]: x for x in risk.check(db, "1", 10, markets.cache.markets["1"], 5000)}
        assert not c["Emergency stop"]["passed"]
    assert agent.runner.running is False


def test_no_false_alarm_below_the_drawdown_limit():
    settle_cfg(recording__enabled=False)
    with SessionLocal() as db:
        db.add(EquitySnapshot(ts=datetime.now(timezone.utc) - timedelta(hours=30), equity=1100.0, cash=1100.0, positions_value=0.0))
        db.commit()
        assert portfolio.drawdown(db)["pct"] == pytest.approx(9.09, abs=0.01)
    asyncio.run(agent.sync_once())
    with SessionLocal() as db:
        assert settings_store.load(db).risk.emergency_stop is False


# ------------------------------------------------------------------ migration of an old database
def test_additive_migration_for_databases_created_by_older_versions(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    Base.metadata.create_all(eng)
    with eng.begin() as c:
        for t, cols in (("positions", ("group_key", "fee_usd")), ("transactions", ("fee_usd", "depth_usd", "group_key"))):
            for col in cols:
                c.execute(text(f"ALTER TABLE {t} DROP COLUMN {col}"))
    assert "group_key" not in {c["name"] for c in inspect(eng).get_columns("positions")}
    add_missing_columns(eng)
    assert {"group_key", "fee_usd"} <= {c["name"] for c in inspect(eng).get_columns("positions")}
    assert {"fee_usd", "depth_usd", "group_key"} <= {c["name"] for c in inspect(eng).get_columns("transactions")}
    add_missing_columns(eng)  # idempotent
