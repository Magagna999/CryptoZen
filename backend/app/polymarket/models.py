"""Normalised internal models. Raw Polymarket payloads never leave this package."""
import json
from datetime import datetime, timezone

from pydantic import BaseModel, Field

from .classify import classify


def _num(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _json_list(v) -> list:
    if isinstance(v, list):
        return v
    if not v:
        return []
    try:
        out = json.loads(v)
        return out if isinstance(out, list) else []
    except (TypeError, ValueError):
        return []


def _dt(v) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00").replace(" ", "T"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class Market(BaseModel):
    """A two-outcome market. 'YES' is outcome[0], 'NO' is outcome[1] (labels kept, e.g. Up/Down)."""

    id: str
    condition_id: str
    question: str
    slug: str | None = None
    event_id: str | None = None
    event_slug: str | None = None
    event_title: str | None = None
    category: str | None = None
    tags: list[str] = []
    description: str = ""
    image: str | None = None
    yes_label: str = "Yes"
    no_label: str = "No"
    yes_token_id: str
    no_token_id: str
    yes_price: float = Field(ge=0, le=1)
    no_price: float = Field(ge=0, le=1)
    yes_bid: float = Field(ge=0, le=1)
    yes_ask: float = Field(ge=0, le=1)
    no_ask: float = Field(ge=0, le=1)
    spread: float = Field(ge=0)
    last_trade_price: float | None = None
    liquidity: float = 0.0
    volume: float = 0.0
    volume_24h: float = 0.0
    end_date: datetime | None = None
    active: bool = True
    closed: bool = False
    accepting_orders: bool = True
    enable_order_book: bool = True
    neg_risk: bool = False
    tick_size: float | None = None
    min_order_size: float | None = None
    fees_enabled: bool = False
    fee_rate: float = 0.0  # taker fee rate (feeSchedule.rate); fee = shares * rate * (p*(1-p))**exponent, makers pay nothing
    fee_exponent: float = 1.0
    resolution_status: str | None = None
    resolved_yes: int | None = None  # 1 YES won, 0 NO won, None unresolved
    is_crypto: bool = False
    assets: list[str] = []
    url: str = ""

    @classmethod
    def from_gamma(cls, m: dict, event: dict | None = None) -> "Market | None":
        """Validate + normalise one Gamma market. Returns None for non-binary or malformed records."""
        ev = event or {}
        outcomes = [str(o) for o in _json_list(m.get("outcomes"))]
        prices = [_num(p) for p in _json_list(m.get("outcomePrices"))]
        tokens = [str(t) for t in _json_list(m.get("clobTokenIds"))]
        if len(outcomes) != 2 or len(prices) != 2 or len(tokens) != 2 or None in prices:
            return None
        if not m.get("id") or not m.get("conditionId") or not all(0 <= p <= 1 for p in prices):
            return None
        yes, no = prices
        bid, ask = _num(m.get("bestBid")), _num(m.get("bestAsk"))
        yes_bid = yes if bid is None else bid
        yes_ask = yes if ask is None else ask
        closed = bool(m.get("closed"))
        tags = [t.get("slug") for t in (ev.get("tags") or []) if t.get("slug")]
        if m.get("tags"):
            tags += [t.get("slug") for t in m["tags"] if t.get("slug")]
        is_crypto, assets = classify(m.get("question") or "", ev.get("title"), tags)
        event_slug = ev.get("slug") or (m.get("events") or [{}])[0].get("slug")
        end = _dt(m.get("endDate") or ev.get("endDate"))
        try:
            return cls(
                id=str(m["id"]), condition_id=m["conditionId"], question=m.get("question") or "",
                slug=m.get("slug"), event_id=str(ev["id"]) if ev.get("id") else None,
                event_slug=event_slug, event_title=ev.get("title"), tags=sorted(set(tags)),
                category=next((t["label"] for t in ev.get("tags") or [] if t.get("slug") in ("bitcoin", "ethereum", "solana", "xrp")), None)
                or ("Crypto" if is_crypto else None),
                description=m.get("description") or "", image=m.get("image") or ev.get("image"),
                yes_label=outcomes[0], no_label=outcomes[1], yes_token_id=tokens[0], no_token_id=tokens[1],
                yes_price=yes, no_price=no, yes_bid=min(1, max(0, yes_bid)), yes_ask=min(1, max(0, yes_ask)),
                no_ask=min(1, max(0, 1 - yes_bid)),
                spread=_num(m.get("spread"), max(0.0, yes_ask - yes_bid)) or 0.0,
                last_trade_price=_num(m.get("lastTradePrice")),
                liquidity=_num(m.get("liquidityNum", m.get("liquidity")), 0.0),
                volume=_num(m.get("volumeNum", m.get("volume")), 0.0), volume_24h=_num(m.get("volume24hr"), 0.0),
                end_date=end, active=bool(m.get("active", True)) and not closed, closed=closed,
                accepting_orders=bool(m.get("acceptingOrders", True)),
                enable_order_book=bool(m.get("enableOrderBook", True)), neg_risk=bool(m.get("negRisk")),
                tick_size=_num(m.get("orderPriceMinTickSize")), min_order_size=_num(m.get("orderMinSize")),
                fees_enabled=bool(m.get("feesEnabled")), fee_rate=_num((m.get("feeSchedule") or {}).get("rate"), 0.0) if m.get("feesEnabled") else 0.0,
                fee_exponent=_num((m.get("feeSchedule") or {}).get("exponent"), 1.0),
                resolution_status=m.get("umaResolutionStatus") or None,
                resolved_yes=(1 if yes >= 0.99 else 0 if yes <= 0.01 else None) if closed else None,
                is_crypto=is_crypto, assets=assets,
                url=f"https://polymarket.com/event/{event_slug}" if event_slug else "https://polymarket.com",
            )
        except ValueError:
            return None


class BookLevel(BaseModel):
    price: float
    size: float


class OrderBook(BaseModel):
    token_id: str
    market: str | None = None
    bids: list[BookLevel]  # best (highest) first
    asks: list[BookLevel]  # best (lowest) first
    best_bid: float | None
    best_ask: float | None
    midpoint: float | None
    spread: float | None
    tick_size: float | None = None
    min_order_size: float | None = None
    last_trade_price: float | None = None
    timestamp: int | None = None

    @classmethod
    def from_clob(cls, d: dict) -> "OrderBook":
        # Verified live: the API returns levels sorted ascending by price, so sort explicitly.
        def lv(rows):
            return [BookLevel(price=p, size=s) for r in rows or [] if (p := _num(r.get("price"))) is not None and (s := _num(r.get("size"))) is not None]
        bids = sorted(lv(d.get("bids")), key=lambda x: -x.price)
        asks = sorted(lv(d.get("asks")), key=lambda x: x.price)
        bb = bids[0].price if bids else None
        ba = asks[0].price if asks else None
        return cls(
            token_id=str(d.get("asset_id", "")), market=d.get("market"), bids=bids, asks=asks, best_bid=bb, best_ask=ba,
            midpoint=(bb + ba) / 2 if bb is not None and ba is not None else None,
            spread=(ba - bb) if bb is not None and ba is not None else None,
            tick_size=_num(d.get("tick_size")), min_order_size=_num(d.get("min_order_size")),
            last_trade_price=_num(d.get("last_trade_price")),
            timestamp=int(d["timestamp"]) if str(d.get("timestamp", "")).isdigit() else None,
        )


class PricePoint(BaseModel):
    t: int  # unix seconds
    p: float


class PublicPosition(BaseModel):
    wallet: str
    token_id: str
    condition_id: str
    title: str | None = None
    outcome: str | None = None
    size: float
    avg_price: float | None = None
    current_price: float | None = None
    current_value: float | None = None
    cost: float | None = None
    unrealized_pnl: float | None = None
    realized_pnl: float | None = None
    status: str | None = None
    redeemable: bool = False

    @classmethod
    def from_data(cls, d: dict) -> "PublicPosition | None":
        if not d.get("token_id") or not d.get("condition_id") or _num(d.get("current_size")) is None:
            return None
        return cls(
            wallet=d.get("proxy_wallet", ""), token_id=str(d["token_id"]), condition_id=d["condition_id"],
            title=d.get("title"), outcome=d.get("outcome"), size=_num(d["current_size"]), avg_price=_num(d.get("avg_price")),
            current_price=_num(d.get("current_price")), current_value=_num(d.get("current_value")),
            cost=_num(d.get("total_cost_usdc")), unrealized_pnl=_num(d.get("unrealized_pnl")),
            realized_pnl=_num(d.get("realized_pnl")), status=d.get("status"), redeemable=bool(d.get("redeemable")),
        )


class PublicTrade(BaseModel):
    wallet: str
    side: str
    token_id: str
    condition_id: str
    price: float
    size: float
    timestamp: int
    title: str | None = None
    outcome: str | None = None
    tx_hash: str | None = None

    @classmethod
    def from_data(cls, d: dict) -> "PublicTrade | None":
        price, size, ts = _num(d.get("price")), _num(d.get("size")), d.get("timestamp")
        if price is None or size is None or not isinstance(ts, int) or d.get("side") not in ("BUY", "SELL"):
            return None
        return cls(
            wallet=d.get("proxy_wallet", ""), side=d["side"], token_id=str(d.get("token_id", "")),
            condition_id=d.get("condition_id", ""), price=price, size=size, timestamp=ts, title=d.get("title"),
            outcome=d.get("outcome"), tx_hash=d.get("transaction_hash"),
        )
