from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from .. import settings_store
from ..models import Alert

_ORDER = {"info": 0, "warning": 1, "critical": 2}


def notify(db: Session, severity: str, kind: str, title: str, body: str = "", dedupe_minutes: int = 0) -> Alert | None:
    """Persist an in-app notification, honouring the user's notification settings.
    dedupe_minutes > 0: skip if an alert with the same title was already raised in that window (for conditions that persist)."""
    s = settings_store.load(db).notifications
    if not s.in_app or _ORDER[severity] < _ORDER[s.min_severity]:
        return None
    if (kind == "agent" and not s.on_proposal) or (kind == "risk" and not s.on_risk) or (
        kind == "transaction" and not s.on_transaction
    ):
        return None
    if dedupe_minutes and db.query(Alert).filter(Alert.title == title, Alert.created_at >= datetime.now(timezone.utc) - timedelta(minutes=dedupe_minutes)).first():
        return None
    a = Alert(severity=severity, kind=kind, title=title, body=body)
    db.add(a)
    db.commit()
    return a
