import asyncio
import json

import httpx
import pytest
from eth_account import Account
from eth_account.messages import encode_typed_data
from fastapi.testclient import TestClient

from app import settings_store
from app.db import SessionLocal, init_db
from app.main import app
from app.models import Decision, Position
from app.polymarket.models import Market
from app.polymarket.service import markets
from app.services import agent, analytics, decision, estimator, liquidity, portfolio, transactions

from .fixtures import gamma_event, gamma_market

init_db()
ACCT = Account.create()


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    async def deep_book(market, outcome):  # never hit the network from tests
        return 5000.0

    monkeypatch.setattr(liquidity, "side_depth_usd", deep_book)
    with SessionLocal() as db:
        for t in ("positions", "transactions", "decisions", "alerts", "equity_snapshots", "settings", "agent_logs"):
            db.execute(__import__("sqlalchemy").text(f"DELETE FROM {t}"))
        db.commit()
    m = Market.from_gamma(gamma_market(liquidity="90000", liquidityNum=90000, volume="500000", volumeNum=500000), gamma_event([gamma_market()]))
    markets.cache.markets = {m.id: m.model_dump(mode="json")}
    markets.cache.fetched_at = 1e12  # never refetch in tests
    markets.cache.error = None
    yield


def sign(tx, chain=137, acct=ACCT):
    td = transactions.typed_data(tx, chain)
    full = {**td, "types": {"EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"}, {"name": "chainId", "type": "uint256"}], **td["types"]}}
    return acct.sign_message(encode_typed_data(full_message=full)).signature.hex()


def with0x(s):
    return s if s.startswith("0x") else "0x" + s


def test_decision_sizing_and_thresholds():
    cfg = settings_store.AppSettings()
    m = markets.cache.markets["1"]  # yes ask .31, no ask .71
    d = decision.evaluate(m, 0.55, 0.8, cfg, 1000)
    assert d["action"] == "BUY_YES" and d["edge"] == pytest.approx(0.24) and 0 < d["size_usd"] <= cfg.risk.max_position_usd
    assert decision.evaluate(m, 0.32, 0.9, cfg, 1000)["action"] == "HOLD"  # edge .01 < .05
    assert decision.evaluate(m, 0.55, 0.2, cfg, 1000)["action"] == "HOLD"  # low confidence
    assert decision.evaluate(m, 0.10, 0.9, cfg, 1000)["action"] == "BUY_NO"
    ok, why = decision.passes_filters({**m, "liquidity": 10}, cfg)
    assert not ok and "liquidity" in why


def test_full_lifecycle_sign_execute_settle_and_analytics(monkeypatch):
    async def fake_estimate(m, key, *a, **k):
        return {"probability": 0.55, "confidence": 0.8, "low": 0.4, "high": 0.7, "rationale": "because", "factors": ["a"]}

    monkeypatch.setattr(estimator, "estimate", fake_estimate)
    with SessionLocal() as db:
        d = asyncio.run(agent.analyze_market(db, markets.cache.markets["1"]))
        assert d.status == "proposed" and d.tx_id and all(c["passed"] for c in d.risk_checks)
        tx = db.get(transactions.Transaction, d.tx_id)
        # wrong signer rejected
        with pytest.raises(transactions.TxError):
            transactions.authorize(db, tx, ACCT.address, with0x(sign(tx, acct=Account.create())))
        # tampered chain rejected
        with pytest.raises(transactions.TxError):
            transactions.authorize(db, tx, ACCT.address, with0x(sign(tx, chain=1)))
        assert tx.status == "proposed"
        tx = transactions.authorize(db, tx, ACCT.address, with0x(sign(tx)))
        assert tx.status == "confirmed" and tx.fill_price == pytest.approx(0.31) and tx.wallet_address == ACCT.address
        s = portfolio.summary(db)
        assert s["open_positions"] == 1 and s["cash"] == pytest.approx(1000 - tx.size_usd)
        with pytest.raises(transactions.TxError):  # replay
            transactions.authorize(db, tx, ACCT.address, with0x(sign(tx)))
        # settle YES wins -> profit
        agent.settle(db, "1", 1)
        p = db.query(Position).one()
        assert p.status == "closed" and p.realized_pnl == pytest.approx(p.shares - p.cost) and p.realized_pnl > 0
        assert db.get(Decision, d.id).resolved_outcome == 1
        a = analytics.compute(db)
        assert a["win_rate"] == 100 and a["brier_model"] == pytest.approx((0.55 - 1) ** 2) and a["brier_market"] == pytest.approx((0.30 - 1) ** 2)


def test_price_move_fails_and_risk_blocks_and_emergency_stop():
    with SessionLocal() as db:
        m = markets.cache.markets["1"]
        tx = asyncio.run(transactions.create(db, m, "YES", 50, 0.31, "manual"))
        m["yes_ask"] = 0.60  # market moved past slippage
        tx = transactions.authorize(db, tx, ACCT.address, with0x(sign(tx)))
        assert tx.status == "failed" and "Price moved" in tx.error
        m["yes_ask"] = 0.31
        big = asyncio.run(transactions.create(db, m, "YES", 5000, 0.31, "manual"))  # exceeds position/cash limits
        assert not all(c["passed"] for c in big.risk_checks)
        assert transactions.authorize(db, big, ACCT.address, with0x(sign(big))).status == "failed"
        s = settings_store.load(db)
        s.risk.emergency_stop = True
        settings_store.save(db, s)
        t3 = asyncio.run(transactions.create(db, m, "YES", 10, 0.31, "manual"))
        with pytest.raises(transactions.TxError) as e:
            transactions.authorize(db, t3, ACCT.address, with0x(sign(t3)))
        assert e.value.status == 423


def test_api_endpoints_end_to_end():
    c = TestClient(app)
    assert c.get("/api/health").json()["ok"]
    r = c.get("/api/markets", params={"q": "bitcoin"}).json()
    assert r["total"] == 1 and r["items"][0]["yes_token_id"]
    assert c.get("/api/markets", params={"q": "zzz"}).json()["total"] == 0
    assert c.get("/api/markets", params={"sort": "bogus"}).status_code == 422
    assert c.get("/api/agent/logs").status_code == 200 and c.get("/api/analytics").json()["win_rate"] is None
    st = c.get("/api/settings").json()
    st["risk"]["max_position_usd"] = 250
    assert c.put("/api/settings", json=st).json()["risk"]["max_position_usd"] == 250
    st["risk"]["max_position_usd"] = -1
    assert c.put("/api/settings", json=st).status_code == 422  # validation
    # manual tx -> typed-data -> authorize through HTTP
    tx = c.post("/api/transactions/manual", json={"market_id": "1", "outcome": "YES", "size_usd": 20}).json()
    td = c.get(f"/api/transactions/{tx['id']}/typed-data").json()
    assert td["primaryType"] == "Authorization" and td["message"]["marketId"] == "1"
    assert c.post(f"/api/transactions/{tx['id']}/authorize", json={"address": ACCT.address, "signature": "0x12"}).status_code == 400
    with SessionLocal() as db:
        sig = with0x(sign(db.get(transactions.Transaction, tx["id"])))
    done = c.post(f"/api/transactions/{tx['id']}/authorize", json={"address": ACCT.address, "signature": sig}).json()
    assert done["status"] == "confirmed" and "signature" not in done
    assert len(c.get("/api/portfolio/positions").json()) == 1 and c.get("/api/portfolio").json()["open_positions"] == 1
    assert c.get("/api/risk").json()["exposure"]["usd"] > 0
    assert c.post("/api/agent/start").status_code == 409  # no API key -> clear error, not a fake agent
    assert c.post("/api/agent/analyze/1").status_code == 409
    assert c.get("/api/wallet/history", params={"address": ACCT.address}).json()["available"] is False
    c.post("/api/alerts/read")
