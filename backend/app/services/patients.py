from __future__ import annotations

import datetime as dt
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Patient, User


def new_patient_code(db: Session) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    while True:
        code = "CC-" + "".join(secrets.choice(alphabet) for _ in range(8))
        if not db.execute(select(Patient).where(Patient.patient_code == code)).scalar_one_or_none():
            return code


def age_years(p: Patient):
    if not p.date_of_birth:
        return None
    t = dt.date.today()
    return t.year - p.date_of_birth.year - ((t.month, t.day) < (p.date_of_birth.month, p.date_of_birth.day))


def patient_context(p: Patient) -> dict:
    return {"age": age_years(p), "sex": p.sex, "pregnant": p.pregnant}


def patient_for_user(db: Session, user: User):
    return db.execute(select(Patient).where(Patient.user_id == user.id)).scalar_one_or_none()
