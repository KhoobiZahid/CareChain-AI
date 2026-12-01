"""Consent-based provider access. Patient ID alone never grants access."""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AccessRequest, AccessSession, Patient, User, now
from . import audit, notify


def request_access(db: Session, provider: User, patient_code: str, message: str = None):
    if not provider.provider_verified:
        raise PermissionError("Provider account is not verified yet")
    p = db.execute(select(Patient).where(Patient.patient_code == patient_code.strip().upper())).scalar_one_or_none()
    if not p:
        # same response timing/shape as success path elsewhere would be ideal; we audit the attempt
        audit.log(db, "access.request_unknown_id", provider, details={"code_tail": patient_code[-3:]})
        raise LookupError("No patient found with that ID")
    dup = db.execute(select(AccessRequest).where(AccessRequest.provider_id == provider.id, AccessRequest.patient_id == p.id,
                                                  AccessRequest.status == "pending")).scalar_one_or_none()
    if dup:
        return dup
    r = AccessRequest(provider_id=provider.id, patient_id=p.id, message=(message or "")[:500] or None)
    db.add(r)
    db.commit()
    audit.log(db, "access.requested", provider, "access_request", r.id, p.id, {})
    notify.notify(db, p.user_id, "access_requested", "New access request",
                  f"{provider.full_name} asked to view your records. Open Access to approve or reject.", {"request_id": r.id}, f"req:{r.id}")
    return r


def decide(db: Session, patient: Patient, request_id: int, approve: bool, minutes: int, actor: User):
    s = get_settings()
    r = db.get(AccessRequest, request_id)
    if not r or r.patient_id != patient.id:
        raise LookupError("Request not found")
    if r.status != "pending":
        raise ValueError("Request already decided")
    r.decided_at = now()
    if not approve:
        r.status = "rejected"
        db.commit()
        audit.log(db, "access.rejected", actor, "access_request", r.id, patient.id, {"provider_id": r.provider_id})
        notify.notify(db, r.provider_id, "access_rejected", "Access request declined", f"The patient ({patient.patient_code}) declined your request.", {"request_id": r.id, "patient_code": patient.patient_code})
        return r, None
    minutes = max(5, min(int(minutes or s.access_session_default_minutes), s.access_session_max_minutes))
    r.status = "approved"
    sess = AccessSession(request_id=r.id, provider_id=r.provider_id, patient_id=patient.id, expires_at=now() + dt.timedelta(minutes=minutes))
    db.add(sess)
    db.commit()
    audit.log(db, "access.approved", actor, "access_session", sess.id, patient.id, {"provider_id": r.provider_id, "minutes": minutes})
    notify.notify(db, r.provider_id, "access_approved", "Access approved",
                  f"The patient ({patient.patient_code}) approved your request for {minutes} minutes.", {"session_id": sess.id, "patient_code": patient.patient_code})
    return r, sess


def active_session(db: Session, provider: User, patient_id: int):
    """Return the live session or None. Expiry is enforced on every call and logged once."""
    sessions = db.execute(select(AccessSession).where(AccessSession.provider_id == provider.id, AccessSession.patient_id == patient_id,
                                                      AccessSession.revoked_at.is_(None))).scalars().all()
    live = None
    for s in sessions:
        if s.expires_at > now():
            live = s
        elif not s.expiry_logged:
            s.expiry_logged = True
            db.commit()
            audit.log(db, "access.expired", None, "access_session", s.id, patient_id, {"provider_id": provider.id})
    return live


def revoke(db: Session, patient: Patient, session_id: int, actor: User):
    s = db.get(AccessSession, session_id)
    if not s or s.patient_id != patient.id:
        raise LookupError("Session not found")
    if s.revoked_at is None:
        s.revoked_at = now()
        db.commit()
        audit.log(db, "access.revoked", actor, "access_session", s.id, patient.id, {"provider_id": s.provider_id})
        notify.notify(db, s.provider_id, "access_revoked", "Access ended", f"The patient ({patient.patient_code}) ended your access to their records.",
                      {"session_id": s.id, "patient_code": patient.patient_code})
    return s
