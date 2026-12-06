import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.polymarket.clob import ClobClient  # noqa: F401
from app.polymarket.data_api import DataClient
from app.polymarket.gamma import GammaClient
from app.polymarket.http import ApiClient
from app.polymarket.service import markets

SIGNER = "0x" + "11" * 20
ACCOUNT = "0x" + "22" * 20
POS = {"proxy_wallet": ACCOUNT, "token_id": "1", "condition_id": "0x" + "ab" * 32, "current_size": 10.0, "avg_price": .4, "current_price": .5, "current_value": 5.0, "status": "OPEN"}


def install(monkeypatch, profile_wallet=ACCOUNT, value=125.5, positions=(POS,), profile_status=200, fail_value=False):
    calls = {"profile": [], "value": [], "positions": []}

    def gamma(req):
        calls["profile"].append(req.url.params["address"])
        if profile_status != 200:
            return httpx.Response(profile_status, text="x")
        return httpx.Response(200, json={"proxyWallet": profile_wallet, "pseudonym": "private-ish", "bio": "do not leak"})

    def data(req):
        if req.url.path == "/v2/value":
            calls["value"].append(req.url.params["user"])
            return httpx.Response(500) if fail_value else httpx.Response(200, json={"data": {"proxy_wallet": req.url.params["user"], "value": value}})
        calls["positions"].append(req.url.params["user"])
        return httpx.Response(200, json={"data": list(positions), "pagination": {"has_more": False}})

    async def nosleep(_):
        pass

    monkeypatch.setattr(markets, "gamma", GammaClient(ApiClient("https://x", transport=httpx.MockTransport(gamma), sleep=nosleep, max_retries=0)))
    monkeypatch.setattr(markets, "data", DataClient(ApiClient("https://x", transport=httpx.MockTransport(data), sleep=nosleep, max_retries=0)))
    return calls


def test_linked_account_wallet_is_resolved_and_queried(monkeypatch):
    calls = install(monkeypatch)
    with TestClient(app) as c:
        j = c.get("/api/wallet/polymarket", params={"address": SIGNER}).json()
    assert j["account_wallet"] == ACCOUNT and j["same_as_signer"] is False and j["source"] == "profile"
    assert j["portfolio_value"] == 125.5 and j["open_positions"] == 1 and j["has_activity"] is True
    assert calls["value"] == [ACCOUNT] and calls["positions"] == [ACCOUNT]            # holdings are read from the ACCOUNT wallet, not the signer
    assert "bio" not in j and "pseudonym" not in j                                    # no profile text is passed on to the UI


def test_no_linked_wallet_is_reported_honestly(monkeypatch):
    install(monkeypatch, profile_wallet=SIGNER, value=0.0, positions=())              # API echoes the queried address
    with TestClient(app) as c:
        j = c.get("/api/wallet/polymarket", params={"address": SIGNER}).json()
    assert j["same_as_signer"] is True and j["has_activity"] is False and j["portfolio_value"] == 0.0


def test_profile_404_falls_back_to_the_signer(monkeypatch):
    install(monkeypatch, profile_status=404)
    with TestClient(app) as c:
        j = c.get("/api/wallet/polymarket", params={"address": SIGNER}).json()
    assert j["account_wallet"] == SIGNER and j["same_as_signer"] is True


def test_manual_account_wallet_overrides_the_lookup(monkeypatch):
    calls = install(monkeypatch)
    with TestClient(app) as c:
        st = c.get("/api/settings").json()
        st["wallet"]["account_wallet"] = "0x" + "33" * 20
        assert c.put("/api/settings", json=st).status_code == 200
        j = c.get("/api/wallet/polymarket", params={"address": SIGNER}).json()
        assert j["source"] == "settings" and j["account_wallet"] == "0x" + "33" * 20 and calls["profile"] == []   # no profile lookup at all
        st["wallet"]["account_wallet"] = "not-an-address"
        assert c.put("/api/settings", json=st).status_code == 422


def test_upstream_failure_is_a_clear_502_and_bad_input_is_rejected(monkeypatch):
    install(monkeypatch, fail_value=True)
    with TestClient(app) as c:
        r = c.get("/api/wallet/polymarket", params={"address": SIGNER})
        assert r.status_code == 502 and "Polymarket API error" in r.json()["detail"]
        assert c.get("/api/wallet/polymarket", params={"address": "0x123"}).status_code == 422


@pytest.mark.parametrize("w,expected", [("0xAbC" + "0" * 37, "0xabc" + "0" * 37), (None, None), ("garbage", None)])
def test_account_wallet_parsing(w, expected):
    import asyncio

    def h(req):
        return httpx.Response(200, json={"proxyWallet": w} if w is not None else {})

    g = GammaClient(ApiClient("https://x", transport=httpx.MockTransport(h)))
    assert asyncio.run(g.account_wallet(SIGNER)) == expected
