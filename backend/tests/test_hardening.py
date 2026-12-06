"""Regression tests for defects found in the pre-PR self-review."""
import asyncio
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import settings_store
from app.db import SessionLocal, init_db
from app.main import app
from app.models import Decision, EquitySnapshot, MarketSnapshot, Position
from app.polymarket.models import Market
from app.polymarket.service import markets
from app.services import agent, portfolio
from app.timeutil import as_utc

from .fixtures import gamma_event, gamma_market

init_db()


def mk(id, q, days=30):
    end = (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:00:00Z")
    raw = gamma_market(id, q, endDate=end, liquidityNum=90000, volumeNum=500000)
    return Market.from_gamma(raw, gamma_event([raw], title=q)).model_dump(mode="json")


@pytest.fixture(autouse=True)
def fresh():
    with SessionLocal() as db:
        for t in ("positions", "transactions", "decisions", "alerts", "equity_snapshots", "settings", "agent_logs", "market_snapshots", "llm_calls"):
            db.execute(text(f"DELETE FROM {t}"))
        db.commit()
    markets.cache.markets = {"e1": mk("e1", "Will the Clarity Act be signed into law in 2026?")}
    markets.cache.fetched_at = 1e12
    markets.cache.last_ok = time.time()
    agent.runner.running = False


@pytest.fixture
def rome(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Rome")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


# ------------------------------------------------------------------ time zones
def test_naive_datetimes_are_utc_not_local(rome):
    naive = datetime(2026, 12, 6, 12, 0)  # what SQLite hands back for a value we stored as UTC
    assert as_utc(naive) == datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    assert naive.astimezone(timezone.utc).hour != 12  # the bug we removed: local-time interpretation shifts it
    aware = datetime(2026, 12, 6, 12, 0, tzinfo=timezone(timedelta(hours=2)))
    assert as_utc(aware).hour == 10


def test_reanalysis_gap_is_correct_in_a_non_utc_timezone(rome):
    with SessionLocal() as db:  # analysed 20 min ago, price moved 12pp: inside the 30-min minimum gap -> must be skipped
        db.add(Decision(market_id="e1", question="q", p_model=.5, p_market=markets.cache.markets["e1"]["yes_price"] + 0.12, edge=0, confidence=.5,
                        p_low=.4, p_high=.6, action="HOLD", status="no_edge", created_at=datetime.now(timezone.utc) - timedelta(minutes=20)))
        db.commit()
        p = agent.plan_cycle(db)
    assert p["picks"] == [] and p["skipped"].get("unchanged since last analysis") == 1


# ------------------------------------------------------------------ emergency stop
def test_settings_save_can_never_switch_the_emergency_stop(monkeypatch):
    with TestClient(app) as c:
        form = c.get("/api/settings").json()                          # user opens Settings: stop = False
        with SessionLocal() as db:
            s = settings_store.load(db); s.risk.emergency_stop = True; settings_store.save(db, s)   # drawdown engages it meanwhile
        form["agent"]["fixed_stake_usd"] = 20                        # unrelated change, Save
        out = c.put("/api/settings", json=form).json()
        assert out["risk"]["emergency_stop"] is True and out["agent"]["fixed_stake_usd"] == 20
        form["risk"]["emergency_stop"] = False
        assert c.put("/api/settings", json=form).json()["risk"]["emergency_stop"] is True   # even an explicit attempt is ignored


def test_release_resets_the_drawdown_baseline_so_it_does_not_re_engage():
    with SessionLocal() as db:
        s = settings_store.load(db); s.recording.enabled = False; settings_store.save(db, s)
        db.add(EquitySnapshot(ts=datetime.now(timezone.utc) - timedelta(hours=30), equity=1300.0, cash=1300.0, positions_value=0.0)); db.commit()
    asyncio.run(agent.sync_once())
    with TestClient(app) as c, SessionLocal() as db:
        assert settings_store.load(db).risk.emergency_stop is True and portfolio.drawdown(db)["pct"] > 15
        assert c.post("/api/risk/emergency-stop", json={"engage": False}).json() == {"emergency_stop": False}
        assert portfolio.drawdown(db)["pct"] == pytest.approx(0.0) and portfolio.drawdown(db)["peak"] == pytest.approx(1000.0)
    asyncio.run(agent.sync_once())                                   # the next sync (60s later) must NOT re-engage it
    with SessionLocal() as db:
        assert settings_store.load(db).risk.emergency_stop is False
        db.add(EquitySnapshot(equity=1100.0, cash=1100.0, positions_value=0.0)); db.commit()   # a NEW peak after the reset counts
        assert portfolio.drawdown(db)["peak"] == pytest.approx(1100.0)


def test_engage_endpoint_stops_the_agent_and_blocks_trading():
    agent.runner.running = True
    with TestClient(app) as c:
        assert c.post("/api/risk/emergency-stop", json={"engage": True}).json()["emergency_stop"] is True
        assert agent.runner.running is False
        assert c.get("/api/settings").json()["risk"]["emergency_stop"] is True
        assert c.post("/api/agent/start").status_code in (409, 423)


# ------------------------------------------------------------------ exits on stale data
def test_exits_do_not_run_on_stale_prices(monkeypatch):
    with SessionLocal() as db:
        s = settings_store.load(db); s.recording.enabled = False; settings_store.save(db, s)
        db.add(Position(market_id="e1", question="q", outcome="YES", shares=100, avg_price=.3, cost=30, last_price=.3)); db.commit()
    markets.cache.markets["e1"]["yes_price"] = 0.05                 # -83%: a stop-loss would fire

    async def cached(mid):
        return markets.cache.markets.get(mid)

    monkeypatch.setattr(markets, "get_market", cached)
    markets.cache.last_ok = time.time() - 3600                      # last successful refresh was an hour ago (API outage)
    asyncio.run(agent.sync_once())
    with SessionLocal() as db:
        assert db.query(Position).one().status == "open"
    markets.cache.last_ok = time.time()
    asyncio.run(agent.sync_once())
    with SessionLocal() as db:
        assert db.query(Position).one().status == "closed"


# ------------------------------------------------------------------ exports and cross-site requests
def test_csv_export_neutralises_formula_injection():
    with SessionLocal() as db:
        st = settings_store.load(db); st.recording.enabled = False; settings_store.save(db, st)   # the startup sweep would add rows of its own
        for q in ('=HYPERLINK("http://evil","x")', "+cmd|calc", "@SUM(A1)", "-2+3", "Normal question?"):
            db.add(MarketSnapshot(market_id="1", question=q, trigger="manual"))
        db.commit()
    with TestClient(app) as c:
        import csv, io
        rows = list(csv.DictReader(io.StringIO(c.get("/api/recording/export.csv").text)))
    qs = [r["question"] for r in rows]
    assert qs == ["'=HYPERLINK(\"http://evil\",\"x\")", "'+cmd|calc", "'@SUM(A1)", "'-2+3", "Normal question?"]


def test_cross_site_state_changes_and_foreign_hosts_are_refused():
    with TestClient(app) as c:
        evil = {"Origin": "http://evil.example"}
        for m, p in (("POST", "/api/agent/stop"), ("POST", "/api/alerts/read"), ("POST", "/api/risk/emergency-stop"), ("PUT", "/api/settings")):
            assert c.request(m, p, headers=evil, json={"engage": False}).status_code == 403, (m, p)
        for ok_origin in ("http://localhost:8000", "http://127.0.0.1:5173", "http://localhost:5173"):
            assert c.post("/api/alerts/read", headers={"Origin": ok_origin}).status_code == 200
        assert c.post("/api/alerts/read").status_code == 200            # no Origin header (curl, scripts): fine
        assert c.get("/api/health", headers={"Host": "attacker.example"}).status_code == 403   # DNS rebinding
        assert c.get("/api/health", headers={"Host": "localhost:8000"}).status_code == 200
        assert c.get("/api/health", headers={"Host": "[::1]:8000"}).status_code == 200


def test_persistent_conditions_raise_one_alert_not_one_per_minute():
    from app.models import Alert

    with SessionLocal() as db:
        s = settings_store.load(db); s.recording.enabled = False; s.risk.max_drawdown_pct = 99; settings_store.save(db, s)
        db.add(EquitySnapshot(ts=datetime.now(timezone.utc) - timedelta(hours=25), equity=1250.0, cash=1250.0, positions_value=0.0)); db.commit()
    for _ in range(4):
        asyncio.run(agent.sync_once())
    with SessionLocal() as db:
        assert db.query(Alert).filter(Alert.title == "Daily loss limit reached").count() == 1
        from app.services import alerts
        assert alerts.notify(db, "info", "system", "X", dedupe_minutes=60) is not None and alerts.notify(db, "info", "system", "X", dedupe_minutes=60) is None
        assert alerts.notify(db, "info", "system", "X") is not None   # no dedupe requested -> always recorded
