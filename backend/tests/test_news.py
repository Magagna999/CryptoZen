import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app import settings_store
from app.db import SessionLocal
from app.main import app
from app.marketdata import news as N
from app.models import Decision, LlmCall, NewsCache, Transaction
from app.polymarket.models import Market
from app.polymarket.service import markets
from app.services import agent, analytics, estimator, liquidity
from app.services import news as news_svc

from .fixtures import gamma_event, gamma_market

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def rfc(dt):
    return dt.strftime("%a, %d %b %Y %H:%M:%S GMT")


def rss(items, google=True):
    body = "".join(f"<item><title>{t}</title><link>https://x/{abs(hash(t))}</link><pubDate>{pd}</pubDate>{f'<source>{s}</source>' if s else ''}</item>" for t, s, pd in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel>{body}</channel></rss>'


def hours_ago(h):
    return rfc(NOW - timedelta(hours=h))


def mk(id="e1", q="Clarity Act (H.R.3633) signed into law in 2026?", title=None, days=40):
    end = (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:00:00Z")
    raw = gamma_market(id, q, endDate=end, liquidityNum=90000, volumeNum=500000)
    return Market.from_gamma(raw, gamma_event([raw], title=title or q)).model_dump(mode="json")


# ------------------------------------------------------------------ query building and relevance
@pytest.mark.parametrize("q,expected", [
    ("Clarity Act (H.R.3633) signed into law in 2026?", '"Clarity Act" crypto'),
    ("Will Microstrategy announce a Bitcoin purchase December 1-7?", "Microstrategy Bitcoin"),
    ("Will Satoshi move any Bitcoin by June 30, 2027?", "Satoshi Bitcoin"),
    ("OKX IPO in 2026?", '"OKX IPO" crypto'),
    ("Variational FDV above $1B one day after launch?", '"Variational FDV" crypto'),
    ("Will the RSA-2048 challenge number be factored by December 31, 2028?", "RSA-2048 crypto"),   # only an identifier left: kept
    ("Bitcoin quantum-resistant upgrade activated by December 31, 2027?", "Bitcoin quantum-resistant upgrade activated"),   # generic asset alone would match every price headline
])
def test_build_query(q, expected):
    assert N.build_query({"question": q}) == expected


def test_generic_asset_markets_need_the_specific_words_in_the_headline():
    m = {"question": "Bitcoin quantum-resistant upgrade activated by December 31, 2027?"}
    terms = N.key_terms(m)
    assert "quantum" in terms and "upgrade" in terms and "Bitcoin" not in terms
    on_topic = N.NewsItem("Espresso clocks 17-second average in quantum-resistant Bitcoin test", "u", "CT", NOW, "google")
    off_topic = N.NewsItem("Bitcoin hovers near lowest in almost 3 years", "u", "Reuters", NOW, "google")
    assert N.relevant(on_topic, terms) and not N.relevant(off_topic, terms)


def test_relevance_rejects_homonyms():
    terms = N.key_terms({"question": "Clarity Act (H.R.3633) signed into law in 2026?"})
    good = N.NewsItem("House Democrats see path to reviving CLARITY Act in 2027", "u", "MeriTalk", NOW, "google")
    bad = N.NewsItem("Congress passes a fix for Social Security - Clarity for retirees", "u", "Time", NOW, "google")
    assert N.relevant(good, terms) and not N.relevant(bad, terms)


# ------------------------------------------------------------------ parsers
def test_parse_google_rss_strips_publisher_and_skips_undated():
    x = rss([("Bitcoin hovers near lowest in 3 years - Reuters", "Reuters", hours_ago(2)), ("No date here", "X", "garbage"), ("", "X", hours_ago(1))])
    items = N.parse_rss(x, "google")
    assert [(i.title, i.source) for i in items] == [("Bitcoin hovers near lowest in 3 years", "Reuters")]
    assert items[0].published_at == NOW - timedelta(hours=2) and items[0].published_at.tzinfo is not None


def test_parse_cointelegraph_and_gdelt():
    ct = N.parse_rss(rss([("Satoshi-era Bitcoin awakenings hit 2.9K BTC", None, "Mon, 07 Dec 2026 06:00:11 +0000")]), "cointelegraph")
    assert ct[0].source == "Cointelegraph" and ct[0].published_at == datetime(2026, 12, 7, 6, 0, 11, tzinfo=timezone.utc)
    g = N.parse_gdelt({"articles": [{"url": "https://a.com/1", "title": "  Clarity   Act vote ", "seendate": "20261207T093000Z", "domain": "a.com"}, {"url": "u", "title": "t", "seendate": "bad"}]})
    assert len(g) == 1 and g[0].title == "Clarity Act vote" and g[0].published_at == datetime(2026, 12, 7, 9, 30, tzinfo=timezone.utc) and g[0].provider == "gdelt"
    assert N.parse_rss("<not xml", "google") == []


# ------------------------------------------------------------------ point-in-time selection
def test_select_is_point_in_time_deduplicated_and_free_of_market_odds():
    mk_ = lambda t, h, s="S": N.NewsItem(t, "u", s, NOW - timedelta(hours=h), "google")  # noqa: E731
    terms = ["Clarity", "Act"]
    items = [mk_("CLARITY Act stalls in Senate", 5), mk_("CLARITY Act stalls in Senate!", 6, "Other"), mk_("Clarity Act news from the FUTURE", -3),
             mk_("Clarity Act history from last month", 24 * 40), mk_("Clarity Act odds: Polymarket traders price 40% chance", 2),
             mk_("Clarity Act prediction market analysis", 3), mk_("Clarity Act hearing scheduled", 1)]
    out = N.select(items, terms, lookback_days=7, max_items=8, as_of=NOW)
    assert [i.title for i in out] == ["Clarity Act hearing scheduled", "CLARITY Act stalls in Senate"]      # newest first, dup/odds/future/too-old removed
    assert len(N.select(items, terms, 7, 1, NOW)) == 1


# ------------------------------------------------------------------ client: pacing, cool-down, errors
def make_client(handler, clock):
    sleeps = []

    async def sleep(s):
        sleeps.append(s)
        clock["t"] += s

    return N.NewsClient(transport=httpx.MockTransport(handler), sleep=sleep, clock=lambda: clock["t"]), sleeps


def test_client_fetches_filters_and_spaces_requests():
    def h(req):
        if "news.google.com" in str(req.url):
            return httpx.Response(200, text=rss([("CLARITY Act stalls in Senate - Reuters", "Reuters", hours_ago(3)), ("Social Security fix passes - Time", "Time", hours_ago(1))]))
        return httpx.Response(200, text=rss([("Senate delays CLARITY Act again", None, hours_ago(2)), ("Unrelated ether news", None, hours_ago(1))]))

    clock = {"t": 1000.0}
    c, sleeps = make_client(h, clock)
    m = mk()
    items, errors = asyncio.run(c.fetch(m, ["google", "cointelegraph"], as_of=NOW))
    assert errors == [] and [i.provider for i in items] == ["cointelegraph", "google"] and all("Clarity" in i.title or "CLARITY" in i.title for i in items)
    asyncio.run(c.fetch(m, ["google"], as_of=NOW))
    assert sleeps and sleeps[-1] == pytest.approx(N.NewsClient.MIN_INTERVAL["google"], abs=0.5)   # second Google call had to wait


def test_provider_cools_down_after_failure_and_recovers():
    calls = []

    def h(req):
        calls.append(str(req.url))
        return httpx.Response(503, text="<html>rate limited</html>") if "google" in str(req.url) else httpx.Response(200, text=rss([]))

    clock = {"t": 0.0}
    c, _ = make_client(h, clock)
    c.google.max_retries = 0
    m = mk()
    _, e1 = asyncio.run(c.fetch(m, ["google"], as_of=NOW))
    assert e1 and "503" in e1[0] and len(calls) == 1
    _, e2 = asyncio.run(c.fetch(m, ["google"], as_of=NOW))
    assert "cooling down" in e2[0] and len(calls) == 1                     # not hammered again
    clock["t"] += N.NewsClient.COOLDOWN + 1
    asyncio.run(c.fetch(m, ["google"], as_of=NOW))
    assert len(calls) == 2                                                  # allowed again after the cool-down


# ------------------------------------------------------------------ service cache
@pytest.fixture
def stub_news(monkeypatch):
    state = {"calls": 0, "fail": False, "items": [("CLARITY Act stalls in Senate - Reuters", "Reuters", hours_ago(3))]}

    def h(req):
        state["calls"] += 1
        if state["fail"]:
            return httpx.Response(500, text="boom")
        return httpx.Response(200, text=rss([(t, s, rfc(datetime.now(timezone.utc) - timedelta(hours=3))) for t, s, _ in state["items"]]))

    async def nosleep(_):
        pass

    c = N.NewsClient(transport=httpx.MockTransport(h), sleep=nosleep)
    for p in (c.google, c.cointelegraph, c.gdelt):
        p.max_retries, p.sleep = 0, nosleep
    monkeypatch.setattr(news_svc, "client", c)
    return state


def test_news_cache_and_graceful_degradation(stub_news):
    cfg = settings_store.NewsSettings(providers=["google"])
    m = mk()
    with SessionLocal() as db:
        a, ea, ca = asyncio.run(news_svc.get_news(db, m, cfg))
        b, _, cb = asyncio.run(news_svc.get_news(db, m, cfg))
        assert len(a) == 1 and ca is False and cb is True and stub_news["calls"] == 1                         # second call served from cache
        assert db.get(NewsCache, "e1").items[0]["title"].startswith("CLARITY")
        stub_news["fail"] = True
        c, errs, from_cache = asyncio.run(news_svc.get_news(db, m, cfg, force=True))
        assert errs and not from_cache and len(c) == 1                                                        # sources down: keep what we had


# ------------------------------------------------------------------ the model's input
def test_prompt_contains_dated_headlines_but_never_the_market_price():
    m = mk()
    items = [N.NewsItem("Senate delays CLARITY Act", "u", "Reuters", NOW - timedelta(hours=3), "google")]
    p = estimator._user_prompt(m, items)
    assert "2026-12-07 09:00 UTC | Reuters | Senate delays CLARITY Act" in p and "Recent news headlines" in p
    assert "Recent news" not in estimator._user_prompt(m)
    assert str(m["yes_price"]) not in p and "price" not in p.lower().replace("resolution criteria", "")


def test_system_note_only_when_news_present():
    seen = {}

    def h(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"probability": .3, "confidence": .6, "low": .2, "high": .4, "rationale": "r", "factors": []})}, "finish_reason": "stop"}]})

    estimator._transport = httpx.MockTransport(h)
    try:
        items = [N.NewsItem("T", "u", "S", NOW, "google")]
        asyncio.run(estimator.estimate(mk(), "k", provider="deepseek", news=items))
        assert "HEADLINES" in seen["body"]["messages"][0]["content"] and "T" in seen["body"]["messages"][1]["content"]
        asyncio.run(estimator.estimate(mk(), "k", provider="deepseek"))
        assert "HEADLINES" not in seen["body"]["messages"][0]["content"]
    finally:
        estimator._transport = None


# ------------------------------------------------------------------ agent: news arm, control arm
@pytest.fixture
def agent_env(monkeypatch, stub_news):
    calls = []

    async def est(m, key, provider="x", model="", thinking=False, news=None):
        calls.append({"news": [n.title for n in news] if news else None})
        return {"probability": 0.55 if news else 0.35, "confidence": 0.8, "low": .3, "high": .7, "rationale": "r", "factors": [], "model": "t"}

    async def nosnap(*a, **k):
        return None

    async def depth(*a, **k):
        return 5000.0

    monkeypatch.setattr(estimator, "estimate", est)
    monkeypatch.setattr(agent, "provider_cfg", lambda db: {"provider": "deepseek", "model": "", "thinking": False, "key": "k"})
    monkeypatch.setattr(agent.snapshots, "capture", nosnap)
    monkeypatch.setattr(liquidity, "side_depth_usd", depth)
    markets.cache.markets = {"e1": mk(), "p1": mk("p1", "Will Bitcoin be above $90,000 on December 31?", days=20)}
    markets.cache.fetched_at = 1e12
    return calls


def test_event_analysis_uses_news_and_a_paired_control_that_is_never_traded(agent_env, monkeypatch):
    monkeypatch.setattr(agent.rng, "random", lambda: 0.0)                      # always draw the control
    with SessionLocal() as db:
        d = asyncio.run(agent.analyze_market(db, markets.cache.markets["e1"], "agent"))
        assert d.arm == "news" and d.news and d.news[0]["title"].startswith("CLARITY") and d.p_model == 0.55
        ctrl = db.query(Decision).filter(Decision.arm == "control").one()
        assert ctrl.pair_of == d.id and ctrl.status == "control" and ctrl.action == "HOLD" and ctrl.p_model == 0.35 and ctrl.size_usd == 0
        assert db.query(Transaction).count() == 1 and db.query(Transaction).one().decision_id == d.id       # only the news arm may become a proposal
        assert db.query(LlmCall).count() == 2
    assert agent_env[0]["news"] and agent_env[1]["news"] is None


def test_no_control_for_manual_runs_zero_share_or_missing_news(agent_env, monkeypatch):
    monkeypatch.setattr(agent.rng, "random", lambda: 0.0)
    with SessionLocal() as db:
        asyncio.run(agent.analyze_market(db, markets.cache.markets["e1"], "manual"))
        assert db.query(Decision).filter(Decision.arm == "control").count() == 0
        s = settings_store.load(db); s.news.control_share = 0.0; settings_store.save(db, s)
        asyncio.run(agent.analyze_market(db, markets.cache.markets["e1"], "agent"))
        assert db.query(Decision).filter(Decision.arm == "control").count() == 0


def test_price_markets_never_fetch_news_and_failures_degrade_to_no_news(agent_env, stub_news):
    with SessionLocal() as db:
        d = asyncio.run(agent.analyze_market(db, markets.cache.markets["p1"], "agent"))
        assert d.arm is None and d.news is None and stub_news["calls"] == 0
        stub_news["fail"] = True
        db.query(NewsCache).delete(); db.commit()
        d2 = asyncio.run(agent.analyze_market(db, markets.cache.markets["e1"], "agent"))
        assert d2.arm == "no_news" and d2.news is None and d2.p_model == 0.35          # analysis still ran, flagged so it is not mistaken for a news run
        s = settings_store.load(db); s.news.enabled = False; settings_store.save(db, s)
        d3 = asyncio.run(agent.analyze_market(db, markets.cache.markets["e1"], "agent"))
        assert d3.arm is None


# ------------------------------------------------------------------ measuring the benefit
def add_pair(db, mid, p_news, p_ctrl, p_mkt, y):
    n = Decision(market_id=mid, question="q", p_model=p_news, p_market=p_mkt, edge=0, confidence=.5, p_low=.1, p_high=.9, action="HOLD", status="no_edge", arm="news", resolved_outcome=y)
    db.add(n); db.commit()
    db.add(Decision(market_id=mid, question="q", p_model=p_ctrl, p_market=p_mkt, edge=0, confidence=.5, p_low=.1, p_high=.9, action="HOLD", status="control", arm="control", pair_of=n.id, resolved_outcome=y))
    db.commit()


def test_news_ab_scores_paired_runs_and_controls_do_not_pollute_main_analytics():
    with SessionLocal() as db:
        assert analytics.news_ab(db)["pairs"] == 0
        add_pair(db, "a", .9, .5, .6, 1); add_pair(db, "b", .2, .5, .4, 0)             # news closer to the truth in both
        r = analytics.news_ab(db)
        assert r["pairs"] == 2 and r["resolved"] == 2 and r["conclusive"] is False                     # far below 30 pairs: says so
        assert r["brier_news"] == pytest.approx((0.01 + 0.04) / 2) and r["brier_control"] == pytest.approx(0.25)
        assert r["gain_vs_control"] == pytest.approx(0.25 - 0.025) and r["news_vs_market"] > 0
        add_pair(db, "c", .5, .5, .5, None)
        assert analytics.news_ab(db)["pending"] == 1
        main = analytics.compute(db)
        assert main["resolved_predictions"] == 2                                                         # the 3 control rows are not counted as predictions


def test_conclusive_needs_enough_independent_markets():
    with SessionLocal() as db:
        for i in range(35):
            add_pair(db, f"m{i}", .6, .5, .5, i % 2)
        r = analytics.news_ab(db)
        assert r["resolved"] == 35 and r["markets"] == 35 and r["conclusive"] is True and len(r["gain_ci"]) == 2


# ------------------------------------------------------------------ API
def test_api_preview_settings_validation_and_control_hidden(stub_news):
    markets.cache.markets = {"e1": mk()}
    markets.cache.fetched_at = 1e12
    with TestClient(app) as c:
        j = c.get("/api/news/preview", params={"market_id": "e1"}).json()
        assert j["query"] == '"Clarity Act" crypto' and j["used_for_ai"] is True and len(j["items"]) == 1 and j["items"][0]["source"] == "Reuters"
        st = c.get("/api/settings").json()
        assert st["news"]["providers"] == ["google", "cointelegraph"] and st["news"]["control_share"] == 0.2
        st["news"]["providers"] = ["google", "bogus"]
        assert c.put("/api/settings", json=st).status_code == 422
        with SessionLocal() as db:
            add_pair(db, "a", .9, .5, .6, 1)
        shown = c.get("/api/decisions?limit=50").json()
        assert [d["arm"] for d in shown] == ["news"]                                                    # control runs never show as decisions
        assert len(c.get("/api/decisions?include_control=true").json()) == 2
        assert c.get("/api/analytics/news-ab").json()["resolved"] == 1


def test_historical_fetch_uses_explicit_date_window_and_skips_the_undated_feed():
    import asyncio
    from datetime import datetime, timezone

    seen = []

    def h(req):
        seen.append(str(req.url))
        return httpx.Response(200, text=rss([]))

    async def nosleep(_):
        pass

    c = N.NewsClient(transport=httpx.MockTransport(h), sleep=nosleep)
    m = {"id": "x", "question": "Will MicroStrategy announce selling any Bitcoin July 7-13?", "event_title": ""}
    asyncio.run(c.fetch(m, ["google", "cointelegraph"], 7, 8, datetime(2026, 7, 10, tzinfo=timezone.utc)))
    assert len(seen) == 1 and "after%3A2026-07-03" in seen[0] and "before%3A2026-07-11" in seen[0] and "when%3A" not in seen[0]  # cointelegraph skipped
