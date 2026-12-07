"""News for event markets: cached per market, never blocks an analysis (failures degrade to 'no news')."""
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from ..marketdata.news import NewsClient, NewsItem, dumps, select, key_terms
from ..models import NewsCache
from ..settings_store import NewsSettings
from ..timeutil import as_utc

client = NewsClient()  # one instance: its pacing / cool-down state must be shared


def _from_json(rows: list[dict]) -> list[NewsItem]:
    return [NewsItem(r["title"], r["url"], r["source"], datetime.fromisoformat(r["published_at"]), r["provider"]) for r in rows]


async def get_news(db: Session, market: dict, cfg: NewsSettings, force: bool = False) -> tuple[list[NewsItem], list[str], bool]:
    """-> (items, errors, from_cache). Cache entries live `cache_hours`; a stale cache is still used if the sources fail."""
    now = datetime.now(timezone.utc)
    row = db.get(NewsCache, market["id"])
    if row and not force and now - as_utc(row.fetched_at) < timedelta(hours=cfg.cache_hours):
        return select(_from_json(row.items), key_terms(market), cfg.lookback_days, cfg.max_items, now), row.errors, True
    items, errors = await client.fetch(market, cfg.providers, cfg.lookback_days, cfg.max_items, now)
    if not items and row:  # sources failed or returned nothing: keep serving what we had rather than losing it
        items = select(_from_json(row.items), key_terms(market), cfg.lookback_days, cfg.max_items, now)
    if row:
        row.fetched_at, row.items, row.errors = now, dumps(items), errors
    else:
        db.add(NewsCache(market_id=market["id"], fetched_at=now, items=dumps(items), errors=errors))
    db.commit()
    return items, errors, False
