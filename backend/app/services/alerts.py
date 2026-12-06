from sqlalchemy.orm import Session

from .. import settings_store
from ..models import Alert

_ORDER = {"info": 0, "warning": 1, "critical": 2}


def notify(db: Session, severity: str, kind: str, title: str, body: str = "") -> Alert | None:
    """Persist an in-app notification, honouring the user's notification settings."""
    s = settings_store.load(db).notifications
    if not s.in_app or _ORDER[severity] < _ORDER[s.min_severity]:
        return None
    if (kind == "agent" and not s.on_proposal) or (kind == "risk" and not s.on_risk) or (
        kind == "transaction" and not s.on_transaction
    ):
        return None
    a = Alert(severity=severity, kind=kind, title=title, body=body)
    db.add(a)
    db.commit()
    return a
