"""Care Chain: events built from REVIEWED documents, proposed links, rule-based findings.

Links are PROPOSALS (status 'proposed') computed from dates and test panels;
the patient can confirm or reject them. Findings are worded as 'potential'
and are never treated as proof of a record error.
"""
from __future__ import annotations

import datetime as dt
import hashlib

from sqlalchemy import select, delete
from sqlalchemy.orm import Session

from ..models import Document, Event, EventLink, ExtractedField, Finding, LabObservation, Patient
from . import notify
from ..labs import doc_info

ORDER_WINDOW_DAYS = 60
RX_WINDOW_DAYS = 45
MISSING_AFTER_DAYS = 14


def _d(v):
    try:
        return dt.date.fromisoformat(v) if v else None
    except (TypeError, ValueError):
        return None


def rebuild_events_for_document(db: Session, doc: Document, patient: Patient):
    """(Re)create events for one document from accepted/edited fields only."""
    db.execute(delete(Event).where(Event.document_id == doc.id))
    db.flush()
    fields = db.execute(select(ExtractedField).where(ExtractedField.document_id == doc.id,
                                                       ExtractedField.review_status.in_(["accepted", "edited"]))).scalars().all()
    if not fields:
        return
    date = doc.document_date
    kinds = {}
    for f in fields:
        kinds.setdefault(f.kind, []).append(f)
    base = dict(patient_id=patient.id, document_id=doc.id, verified=True)
    if doc.doc_type == "lab_report" and "lab" in kinds:
        labs = [f.data for f in kinds["lab"]]
        panels = doc_info.infer_panels(labs, [])
        abn = [x["name"] for x in labs if x.get("status") in ("LOW", "HIGH")]
        db.add(Event(type="lab_report", event_date=date, title="Lab report: " + (", ".join(panels) or "laboratory results"),
                     data={"panels": panels, "tests": len(labs), "abnormal": abn}, **base))
    if "consult_note" in kinds or (doc.doc_type == "consultation_note"):
        c = kinds["consult_note"][0].data if "consult_note" in kinds else {}
        db.add(Event(type="consultation", event_date=date, title="Consultation" + (": " + c["diagnosis"]["text"][:60] if c.get("diagnosis") else ""),
                     data={k: (v.get("text") if isinstance(v, dict) else v) for k, v in c.items()}, **base))
    for f in kinds.get("test_order", []):
        t = f.data
        db.add(Event(type="test_order", event_date=date, title="Test ordered: " + t.get("raw", ""),
                     data={"test": t.get("raw"), "panel": t.get("panel")}, **base))
    if "medication" in kinds:
        meds = [{k: m.data.get(k) for k in ("name", "strength", "frequency", "duration", "form")} for m in kinds["medication"]]
        db.add(Event(type="prescription", event_date=date, title="Prescription: " + ", ".join(m["name"] for m in meds if m["name"])[:100],
                     data={"medications": meds}, **base))
    for f in kinds.get("followup", []):
        fu = f.data
        fdate = _d(fu.get("iso"))
        if not fdate and date and fu.get("interval"):
            n, u = fu["interval"]["n"], fu["interval"]["unit"]
            fdate = date + dt.timedelta(days={"day": 1, "week": 7, "month": 30}[u] * n)
        db.add(Event(type="follow_up", event_date=fdate, title="Follow-up: " + fu.get("text", "")[:80], data={"text": fu.get("text"), "derived_from_interval": not fu.get("iso")}, **base))
    db.flush()


def rebuild_links(db: Session, patient_id: int):
    keep = db.execute(select(EventLink).where(EventLink.patient_id == patient_id, EventLink.status != "proposed")).scalars().all()
    decided = {(l.from_event, l.to_event, l.relation) for l in keep}
    db.execute(delete(EventLink).where(EventLink.patient_id == patient_id, EventLink.status == "proposed"))
    ev = db.execute(select(Event).where(Event.patient_id == patient_id)).scalars().all()
    by_type = lambda t: sorted([e for e in ev if e.type == t], key=lambda e: e.event_date or dt.date.max)

    def add(a, b, rel, score, basis):
        if (a.id, b.id, rel) in decided:
            return
        db.add(EventLink(patient_id=patient_id, from_event=a.id, to_event=b.id, relation=rel, score=round(score, 2), basis=basis))

    consults, orders, labs, rxs, fus = by_type("consultation"), by_type("test_order"), by_type("lab_report"), by_type("prescription"), by_type("follow_up")
    for o in orders:  # consultation -> test order (same document)
        for c in consults:
            if c.document_id == o.document_id:
                add(c, o, "ordered", 1.0, "same document")
    for o in orders:  # test order -> lab report (panel match, date window)
        for l in labs:
            if not o.event_date or not l.event_date:
                continue
            gap = (l.event_date - o.event_date).days
            if 0 <= gap <= ORDER_WINDOW_DAYS and o.data.get("panel") and o.data["panel"] in (l.data.get("panels") or []):
                add(o, l, "fulfilled_by", 1.0 - gap / (2 * ORDER_WINDOW_DAYS), f"panel {o.data['panel']} matched, {gap} day(s) after order")
    for l in labs:  # lab report -> prescription
        for r in rxs:
            if l.event_date and r.event_date and 0 <= (r.event_date - l.event_date).days <= RX_WINDOW_DAYS:
                add(l, r, "followed_by", 0.6, f"prescription {(r.event_date - l.event_date).days} day(s) after report")
    for r in rxs:  # prescription -> follow-up (same doc) ; else nearest later follow-up
        for f in fus:
            if f.document_id == r.document_id:
                add(r, f, "follow_up", 1.0, "same document")
    for c in consults:
        for f in fus:
            if f.document_id == c.document_id:
                add(c, f, "follow_up", 1.0, "same document")
    db.flush()


def _fp(*parts) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:32]


def run_rules(db: Session, patient_id: int, today: dt.date = None):
    today = today or dt.date.today()
    ev = db.execute(select(Event).where(Event.patient_id == patient_id)).scalars().all()
    links = db.execute(select(EventLink).where(EventLink.patient_id == patient_id, EventLink.status != "rejected")).scalars().all()
    linked_from = {(l.from_event, l.relation) for l in links}
    new = {}

    def add(kind, msg, eids, fp):
        new[fp] = (kind, msg, eids)

    labs = [e for e in ev if e.type == "lab_report"]
    for o in [e for e in ev if e.type == "test_order"]:
        if (o.id, "fulfilled_by") in linked_from or not o.event_date:
            continue
        panel = o.data.get("panel")
        later = [l for l in labs if l.event_date and l.event_date >= o.event_date and (l.event_date - o.event_date).days <= ORDER_WINDOW_DAYS]
        siblings_done = any((x.id, "fulfilled_by") in linked_from for x in ev if x.type == "test_order" and x.document_id == o.document_id and x.id != o.id)
        if later and panel and not siblings_done:
            have = sorted({p for l in later for p in (l.data.get("panels") or [])})
            add("test_report_mismatch", f"Potential mismatch: '{o.data.get('test')}' was ordered on {o.event_date} but the lab report(s) received afterwards cover {', '.join(have) or 'other tests'}. Verify the correct report was uploaded.",
                [o.id] + [l.id for l in later], _fp("mismatch", o.id))
        elif (today - o.event_date).days > MISSING_AFTER_DAYS:
            add("missing_link", f"Potential missing record: no lab report found for the test ordered on {o.event_date} ('{o.data.get('test')}').", [o.id], _fp("missing", o.id))
    for r in [e for e in ev if e.type == "prescription"]:
        near_consult = [c for c in ev if c.type == "consultation" and c.event_date and r.event_date and 0 <= (r.event_date - c.event_date).days <= 30]
        if not near_consult:
            add("missing_link", f"Potential missing record: prescription dated {r.event_date} has no consultation note within the preceding 30 days.", [r.id], _fp("norx", r.id))
    obs = db.execute(select(LabObservation).where(LabObservation.patient_id == patient_id, LabObservation.value.isnot(None))).scalars().all()
    groups = {}
    for o in obs:
        if o.test_code and o.observed_on:
            groups.setdefault((o.test_code, o.observed_on), []).append(o)
    for (code, day), lst in groups.items():
        docs = {o.document_id for o in lst}
        if len(docs) > 1:
            vals = [(o.canonical_value if o.canonical_value is not None else o.value) for o in lst]
            lo, hi = min(vals), max(vals)
            if hi > 0 and (hi - lo) / hi > 0.05:
                add("potential_contradiction", f"Potential contradiction: {lst[0].name} on {day} differs between documents ({', '.join(f'{o.value} {o.unit or ''} in document {o.document_id}' for o in lst)}).",
                    [], _fp("contra", code, day, tuple(sorted(docs))))
    existing = {f.fingerprint: f for f in db.execute(select(Finding).where(Finding.patient_id == patient_id)).scalars().all()}
    created = 0
    for fp, (kind, msg, eids) in new.items():
        if fp in existing:
            if existing[fp].status == "resolved":
                existing[fp].status = "open"
            continue
        db.add(Finding(patient_id=patient_id, kind=kind, message=msg, event_ids=eids, fingerprint=fp))
        created += 1
    for fp, f in existing.items():  # auto-resolve findings whose cause disappeared
        if fp not in new and f.status == "open":
            f.status = "resolved"
    db.commit()
    if created:
        pat = db.get(Patient, patient_id)
        notify.notify(db, pat.user_id, "finding", "Possible issue in your records",
                      f"CareChain found {created} possible issue(s) in your records (for example a missing report). Open Care chain to review; these are not proof of an error.",
                      {"count": created})


def refresh_patient_chain(db: Session, patient: Patient):
    docs = db.execute(select(Document).where(Document.patient_id == patient.id)).scalars().all()
    for d in docs:
        if d.status in ("reviewed", "needs_review"):
            rebuild_events_for_document(db, d, patient)
    rebuild_links(db, patient.id)
    db.commit()
    run_rules(db, patient.id)
