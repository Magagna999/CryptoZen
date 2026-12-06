import asyncio
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal, init_db
from app.main import app
from app.marketdata.spot import SpotClient
from app.models import MarketSnapshot
from app.polymarket.http import ApiClient
from app.polymarket.models import Market
from app.polymarket.service import markets
from app.services import agent, snapshots
from app.polymarket.models import OrderBook, PublicTrade

from .fixtures import BOOK, COND, NO_TOK, YES_TOK, gamma_event, gamma_market

init_db()


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    with SessionLocal() as db:
        for t in ("market_snapshots", "decisions", "settings", "alerts", "positions", "transactions"):
            db.execute(__import__("sqlalchemy").text(f"DELETE FROM {t}"))
        db.commit()
    m = Market.from_gamma(gamma_market(question="Will Bitcoin reach $150,000 by December 31, 2026?", liquidityNum=90000), gamma_event([gamma_market()]))
    markets.cache.markets = {m.id: m.model_dump(mode="json")}
    markets.cache.fetched_at = 1e12
    monkeypatch.setattr(agent, "_last_sweep", 0.0)


def mock_apis(monkeypatch, fail_spot=False):
    now = int(time.time())

    def h(req):
        if req.url.path == "/book":
            return httpx.Response(200, json=BOOK)
        if req.url.path == "/v2/trades":
            return httpx.Response(200, json={"data": [
                {"side": "BUY", "token_id": YES_TOK, "condition_id": COND, "size": 100, "price": 0.3, "timestamp": now - 600, "proxy_wallet": "0xa"},      # +30 (1h)
                {"side": "BUY", "token_id": NO_TOK, "condition_id": COND, "size": 10, "price": 0.7, "timestamp": now - 1200, "proxy_wallet": "0xb"},       # -7  (1h)
                {"side": "SELL", "token_id": YES_TOK, "condition_id": COND, "size": 5000, "price": 0.3, "timestamp": now - 7200, "proxy_wallet": "0xc"},  # -1500 (24h only, big)
                {"side": "BUY", "token_id": YES_TOK, "condition_id": COND, "size": 100, "price": 0.3, "timestamp": now - 90000, "proxy_wallet": "0xd"}],  # >24h: ignored
                "pagination": {"has_more": False}})
        if req.url.path == "/api/v3/klines":
            if fail_spot:
                return httpx.Response(500)
            return httpx.Response(200, json=[[0, "0", "0", "0", str(100 + i * 0.1), "0"] for i in range(205)])
        return httpx.Response(404)

    t = httpx.MockTransport(h)
    from app.polymarket.clob import ClobClient
    from app.polymarket.data_api import DataClient

    async def nosleep(_):
        pass

    monkeypatch.setattr(markets, "clob", ClobClient(ApiClient("https://x", transport=t, sleep=nosleep)))
    monkeypatch.setattr(markets, "data", DataClient(ApiClient("https://x", transport=t, sleep=nosleep)))
    monkeypatch.setattr(snapshots, "spot_client", SpotClient(ApiClient("https://x", transport=t, sleep=nosleep, max_retries=1)))


def test_book_and_flow_metrics_pure():
    b = snapshots.book_metrics(OrderBook.from_clob(BOOK))
    assert b["yes_bid"] == 0.29 and b["yes_ask"] == 0.31 and b["spread"] == pytest.approx(0.02)
    assert b["bid_depth_5c_usd"] == pytest.approx(0.29 * 20 + 0.28 * 50)  # bids within 5c of best
    assert b["ask_depth_5c_usd"] == pytest.approx(0.31 * 30 + 0.32 * 40)
    assert -1 <= b["imbalance"] <= 1
    assert snapshots.book_metrics(None) == {}


def test_capture_records_book_flow_spot(monkeypatch):
    mock_apis(monkeypatch)
    with SessionLocal() as db:
        s = asyncio.run(snapshots.capture(db, markets.cache.markets["1"], "manual"))
        assert s.errors == [] and s.asset == "BTC" and s.trigger == "manual"
        assert s.yes_ask == 0.31 and s.bid_depth_5c_usd > 0
        f = s.flow
        assert f["n_1h"] == 2 and f["signed_usd_1h"] == pytest.approx(30 - 7)
        assert f["n_24h"] == 3 and f["signed_usd_24h"] == pytest.approx(30 - 7 - 1500) and f["big_usd_24h"] == pytest.approx(1500)
        assert s.spot["symbol"] == "BTCUSDT" and s.spot["price"] == pytest.approx(100 + 204 * 0.1) and s.spot["ret_24h"] > 0


def test_capture_survives_component_failure(monkeypatch):
    mock_apis(monkeypatch, fail_spot=True)
    with SessionLocal() as db:
        s = asyncio.run(snapshots.capture(db, markets.cache.markets["1"], "sweep"))
        assert s.spot is None and any(e.startswith("spot:") for e in s.errors)
        assert s.yes_ask == 0.31 and s.flow is not None  # the rest was still recorded


def test_sweep_respects_settings_and_labels_on_settle(monkeypatch):
    mock_apis(monkeypatch)
    assert asyncio.run(agent.sweep_once()) == 1
    assert asyncio.run(agent.sweep_once()) == 0  # interval not elapsed
    assert asyncio.run(agent.sweep_once(force=True)) == 1
    with SessionLocal() as db:
        assert db.query(MarketSnapshot).count() == 2
        agent.settle(db, "1", 1)
        assert {s.resolved_yes for s in db.query(MarketSnapshot).all()} == {1}


def test_recording_api_and_export(monkeypatch):
    mock_apis(monkeypatch)
    monkeypatch.setattr(agent, "_last_sweep", time.time())  # the app's startup sweep would otherwise record immediately
    with TestClient(app) as c:
        assert c.get("/api/recording").json()["snapshots"] == 0
        r = c.post("/api/recording/capture", params={"market_id": "1"})
        assert r.status_code == 200 and r.json()["flow"]["n_24h"] == 3
        st = c.get("/api/recording").json()
        assert st["snapshots"] == 1 and st["markets"] == 1 and st["labelled"] == 0
        csv_text = c.get("/api/recording/export.csv").text.splitlines()
        assert csv_text[0].startswith("id,ts,market_id") and "flow_signed_usd_24h" in csv_text[0] and "spot_vol_ann" in csv_text[0]
        assert len(csv_text) == 2 and ",BTC," in csv_text[1]
        s = c.get("/api/settings").json()
        s["recording"]["enabled"] = False
        assert c.put("/api/settings", json=s).json()["recording"]["enabled"] is False
    assert asyncio.run(agent.sweep_once(force=True)) == 0  # disabled -> records nothing
