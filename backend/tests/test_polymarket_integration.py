"""Integration tests for the Polymarket read-only package, using mocked HTTP + a fake WebSocket server."""
import asyncio
import json

import httpx
import pytest
import websockets

from app.polymarket.classify import classify
from app.polymarket.clob import ClobClient
from app.polymarket.data_api import DataClient
from app.polymarket.gamma import GammaClient
from app.polymarket.http import ApiClient, ApiError
from app.polymarket.models import Market, OrderBook
from app.polymarket.service import PolymarketService
from app.polymarket.stream import MarketStream

from .fixtures import BOOK, COND, NO_TOK, YES_TOK, gamma_event, gamma_market


def client(handler, **kw):
    async def nosleep(_):
        pass

    return ApiClient("https://mock.test", transport=httpx.MockTransport(handler), sleep=nosleep, **kw)


# ---------------------------------------------------------------- normalisation
def test_market_normalisation_and_tokens():
    m = Market.from_gamma(gamma_market(), gamma_event([gamma_market()]))
    assert m.yes_token_id == YES_TOK and m.no_token_id == NO_TOK
    assert (m.yes_price, m.no_price) == (0.30, 0.70)
    assert m.yes_bid == 0.29 and m.yes_ask == 0.31 and round(m.no_ask, 2) == 0.71
    assert m.is_crypto and m.assets == ["BTC"] and m.end_date.year == 2026
    assert m.url.endswith("/btc-150k-event")


def test_up_down_market_maps_to_first_second_outcome():
    m = Market.from_gamma(gamma_market(outcomes=json.dumps(["Up", "Down"])))
    assert (m.yes_label, m.no_label) == ("Up", "Down")


@pytest.mark.parametrize("bad", [
    {"outcomes": json.dumps(["A", "B", "C"])},
    {"outcomePrices": json.dumps(["0.5"])},
    {"outcomePrices": json.dumps(["1.5", "-0.5"])},
    {"outcomePrices": "not json"},
    {"clobTokenIds": json.dumps(["only-one"])},
    {"conditionId": ""},
])
def test_invalid_markets_rejected(bad):
    assert Market.from_gamma(gamma_market(**bad)) is None


def test_resolved_market_detected():
    m = Market.from_gamma(gamma_market(closed=True, outcomePrices=json.dumps(["0", "1"]), umaResolutionStatus="resolved"))
    assert m.closed and not m.active and m.resolved_yes == 0 and m.resolution_status == "resolved"


def test_crypto_classification():
    assert classify("Will ETH hit $5k?", None, [])[0]
    assert classify("Will Solana flip Ethereum?", None, [])[1] == ["ETH", "SOL"]
    assert classify("Anything", "x", ["crypto-prices"])[0]
    assert not classify("Will the Lakers win?", "NBA", ["sports"])[0]
    assert not classify("Cryptography conference attendance", None, ["cryptography"])[0]


def test_order_book_sorted_best_first():
    b = OrderBook.from_clob(BOOK)
    assert b.best_bid == 0.29 and b.best_ask == 0.31 and b.bids[0].price == 0.29 and b.asks[0].price == 0.31
    assert b.midpoint == pytest.approx(0.30) and b.spread == pytest.approx(0.02)


# ---------------------------------------------------------------- HTTP resilience
def test_retries_5xx_then_succeeds():
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(503) if len(calls) < 3 else httpx.Response(200, json={"ok": 1})

    c = client(h)
    assert asyncio.run(c.get("/x")) == {"ok": 1}
    assert len(calls) == 3 and c.stats.retries == 2


def test_rate_limit_429_honours_retry_after():
    sleeps, calls = [], []

    async def sleep(s):
        sleeps.append(s)

    def h(req):
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "2"}) if len(calls) == 1 else httpx.Response(200, json=[])

    c = ApiClient("https://mock.test", transport=httpx.MockTransport(h), sleep=sleep)
    asyncio.run(c.get("/x"))
    assert sleeps == [2.0] and c.stats.rate_limited == 1


def test_gives_up_after_max_retries():
    c = client(lambda r: httpx.Response(500), max_retries=2)
    with pytest.raises(ApiError):
        asyncio.run(c.get("/x"))
    assert c.stats.requests == 3 and c.stats.failures == 1


def test_network_error_retried():
    n = []

    def h(req):
        n.append(1)
        if len(n) == 1:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, json={"a": 1})

    assert asyncio.run(client(h).get("/x")) == {"a": 1}


def test_4xx_not_retried_and_not_found_distinct():
    n = []

    def h(req):
        n.append(1)
        return httpx.Response(422, text="bad")

    with pytest.raises(ApiError) as e:
        asyncio.run(client(h).get("/x"))
    assert e.value.status == 422 and len(n) == 1


# ---------------------------------------------------------------- Gamma
def test_gamma_crypto_markets_pages_with_keyset_cursor():
    seen = []

    def h(req):
        assert req.url.path == "/events/keyset"
        q = dict(req.url.params)
        seen.append(q)
        assert q["tag_slug"] == "crypto" and q["closed"] == "false" and "offset" not in q
        if "after_cursor" not in q:
            return httpx.Response(200, json={"events": [gamma_event([gamma_market("1"), gamma_market("2", outcomes=json.dumps(["A", "B", "C"]))])], "next_cursor": "CUR1"})
        assert q["after_cursor"] == "CUR1"
        return httpx.Response(200, json={"events": [gamma_event([gamma_market("3")], id="11")], "next_cursor": None})

    g = GammaClient(client(h))
    ms = asyncio.run(g.crypto_markets())
    assert sorted(m.id for m in ms) == ["1", "3"] and g.skipped_invalid == 1 and len(seen) == 2


def test_gamma_market_lookup_404_is_none():
    g = GammaClient(client(lambda r: httpx.Response(404, text="nope")))
    assert asyncio.run(g.market("999")) is None


# ---------------------------------------------------------------- CLOB
def test_clob_book_history_spread_midpoint():
    def h(req):
        p = req.url.path
        if p == "/book":
            return httpx.Response(200, json=BOOK) if req.url.params["token_id"] == YES_TOK else httpx.Response(404, json={"error": "No orderbook exists for the requested token id"})
        if p == "/spread":
            return httpx.Response(200, json={"spread": "0.02"})
        if p == "/midpoint":
            return httpx.Response(200, json={"mid": "0.30"})
        if p == "/prices-history":
            assert req.url.params["market"] == YES_TOK and req.url.params["interval"] == "1w" and req.url.params["fidelity"] == "60"
            return httpx.Response(200, json={"history": [{"t": 1, "p": 0.2}, {"t": 2, "p": 0.3}, {"t": 3, "p": 7}, {"t": "x", "p": 0.1}]})
        if p == "/books":
            assert json.loads(req.content) == [{"token_id": YES_TOK}]
            return httpx.Response(200, json=[BOOK])
        raise AssertionError(p)

    c = ClobClient(client(h))
    assert asyncio.run(c.order_book(YES_TOK)).best_ask == 0.31
    assert asyncio.run(c.order_book("nobook")) is None
    assert asyncio.run(c.spread(YES_TOK)) == 0.02 and asyncio.run(c.midpoint(YES_TOK)) == 0.30
    pts = asyncio.run(c.price_history(YES_TOK, "1w", 60))
    assert [p.p for p in pts] == [0.2, 0.3]  # out-of-range / malformed points dropped
    assert len(asyncio.run(c.order_books([YES_TOK]))) == 1
    with pytest.raises(ValueError):
        asyncio.run(c.price_history(YES_TOK, "2y"))


# ---------------------------------------------------------------- Data API
def test_data_api_positions_and_trades():
    addr = "0x" + "a" * 40

    def h(req):
        if req.url.path == "/v2/positions":
            assert req.url.params["user"] == addr
            return httpx.Response(200, json={"data": [
                {"proxy_wallet": addr, "token_id": YES_TOK, "condition_id": COND, "current_size": 10.5, "avg_price": 0.4, "current_price": 0.5,
                 "current_value": 5.25, "total_cost_usdc": 4.2, "unrealized_pnl": 1.05, "realized_pnl": 0, "status": "OPEN", "title": "T", "outcome": "Yes"},
                {"broken": True}],
                "pagination": {"has_more": True, "next_cursor": "C2"}})
        assert req.url.path == "/v2/trades"
        return httpx.Response(200, json={"data": [
            {"proxy_wallet": addr, "side": "BUY", "token_id": YES_TOK, "condition_id": COND, "size": 3, "price": 0.4, "timestamp": 1796576970, "outcome": "Yes"},
            {"side": "HOLD", "price": 1, "size": 1, "timestamp": 1}], "pagination": {"has_more": False}})

    d = DataClient(client(h))
    pos, cur = asyncio.run(d.positions(user=addr))
    assert len(pos) == 1 and pos[0].size == 10.5 and cur == "C2"
    tr, cur = asyncio.run(d.trades(condition=COND))
    assert len(tr) == 1 and tr[0].side == "BUY" and cur is None
    with pytest.raises(ValueError):
        asyncio.run(d.positions())
    with pytest.raises(ValueError):
        asyncio.run(d.positions(user="not-an-address"))


# ---------------------------------------------------------------- Service
def test_service_refresh_keeps_last_good_on_failure():
    state = {"fail": False}

    def h(req):
        if state["fail"]:
            return httpx.Response(500)
        return httpx.Response(200, json={"events": [gamma_event([gamma_market()])], "next_cursor": None})

    svc = PolymarketService(transport=httpx.MockTransport(h), enable_stream=False)
    for c in (svc.http_gamma,):
        c.sleep = lambda s: asyncio.sleep(0)
        c.max_retries = 1
    c = asyncio.run(svc.refresh(force=True))
    assert len(c.markets) == 1 and c.error is None
    state["fail"] = True
    c = asyncio.run(svc.refresh(force=True))
    assert len(c.markets) == 1 and c.error and svc.status()["stale"]


def test_service_applies_stream_quotes():
    svc = PolymarketService(transport=httpx.MockTransport(lambda r: httpx.Response(200)), enable_stream=False)
    m = Market.from_gamma(gamma_market())
    svc.cache.markets[m.id] = m.model_dump(mode="json")
    svc._token_to_market = {YES_TOK: m.id}
    svc._on_stream_event({"type": "best_bid_ask", "token_id": YES_TOK, "best_bid": 0.40, "best_ask": 0.44})
    got = svc.cache.markets[m.id]
    assert got["yes_bid"] == 0.40 and got["spread"] == pytest.approx(0.04) and got["yes_price"] == pytest.approx(0.42)
    svc._on_stream_event({"type": "best_bid_ask", "token_id": YES_TOK, "best_bid": 0.9, "best_ask": 0.1})  # crossed -> ignored
    assert svc.cache.markets[m.id]["yes_bid"] == 0.40


# ---------------------------------------------------------------- WebSocket
def test_websocket_subscribe_heartbeat_events_and_reconnect():
    async def run():
        received, subs, conns = [], [], []

        async def server(ws):
            conns.append(1)
            subs.append(json.loads(await ws.recv()))
            await ws.send(json.dumps({"event_type": "book", **BOOK}))
            await ws.send(json.dumps([{"event_type": "price_change", "price_changes": [{"asset_id": YES_TOK, "best_bid": "0.5", "best_ask": "0.6"}]}]))
            await ws.send(json.dumps({"event_type": "unknown_thing"}))
            await ws.send("garbage")
            if len(conns) == 1:
                async for msg in ws:  # first connection: expect a PING, then drop the link
                    if msg == "PING":
                        await ws.send("PONG")
                        await ws.close()
                        return
            else:
                await asyncio.sleep(0.3)

        async with websockets.serve(server, "127.0.0.1", 0) as srv:
            port = srv.sockets[0].getsockname()[1]
            st = MarketStream(lambda e: received.append(e), url=f"ws://127.0.0.1:{port}", ping_interval=0.05, backoff_base=0.05)
            st.assets = {YES_TOK}
            st.start()
            for _ in range(100):
                await asyncio.sleep(0.05)
                if len(conns) >= 2:
                    break
            await asyncio.sleep(0.1)
            await st.stop()
            return received, subs, conns, st

    received, subs, conns, st = asyncio.run(run())
    assert len(conns) >= 2 and st.reconnects >= 1  # reconnected after server closed
    assert all(s["type"] == "market" and s["assets_ids"] == [YES_TOK] for s in subs)  # re-subscribed each time
    types = [e["type"] for e in received]
    assert types.count("book") >= 2 and "price_change" in types and "garbage" not in types
    assert received[0]["best_bid"] == 0.29


def test_stream_dynamic_subscription_diff():
    async def run():
        msgs = []

        async def server(ws):
            msgs.append(json.loads(await ws.recv()))
            async for m in ws:
                if m != "PING":
                    msgs.append(json.loads(m))

        async with websockets.serve(server, "127.0.0.1", 0) as srv:
            port = srv.sockets[0].getsockname()[1]
            st = MarketStream(lambda e: None, url=f"ws://127.0.0.1:{port}", ping_interval=5)
            st.assets = {"a", "b"}
            st.start()
            while not st.connected:
                await asyncio.sleep(0.02)
            await st.set_assets({"b", "c"})
            await asyncio.sleep(0.2)
            await st.stop()
            return msgs

    msgs = asyncio.run(run())
    assert msgs[1] == {"operation": "subscribe", "assets_ids": ["c"]}
    assert msgs[2] == {"operation": "unsubscribe", "assets_ids": ["a"]}
