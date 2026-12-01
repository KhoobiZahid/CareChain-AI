from __future__ import annotations

import datetime as dt
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from .. import firebase_auth
from ..config import get_settings
from ..deps import bearer_token, current_user
from ..models import Patient, User, now
from ..security import create_token, hash_password, validate_password, verify_password
from ..services import audit, notify
from ..services.patients import age_years, new_patient_code, patient_for_user

router = APIRouter(prefix="/auth", tags=["auth"])
MAX_FAILS, LOCK_MIN = 5, 10


class RegisterIn(BaseModel):
    email: EmailStr
    password: str
    full_name: str = Field(min_length=2, max_length=120)
    role: str = Field(pattern="^(patient|provider)$")
    language: str = Field(default="en", pattern="^(en|ur)$")
    date_of_birth: Optional[dt.date] = None
    sex: Optional[str] = Field(default=None, pattern="^(male|female)$")
    pregnant: Optional[bool] = None


class FirebaseRegisterIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    role: str = Field(pattern="^(patient|provider)$")
    language: str = Field(default="en", pattern="^(en|ur)$")
    date_of_birth: Optional[dt.date] = None
    sex: Optional[str] = Field(default=None, pattern="^(male|female)$")
    pregnant: Optional[bool] = None


def _check_dob(d):
    if d is not None and (d > dt.date.today() or d.year < 1900):
        raise HTTPException(422, "Date of birth is not valid")


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class ProfileIn(BaseModel):
    full_name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    language: Optional[str] = Field(default=None, pattern="^(en|ur)$")
    date_of_birth: Optional[dt.date] = None
    sex: Optional[str] = Field(default=None, pattern="^(male|female)$")
    pregnant: Optional[bool] = None


def user_out(db: Session, u: User) -> dict:
    d = {"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role, "language": u.language,
         "provider_verified": u.provider_verified if u.role == "provider" else None}
    if u.role == "patient":
        p = patient_for_user(db, u)
        d["patient"] = {"patient_id": p.patient_code, "age": age_years(p), "sex": p.sex, "pregnant": p.pregnant,
                        "date_of_birth": p.date_of_birth.isoformat() if p.date_of_birth else None}
    return d


def _local_only():
    if not get_settings().local_auth_enabled():
        raise HTTPException(404, "Password sign-in is disabled; use Firebase sign-in")


@router.get("/config")
def public_config():
    """Non-secret client configuration (the Firebase web API key is public by design)."""
    s = get_settings()
    return {"auth_mode": s.auth_backend, "local_enabled": s.local_auth_enabled(), "firebase_enabled": s.firebase_enabled(),
            "firebase": ({"project_id": s.firebase_project_id, "api_key": s.firebase_web_api_key} if s.firebase_enabled() else None),
            "require_email_verified": s.require_email_verified}


@router.post("/firebase/register", status_code=201)
def firebase_register(body: FirebaseRegisterIn, request: Request, db: Session = Depends(get_db)):
    """Create the CareChain profile for an already-created Firebase account. Idempotent."""
    s = get_settings()
    token = bearer_token(request)
    if not token:
        raise HTTPException(401, "Not authenticated")
    ident = firebase_auth.verify(token)
    if not ident.email:
        raise HTTPException(422, "The Firebase account has no e-mail address")
    if s.require_email_verified and not ident.email_verified:
        raise HTTPException(403, "Please verify your e-mail address first")
    _check_dob(body.date_of_birth)
    u = db.execute(select(User).where(User.external_uid == ident.uid)).scalar_one_or_none()
    if u:
        return {"user": user_out(db, u), "created": False}
    existing = db.execute(select(User).where(User.email == ident.email)).scalar_one_or_none()
    if existing:
        if existing.external_uid is None and ident.email_verified:  # link verified owner of the e-mail
            existing.external_uid = ident.uid
            db.commit()
            audit.log(db, "auth.firebase_linked", existing, "user", existing.id)
            return {"user": user_out(db, existing), "created": False}
        raise HTTPException(409, "An account with this e-mail already exists. Verify your e-mail in Firebase and sign in again to link it.")
    u = User(email=ident.email, password_hash="!firebase", full_name=body.full_name.strip(), role=body.role, language=body.language,
             external_uid=ident.uid)
    db.add(u)
    db.flush()
    if body.role == "patient":
        db.add(Patient(user_id=u.id, patient_code=new_patient_code(db), date_of_birth=body.date_of_birth, sex=body.sex, pregnant=body.pregnant))
    db.commit()
    audit.log(db, "user.registered", u, "user", u.id, details={"role": u.role, "via": "firebase"})
    if u.role == "provider":
        notify.notify_admins(db, "provider_pending", "Provider awaiting verification", f"{u.full_name} registered as a provider and needs verification.", {"user_id": u.id}, f"prov:{u.id}")
    return {"user": user_out(db, u), "created": True}


@router.post("/register", status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)):
    _local_only()
    _check_dob(body.date_of_birth)
    try:
        validate_password(body.password)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if db.execute(select(User).where(User.email == body.email.lower())).scalar_one_or_none():
        raise HTTPException(409, "An account with this email already exists")
    u = User(email=body.email.lower(), password_hash=hash_password(body.password), full_name=body.full_name.strip(), role=body.role, language=body.language)
    db.add(u)
    db.flush()
    if body.role == "patient":
        db.add(Patient(user_id=u.id, patient_code=new_patient_code(db), date_of_birth=body.date_of_birth, sex=body.sex, pregnant=body.pregnant))
    db.commit()
    audit.log(db, "user.registered", u, "user", u.id, details={"role": u.role})
    if u.role == "provider":
        notify.notify_admins(db, "provider_pending", "Provider awaiting verification", f"{u.full_name} registered as a provider and needs verification.", {"user_id": u.id}, f"prov:{u.id}")
    return {"token": create_token(u.id, u.role), "user": user_out(db, u)}


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    _local_only()
    u = db.execute(select(User).where(User.email == body.email.lower())).scalar_one_or_none()
    if u and u.locked_until and u.locked_until > now():
        raise HTTPException(423, "Account temporarily locked after repeated failed logins. Try again later.")
    if not u or not u.is_active or u.password_hash.startswith("!") or not verify_password(body.password, u.password_hash):
        if u:
            u.failed_logins += 1
            if u.failed_logins >= MAX_FAILS:
                u.locked_until = now() + dt.timedelta(minutes=LOCK_MIN)
                u.failed_logins = 0
                audit.log(db, "auth.locked", u, "user", u.id, commit=False)
            db.commit()
        audit.log(db, "auth.login_failed", None, "user", u.id if u else None)
        raise HTTPException(401, "Incorrect email or password")
    u.failed_logins, u.locked_until = 0, None
    db.commit()
    audit.log(db, "auth.login", u, "user", u.id)
    return {"token": create_token(u.id, u.role), "user": user_out(db, u)}


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return user_out(db, user)


@router.patch("/me")
def update_me(body: ProfileIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _check_dob(body.date_of_birth)
    if body.full_name:
        user.full_name = body.full_name.strip()
    if body.language:
        user.language = body.language
    if user.role == "patient":
        p = patient_for_user(db, user)
        for k in ("date_of_birth", "sex", "pregnant"):
            v = getattr(body, k)
            if v is not None:
                setattr(p, k, v)
    db.commit()
    audit.log(db, "user.profile_updated", user, "user", user.id)
    return user_out(db, user)
