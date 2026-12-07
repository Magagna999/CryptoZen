"""Wallet self-test: sign a harmless one-time EIP-712 challenge (no transaction, no gas, no funds) and verify it.

Nothing is stored beyond a short-lived in-memory nonce; no key ever touches the backend.
"""
import secrets
import time
from datetime import datetime, timezone

from eth_account import Account
from eth_account.messages import encode_typed_data

TTL = 300  # seconds
_nonces: dict[str, tuple[str, float]] = {}

TYPES = {"WalletCheck": [
    {"name": "purpose", "type": "string"}, {"name": "address", "type": "address"},
    {"name": "nonce", "type": "string"}, {"name": "issuedAt", "type": "string"}]}
PURPOSE = "CryptoScope AI wallet test - no transaction, no gas, no funds move"


class CheckError(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def _gc():
    now = time.time()
    for k in [k for k, (_, exp) in _nonces.items() if exp < now]:
        del _nonces[k]


def challenge(address: str, chain_id: int) -> dict:
    _gc()
    nonce = secrets.token_hex(16)
    _nonces[nonce] = (address.lower(), time.time() + TTL)
    return {"domain": {"name": "CryptoScope AI", "version": "1", "chainId": chain_id}, "types": TYPES, "primaryType": "WalletCheck",
            "message": {"purpose": PURPOSE, "address": address, "nonce": nonce, "issuedAt": datetime.now(timezone.utc).isoformat()}}


def verify(address: str, nonce: str, issued_at: str, signature: str, chain_id: int) -> str:
    """Returns the recovered signer; raises CheckError when the challenge is unknown/expired/reused or the signer differs."""
    _gc()
    entry = _nonces.pop(nonce, None)  # single use, even if verification then fails
    if entry is None:
        raise CheckError("Challenge expired, unknown or already used - run the test again")
    if entry[0] != address.lower():
        raise CheckError("Challenge was issued for a different address", 403)
    td = {"domain": {"name": "CryptoScope AI", "version": "1", "chainId": chain_id},
          "types": {"EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"}, {"name": "chainId", "type": "uint256"}], **TYPES},
          "primaryType": "WalletCheck", "message": {"purpose": PURPOSE, "address": address, "nonce": nonce, "issuedAt": issued_at}}
    try:
        signer = Account.recover_message(encode_typed_data(full_message=td), signature=signature)
    except Exception:
        raise CheckError("Signature is malformed or does not match the challenge (wrong network or altered message?)") from None
    if signer.lower() != address.lower():
        raise CheckError(f"Signature was made by {signer}, not by the connected address {address}", 403)
    return signer
