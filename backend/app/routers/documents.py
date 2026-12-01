from __future__ import annotations

import hashlib
import re

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db, session
from ..deps import current_patient, require_perm
from ..models import Document, DocumentPage, ExtractedField, LabObservation, Patient, User
from ..services import audit, chain, ingest
from ..storage import get_storage

router = APIRouter(tags=["documents"])


def content_disposition(name: str) -> str:
    """Header-safe download name (no quotes/newlines; RFC 5987 UTF-8 form for non-ASCII)."""
    from urllib.parse import quote
    safe = re.sub(r"[^A-Za-z0-9._ -]", "_", name)[:120] or "document"
    return f"attachment; filename=\"{safe}\"; filename*=UTF-8''{quote(name[:120])}"


def doc_out(d: Document, full: bool = False) -> dict:
    out = {"id": d.id, "filename": d.filename, "status": d.status, "doc_type": d.doc_type, "source_kind": d.source_kind,
           "page_count": d.page_count, "overall_confidence": d.overall_confidence, "document_date": d.document_date.isoformat() if d.document_date else None,
           "uploaded_at": d.uploaded_at.isoformat(), "reviewed_at": d.reviewed_at.isoformat() if d.reviewed_at else None,
           "sha256": d.sha256, "size_bytes": d.size_bytes, "warnings": d.warnings or [], "errors": d.errors or []}
    if full:
        out["header"] = d.header_json or {}
        out["extracted_text"] = d.extracted_text
    return out


def field_out(f: ExtractedField) -> dict:
    return {"id": f.id, "kind": f.kind, "page": f.page, "data": f.data, "original": f.original, "confidence": f.confidence,
            "confidence_level": f.confidence_level, "review_status": f.review_status}


def pages_out(db: Session, d: Document) -> list:
    rows = db.execute(select(DocumentPage).where(DocumentPage.document_id == d.id).order_by(DocumentPage.page_no)).scalars().all()
    return [{"page_no": p.page_no, "method": p.method, "engine": p.engine, "text": p.text, "confidence": p.confidence, "warnings": p.warnings or [],
             "width": p.width, "height": p.height, "tables": (p.layout_json or {}).get("tables", []),
             "preprocessing": (p.layout_json or {}).get("preprocessing", {}), "words": (p.layout_json or {}).get("words", [])} for p in rows]


def own_doc(db: Session, patient: Patient, doc_id: int) -> Document:
    d = db.get(Document, doc_id)
    if not d or d.patient_id != patient.id:
        raise HTTPException(404, "Document not found")  # same answer for 'not yours' and 'missing'
    return d


def process_in_background(doc_id: int, user_id: int):
    db = session()
    try:
        doc = db.get(Document, doc_id)
        user = db.get(User, user_id)
        patient = db.get(Patient, doc.patient_id)
        ingest.run_extraction(db, doc, user, patient)
    finally:
        db.close()


@router.post("/documents", status_code=202)
async def upload(background: BackgroundTasks, file: UploadFile = File(...), user: User = Depends(require_perm("document:upload")),
                 patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    from ..config import get_settings
    data = await file.read(get_settings().max_upload_mb * 1024 * 1024 + 1)
    if not data:
        raise HTTPException(400, "Empty file")
    try:
        doc = ingest.create_document(db, patient, user, file.filename or "upload", data)
    except ValueError as e:
        raise HTTPException(415 if "Unsupported" in str(e) else 413, str(e))
    background.add_task(process_in_background, doc.id, user.id)
    return doc_out(doc)


@router.get("/documents")
def list_documents(patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    rows = db.execute(select(Document).where(Document.patient_id == patient.id).order_by(Document.uploaded_at.desc())).scalars().all()
    return [doc_out(d) for d in rows]


@router.get("/documents/{doc_id}")
def get_document(doc_id: int, patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    d = own_doc(db, patient, doc_id)
    out = doc_out(d, full=True)
    fields = db.execute(select(ExtractedField).where(ExtractedField.document_id == d.id).order_by(ExtractedField.id)).scalars().all()
    out["fields"] = [field_out(f) for f in fields]
    out["pending_fields"] = sum(1 for f in fields if f.review_status == "pending")
    return out


@router.get("/documents/{doc_id}/pages")
def get_pages(doc_id: int, patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    return pages_out(db, own_doc(db, patient, doc_id))


@router.get("/documents/{doc_id}/file")
def get_file(doc_id: int, user: User = Depends(require_perm("document:read_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    d = own_doc(db, patient, doc_id)
    audit.log(db, "document.download", user, "document", d.id, patient.id)
    return Response(get_storage().read(d.storage_key), media_type=d.mime, headers={"Content-Disposition": content_disposition(d.filename), "Cache-Control": "no-store"})


@router.get("/documents/{doc_id}/pages/{page_no}/image")
def get_page_image(doc_id: int, page_no: int, patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    d = own_doc(db, patient, doc_id)
    try:
        data = get_storage().read(f"{d.preview_prefix}/page_{page_no}.jpg")
    except (FileNotFoundError, ValueError, TypeError):
        raise HTTPException(404, "Preview not available")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


class FieldAction(BaseModel):
    action: str  # accept | edit | reject
    data: dict = {}


@router.patch("/fields/{field_id}")
def review_field(field_id: int, body: FieldAction, user: User = Depends(require_perm("document:review_own")),
                 patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    f = db.get(ExtractedField, field_id)
    if not f:
        raise HTTPException(404, "Field not found")
    doc = own_doc(db, patient, f.document_id)
    try:
        f, complete = ingest.apply_review(db, f, body.action, body.data, user, patient)
    except ValueError as e:
        raise HTTPException(422, str(e))
    chain.refresh_patient_chain(db, patient)
    return {"field": field_out(f), "document_status": db.get(Document, doc.id).status}


@router.post("/documents/{doc_id}/confirm-high-confidence")
def confirm_high(doc_id: int, user: User = Depends(require_perm("document:review_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    d = own_doc(db, patient, doc_id)
    fields = db.execute(select(ExtractedField).where(ExtractedField.document_id == d.id, ExtractedField.review_status == "pending",
                                                       ExtractedField.confidence_level == "high")).scalars().all()
    n = 0
    for f in fields:
        if f.data.get("alternatives"):  # never auto-confirm a disputed reading
            continue
        ingest.apply_review(db, f, "accept", {}, user, patient)
        n += 1
    chain.refresh_patient_chain(db, patient)
    return {"confirmed": n, "pending": db.query(ExtractedField).filter(ExtractedField.document_id == d.id, ExtractedField.review_status == "pending").count()}


@router.post("/documents/{doc_id}/reprocess", status_code=202)
def reprocess(doc_id: int, background: BackgroundTasks, user: User = Depends(require_perm("document:upload")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    d = own_doc(db, patient, doc_id)
    db.query(LabObservation).filter(LabObservation.document_id == d.id).delete()
    d.status = "processing"
    db.commit()
    audit.log(db, "document.reprocess", user, "document", d.id, patient.id)
    background.add_task(process_in_background, d.id, user.id)
    return doc_out(d)


@router.get("/documents/{doc_id}/verify-integrity")
def verify_integrity(doc_id: int, user: User = Depends(require_perm("document:read_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    """Recompute SHA-256 of the stored original and compare with the hash recorded at upload."""
    d = own_doc(db, patient, doc_id)
    actual = hashlib.sha256(get_storage().read(d.storage_key)).hexdigest()
    ok = actual == d.sha256
    audit.log(db, "document.integrity_check", user, "document", d.id, patient.id, {"match": ok})
    return {"document_id": d.id, "recorded_sha256": d.sha256, "current_sha256": actual, "intact": ok}


@router.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: int, user: User = Depends(require_perm("document:delete_own")), patient: Patient = Depends(current_patient), db: Session = Depends(get_db)):
    d = own_doc(db, patient, doc_id)
    st = get_storage()
    st.delete(d.storage_key)
    for i in range(1, (d.page_count or 0) + 1):
        try:
            st.delete(f"{d.preview_prefix}/page_{i}.jpg")
        except Exception:
            pass
    db.delete(d)
    db.commit()
    audit.log(db, "document.deleted", user, "document", doc_id, patient.id, {"sha256": d.sha256})
    chain.refresh_patient_chain(db, patient)
    return Response(status_code=204)
