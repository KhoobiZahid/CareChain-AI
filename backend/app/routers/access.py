from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_patient, require_perm
from ..models import AccessRequest, AccessSession, Patient, User, now
from ..services import access as svc

router = APIRouter(prefix="/access", tags=["access"])


class Decision(BaseModel):
    approve: bool
    minutes: int = 30


@router.get("/requests")
def list_requests(user: User = Depends(require_perm("access:decide")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    rows = db.execute(select(AccessRequest, User).join(User, User.id == AccessRequest.provider_id).where(AccessRequest.patient_id == patient.id)
                      .order_by(AccessRequest.requested_at.desc())).all()
    return [{"id": r.id, "status": r.status, "provider": {"id": u.id, "name": u.full_name, "verified": u.provider_verified}, "message": r.message,
             "requested_at": r.requested_at.isoformat(), "decided_at": r.decided_at.isoformat() if r.decided_at else None} for r, u in rows]


@router.post("/requests/{rid}/decision")
def decide(rid: int, body: Decision, user: User = Depends(require_perm("access:decide")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    try:
        r, s = svc.decide(db, patient, rid, body.approve, body.minutes, user)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"status": r.status, "session": ({"id": s.id, "expires_at": s.expires_at.isoformat()} if s else None)}


@router.get("/sessions")
def list_sessions(user: User = Depends(require_perm("access:decide")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    rows = db.execute(select(AccessSession, User).join(User, User.id == AccessSession.provider_id).where(AccessSession.patient_id == patient.id)
                      .order_by(AccessSession.started_at.desc())).all()
    t = now()
    return [{"id": s.id, "provider": u.full_name, "started_at": s.started_at.isoformat(), "expires_at": s.expires_at.isoformat(),
             "state": "revoked" if s.revoked_at else "active" if s.expires_at > t else "expired"} for s, u in rows]


@router.post("/sessions/{sid}/revoke")
def revoke(sid: int, user: User = Depends(require_perm("access:decide")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    try:
        s = svc.revoke(db, patient, sid, user)
    except LookupError as e:
        raise HTTPException(404, str(e))
    return {"id": s.id, "revoked": True}
