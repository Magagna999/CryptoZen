"""User preferences persisted in the database, validated by pydantic."""
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from .models import Setting


class WalletSettings(BaseModel):
    allowed_address: str = Field("", pattern=r"^(0x[0-9a-fA-F]{40})?$")  # if set, only this address may authorize transactions
    account_wallet: str = Field("", pattern=r"^(0x[0-9a-fA-F]{40})?$")  # your Polymarket ACCOUNT wallet (profile menu on polymarket.com); empty = look it up
    default_chain_id: int = 137
    execution_mode: str = Field("paper", pattern="^(paper|live)$")


class AgentSettings(BaseModel):
    sizing_mode: str = Field("fixed", pattern="^(fixed|kelly)$")  # fixed stake until an edge is proven out-of-sample
    fixed_stake_usd: float = Field(15.0, gt=0)
    provider: str = Field("deepseek", pattern="^(anthropic|deepseek)$")
    model: str = Field("", max_length=80)  # empty -> provider default
    thinking: bool = False  # DeepSeek thinking mode (slower, costlier); ignored by other providers
    interval_minutes: int = Field(15, ge=1, le=1440)
    markets_per_cycle: int = Field(5, ge=1, le=25)
    reanalyze_after_minutes: int = Field(1440, ge=5, le=10080)  # re-ask at most this often even if nothing moved
    reanalyze_min_move: float = Field(0.05, ge=0.0, le=0.5)  # ...or earlier if the market price moved this much since the last analysis
    reanalyze_min_gap_minutes: int = Field(30, ge=1, le=1440)
    daily_call_budget: int = Field(100, ge=0, le=100000)  # LLM calls per rolling 24h by the agent (0 = unlimited)
    min_edge: float = Field(0.05, ge=0.0, le=0.5)
    min_confidence: float = Field(0.5, ge=0.0, le=1.0)
    kelly_fraction: float = Field(0.25, gt=0.0, le=1.0)
    max_slippage: float = Field(0.03, ge=0.0, le=0.3)


class ProfileSettings(BaseModel):
    """One strategy profile = one kind of market. `use_llm` False means: record data only, never spend tokens."""
    enabled: bool = True
    use_llm: bool = True
    min_days: float = Field(1.0, ge=0)
    max_days: float = Field(365.0, gt=0)


class Profiles(BaseModel):
    events: ProfileSettings = ProfileSettings(enabled=True, use_llm=True, min_days=1, max_days=365)  # regulation, launches, company actions
    price: ProfileSettings = ProfileSettings(enabled=True, use_llm=False, min_days=1, max_days=120)  # spot-price thresholds: no edge found
    updown: ProfileSettings = ProfileSettings(enabled=True, use_llm=False, min_days=0, max_days=3)  # short up/down candles: record only


class RiskSettings(BaseModel):
    starting_capital: float = Field(1000.0, gt=0)
    max_position_usd: float = Field(100.0, gt=0)
    max_exposure_pct: float = Field(50.0, gt=0, le=100)
    max_daily_loss_usd: float = Field(100.0, gt=0)
    max_market_concentration_pct: float = Field(25.0, gt=0, le=100)
    max_open_positions: int = Field(10, ge=1, le=200)
    max_group_pct: float = Field(10.0, gt=0, le=100)  # correlated bets (same asset, same resolution day) count as ONE
    max_asset_pct: float = Field(25.0, gt=0, le=100)  # total exposure to one asset across ALL resolution days (BTC Dec + BTC Jan...)
    max_depth_pct: float = Field(10.0, gt=0, le=100)  # order size as % of book depth within 5c on the side taken
    max_drawdown_pct: float = Field(15.0, gt=0, le=100)  # from peak equity; reaching it engages the emergency stop automatically
    emergency_stop: bool = False


class MarketFilters(BaseModel):
    min_liquidity: float = Field(5000.0, ge=0)
    min_volume: float = Field(10000.0, ge=0)
    max_spread: float = Field(0.08, ge=0, le=1)
    min_days_to_resolution: float = Field(1.0, ge=0)
    max_days_to_resolution: float = Field(120.0, gt=0)
    keywords: str = ""  # optional comma-separated include keywords


class NotificationSettings(BaseModel):
    in_app: bool = True
    browser: bool = False
    min_severity: str = Field("info", pattern="^(info|warning|critical)$")
    on_proposal: bool = True
    on_risk: bool = True
    on_transaction: bool = True


class ExitSettings(BaseModel):
    """Automatic exits (paper mode). Triggers use the MID price (a wide spread alone must not stop you out);
    the exit is executed at the bid, minus the taker fee. 0 disables a rule."""
    enabled: bool = True
    stop_loss_pct: float = Field(50.0, ge=0, le=100)  # close if the position lost this % of its cost
    take_profit_pct: float = Field(0.0, ge=0)  # close if it gained this % of its cost (off by default)
    pre_resolution_hours: float = Field(12.0, ge=0)  # inside this window before resolution, close positions that are losing


class RecordingSettings(BaseModel):
    """Prospective data recording (order book, flow, spot) for honest future testing."""
    enabled: bool = True
    interval_minutes: int = Field(15, ge=5, le=1440)
    top_n: int = Field(20, ge=1, le=100)
    min_liquidity: float = Field(5000.0, ge=0)


class NewsSettings(BaseModel):
    """Headlines given to the AI for EVENT markets (free public sources; headlines only)."""
    enabled: bool = True
    providers: list[str] = ["google", "cointelegraph"]  # google | cointelegraph | gdelt
    lookback_days: int = Field(7, ge=1, le=30)
    max_items: int = Field(8, ge=1, le=15)
    cache_hours: float = Field(6.0, ge=0.1, le=72)
    control_share: float = Field(0.2, ge=0.0, le=1.0)  # share of analyses that ALSO get a no-news control run, to measure whether news help

    @field_validator("providers")
    @classmethod
    def _known(cls, v):
        bad = [p for p in v if p not in ("google", "cointelegraph", "gdelt")]
        if bad:
            raise ValueError(f"unknown news provider(s): {bad}")
        return list(dict.fromkeys(v))


class Preferences(BaseModel):
    theme: str = Field("dark", pattern="^(dark|light)$")
    refresh_seconds: int = Field(15, ge=5, le=300)
    currency_decimals: int = Field(2, ge=0, le=4)
    compact_numbers: bool = True


class AppSettings(BaseModel):
    wallet: WalletSettings = WalletSettings()
    agent: AgentSettings = AgentSettings()
    profiles: Profiles = Profiles()
    risk: RiskSettings = RiskSettings()
    filters: MarketFilters = MarketFilters()
    notifications: NotificationSettings = NotificationSettings()
    news: NewsSettings = NewsSettings()
    exits: ExitSettings = ExitSettings()
    recording: RecordingSettings = RecordingSettings()
    preferences: Preferences = Preferences()


def load(db: Session) -> AppSettings:
    rows = {r.key: r.value for r in db.query(Setting).all()}
    data = {k: v for k, v in rows.items() if k in AppSettings.model_fields}
    return AppSettings(**data)


def save(db: Session, s: AppSettings) -> AppSettings:
    for key, value in s.model_dump().items():
        row = db.get(Setting, key)
        if row:
            row.value = value
        else:
            db.add(Setting(key=key, value=value))
    db.commit()
    return s


def get_secret(db: Session, name: str) -> str:
    row = db.get(Setting, f"secret:{name}")
    return (row.value or {}).get("v", "") if row else ""


def set_secret(db: Session, name: str, value: str):
    row = db.get(Setting, f"secret:{name}")
    if row:
        row.value = {"v": value}
    else:
        db.add(Setting(key=f"secret:{name}", value={"v": value}))
    db.commit()


def set_flag(db: Session, name: str, value):
    row = db.get(Setting, f"flag:{name}")
    if row:
        row.value = {"v": value}
    else:
        db.add(Setting(key=f"flag:{name}", value={"v": value}))
    db.commit()


def get_flag(db: Session, name: str, default=None):
    row = db.get(Setting, f"flag:{name}")
    return (row.value or {}).get("v", default) if row else default
