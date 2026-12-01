from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import require_perm
from ..models import AccessRequest, AccessSession, Document, Event, ExtractedField, Finding, Patient, User, now
from ..services import access as svc, audit, rag, summary
from ..services.compare import compare_all
from ..services.insights import build_insights
from ..services.patients import patient_context
from ..storage import get_storage
from .documents import content_disposition, doc_out, field_out, pages_out
from .records import event_out

router = APIRouter(prefix="/provider", tags=["provider"])


class RequestIn(BaseModel):
    patient_code: str = Field(min_length=5, max_length=20)
    message: str = Field(default="", max_length=500)


@router.post("/access-requests", status_code=201)
def request_access(body: RequestIn, user: User = Depends(require_perm("access:request")), db: Session = Depends(get_db)):
    try:
        r = svc.request_access(db, user, body.patient_code, body.message)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except LookupError:
        r = None  # unknown ID: answer exactly like success so Patient IDs cannot be enumerated
    return {"id": r.id if r else None, "status": "pending",
            "note": "If this Patient ID exists, the patient can now approve or reject your request. A Patient ID alone grants no access."}


@router.get("/access-requests")
def my_requests(user: User = Depends(require_perm("access:request")), db: Session = Depends(get_db)):
    rows = db.execute(select(AccessRequest, Patient).join(Patient, Patient.id == AccessRequest.patient_id).where(AccessRequest.provider_id == user.id)
                      .order_by(AccessRequest.requested_at.desc())).all()
    out = []
    for r, p in rows:
        s = db.execute(select(AccessSession).where(AccessSession.request_id == r.id)).scalar_one_or_none()
        out.append({"id": r.id, "patient_code": p.patient_code, "status": r.status, "requested_at": r.requested_at.isoformat(),
                    "session_expires_at": s.expires_at.isoformat() if s else None,
                    "session_active": bool(s and s.revoked_at is None and s.expires_at > now())})
    return out


def _session_patient(db: Session, user: User, code: str):
    p = db.execute(select(Patient).where(Patient.patient_code == code.upper())).scalar_one_or_none()
    s = svc.active_session(db, user, p.id) if p else None
    if not p or not s:
        # identical response for "no such patient" and "no consent": do not reveal which IDs exist
        raise HTTPException(403, "No active consent session for this patient. Request access and wait for the patient's approval.")
    return p, s


@router.get("/patients/{code}/overview")
def overview(code: str, user: User = Depends(require_perm("session:read_records")), db: Session = Depends(get_db)):
    p, s = _session_patient(db, user, code)
    audit.log(db, "record.viewed_overview", user, "patient", p.id, p.id, {"session_id": s.id})
    docs = db.execute(select(Document).where(Document.patient_id == p.id).order_by(Document.uploaded_at.desc())).scalars().all()
    ev = db.execute(select(Event).where(Event.patient_id == p.id)).scalars().all()
    ev.sort(key=lambda e: (e.event_date is None, e.event_date))
    return {"patient": {"patient_id": p.patient_code, "name": p.user.full_name, **patient_context(p)}, "session_expires_at": s.expires_at.isoformat(),
            "documents": [doc_out(d) for d in docs], "timeline": [event_out(e) for e in ev], "labs": compare_all(db, p.id),
            "summary": summary.build_summary(db, p),
            "findings": [{"id": f.id, "kind": f.kind, "message": f.message, "status": f.status} for f in db.execute(select(Finding).where(Finding.patient_id == p.id, Finding.status == "open")).scalars()]}


def _doc(db, p, doc_id):
    d = db.get(Document, doc_id)
    if not d or d.patient_id != p.id:
        raise HTTPException(404, "Document not found")
    return d


@router.get("/patients/{code}/documents/{doc_id}")
def provider_document(code: str, doc_id: int, user: User = Depends(require_perm("session:read_records")), db: Session = Depends(get_db)):
    p, s = _session_patient(db, user, code)
    d = _doc(db, p, doc_id)
    audit.log(db, "record.viewed_document", user, "document", d.id, p.id, {"session_id": s.id})
    out = doc_out(d, full=True)
    out["pages"] = pages_out(db, d)
    out["fields"] = [field_out(f) for f in db.execute(select(ExtractedField).where(ExtractedField.document_id == d.id)).scalars()]
    return out


@router.get("/patients/{code}/documents/{doc_id}/file")
def provider_file(code: str, doc_id: int, user: User = Depends(require_perm("session:read_records")), db: Session = Depends(get_db)):
    p, s = _session_patient(db, user, code)
    d = _doc(db, p, doc_id)
    audit.log(db, "record.downloaded_document", user, "document", d.id, p.id, {"session_id": s.id})
    return Response(get_storage().read(d.storage_key), media_type=d.mime, headers={"Content-Disposition": content_disposition(d.filename), "Cache-Control": "no-store"})


@router.get("/patients/{code}/documents/{doc_id}/pages/{page_no}/image")
def provider_page_image(code: str, doc_id: int, page_no: int, user: User = Depends(require_perm("session:read_records")), db: Session = Depends(get_db)):
    p, s = _session_patient(db, user, code)
    d = _doc(db, p, doc_id)
    try:
        data = get_storage().read(f"{d.preview_prefix}/page_{page_no}.jpg")
    except Exception:
        raise HTTPException(404, "Preview not available")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/patients/{code}/documents/{doc_id}/insights")
def insights(code: str, doc_id: int, user: User = Depends(require_perm("insights:read")), db: Session = Depends(get_db)):
    """AI Medical Insights: provider-only, requires an active patient-consented session."""
    p, s = _session_patient(db, user, code)
    d = _doc(db, p, doc_id)
    fields = db.execute(select(ExtractedField).where(ExtractedField.document_id == d.id, ExtractedField.kind == "lab")).scalars().all()
    rows = [{**f.data, "review_status": f.review_status, "confidence_level": f.confidence_level} for f in fields]
    pending = sum(1 for f in fields if f.review_status == "pending")
    res = build_insights(rows, patient_context(p), d.warnings, all_reviewed=(pending == 0 and len(fields) > 0))
    from ..models import Insight
    db.add(Insight(document_id=d.id, generated_for=user.id, engine=res["engine"], content=res))
    db.commit()
    audit.log(db, "insights.generated", user, "document", d.id, p.id, {"session_id": s.id, "tests": len(res["tests"])})
    return res


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=500)


@router.post("/patients/{code}/ask")
def provider_ask(code: str, body: AskIn, user: User = Depends(require_perm("session:read_records")), db: Session = Depends(get_db)):
    p, s = _session_patient(db, user, code)
    audit.log(db, "record.ask", user, "patient", p.id, p.id, {"session_id": s.id})
    return rag.ask(db, p.id, body.question)
