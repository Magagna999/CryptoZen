from datetime import datetime, timezone


def as_utc(dt: datetime) -> datetime:
    """SQLite returns datetimes WITHOUT tzinfo even though we always store UTC. `.astimezone()` on such a value would
    assume the computer's LOCAL time zone (wrong by 1-2h in Italy); a naive value here always means UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
