from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from . import settings_store
from .config import env
from .db import get_db
from .models import Alert, AgentLog, Decision, EquitySnapshot, LadderScan, MarketSnapshot, Position, Transaction
from .polymarket.http import ApiError
from .polymarket.service import markets
from .services import agent as agent_svc
from .services import alerts, analytics, estimator, exits, ladders, portfolio, risk, snapshots, transactions, wallet_check

router = APIRouter(prefix="/api")


def iso(o):
    return {c.name: (getattr(o, c.name).isoformat() if isinstance(getattr(o, c.name), datetime) else getattr(o, c.name))
            for c in o.__table__.columns}


# ------------------------------------------------------------------ health / data sources
@router.get("/health")
def health(db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    return {"ok": True, "time": datetime.now(timezone.utc).isoformat(), "mode": cfg.wallet.execution_mode,
            "emergency_stop": cfg.risk.emergency_stop, "polymarket": markets.status(),
            "estimator": agent_svc.estimator_status(db), "agent": agent_svc.runner.state(),
            "unread_alerts": db.query(Alert).filter(Alert.read.is_(False)).count()}


# ------------------------------------------------------------------ markets
def _enrich(m: dict, db_decisions: dict) -> dict:
    d = db_decisions.get(m["id"])
    return {**m, "ai": ({"p_model": d.p_model, "edge": d.edge, "confidence": d.confidence, "action": d.action,
                         "at": d.created_at.isoformat()} if d else None)}


@router.get("/markets")
async def list_markets(q: str = "", asset: str = "", sort: str = "volume_24h", order: str = "desc",
                       min_liquidity: float = 0, max_spread: float = 1, ends_within_days: float | None = None,
                       limit: int = Query(200, le=2000), offset: int = 0, db: Session = Depends(get_db)):
    cache = await markets.refresh()
    items = list(cache.markets.values())
    if q:
        items = [m for m in items if q.lower() in (m["question"] + " " + (m["event_title"] or "")).lower()]
    if asset:
        items = [m for m in items if asset.upper() in m["assets"]]
    items = [m for m in items if m["liquidity"] >= min_liquidity and m["spread"] <= max_spread]
    if ends_within_days is not None:
        now = datetime.now(timezone.utc)
        items = [m for m in items if m["end_date"] and 0 <= (datetime.fromisoformat(m["end_date"]) - now).total_seconds() / 86400 <= ends_within_days]
    if sort not in ("volume_24h", "volume", "liquidity", "spread", "yes_price", "end_date"):
        raise HTTPException(422, "invalid sort")
    items.sort(key=lambda m: (m[sort] is None, m[sort] or 0), reverse=(order == "desc"))
    page = items[offset:offset + limit]
    latest: dict = {}
    if page:  # only the latest decision of the markets on this page (indexed lookup, not a full scan)
        ids = [m["id"] for m in page]
        for d in db.query(Decision).filter(Decision.market_id.in_(ids)).order_by(Decision.created_at.desc()).limit(len(ids) * 20).all():
            latest.setdefault(d.market_id, d)
    return {"total": len(items), "items": [_enrich(m, latest) for m in page], "source": markets.status()}


async def _market(market_id: str) -> dict:
    await markets.refresh()
    m = markets.cache.markets.get(market_id) or await markets.get_market(market_id)
    if not m:
        raise HTTPException(404, "Market not found")
    return m


@router.get("/markets/{market_id}")
async def get_market(market_id: str):
    return await _market(market_id)


def _upstream(e: Exception):
    return HTTPException(502, f"Polymarket API error: {e}")


@router.get("/markets/{market_id}/book")
async def market_book(market_id: str, outcome: str = "YES"):
    m = await _market(market_id)
    try:
        b = await markets.clob.order_book(m["yes_token_id"] if outcome.upper() == "YES" else m["no_token_id"])
    except ApiError as e:
        raise _upstream(e) from e
    if not b:
        raise HTTPException(404, "No order book for this token")
    return b.model_dump()


@router.get("/markets/{market_id}/history")
async def market_history(market_id: str, interval: str = "1w", fidelity: int = 60):
    m = await _market(market_id)
    try:
        return [p.model_dump() for p in await markets.clob.price_history(m["yes_token_id"], interval, fidelity)]
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except ApiError as e:
        raise _upstream(e) from e


@router.get("/markets/{market_id}/trades")
async def market_trades(market_id: str, limit: int = Query(30, le=100)):
    m = await _market(market_id)
    try:
        rows, _ = await markets.data.trades(condition=m["condition_id"], limit=limit)
    except ApiError as e:
        raise _upstream(e) from e
    return [t.model_dump() for t in rows]


@router.get("/markets/{market_id}/holders")
async def market_holders(market_id: str, limit: int = Query(20, le=100)):
    m = await _market(market_id)
    try:
        rows, _ = await markets.data.positions(condition=m["condition_id"], limit=limit)
    except ApiError as e:
        raise _upstream(e) from e
    return [p.model_dump() for p in rows]


# ------------------------------------------------------------------ settings
class SettingsIn(settings_store.AppSettings):
    pass


@router.get("/settings")
def get_settings(db: Session = Depends(get_db)):
    return {**settings_store.load(db).model_dump(), "secrets": {"anthropic_configured": bool(settings_store.get_secret(db, "anthropic") or env.anthropic_api_key), "deepseek_configured": bool(settings_store.get_secret(db, "deepseek") or env.deepseek_api_key)}}


@router.put("/settings")
def put_settings(s: SettingsIn, db: Session = Depends(get_db)):
    prev = settings_store.load(db)
    s.risk.emergency_stop = prev.risk.emergency_stop  # only /risk/emergency-stop may change it: a stale form must never switch it off
    settings_store.save(db, s)
    return get_settings(db)


class StopIn(BaseModel):
    engage: bool


@router.post("/risk/emergency-stop")
async def emergency_stop(body: StopIn, db: Session = Depends(get_db)):
    s = settings_store.load(db)
    s.risk.emergency_stop = body.engage
    settings_store.save(db, s)
    if body.engage:
        await agent_svc.runner.stop("Agent stopped: emergency stop engaged")
        alerts.notify(db, "critical", "risk", "Emergency stop ENGAGED", "Agent stopped; no trade can be authorized until released.")
    else:  # releasing starts a fresh drawdown baseline, otherwise the old peak would re-engage the stop within a minute
        settings_store.set_flag(db, "dd_baseline", datetime.now(timezone.utc).isoformat())
        alerts.notify(db, "info", "risk", "Emergency stop released", "Drawdown is now measured from the current equity.")
    return {"emergency_stop": body.engage}


class SecretIn(BaseModel):
    value: str = Field(max_length=300)


@router.put("/settings/secret/{provider}")
def put_secret(provider: str, body: SecretIn, db: Session = Depends(get_db)):
    if provider not in ("anthropic", "deepseek"):
        raise HTTPException(404, "Unknown provider")
    settings_store.set_secret(db, provider, body.value.strip())
    return get_settings(db)["secrets"]


# ------------------------------------------------------------------ portfolio
@router.get("/portfolio")
def get_portfolio(db: Session = Depends(get_db)):
    return portfolio.summary(db)


@router.get("/portfolio/positions")
def positions(status: str = "open", db: Session = Depends(get_db)):
    rows = db.query(Position).filter(Position.status == status).order_by(Position.opened_at.desc()).all()
    return [portfolio.position_view(p) for p in rows]


@router.get("/portfolio/equity")
def equity(db: Session = Depends(get_db)):
    return [{"ts": s.ts.isoformat(), "equity": s.equity, "cash": s.cash, "positions_value": s.positions_value}
            for s in db.query(EquitySnapshot).order_by(EquitySnapshot.ts).all()]


@router.get("/portfolio/exposure")
def exposure(db: Session = Depends(get_db)):
    e = portfolio.exposure(db)
    s = portfolio.summary(db)
    return {**e, "equity": s["equity"], "cash": s["cash"]}


class CloseIn(BaseModel):
    pass


@router.post("/portfolio/positions/{pid}/close")
async def close_position(pid: int, db: Session = Depends(get_db)):
    """Close a paper position at the current market price."""
    p = db.get(Position, pid)
    if not p or p.status != "open":
        raise HTTPException(404, "Open position not found")
    m = await markets.get_market(p.market_id)
    if not m:
        raise HTTPException(502, "Cannot price this market right now")
    exits.close_at_market(db, p, m, "Closed manually")
    return portfolio.position_view(p)


# ------------------------------------------------------------------ AI / agent
@router.get("/agent")
def agent_state(db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    return {**agent_svc.runner.state(), "estimator": agent_svc.estimator_status(db), "config": cfg.agent.model_dump(),
            "usage": {"calls_24h": agent_svc.calls_24h(db), "budget": cfg.agent.daily_call_budget},
            "emergency_stop": cfg.risk.emergency_stop}


@router.get("/agent/plan")
async def agent_plan(db: Session = Depends(get_db)):
    """Dry run of the next cycle: which markets WOULD be sent to the LLM and why others are skipped. Costs no tokens."""
    await markets.refresh()
    p = agent_svc.plan_cycle(db)
    return {**p, "picks": [{"id": m["id"], "question": m["question"], "kind": agent_svc.market_kind(m), "yes_price": m["yes_price"],
                            "end_date": m["end_date"], "volume_24h": m["volume_24h"]} for m in p["picks"]]}


@router.post("/agent/start")
def agent_start(db: Session = Depends(get_db)):
    if settings_store.load(db).risk.emergency_stop:
        raise HTTPException(423, "Emergency stop is active")
    if not agent_svc.estimator_status(db)["available"]:
        raise HTTPException(409, "No API key configured for the selected AI provider — add one in Settings → Agent")
    agent_svc.runner.start()
    return agent_svc.runner.state()


@router.post("/agent/stop")
async def agent_stop():
    await agent_svc.runner.stop()
    return agent_svc.runner.state()


@router.post("/agent/analyze/{market_id}")
async def analyze_now(market_id: str, db: Session = Depends(get_db)):
    if settings_store.load(db).risk.emergency_stop:
        raise HTTPException(423, "Emergency stop is active")
    m = await _market(market_id)
    try:
        d = await agent_svc.analyze_market(db, m)
    except estimator.EstimatorUnavailable as e:
        raise HTTPException(409, f"{e} — add a key in Settings → Agent") from e
    except ValueError as e:
        raise HTTPException(502, f"The model's answer could not be used: {e}") from e
    except Exception as e:
        raise HTTPException(502, f"Analysis failed: {e}") from e
    return iso(d)


@router.get("/decisions")
def decisions(limit: int = Query(50, le=500), status: str | None = None, market_id: str | None = None,
              latest_per_market: bool = False, include_control: bool = False, db: Session = Depends(get_db)):
    q = db.query(Decision).order_by(Decision.created_at.desc())
    if not include_control:  # control runs exist only to measure the news; they are never decisions
        q = q.filter(or_(Decision.arm.is_(None), Decision.arm != "control"))
    if status:
        q = q.filter(Decision.status == status)
    if market_id:
        q = q.filter(Decision.market_id == market_id)
    rows = q.limit(2000 if latest_per_market else limit).all()
    if latest_per_market:
        seen, out = set(), []
        for d in rows:
            if d.market_id not in seen:
                seen.add(d.market_id)
                out.append(d)
        rows = out[:limit]
    live = markets.cache.markets
    return [{**iso(d), "p_market_now": live[d.market_id]["yes_price"] if d.market_id in live else None} for d in rows]


@router.get("/agent/logs")
def agent_logs(limit: int = Query(100, le=500), db: Session = Depends(get_db)):
    return [iso(l) for l in db.query(AgentLog).order_by(AgentLog.ts.desc()).limit(limit).all()]


# ------------------------------------------------------------------ transactions
def _tx_or_404(db, tid) -> Transaction:
    tx = db.get(Transaction, tid)
    if not tx:
        raise HTTPException(404, "Transaction not found")
    return tx


@router.get("/transactions")
def list_transactions(status: str | None = None, limit: int = Query(100, le=500), db: Session = Depends(get_db)):
    q = db.query(Transaction).order_by(Transaction.created_at.desc())
    if status:
        q = q.filter(Transaction.status.in_(status.split(",")))
    return [transactions.view(t) for t in q.limit(limit).all()]


@router.get("/transactions/{tid}")
def get_tx(tid: int, db: Session = Depends(get_db)):
    tx = _tx_or_404(db, tid)
    m = markets.cache.markets.get(tx.market_id)
    live = (m["yes_ask"] if tx.outcome == "YES" else m["no_ask"]) if m else None
    return {**transactions.view(tx), "live_price": live,
            "recheck": risk.check(db, tx.market_id, tx.size_usd, m, tx.depth_usd) if tx.status in ("proposed", "awaiting_signature") else None}


@router.get("/transactions/{tid}/typed-data")
def tx_typed_data(tid: int, db: Session = Depends(get_db)):
    tx = _tx_or_404(db, tid)
    return transactions.typed_data(tx, settings_store.load(db).wallet.default_chain_id)


class AuthIn(BaseModel):
    address: str = Field(pattern=r"^0x[0-9a-fA-F]{40}$")
    signature: str = Field(pattern=r"^0x[0-9a-fA-F]+$")


@router.post("/transactions/{tid}/authorize")
def tx_authorize(tid: int, body: AuthIn, db: Session = Depends(get_db)):
    tx = _tx_or_404(db, tid)
    try:
        return transactions.view(transactions.authorize(db, tx, body.address, body.signature))
    except transactions.TxError as e:
        raise HTTPException(e.status, str(e)) from e


@router.post("/transactions/{tid}/reject")
def tx_reject(tid: int, db: Session = Depends(get_db)):
    try:
        return transactions.view(transactions.reject(db, _tx_or_404(db, tid)))
    except transactions.TxError as e:
        raise HTTPException(e.status, str(e)) from e


class ManualIn(BaseModel):
    market_id: str
    outcome: str = Field(pattern="^(YES|NO)$")
    size_usd: float = Field(gt=0, le=1_000_000)


@router.post("/transactions/manual")
async def tx_manual(body: ManualIn, db: Session = Depends(get_db)):
    m = await _market(body.market_id)
    price = m["yes_ask"] if body.outcome == "YES" else m["no_ask"]
    if not 0 < price < 1:
        raise HTTPException(422, "Market has no valid price")
    return transactions.view(await transactions.create(db, m, body.outcome, round(body.size_usd, 2), price, "manual"))


# ------------------------------------------------------------------ risk / analytics / alerts
@router.get("/risk")
def risk_overview(db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    s, e = portfolio.summary(db), portfolio.exposure(db)
    eq = max(s["equity"], 1e-9)
    conc = [{**m, "pct": m["value"] / eq * 100} for m in e["by_market"]]
    return {
        "limits": cfg.risk.model_dump(), "equity": s["equity"], "cash": s["cash"],
        "exposure": {"usd": e["total"], "pct": e["total"] / eq * 100, "limit_pct": cfg.risk.max_exposure_pct, "by_side": e["by_side"]},
        "daily_loss": {"usd": max(0.0, -s["daily_pnl"]), "limit_usd": cfg.risk.max_daily_loss_usd},
        "positions": {"open": s["open_positions"], "limit": cfg.risk.max_open_positions},
        "concentration": conc, "max_concentration_pct": max((c["pct"] for c in conc), default=0.0),
        "groups": [{**g, "pct": g["value"] / eq * 100} for g in e["by_group"]], "max_group_pct": max((g["value"] / eq * 100 for g in e["by_group"]), default=0.0),
        "assets": [{**a, "pct": a["value"] / eq * 100} for a in e["by_asset"]], "max_asset_pct": max((a["value"] / eq * 100 for a in e["by_asset"]), default=0.0),
        "drawdown": portfolio.drawdown(db),
        "alerts": [iso(a) for a in db.query(Alert).filter(Alert.kind == "risk").order_by(Alert.created_at.desc()).limit(20).all()],
    }


@router.get("/analytics/news-ab")
def analytics_news_ab(db: Session = Depends(get_db)):
    return analytics.news_ab(db)


@router.get("/news/preview")
async def news_preview(market_id: str, refresh: bool = False, db: Session = Depends(get_db)):
    """Exactly what the AI would read for this market (free: no LLM call)."""
    from .marketdata.news import build_query, key_terms
    from .services import news as news_svc

    m = await _market(market_id)
    cfg = settings_store.load(db).news
    items, errors, cached = await news_svc.get_news(db, m, cfg, force=refresh)
    return {"query": build_query(m), "terms": key_terms(m), "providers": cfg.providers, "from_cache": cached, "errors": errors,
            "used_for_ai": cfg.enabled and agent_svc.market_kind(m) == "event", "items": [i.to_json() for i in items]}


@router.get("/analytics")
def get_analytics(db: Session = Depends(get_db)):
    return analytics.compute(db)


@router.get("/alerts")
def list_alerts(limit: int = Query(50, le=200), db: Session = Depends(get_db)):
    return [iso(a) for a in db.query(Alert).order_by(Alert.created_at.desc()).limit(limit).all()]


@router.post("/alerts/read")
def mark_read(db: Session = Depends(get_db)):
    db.query(Alert).filter(Alert.read.is_(False)).update({"read": True})
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ wallet (public chain data only; no keys ever touch the backend)
class WalletVerifyIn(BaseModel):
    address: str = Field(pattern=r"^0x[0-9a-fA-F]{40}$")
    nonce: str = Field(min_length=8, max_length=64)
    issued_at: str = Field(max_length=64)
    signature: str = Field(pattern=r"^0x[0-9a-fA-F]+$")


@router.get("/wallet/challenge")
def wallet_challenge(address: str = Query(pattern=r"^0x[0-9a-fA-F]{40}$"), db: Session = Depends(get_db)):
    return wallet_check.challenge(address, settings_store.load(db).wallet.default_chain_id)


@router.post("/wallet/verify")
def wallet_verify(body: WalletVerifyIn, db: Session = Depends(get_db)):
    w = settings_store.load(db).wallet
    try:
        signer = wallet_check.verify(body.address, body.nonce, body.issued_at, body.signature, w.default_chain_id)
    except wallet_check.CheckError as e:
        raise HTTPException(e.status, str(e)) from e
    allowed = w.allowed_address
    return {"ok": True, "signer": signer, "chain_id": w.default_chain_id,
            "allowed_signer_ok": (not allowed) or allowed.lower() == signer.lower(), "allowed_signer": allowed or None}


@router.get("/wallet/polymarket")
async def wallet_polymarket(address: str = Query(pattern=r"^0x[0-9a-fA-F]{40}$"), db: Session = Depends(get_db)):
    """Public Polymarket facts about the connected signer: which ACCOUNT wallet holds its funds, and what it holds.
    Read-only public data (Gamma profile + Data API); nothing is signed or sent from the wallet."""
    override = settings_store.load(db).wallet.account_wallet
    try:
        account = override.lower() if override else (await markets.gamma.account_wallet(address) or address.lower())
        value = await markets.data.value(account)
        rows, more = await markets.data.positions(user=account, status="OPEN", limit=100)
    except (ApiError, ValueError) as e:
        raise _upstream(e) from e
    return {"signer": address.lower(), "account_wallet": account, "source": "settings" if override else "profile",
            "same_as_signer": account == address.lower(), "portfolio_value": value, "open_positions": len(rows),
            "open_positions_more": bool(more), "has_activity": bool((value or 0) > 0 or rows)}


@router.get("/wallet/history")
async def wallet_history(address: str = Query(pattern=r"^0x[0-9a-fA-F]{40}$"), chain_id: int = 137):
    if not env.etherscan_api_key:
        return {"available": False, "reason": "Set ETHERSCAN_API_KEY in .env to load on-chain history.", "items": []}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get("https://api.etherscan.io/v2/api", params={
            "chainid": chain_id, "module": "account", "action": "txlist", "address": address, "page": 1, "offset": 25,
            "sort": "desc", "apikey": env.etherscan_api_key})
    data = r.json()
    if data.get("status") != "1" and data.get("message") != "No transactions found":
        return {"available": False, "reason": str(data.get("result"))[:200], "items": []}
    return {"available": True, "items": [
        {"hash": t["hash"], "from": t["from"], "to": t["to"], "value": t["value"], "ts": int(t["timeStamp"]),
         "ok": t["isError"] == "0", "method": t.get("functionName", "").split("(")[0]} for t in (data["result"] if isinstance(data["result"], list) else [])]}


# ------------------------------------------------------------------ ladder consistency
@router.get("/ladders")
async def ladder_status(db: Session = Depends(get_db)):
    """Live scan of every strike ladder at executable prices + what the recorded scans say about how often a gap appears."""
    from sqlalchemy import func

    await markets.refresh()
    now = ladders.scan(list(markets.cache.markets.values()))
    h = db.query(func.count(LadderScan.id), func.coalesce(func.sum(LadderScan.pairs), 0), func.coalesce(func.sum(LadderScan.mid_violations), 0),
                 func.coalesce(func.sum(LadderScan.touch_violations), 0), func.coalesce(func.sum(LadderScan.profitable), 0),
                 func.max(LadderScan.best_net), func.min(LadderScan.ts)).one()
    return {"now": now, "history": {"scans": h[0], "pairs_checked": int(h[1]), "mid_violations": int(h[2]), "touch_violations": int(h[3]),
                                    "profitable": int(h[4]), "best_net_ever": h[5], "since": h[6].isoformat() if h[6] else None}}


# ------------------------------------------------------------------ prospective data recording
@router.get("/recording")
def recording_status(db: Session = Depends(get_db)):
    from sqlalchemy import func

    cfg = settings_store.load(db).recording
    total = db.query(func.count(MarketSnapshot.id)).scalar()
    last = db.query(MarketSnapshot).order_by(MarketSnapshot.ts.desc()).first()
    labelled = db.query(func.count(MarketSnapshot.id)).filter(MarketSnapshot.resolved_yes.isnot(None)).scalar()
    with_err = db.query(func.count(MarketSnapshot.id)).filter(func.json_array_length(MarketSnapshot.errors) > 0).scalar() if db.bind.dialect.name == "sqlite" else None
    return {"enabled": cfg.enabled, "interval_minutes": cfg.interval_minutes, "top_n": cfg.top_n, "snapshots": total,
            "markets": db.query(func.count(func.distinct(MarketSnapshot.market_id))).scalar(), "labelled": labelled,
            "with_errors": with_err, "last_at": last.ts.isoformat() if last else None,
            "last_errors": last.errors if last else None}


@router.post("/recording/capture")
async def recording_capture(market_id: str | None = None, db: Session = Depends(get_db)):
    if market_id:
        m = await _market(market_id)
        return snapshots.view(await snapshots.capture(db, m, "manual"))
    await markets.refresh()
    return {"captured": await agent_svc.sweep_once(force=True)}


@router.get("/recording/export.csv")
def recording_export(db: Session = Depends(get_db)):
    import csv
    import io

    from fastapi.responses import Response

    cols = ["id", "ts", "market_id", "question", "asset", "kind", "trigger", "decision_id", "yes_bid", "yes_ask", "yes_mid", "spread",
            "bid_depth_5c_usd", "ask_depth_5c_usd", "imbalance", "last_trade_price", "volume_24h", "liquidity", "end_date", "resolved_yes"]
    flow_k = ["n_1h", "signed_usd_1h", "gross_usd_1h", "n_24h", "signed_usd_24h", "gross_usd_24h", "big_usd_24h", "truncated"]
    spot_k = ["symbol", "price", "ret_24h", "ret_7d", "vol_ann"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols + [f"flow_{k}" for k in flow_k] + [f"spot_{k}" for k in spot_k])
    def safe(x):  # market titles come from the internet: a cell starting with = + - @ would run as a formula in Excel/Numbers
        return "'" + x if isinstance(x, str) and x[:1] in ("=", "+", "-", "@", "\t", "\r") else x

    for r in db.query(MarketSnapshot).order_by(MarketSnapshot.id).yield_per(500):
        v = snapshots.view(r)
        w.writerow([safe(v[c]) for c in cols] + [(r.flow or {}).get(k) for k in flow_k] + [(r.spot or {}).get(k) for k in spot_k])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=cryptoscope_snapshots.csv"})


@router.get("/dashboard")
async def dashboard(db: Session = Depends(get_db)):
    cache = await markets.refresh()
    s = portfolio.summary(db)
    return {
        "portfolio": s, "active_markets": len(cache.markets),
        "pending_transactions": db.query(Transaction).filter(Transaction.status == "proposed").count(),
        "agent": agent_svc.runner.state(),
        "decisions": [iso(d) for d in db.query(Decision).order_by(Decision.created_at.desc()).limit(8).all()],
        "top_markets": sorted(cache.markets.values(), key=lambda m: -m["volume_24h"])[:6],
        "source": markets.status(),
    }
