import asyncio
import time
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app import settings_store
from app.db import SessionLocal, init_db
from app.models import Alert, Position
from app.polymarket.models import Market
from app.polymarket.service import markets
from app.services import agent, exits, risk
from app.services.groups import group_key
from app.settings_store import ExitSettings

from .fixtures import gamma_event, gamma_market

init_db()
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


def mk(id="1", q="Will Bitcoin be above $90,000 on December 31, 2026?", end="2026-12-31T00:00:00Z", **o):
    raw = gamma_market(id, q, endDate=end, liquidityNum=90000, volumeNum=500000, **o)
    return Market.from_gamma(raw, gamma_event([raw], title=q)).model_dump(mode="json")


def pos(shares=161.29, avg=0.31, cost=50.0, outcome="YES", market_id="1", **kw):
    return Position(market_id=market_id, question="q", outcome=outcome, shares=shares, avg_price=avg, cost=cost, last_price=avg, opened_at=NOW, **kw)


@pytest.fixture(autouse=True)
def fresh():
    with SessionLocal() as db:
        for t in ("positions", "transactions", "decisions", "alerts", "equity_snapshots", "settings", "agent_logs", "market_snapshots"):
            db.execute(text(f"DELETE FROM {t}"))
        db.commit()
    markets.cache.markets = {m["id"]: m for m in (mk("1"), mk("2", "Will Bitcoin be above $95,000 on January 15, 2027?", end="2027-01-15T00:00:00Z"),
                                                  mk("3", "Will Ethereum be above $4,000 on December 31, 2026?"))}
    markets.cache.fetched_at = 1e12
    markets.cache.last_ok = time.time()  # fresh data: exits refuse to act on stale prices


CFG = ExitSettings()  # enabled, stop 50%, no take-profit, pre-resolution 12h


def test_stop_loss_uses_mid_not_spread():
    p = pos()
    assert exits.exit_reason(p, mk(yes_price=0.30), CFG, NOW) is None                      # -3%: fine
    wide = mk(yes_price=0.30, yes_bid=0.05, yes_ask=0.55)                                    # huge spread, mid unchanged
    assert exits.exit_reason(p, {**wide, "yes_price": 0.30}, CFG, NOW) is None             # spread alone never stops you out
    r = exits.exit_reason(p, {**mk(), "yes_price": 0.10}, CFG, NOW)                          # 0.10*161.29 = 16.1 vs cost 50 -> -68%
    assert r and r.startswith("Stop-loss") and "-68%" in r
    no_pos = pos(shares=72.46, avg=0.69, outcome="NO")                                       # NO bet: loses when YES rises
    assert exits.exit_reason(no_pos, {**mk(), "no_price": 0.30}, CFG, NOW).startswith("Stop-loss")


def test_take_profit_is_off_by_default_and_works_when_enabled():
    p = pos()
    hi = {**mk(), "yes_price": 0.50}                                                         # +61%
    assert exits.exit_reason(p, hi, CFG, NOW) is None
    r = exits.exit_reason(p, hi, ExitSettings(take_profit_pct=40), NOW)
    assert r and r.startswith("Take-profit")


def test_pre_resolution_exit_only_when_losing_and_inside_window():
    soon = {**mk(end="2026-12-06T18:00:00Z"), "yes_price": 0.25}                             # 6h left, -19%
    assert exits.exit_reason(pos(), soon, CFG, NOW).startswith("Pre-resolution exit")
    assert exits.exit_reason(pos(), {**soon, "yes_price": 0.40}, CFG, NOW) is None             # winning: keep to resolution
    assert exits.exit_reason(pos(), {**mk(end="2026-12-20T00:00:00Z"), "yes_price": 0.25}, CFG, NOW) is None  # far from the end
    assert exits.exit_reason(pos(), {**soon}, ExitSettings(pre_resolution_hours=0), NOW) is None


def test_disabled_and_inactive_markets_never_exit():
    bad = {**mk(), "yes_price": 0.01}
    assert exits.exit_reason(pos(), bad, ExitSettings(enabled=False), NOW) is None
    assert exits.exit_reason(pos(), {**bad, "active": False}, CFG, NOW) is None


def test_close_at_market_sells_at_bid_and_pays_exit_fee():
    m = mk(yes_price=0.20, bestBid=0.19, bestAsk=0.21, feesEnabled=True, feeSchedule={"rate": 0.05, "exponent": 1})
    with SessionLocal() as db:
        p = pos(); db.add(p); db.commit()
        exits.close_at_market(db, p, m, "Stop-loss: test")
        fee = 161.29 * 0.05 * 0.19 * 0.81
        assert p.status == "closed" and p.close_price == pytest.approx(0.19) and p.exit_reason == "Stop-loss: test"
        assert p.realized_pnl == pytest.approx(161.29 * 0.19 - round(fee, 5) - 50, abs=1e-3)


def test_sync_closes_losing_positions_automatically_with_alert(monkeypatch):
    with SessionLocal() as db:
        s = settings_store.load(db); s.recording.enabled = False; settings_store.save(db, s)
        db.add_all([pos(market_id="1"), pos(market_id="3")]); db.commit()
    markets.cache.markets["1"]["yes_price"] = 0.10      # -68% -> stop
    markets.cache.markets["3"]["yes_price"] = 0.31      # unchanged -> stays
    async def cached(mid):
        return markets.cache.markets.get(mid)
    monkeypatch.setattr(markets, "get_market", cached)
    asyncio.run(agent.sync_once())
    with SessionLocal() as db:
        by = {p.market_id: p for p in db.query(Position).all()}
        assert by["1"].status == "closed" and by["1"].exit_reason.startswith("Stop-loss") and by["1"].realized_pnl < 0
        assert by["3"].status == "open"
        assert any("closed automatically" in a.title for a in db.query(Alert).all())


def test_exits_can_be_switched_off(monkeypatch):
    with SessionLocal() as db:
        s = settings_store.load(db); s.recording.enabled = False; s.exits.enabled = False; settings_store.save(db, s)
        db.add(pos(market_id="1")); db.commit()
    markets.cache.markets["1"]["yes_price"] = 0.05
    async def cached(mid):
        return markets.cache.markets.get(mid)
    monkeypatch.setattr(markets, "get_market", cached)
    asyncio.run(agent.sync_once())
    with SessionLocal() as db:
        assert db.query(Position).one().status == "open"


# ------------------------------------------------------------------ per-asset cap across dates
def open_btc(db, market_id, usd):
    m = markets.cache.markets[market_id]
    db.add(Position(market_id=market_id, question=m["question"], outcome="YES", shares=usd / 0.31, avg_price=0.31, cost=usd, last_price=0.31,
                    group_key=group_key(m), market_end=NOW))
    db.commit()


def test_asset_cap_spans_resolution_days():
    with SessionLocal() as db:
        s = settings_store.load(db); s.risk.max_group_pct = 100; s.risk.max_market_concentration_pct = 100; s.risk.max_exposure_pct = 100
        settings_store.save(db, s)
        open_btc(db, "1", 130)   # BTC | Dec 31
        open_btc(db, "2", 110)   # BTC | Jan 15  -> ~24% of equity in BTC overall, no single group above 13%
        btc_new = mk("9", "Will Bitcoin be above $100,000 on February 1, 2027?", end="2027-02-01T00:00:00Z")
        c = {x["name"]: x for x in risk.check(db, "9", 30, btc_new, 5000)}
        assert c["Correlated group"]["passed"] and not c["Asset exposure"]["passed"] and "BTC (all dates)" in c["Asset exposure"]["detail"]
        eth = {x["name"]: x for x in risk.check(db, "3", 30, markets.cache.markets["3"], 5000)}
        assert eth["Asset exposure"]["passed"]
        room = risk.size_room(db, "9", btc_new, 5000)
        assert 0 < room["Asset exposure"] < 30
        assert risk.size_room(db, "x", {"id": "x", "assets": [], "end_date": None}, 5000)["Asset exposure"] == float("inf")
