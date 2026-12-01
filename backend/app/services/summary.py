"""Template-based handoff summary built only from VERIFIED data. No generative text."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Document, Event, Finding, Patient
from .compare import compare_all
from .patients import age_years


def build_summary(db: Session, patient: Patient) -> dict:
    ev = db.execute(select(Event).where(Event.patient_id == patient.id).order_by(Event.event_date)).scalars().all()
    unverified = db.query(Document).filter(Document.patient_id == patient.id, Document.status.in_(["needs_review", "uploaded", "processing"])).count()
    verified = db.query(Document).filter(Document.patient_id == patient.id, Document.status == "reviewed").count()
    consults = [e for e in ev if e.type == "consultation"]
    rx = [e for e in ev if e.type == "prescription"]
    orders = [e for e in ev if e.type == "test_order"]
    fus = [e for e in ev if e.type == "follow_up"]
    abnormal = []
    for it in compare_all(db, patient.id):
        s = it["latest"]
        if s["status"] in ("LOW", "HIGH"):
            abnormal.append({"test": it["name"], "value": s["value"], "unit": s["unit"], "status": s["status"], "date": s["date"],
                             "reference": [s["ref_low"], s["ref_high"]], "document_id": s["document_id"],
                             "previous": it["previous"]["value"] if it["previous"] else None})
    open_findings = db.query(Finding).filter(Finding.patient_id == patient.id, Finding.status == "open").count()
    out = {
        "patient": {"patient_id": patient.patient_code, "age": age_years(patient), "sex": patient.sex},
        "basis": f"Generated from {verified} verified document(s). {unverified} document(s) awaiting review were NOT included.",
        "latest_consultation": ({"date": str(consults[-1].event_date), "title": consults[-1].title, "data": consults[-1].data, "document_id": consults[-1].document_id} if consults else None),
        "tests_ordered": [{"test": e.data.get("test"), "date": str(e.event_date), "document_id": e.document_id} for e in orders],
        "abnormal_latest_results": abnormal,
        "current_medications": ([{**m, "prescribed_on": str(rx[-1].event_date), "document_id": rx[-1].document_id} for m in rx[-1].data.get("medications", [])] if rx else []),
        "follow_up": ({"text": fus[-1].data.get("text"), "date": str(fus[-1].event_date) if fus[-1].event_date else None} if fus else None),
        "open_record_findings": open_findings,
        "note": "Record summary only. Not a clinical interpretation.",
    }
    return out
