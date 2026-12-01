from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_patient, require_perm
from ..models import AuditLog, Event, EventLink, Finding, Patient, User
from ..services import audit, chain, rag, summary
from ..services.compare import compare_all

router = APIRouter(tags=["records"])


def event_out(e: Event) -> dict:
    return {"id": e.id, "type": e.type, "date": e.event_date.isoformat() if e.event_date else None, "title": e.title, "data": e.data,
            "document_id": e.document_id, "verified": e.verified}


@router.get("/timeline")
def timeline(user: User = Depends(require_perm("timeline:read_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    ev = db.execute(select(Event).where(Event.patient_id == patient.id)).scalars().all()
    ev.sort(key=lambda e: (e.event_date is None, e.event_date))
    return [event_out(e) for e in ev]


@router.get("/chain")
def care_chain(user: User = Depends(require_perm("chain:read_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    ev = db.execute(select(Event).where(Event.patient_id == patient.id)).scalars().all()
    links = db.execute(select(EventLink).where(EventLink.patient_id == patient.id)).scalars().all()
    return {"events": [event_out(e) for e in ev],
            "links": [{"id": l.id, "from": l.from_event, "to": l.to_event, "relation": l.relation, "score": l.score, "basis": l.basis, "status": l.status} for l in links]}


class LinkAction(BaseModel):
    status: str = Field(pattern="^(confirmed|rejected|proposed)$")


@router.patch("/links/{link_id}")
def set_link(link_id: int, body: LinkAction, user: User = Depends(require_perm("chain:read_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    l = db.get(EventLink, link_id)
    if not l or l.patient_id != patient.id:
        raise HTTPException(404, "Link not found")
    l.status = body.status
    db.commit()
    audit.log(db, "link.set_" + body.status, user, "event_link", l.id, patient.id)
    chain.run_rules(db, patient.id)
    return {"id": l.id, "status": l.status}


@router.get("/findings")
def findings(user: User = Depends(require_perm("findings:read_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    rows = db.execute(select(Finding).where(Finding.patient_id == patient.id).order_by(Finding.created_at.desc())).scalars().all()
    return [{"id": f.id, "kind": f.kind, "message": f.message, "event_ids": f.event_ids, "status": f.status} for f in rows]


class FindingAction(BaseModel):
    status: str = Field(pattern="^(open|dismissed)$")


@router.patch("/findings/{fid}")
def set_finding(fid: int, body: FindingAction, user: User = Depends(require_perm("findings:read_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    f = db.get(Finding, fid)
    if not f or f.patient_id != patient.id:
        raise HTTPException(404, "Finding not found")
    f.status = body.status
    db.commit()
    audit.log(db, "finding." + body.status, user, "finding", f.id, patient.id)
    return {"id": f.id, "status": f.status}


@router.get("/labs/compare")
def labs_compare(code: str = None, user: User = Depends(require_perm("compare:read_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    """Numeric comparison only (previous vs latest). No interpretation is attached for patients."""
    return compare_all(db, patient.id, code)


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=500)


@router.post("/ask")
def ask(body: AskIn, user: User = Depends(require_perm("qa:ask_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    res = rag.ask(db, patient.id, body.question)
    audit.log(db, "qa.ask", user, "patient", patient.id, patient.id, {"grounded": res["grounded"], "method": res["method"]})
    return res


@router.get("/summary")
def my_summary(user: User = Depends(require_perm("summary:read_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    return summary.build_summary(db, patient)


@router.get("/audit/me")
def my_audit(limit: int = 100, user: User = Depends(require_perm("access:history_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    rows = db.execute(select(AuditLog).where(AuditLog.patient_id == patient.id).order_by(AuditLog.id.desc()).limit(min(limit, 500))).scalars().all()
    return [{"id": r.id, "ts": r.ts, "action": r.action, "actor_role": r.actor_role, "actor_id": r.actor_id, "target_type": r.target_type, "target_id": r.target_id} for r in rows]
