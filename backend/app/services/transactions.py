"""Transaction lifecycle: proposed -> (EIP-712 signature from MetaMask) -> executed (paper) | failed | rejected.

Live on-chain execution would need Polymarket CLOB L1/L2 credentials and signed orders; it is not
implemented, so `execution_mode=live` is refused with a clear error instead of pretending.
"""
from datetime import datetime, timezone

from eth_account import Account
from eth_account.messages import encode_typed_data
from sqlalchemy.orm import Session

from .. import settings_store
from ..models import Decision, Position, Transaction
from ..polymarket.service import markets
from . import alerts, fees, liquidity, portfolio, risk
from .groups import group_key

TYPES = {
    "Authorization": [
        {"name": "txId", "type": "uint256"}, {"name": "marketId", "type": "string"},
        {"name": "outcome", "type": "string"}, {"name": "limitPrice", "type": "string"},
        {"name": "sizeUsd", "type": "string"}, {"name": "mode", "type": "string"}, {"name": "nonce", "type": "uint256"},
    ]
}


class TxError(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def typed_data(tx: Transaction, chain_id: int) -> dict:
    return {
        "domain": {"name": "CryptoScope AI", "version": "1", "chainId": chain_id},
        "types": TYPES, "primaryType": "Authorization",
        "message": {"txId": tx.id, "marketId": tx.market_id, "outcome": tx.outcome, "limitPrice": f"{tx.price:.4f}",
                    "sizeUsd": f"{tx.size_usd:.2f}", "mode": tx.mode, "nonce": tx.nonce},
    }


def recover(td: dict, signature: str) -> str:
    full = {**td, "types": {"EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                                             {"name": "chainId", "type": "uint256"}], **td["types"]}}
    return Account.recover_message(encode_typed_data(full_message=full), signature=signature)


async def create(db: Session, market: dict, outcome: str, size_usd: float, price: float, source: str,
                 p_model=None, decision_id=None, depth_usd=None) -> Transaction:
    mode = settings_store.load(db).wallet.execution_mode
    if depth_usd is None:
        depth_usd = await liquidity.side_depth_usd(market, outcome)
    checks = risk.check(db, market["id"], size_usd, market, depth_usd)
    shares, fee = fees.shares_for_budget(size_usd, price, market.get("fee_rate", 0.0), market.get("fee_exponent", 1.0))
    tx = Transaction(market_id=market["id"], question=market["question"], outcome=outcome, price=price,
                     size_usd=size_usd, shares=shares, fee_usd=fee, depth_usd=depth_usd, group_key=group_key(market),
                     source=source, mode=mode, risk_checks=checks,
                     p_model=p_model, p_market=market["yes_price"], decision_id=decision_id, nonce=int(datetime.now().timestamp()))
    db.add(tx)
    db.commit()
    return tx


def authorize(db: Session, tx: Transaction, address: str, signature: str) -> Transaction:
    cfg = settings_store.load(db)
    if tx.status not in ("proposed", "awaiting_signature"):
        raise TxError(f"Transaction is {tx.status}; cannot authorize", 409)
    if cfg.risk.emergency_stop:
        raise TxError("Emergency stop is active — trading halted", 423)
    if cfg.wallet.execution_mode == "live":
        raise TxError("Live on-chain execution is not implemented. Switch to paper mode in Settings → Wallet.", 501)
    chain = cfg.wallet.default_chain_id
    try:
        signer = recover(typed_data(tx, chain), signature)
    except Exception:
        raise TxError("Signature is malformed or does not match this transaction")
    if signer.lower() != address.lower():
        raise TxError("Signature was not produced by the connected address", 403)
    allowed = cfg.wallet.allowed_address
    if allowed and allowed.lower() != signer.lower():
        raise TxError(f"Only {allowed} is allowed to authorize (Settings → Wallet)", 403)
    tx.wallet_address, tx.signature, tx.status = signer, signature, "awaiting_signature"
    db.commit()
    return execute_paper(db, tx)


def execute_paper(db: Session, tx: Transaction) -> Transaction:
    """Fill at the live ask at execution time; fail if price moved past the slippage limit or risk fails."""
    cfg = settings_store.load(db)
    m = markets.cache.markets.get(tx.market_id)
    fail = None
    if not m or not m["active"]:
        fail = "Market is no longer tradable"
    else:
        fill = m["yes_ask"] if tx.outcome == "YES" else m["no_ask"]
        if fill - tx.price > cfg.agent.max_slippage:
            fail = f"Price moved: fill {fill:.3f} exceeds limit {tx.price:.3f} + slippage {cfg.agent.max_slippage:.3f}"
        else:
            checks = risk.check(db, tx.market_id, tx.size_usd, m, tx.depth_usd)
            tx.risk_checks = checks
            if not risk.passed(checks):
                fail = "Risk check failed: " + "; ".join(c["name"] for c in checks if not c["passed"])
    if fail:
        tx.status, tx.error = "failed", fail
        db.commit()
        alerts.notify(db, "warning", "transaction", f"Transaction #{tx.id} failed", fail)
        return tx
    rate, exp = m.get("fee_rate", 0.0), m.get("fee_exponent", 1.0)
    shares, fee = fees.shares_for_budget(tx.size_usd, fill, rate, exp)  # budget covers the shares AND the taker fee
    db.add(Position(market_id=tx.market_id, question=tx.question, outcome=tx.outcome, shares=shares, avg_price=fill,
                    cost=tx.size_usd, last_price=fill, tx_id=tx.id, mode="paper", group_key=group_key(m), fee_usd=fee,
                    market_end=datetime.fromisoformat(m["end_date"]) if m["end_date"] else None))
    tx.status, tx.fill_price, tx.shares, tx.fee_usd, tx.error = "confirmed", fill, shares, fee, None
    db.commit()
    portfolio.take_snapshot(db, min_gap_seconds=0)
    alerts.notify(db, "info", "transaction", f"Transaction #{tx.id} confirmed (paper)",
                  f"{tx.outcome} {tx.size_usd:.2f} USD @ {fill:.3f} (fee ${fee:.3f}) — {tx.question[:80]}")
    return tx


def reject(db: Session, tx: Transaction, reason: str = "Rejected by user"):
    if tx.status not in ("proposed", "awaiting_signature"):
        raise TxError(f"Transaction is {tx.status}", 409)
    tx.status, tx.error = "rejected", reason
    db.commit()
    return tx


def view(tx: Transaction) -> dict:
    return {c.name: (getattr(tx, c.name).isoformat() if isinstance(getattr(tx, c.name), datetime) else getattr(tx, c.name))
            for c in tx.__table__.columns if c.name != "signature"} | {"signed": bool(tx.signature)}
