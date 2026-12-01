"""Document ingestion: store original, run OCR pipeline, persist pages and reviewable fields."""
from __future__ import annotations

import datetime as dt
import hashlib
import tempfile
from pathlib import Path

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..labs import status as lab_status
from ..models import Document, DocumentPage, ExtractedField, Patient, User, now
from ..ocr import process_document
from ..ocr.pipeline import identify
from ..storage import get_storage
from . import audit, notify
from .patients import patient_context

MIME = {"pdf": "application/pdf", "image": "image/*", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def _date(h: dict, key: str):
    v = (h.get(key) or {}).get("iso")
    try:
        return dt.date.fromisoformat(v) if v else None
    except ValueError:
        return None


def create_document(db: Session, patient: Patient, user: User, filename: str, data: bytes) -> Document:
    s = get_settings()
    if len(data) > s.max_upload_mb * 1024 * 1024:
        raise ValueError(f"File exceeds {s.max_upload_mb} MB limit")
    kind = identify(data, filename)
    if kind not in ("pdf", "image", "docx"):
        raise ValueError("Unsupported file type. Upload PDF, image (JPG/PNG/TIFF/BMP/WEBP) or DOCX.")
    safe = Path(filename).name[:200] or "upload"
    key = get_storage().save(data, suffix=Path(safe).suffix.lower()[:8])
    doc = Document(patient_id=patient.id, filename=safe, mime=MIME[kind], storage_key=key, sha256=hashlib.sha256(data).hexdigest(),
                   size_bytes=len(data), status="processing")
    db.add(doc)
    db.commit()
    audit.log(db, "document.upload", user, "document", doc.id, patient.id, {"sha256": doc.sha256, "size": doc.size_bytes})
    return doc


def run_extraction(db: Session, doc: Document, user: User, patient: Patient) -> Document:
    storage = get_storage()
    data = storage.read(doc.storage_key)
    ctx = patient_context(patient)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            res = process_document(data, filename=doc.filename, sex_hint=ctx["sex"], preview_dir=tmp, dpi=get_settings().ocr_dpi)
            doc.preview_prefix = f"previews/{doc.id}"
            for f in sorted(Path(tmp).glob("page_*.jpg")):
                storage.save_named(f"{doc.preview_prefix}/{f.name}", f.read_bytes())
    except Exception as e:  # pipeline itself never raises for bad files, this is a safety net
        doc.status, doc.errors = "failed", [f"Processing failed: {type(e).__name__}: {e}"]
        db.commit()
        audit.log(db, "document.ocr_failed", user, "document", doc.id, patient.id, {"error": str(e)[:200]})
        return doc
    for old in list(doc.pages):
        db.delete(old)
    db.query(ExtractedField).filter(ExtractedField.document_id == doc.id).delete()
    db.flush()
    doc.source_kind, doc.doc_type, doc.page_count = res["kind"], res["doc_type"], res["page_count"]
    doc.overall_confidence, doc.extracted_text = res["overall_confidence"], res["full_text"]
    doc.header_json, doc.warnings, doc.errors = res["header"], list(res["warnings"]), list(res["errors"])
    doc.document_date = _date(res["header"], "collection_date") or _date(res["header"], "report_date") or _date(res["header"], "document_date")
    # identity cross-check against the account holder (never silently accepted)
    nm = (res["header"].get("patient_name") or {}).get("value")
    if nm and fuzz.token_set_ratio(nm.lower(), patient.user.full_name.lower()) < 70:
        doc.warnings.append(f"Patient name on the document ('{nm}') does not match the account holder; confirm this document belongs to this patient.")
    sx = (res["header"].get("sex") or {}).get("value")
    if sx and patient.sex and sx != patient.sex:
        doc.warnings.append(f"Sex on the document ({sx}) differs from the patient profile ({patient.sex}).")
    for p in res["pages"]:
        db.add(DocumentPage(document_id=doc.id, page_no=p["page_no"], method=p["method"], engine=p["engine"], text=p["text"],
                            confidence=p["confidence"], warnings=p["warnings"], width=p["width"], height=p["height"],
                            layout_json={"words": p.get("words", []), "lines": p["lines"], "tables": p["tables"], "preprocessing": p["preprocessing"]}))
    for r in res["lab_results"]:
        db.add(ExtractedField(document_id=doc.id, kind="lab", page=r["page"], data=r, original=r, confidence=r["confidence"],
                              confidence_level=r["confidence_level"]))
    for m in res["medications"]:
        db.add(ExtractedField(document_id=doc.id, kind="medication", page=m["page"], data=m, original=m, confidence=m["confidence"],
                              confidence_level=m["confidence_level"]))
    for t in res["tests_ordered"]:
        lvl = "high" if t["confidence"] >= 0.9 else "medium" if t["confidence"] >= 0.7 else "low"
        db.add(ExtractedField(document_id=doc.id, kind="test_order", page=t["page"], data=t, original=t, confidence=t["confidence"], confidence_level=lvl))
    fu = res["consultation"].get("follow_up")
    if fu:
        lvl = "high" if fu["confidence"] >= 0.9 else "medium"
        db.add(ExtractedField(document_id=doc.id, kind="followup", page=fu["page"], data=fu, original=fu, confidence=fu["confidence"], confidence_level=lvl))
    consult = {k: v for k, v in res["consultation"].items() if k != "follow_up"}
    if consult:
        db.add(ExtractedField(document_id=doc.id, kind="consult_note", page=1, data=consult, original=consult, confidence=0.9, confidence_level="medium"))
    has_fields = (len(res["lab_results"]) + len(res["medications"]) + len(res["tests_ordered"]) + (1 if fu else 0) + (1 if consult else 0)) > 0
    doc.status = "failed" if res["errors"] else ("needs_review" if has_fields or res["needs_review"] else "needs_review")
    db.commit()
    if doc.status == "failed":
        notify.notify(db, patient.user_id, "document_failed", "Document could not be processed",
                      "A document you uploaded could not be read. Open Records to retry or upload a clearer copy.", {"document_id": doc.id})
    else:
        notify.notify(db, patient.user_id, "document_ready", "Document ready for review",
                      "A document was processed. Please check the extracted values against the original and confirm them.", {"document_id": doc.id})
    audit.log(db, "document.ocr_completed", user, "document", doc.id, patient.id,
              {"kind": res["kind"], "doc_type": res["doc_type"], "pages": res["page_count"], "lab_rows": len(res["lab_results"]),
               "confidence": res["overall_confidence"], "status": doc.status})
    return doc


def apply_review(db: Session, field: ExtractedField, action: str, new_data: dict, user: User, patient: Patient):
    """accept | edit | reject. `original` is never overwritten."""
    from ..models import LabObservation
    from sqlalchemy import delete
    if action == "reject":
        field.review_status = "rejected"
        db.execute(delete(LabObservation).where(LabObservation.field_id == field.id))
    elif action in ("accept", "edit"):
        if action == "edit":
            merged = dict(field.data)
            allowed = {"value", "unit", "ref_low", "ref_high", "name", "name_raw", "test_code", "printed_flag", "text", "strength",
                       "frequency", "duration", "form", "raw", "panel", "iso", "interval"}
            for k, v in new_data.items():
                if k in allowed:
                    merged[k] = v
            if field.kind == "lab":
                if merged.get("ref_low") is not None or merged.get("ref_high") is not None:
                    merged["ref_source"] = "report"
                merged = lab_status.recompute(merged, patient.sex)
                merged["value_raw"] = str(merged.get("value")) if merged.get("value") is not None else merged.get("value_raw")
                merged["issues"] = [i for i in merged.get("issues", []) if "verify" not in i] + ["manually corrected by user"]
            field.data = merged
        field.review_status = "accepted" if action == "accept" else "edited"
        if field.kind == "lab":
            d = field.data
            doc = db.get(Document, field.document_id)
            obs = db.execute(select(LabObservation).where(LabObservation.field_id == field.id)).scalar_one_or_none()
            if obs is None:
                obs = LabObservation(patient_id=patient.id, document_id=field.document_id, field_id=field.id, name=d["name"])
                db.add(obs)
            obs.test_code, obs.name, obs.value, obs.unit = d.get("test_code"), d["name"], d.get("value"), d.get("unit")
            obs.canonical_value, obs.ref_low, obs.ref_high = d.get("canonical_value"), d.get("ref_low"), d.get("ref_high")
            obs.ref_source, obs.status, obs.critical = d.get("ref_source"), d.get("status", "UNKNOWN"), bool(d.get("critical"))
            obs.observed_on = doc.document_date
            obs.verified = True
    else:
        raise ValueError("action must be accept, edit or reject")
    field.reviewed_by, field.reviewed_at = user.id, now()
    db.flush()
    audit.log(db, f"field.{action}", user, "extracted_field", field.id, patient.id,
              {"document_id": field.document_id, "kind": field.kind, "from": field.original.get("value_raw", None) if field.kind == "lab" else None,
               "to": field.data.get("value") if field.kind == "lab" else None}, commit=False)
    doc = db.get(Document, field.document_id)
    pending = db.query(ExtractedField).filter(ExtractedField.document_id == doc.id, ExtractedField.review_status == "pending").count()
    if pending == 0 and doc.status in ("needs_review", "processing"):
        doc.status, doc.reviewed_at = "reviewed", now()
        audit.log(db, "document.review_complete", user, "document", doc.id, patient.id, {}, commit=False)
    elif pending > 0 and doc.status == "reviewed":
        doc.status, doc.reviewed_at = "needs_review", None
    db.commit()
    return field, pending == 0
