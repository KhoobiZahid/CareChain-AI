"""In-app notifications (free; polled by the apps).

Privacy rule: titles/bodies are fixed templates and never contain medical data, file names or patient names.
`data` carries ids only so the apps can navigate. Delivery by push (FCM) is NOT implemented.
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import AccessSession, Notification, Patient, User, now

EXPIRING_SOON_MIN = 10
RETENTION_DAYS = 90


def notify(db: Session, user_id: int, type_: str, title: str, body: str, data: Optional[dict] = None,
           dedupe_key: Optional[str] = None, commit: bool = True) -> Optional[Notification]:
    """Create a notification. With `dedupe_key`, the same event is never notified twice to the same user."""
    if dedupe_key and db.execute(select(Notification.id).where(Notification.user_id == user_id, Notification.dedupe_key == dedupe_key)).first():
        return None
    n = Notification(user_id=user_id, type=type_, title=title[:120], body=body[:300], data=data or {}, dedupe_key=dedupe_key)
    db.add(n)
    try:
        db.commit() if commit else db.flush()
    except IntegrityError:  # lost a race on dedupe_key: already notified
        db.rollback()
        return None
    return n


def notify_admins(db: Session, type_: str, title: str, body: str, data: Optional[dict] = None, dedupe_key: Optional[str] = None):
    for (uid,) in db.execute(select(User.id).where(User.role == "admin", User.is_active.is_(True))).all():
        notify(db, uid, type_, title, body, data, dedupe_key)


def unread_count(db: Session, user_id: int) -> int:
    return db.scalar(select(func.count(Notification.id)).where(Notification.user_id == user_id, Notification.read_at.is_(None))) or 0


def sweep_time_based(db: Session, user: User) -> None:
    """Create 'access ending soon / ended' notifications for the calling user's sessions (idempotent)."""
    t = now()
    q = select(AccessSession)
    if user.role == "provider":
        q = q.where(AccessSession.provider_id == user.id)
    elif user.role == "patient":
        p = db.execute(select(Patient).where(Patient.user_id == user.id)).scalar_one_or_none()
        if not p:
            return
        q = q.where(AccessSession.patient_id == p.id)
    else:
        return
    for s in db.execute(q.where(AccessSession.revoked_at.is_(None))).scalars():
        left = (s.expires_at - t).total_seconds() / 60
        if 0 < left <= EXPIRING_SOON_MIN:
            notify(db, user.id, "access_expiring", "Access ends soon",
                   f"A record-access session ends in about {int(left) + 1} minutes.", {"session_id": s.id}, f"expiring:{s.id}")
        elif left <= 0 and user.role == "provider" and (t - s.expires_at) < dt.timedelta(days=2):
            notify(db, user.id, "access_expired", "Access expired",
                   "Your access to a patient's records has expired. Request access again if you still need it.", {"session_id": s.id}, f"expired:{s.id}")


def purge_old(db: Session, days: int = RETENTION_DAYS) -> int:
    r = db.execute(delete(Notification).where(Notification.created_at < now() - dt.timedelta(days=days)))
    db.commit()
    return r.rowcount or 0


def mark_read(db: Session, user_id: int, nid: Optional[int] = None) -> int:
    q = update(Notification).where(Notification.user_id == user_id, Notification.read_at.is_(None))
    if nid is not None:
        q = q.where(Notification.id == nid)
    r = db.execute(q.values(read_at=now()))
    db.commit()
    return r.rowcount or 0
