from __future__ import annotations

from typing import Optional

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import firebase_auth
from .config import get_settings
from .db import get_db
from .models import Patient, User
from .security import decode_token, has_permission

PROFILE_MISSING = "profile_missing"


def bearer_token(request: Request) -> Optional[str]:
    h = request.headers.get("authorization", "")
    return h[7:].strip() if h.lower().startswith("bearer ") else None


def _unauth(msg: str = "Not authenticated"):
    return HTTPException(401, msg, headers={"WWW-Authenticate": "Bearer"})


def resolve_firebase_user(token: str, db: Session) -> User:
    """Map a verified Firebase identity to the local user. Role/permissions come from the local DB only."""
    ident = firebase_auth.verify(token)
    u = db.execute(select(User).where(User.external_uid == ident.uid)).scalar_one_or_none()
    if u is None:
        # first Firebase sign-in of a pre-existing local/bootstrap account: link ONLY on a verified e-mail
        if ident.email and ident.email_verified:
            cand = db.execute(select(User).where(User.email == ident.email, User.external_uid.is_(None))).scalar_one_or_none()
            if cand is not None:
                cand.external_uid = ident.uid
                db.commit()
                from .services import audit
                audit.log(db, "auth.firebase_linked", cand, "user", cand.id)
                u = cand
    if u is None:
        raise HTTPException(403, PROFILE_MISSING)  # valid Firebase account, no CareChain profile yet
    s = get_settings()
    if s.require_email_verified and not ident.email_verified:
        raise HTTPException(403, "Please verify your e-mail address first")
    return u


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = bearer_token(request)
    if not token:
        raise _unauth()
    s = get_settings()
    u = None
    if firebase_auth.looks_like_firebase_token(token):
        if not s.firebase_enabled():
            raise _unauth("Invalid or expired token")
        u = resolve_firebase_user(token, db)
    else:
        if not s.local_auth_enabled():
            raise _unauth("Invalid or expired token")
        try:
            payload = decode_token(token)
        except jwt.PyJWTError:
            raise _unauth("Invalid or expired token")
        u = db.get(User, int(payload["sub"]))
    if not u or not u.is_active:
        raise _unauth("Account disabled or not found")
    return u


def require_perm(perm: str):
    def dep(user: User = Depends(current_user)) -> User:
        if not has_permission(user.role, perm):
            raise HTTPException(403, "You do not have permission for this action")
        return user
    return dep


def current_patient(user: User = Depends(require_perm("document:read_own")), db: Session = Depends(get_db)) -> Patient:
    p = db.execute(select(Patient).where(Patient.user_id == user.id)).scalar_one_or_none()
    if not p:
        raise HTTPException(404, "Patient profile not found")
    return p
