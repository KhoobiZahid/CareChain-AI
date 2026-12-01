from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import Notification, User
from ..services import notify as svc

router = APIRouter(prefix="/notifications", tags=["notifications"])


def out(n: Notification) -> dict:
    return {"id": n.id, "type": n.type, "title": n.title, "body": n.body, "data": n.data, "created_at": n.created_at.isoformat() + "Z", "read": n.read_at is not None}


@router.get("")
def list_notifications(limit: int = 50, unread_only: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    svc.sweep_time_based(db, user)
    q = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    rows = db.execute(q.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(max(1, min(limit, 200)))).scalars().all()
    return {"unread": svc.unread_count(db, user.id), "items": [out(n) for n in rows]}


@router.get("/unread-count")
def unread(user: User = Depends(current_user), db: Session = Depends(get_db)):
    svc.sweep_time_based(db, user)
    return {"unread": svc.unread_count(db, user.id)}


@router.post("/read-all")
def read_all(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"marked": svc.mark_read(db, user.id), "unread": 0}


@router.post("/{nid}/read")
def read_one(nid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    n = db.get(Notification, nid)
    if not n or n.user_id != user.id:
        raise HTTPException(404, "Notification not found")
    svc.mark_read(db, user.id, nid)
    return {"id": nid, "read": True, "unread": svc.unread_count(db, user.id)}


@router.delete("/{nid}", status_code=204)
def delete_one(nid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    n = db.get(Notification, nid)
    if not n or n.user_id != user.id:
        raise HTTPException(404, "Notification not found")
    db.delete(n)
    db.commit()
    return Response(status_code=204)
