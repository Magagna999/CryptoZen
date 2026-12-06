import time

import pytest
from eth_account import Account
from eth_account.messages import encode_typed_data
from fastapi.testclient import TestClient

from app.db import SessionLocal, init_db
from app.main import app
from app.services import wallet_check

init_db()
ACCT = Account.create()


def sign(td, acct=ACCT):
    full = {**td, "types": {"EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"}, {"name": "chainId", "type": "uint256"}], **td["types"]}}
    s = acct.sign_message(encode_typed_data(full_message=full)).signature.hex()
    return s if s.startswith("0x") else "0x" + s


@pytest.fixture
def client():
    with SessionLocal() as db:
        db.execute(__import__("sqlalchemy").text("DELETE FROM settings"))
        db.commit()
    wallet_check._nonces.clear()
    with TestClient(app) as c:
        yield c


def verify(c, td, sig, address=None):
    m = td["message"]
    return c.post("/api/wallet/verify", json={"address": address or m["address"], "nonce": m["nonce"], "issued_at": m["issuedAt"], "signature": sig})


def test_challenge_sign_verify_roundtrip(client):
    td = client.get("/api/wallet/challenge", params={"address": ACCT.address}).json()
    assert td["primaryType"] == "WalletCheck" and td["domain"]["chainId"] == 137 and "no gas" in td["message"]["purpose"]
    r = verify(client, td, sign(td))
    assert r.status_code == 200 and r.json()["ok"] and r.json()["signer"] == ACCT.address and r.json()["allowed_signer_ok"] is True


def test_nonce_is_single_use(client):
    td = client.get("/api/wallet/challenge", params={"address": ACCT.address}).json()
    sig = sign(td)
    assert verify(client, td, sig).status_code == 200
    again = verify(client, td, sig)
    assert again.status_code == 400 and "already used" in again.json()["detail"]


def test_wrong_signer_wrong_chain_tampered_and_expired_are_rejected(client):
    td = client.get("/api/wallet/challenge", params={"address": ACCT.address}).json()
    other = Account.create()
    r = verify(client, td, sign(td, other))
    assert r.status_code == 403 and "not by the connected address" in r.json()["detail"]
    td = client.get("/api/wallet/challenge", params={"address": ACCT.address}).json()
    wrong_chain = {**td, "domain": {**td["domain"], "chainId": 1}}
    assert verify(client, td, sign(wrong_chain)).status_code in (400, 403)  # signed for another network -> different signer/hash
    td = client.get("/api/wallet/challenge", params={"address": ACCT.address}).json()
    tampered = {**td, "message": {**td["message"], "purpose": "send me your funds"}}
    assert verify(client, td, sign(tampered)).status_code in (400, 403)
    td = client.get("/api/wallet/challenge", params={"address": ACCT.address}).json()
    wallet_check._nonces[td["message"]["nonce"]] = (ACCT.address.lower(), time.time() - 1)  # expired
    assert verify(client, td, sign(td)).status_code == 400
    assert client.get("/api/wallet/challenge", params={"address": "nope"}).status_code == 422


def test_challenge_for_other_address_cannot_be_used_by_someone_else(client):
    td = client.get("/api/wallet/challenge", params={"address": ACCT.address}).json()
    thief = Account.create()
    r = client.post("/api/wallet/verify", json={"address": thief.address, "nonce": td["message"]["nonce"], "issued_at": td["message"]["issuedAt"], "signature": sign(td, thief)})
    assert r.status_code == 403


def test_allowed_signer_flag(client):
    st = client.get("/api/settings").json()
    st["wallet"]["allowed_address"] = Account.create().address
    client.put("/api/settings", json=st)
    td = client.get("/api/wallet/challenge", params={"address": ACCT.address}).json()
    j = verify(client, td, sign(td)).json()
    assert j["ok"] and j["allowed_signer_ok"] is False  # works, but warns: not the address allowed to authorize trades
