from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def now():
    return datetime.now(timezone.utc)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class Decision(Base):
    """One analysis of one market by the AI estimator, plus what the agent did about it."""

    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    market_id: Mapped[str] = mapped_column(String(64), index=True)
    question: Mapped[str] = mapped_column(Text)
    p_model: Mapped[float] = mapped_column(Float)
    p_market: Mapped[float] = mapped_column(Float)
    edge: Mapped[float] = mapped_column(Float)  # edge of the chosen side (or best side if HOLD)
    confidence: Mapped[float] = mapped_column(Float)
    p_low: Mapped[float] = mapped_column(Float)
    p_high: Mapped[float] = mapped_column(Float)
    action: Mapped[str] = mapped_column(String(16))  # BUY_YES / BUY_NO / HOLD
    size_usd: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(16))  # proposed / blocked / no_edge
    rationale: Mapped[str] = mapped_column(Text, default="")
    factors: Mapped[list] = mapped_column(JSON, default=list)
    risk_checks: Mapped[list] = mapped_column(JSON, default=list)
    model: Mapped[str] = mapped_column(String(64), default="")
    tx_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"), nullable=True)
    resolved_outcome: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1 = YES won
    news: Mapped[list | None] = mapped_column(JSON, nullable=True)  # headlines shown to the model (audit + point-in-time replay)
    arm: Mapped[str | None] = mapped_column(String(10), nullable=True)  # news / no_news / control (control = same question WITHOUT news, never traded)
    pair_of: Mapped[int | None] = mapped_column(Integer, nullable=True)  # control decision -> the news decision it is paired with
    market_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Transaction(Base):
    __tablename__ = "transactions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    market_id: Mapped[str] = mapped_column(String(64), index=True)
    question: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(String(3))  # YES / NO
    price: Mapped[float] = mapped_column(Float)  # limit price per share (0-1)
    size_usd: Mapped[float] = mapped_column(Float)
    shares: Mapped[float] = mapped_column(Float)
    # proposed -> awaiting_signature -> confirmed | failed ;  proposed -> rejected
    status: Mapped[str] = mapped_column(String(24), default="proposed", index=True)
    source: Mapped[str] = mapped_column(String(16), default="agent")  # agent / manual
    mode: Mapped[str] = mapped_column(String(8), default="paper")
    wallet_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    signature: Mapped[str | None] = mapped_column(Text, nullable=True)
    nonce: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    risk_checks: Mapped[list] = mapped_column(JSON, default=list)
    p_model: Mapped[float | None] = mapped_column(Float, nullable=True)
    p_market: Mapped[float | None] = mapped_column(Float, nullable=True)
    decision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fill_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    fee_usd: Mapped[float | None] = mapped_column(Float, nullable=True)  # taker fee charged at fill
    depth_usd: Mapped[float | None] = mapped_column(Float, nullable=True)  # book depth (within 5c) on the side being taken, at proposal time
    group_key: Mapped[str | None] = mapped_column(String(80), nullable=True)


class Position(Base):
    __tablename__ = "positions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    market_id: Mapped[str] = mapped_column(String(64), index=True)
    question: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(String(3))
    shares: Mapped[float] = mapped_column(Float)
    avg_price: Mapped[float] = mapped_column(Float)
    cost: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(8), default="open", index=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    close_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    realized_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_price: Mapped[float | None] = mapped_column(Float, nullable=True)  # last mark for this outcome
    market_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tx_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mode: Mapped[str] = mapped_column(String(8), default="paper")
    group_key: Mapped[str | None] = mapped_column(String(80), nullable=True)  # correlation group: asset|resolution day
    fee_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    severity: Mapped[str] = mapped_column(String(8))  # info / warning / critical
    kind: Mapped[str] = mapped_column(String(24))  # risk / agent / transaction / system
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    read: Mapped[bool] = mapped_column(Boolean, default=False)


class EquitySnapshot(Base):
    __tablename__ = "equity_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    equity: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)
    positions_value: Mapped[float] = mapped_column(Float)


class AgentLog(Base):
    __tablename__ = "agent_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    level: Mapped[str] = mapped_column(String(8), default="info")
    message: Mapped[str] = mapped_column(Text)


class MarketSnapshot(Base):
    """Prospective record of market microstructure + context at decision time (labelled with the outcome later)."""

    __tablename__ = "market_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    market_id: Mapped[str] = mapped_column(String(64), index=True)
    question: Mapped[str] = mapped_column(Text)
    asset: Mapped[str | None] = mapped_column(String(8), nullable=True)
    trigger: Mapped[str] = mapped_column(String(12))  # decision / sweep / manual
    decision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    yes_bid: Mapped[float | None] = mapped_column(Float, nullable=True)
    yes_ask: Mapped[float | None] = mapped_column(Float, nullable=True)
    yes_mid: Mapped[float | None] = mapped_column(Float, nullable=True)
    spread: Mapped[float | None] = mapped_column(Float, nullable=True)
    bid_depth_5c_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    ask_depth_5c_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    imbalance: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_trade_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_24h: Mapped[float | None] = mapped_column(Float, nullable=True)
    liquidity: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    flow: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    spot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    resolved_yes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str | None] = mapped_column(String(8), nullable=True)  # event / price / updown


class LlmCall(Base):
    """Every LLM call the app makes (for the daily budget and a cost view)."""

    __tablename__ = "llm_calls"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    market_id: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(80), default="")
    source: Mapped[str] = mapped_column(String(8), default="agent")  # agent / manual
    ok: Mapped[bool] = mapped_column(Boolean, default=True)


class LadderScan(Base):
    """One scan of every strike ladder with executable prices (how often is a guaranteed-profit pair available?)."""

    __tablename__ = "ladder_scans"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    markets: Mapped[int] = mapped_column(Integer)
    ladders: Mapped[int] = mapped_column(Integer)
    pairs: Mapped[int] = mapped_column(Integer)
    mid_violations: Mapped[int] = mapped_column(Integer)
    touch_violations: Mapped[int] = mapped_column(Integer)
    profitable: Mapped[int] = mapped_column(Integer)
    best_net: Mapped[float | None] = mapped_column(Float, nullable=True)
    best: Mapped[list] = mapped_column(JSON, default=list)


class NewsCache(Base):
    __tablename__ = "news_cache"
    market_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    items: Mapped[list] = mapped_column(JSON, default=list)
    errors: Mapped[list] = mapped_column(JSON, default=list)
