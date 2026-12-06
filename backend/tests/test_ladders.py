import itertools
import time

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import Alert, LadderScan
from app.polymarket.models import Market
from app.polymarket.service import markets
from app.services import agent, ladders

from .fixtures import gamma_event, gamma_market

FEES = {"feesEnabled": True, "feeSchedule": {"rate": 0.01, "exponent": 1, "takerOnly": True, "rebateRate": 0.2}}
END = "2027-12-31T00:00:00Z"


def mk(id, question, bid, ask, price=None, title="Bitcoin above ___ on December 31?", **over):
    raw = gamma_market(id, question, endDate=END, bestBid=bid, bestAsk=ask, spread=round(ask - bid, 4), liquidityNum=90000, volumeNum=500000,
                       outcomePrices=f'["{price if price is not None else (bid + ask) / 2}", "{1 - (price if price is not None else (bid + ask) / 2)}"]', **FEES, **over)
    return Market.from_gamma(raw, gamma_event([raw], title=title)).model_dump(mode="json")


def above(strike, bid, ask, price=None, **kw):
    return mk(f"a{strike}", f"Will the price of Bitcoin be above ${strike:,} on December 31?", bid, ask, price, **kw)


def test_coherent_ladder_has_no_gap():
    r = ladders.scan([above(90000, .58, .60), above(95000, .43, .45), above(100000, .20, .22)])
    assert (r["ladders"], r["pairs"], r["mid_violations"], r["touch_violations"], r["profitable"]) == (1, 2, 0, 0, 0)
    assert r["best_net"] < 0


def test_mid_violation_is_not_executable():
    easy, hard = above(90000, .40, .60, price=.50), above(95000, .45, .59, price=.52)   # hard "mid" above easy "mid", but the books are wide
    r = ladders.scan([easy, hard])
    assert r["mid_violations"] == 1 and r["touch_violations"] == 0 and r["profitable"] == 0   # exactly the illusion a midpoint series produces


def test_executable_gap_is_profit_after_fees():
    easy, hard = above(90000, .48, .50), above(95000, .58, .60)
    p = ladders.pair_economics(easy, hard)
    assert p["gross"] == pytest.approx(.58 - .50)
    assert p["fees"] == pytest.approx(0.01 * .50 * .50 + 0.01 * .42 * .58)            # YES(easy) at .50 and NO(hard) at 1-.58
    assert p["net"] == pytest.approx(.08 - p["fees"]) and p["cost"] == pytest.approx(.50 + .42 + p["fees"])
    r = ladders.scan([easy, hard])
    assert r["profitable"] == 1 and r["best"][0]["net"] == pytest.approx(p["net"], abs=1e-5) and r["best"][0]["easy"]["ask"] == .50


def test_a_gap_smaller_than_the_fees_is_not_a_trade():
    r = ladders.scan([above(90000, .48, .50), above(95000, .5005, .52)])             # gross +0.0005 < fees
    assert r["touch_violations"] == 1 and r["profitable"] == 0


def test_payoff_is_at_least_one_in_every_consistent_outcome():
    for y_easy, y_hard in itertools.product((0, 1), repeat=2):
        payoff = y_easy + (1 - y_hard)                                                # YES(easy) + NO(hard)
        if (y_easy, y_hard) == (0, 1):
            assert payoff == 0                                                        # only an INCONSISTENT resolution can lose (harder strike hit, easier not)
        else:
            assert payoff >= 1


def test_direction_below_and_dip_are_ordered_the_other_way():
    dip = lambda k, bid, ask: mk(f"d{k}", f"Will Bitcoin dip to ${k:,} by December 31?", bid, ask, title="What price will Bitcoin hit?")   # noqa: E731
    fam = ladders.build_ladders([dip(40000, .30, .32), dip(35000, .20, .22), dip(30000, .10, .12)])
    (members,) = fam.values()
    assert [m["strike"] for m in members] == [40000, 35000, 30000]                    # easiest (highest dip level) first
    up = ladders.build_ladders([mk(f"r{k}", f"Will Bitcoin reach ${k:,} by December 31?", .3, .32, title="reach") for k in (90000, 100000, 95000)])
    assert [m["strike"] for m in next(iter(up.values()))] == [90000, 95000, 100000]


def test_ladders_need_same_event_kind_and_end_date_and_two_strikes():
    other_event = above(95000, .43, .45, title="Different event")
    assert ladders.scan([above(90000, .58, .60), other_event])["ladders"] == 0       # not the same ladder
    assert ladders.scan([above(90000, .58, .60)])["ladders"] == 0
    dust = ladders.scan([above(90000, .005, .008), above(95000, .004, .006)])         # 1-cent tick dust is ignored
    assert dust["pairs"] == 0


# ---------------------------------------------------------------- recorded by the app
def test_sweep_records_scan_and_alerts_once(monkeypatch):
    markets.cache.markets = {m["id"]: m for m in (above(90000, .48, .50), above(95000, .58, .60))}
    markets.cache.fetched_at, markets.cache.last_ok = 1e12, time.time()
    with SessionLocal() as db:
        agent.record_ladder_scan(db)
        agent.record_ladder_scan(db)                                                   # same condition a minute later
        scans = db.query(LadderScan).all()
        assert len(scans) == 2 and scans[0].profitable == 1 and scans[0].best[0]["net"] > 0
        assert db.query(Alert).filter(Alert.title.like("Ladder candidate%")).count() == 1   # deduplicated
    markets.cache.markets = {m["id"]: m for m in (above(90000, .58, .60), above(95000, .43, .45))}
    with SessionLocal() as db:
        r = agent.record_ladder_scan(db)
        assert r["profitable"] == 0 and db.query(Alert).filter(Alert.title.like("Ladder candidate%")).count() == 1   # no new alert when coherent


def test_ladder_endpoint_reports_now_and_history():
    markets.cache.markets = {m["id"]: m for m in (above(90000, .48, .50), above(95000, .58, .60))}
    markets.cache.fetched_at, markets.cache.last_ok = 1e12, time.time()
    with TestClient(app) as c:
        j = c.get("/api/ladders").json()
        assert j["now"]["profitable"] == 1 and j["history"]["scans"] == 0
        with SessionLocal() as db:
            agent.record_ladder_scan(db)
        h = c.get("/api/ladders").json()["history"]
        assert h["scans"] == 1 and h["pairs_checked"] == 1 and h["profitable"] == 1 and h["best_net_ever"] > 0 and h["since"]
