from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from .. import firebase_auth
from ..deps import require_perm
from ..models import AuditLog, Document, User
from ..security import ROLE_PERMISSIONS
from ..services import audit, notify

router = APIRouter(prefix="/admin", tags=["admin"])


def u_out(u: User):
    return {"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role, "is_active": u.is_active,
            "provider_verified": u.provider_verified, "created_at": u.created_at.isoformat()}


@router.get("/users")
def users(user: User = Depends(require_perm("user:manage")), db: Session = Depends(get_db)):
    return [u_out(u) for u in db.execute(select(User).order_by(User.id)).scalars()]


class UserPatch(BaseModel):
    is_active: bool | None = None
    role: str | None = None


@router.patch("/users/{uid}")
def patch_user(uid: int, body: UserPatch, admin: User = Depends(require_perm("user:manage")), db: Session = Depends(get_db)):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "User not found")
    if u.id == admin.id and (body.is_active is False or (body.role and body.role != "admin")):
        raise HTTPException(409, "You cannot disable or demote your own admin account")
    if body.role is not None:
        if body.role not in ROLE_PERMISSIONS or (u.role == "patient" and body.role != "patient"):
            raise HTTPException(422, "Invalid role change")
        u.role = body.role
    if body.is_active is not None:
        u.is_active = body.is_active
    db.commit()
    details = body.model_dump(exclude_none=True)
    if body.is_active is not None and u.external_uid:
        details["firebase"] = firebase_auth.set_disabled(u.external_uid, not body.is_active)
    audit.log(db, "admin.user_updated", admin, "user", u.id, details=details)
    return u_out(u)


@router.post("/providers/{uid}/verify")
def verify_provider(uid: int, admin: User = Depends(require_perm("provider:verify")), db: Session = Depends(get_db)):
    """Simulated provider verification (the proposal's MVP does not integrate a licensing authority)."""
    u = db.get(User, uid)
    if not u or u.role != "provider":
        raise HTTPException(404, "Provider not found")
    u.provider_verified = True
    db.commit()
    audit.log(db, "admin.provider_verified", admin, "user", u.id)
    notify.notify(db, u.id, "provider_verified", "Account verified", "An administrator verified your provider account. You can now request patient access.", {})
    return u_out(u)


@router.get("/roles")
def roles(admin: User = Depends(require_perm("user:manage"))):
    return {r: sorted(p) for r, p in ROLE_PERMISSIONS.items()}


@router.get("/audit")
def audit_list(limit: int = 200, admin: User = Depends(require_perm("audit:read")), db: Session = Depends(get_db)):
    rows = db.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 1000))).scalars().all()
    return [{"id": r.id, "ts": r.ts, "actor_id": r.actor_id, "actor_role": r.actor_role, "action": r.action, "target_type": r.target_type,
             "target_id": r.target_id, "patient_id": r.patient_id, "details": r.details, "prev_hash": r.prev_hash, "entry_hash": r.entry_hash} for r in rows]


@router.get("/audit/verify")
def audit_verify(admin: User = Depends(require_perm("audit:verify")), db: Session = Depends(get_db)):
    res = audit.verify_chain(db)
    audit.log(db, "audit.chain_verified", admin, details={"valid": res["valid"], "entries": res["entries"]})
    return res


@router.get("/stats")
def stats(admin: User = Depends(require_perm("system:stats")), db: Session = Depends(get_db)):
    return {"users": db.scalar(select(func.count(User.id))), "documents": db.scalar(select(func.count(Document.id))),
            "audit_entries": db.scalar(select(func.count(AuditLog.id)))}
