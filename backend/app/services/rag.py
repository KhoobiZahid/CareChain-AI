"""Ask Your Records: retrieval-grounded answers over ONE patient's own records.

Deterministic structured answers for common questions (latest value, history,
medications, follow-up); TF-IDF retrieval over verified observations, events
and reviewed document text otherwise. If nothing supports the question the
answer says so. Diagnosis/treatment questions are declined. An LLM (optional)
may only rephrase retrieved excerpts.
"""
from __future__ import annotations

import re

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..labs import catalog as C
from ..models import Document, DocumentPage, Event, LabObservation
from . import llm
from .compare import compare_all

NO_SUPPORT = "No supporting record found for this question in the records available to me."
MEDICAL_ADVICE = re.compile(r"\b(do i have|diagnos\w*|what (?:disease|condition)|should i (?:take|stop|start)|how (?:much|many) (?:should|do) i take|treat\w*|cure|prescribe|dose|dosage|is it serious|will i (?:die|recover))\b", re.I)
THRESHOLD = 0.12


def _chunks(db: Session, patient_id: int):
    ch = []
    for o in db.execute(select(LabObservation).where(LabObservation.patient_id == patient_id)).scalars():
        when = o.observed_on.isoformat() if o.observed_on else "undated"
        ch.append({"text": f"Lab result {o.name}: {o.value} {o.unit or ''} on {when}. Status {o.status}. Reference range {o.ref_low}-{o.ref_high}.",
                   "doc": o.document_id, "page": None, "kind": "lab_result"})
    for e in db.execute(select(Event).where(Event.patient_id == patient_id)).scalars():
        ch.append({"text": f"{e.type.replace('_', ' ')} on {e.event_date or 'undated'}: {e.title}. {e.data}", "doc": e.document_id, "page": None, "kind": "event", "event": e.id})
    q = select(DocumentPage, Document).join(Document, Document.id == DocumentPage.document_id).where(Document.patient_id == patient_id, Document.status == "reviewed")
    for p, d in db.execute(q).all():
        lines = [x for x in p.text.split("\n") if x.strip()]
        for i in range(0, len(lines), 6):
            ch.append({"text": " ".join(lines[i:i + 6]), "doc": d.id, "page": p.page_no, "kind": "document_text"})
    return ch


def _find_test(question: str):
    for alias, e, rx in C.alias_table():
        if len(alias) >= 3 and re.search(r"\b" + re.escape(alias) + r"\b", question, re.I):
            return e
    return None


def ask(db: Session, patient_id: int, question: str, top_k: int = 4) -> dict:
    qn = question.strip()
    if not qn:
        return {"answer": "Please type a question.", "sources": [], "grounded": False, "method": "none"}
    if MEDICAL_ADVICE.search(qn):
        return {"answer": "I can show what your records say, but I can't diagnose conditions or advise on treatment or doses. Please ask your doctor. "
                          "You can ask things like 'what was my latest hemoglobin?' or 'what medicines were prescribed?'",
                "sources": [], "grounded": False, "method": "declined_medical_advice"}
    ql = qn.lower()
    # ---- structured answers
    test = _find_test(qn)
    if test and re.search(r"latest|last|recent|current|most recent|what (?:is|was)|history|trend|all", ql):
        items = compare_all(db, patient_id, test["code"])
        if items:
            it = items[0]
            if re.search(r"history|trend|all|over time", ql) and len(it["series"]) > 1:
                txt = "; ".join(f"{s['date']}: {s['value']} {s['unit'] or ''} ({s['status']})" for s in it["series"])
                ans = f"Your recorded {it['name']} results: {txt}."
            else:
                s = it["latest"]
                ans = f"Your latest {it['name']} was {s['value']} {s['unit'] or ''} on {s['date']} ({s['status']} compared with the report's reference range {s['ref_low']}-{s['ref_high']})."
                if it["change"] and "absolute" in it["change"]:
                    ans += f" Previous value: {it['previous']['value']} on {it['previous']['date']} ({it['change']['direction']} by {abs(it['change']['absolute'])})."
            srcs = [{"document_id": s["document_id"], "page": None, "snippet": f"{it['name']} {s['value']} {s['unit'] or ''} ({s['date']})"} for s in it["series"][-3:]]
            return {"answer": ans, "sources": srcs, "grounded": True, "method": "structured_lab"}
        return {"answer": f"No {test['name']} result was found in your confirmed records.", "sources": [], "grounded": False, "method": "structured_lab"}
    if re.search(r"medic|prescri|tablet|drug", ql):
        ev = db.execute(select(Event).where(Event.patient_id == patient_id, Event.type == "prescription").order_by(Event.event_date.desc())).scalars().all()
        if not ev:
            return {"answer": NO_SUPPORT, "sources": [], "grounded": False, "method": "structured_meds"}
        e = ev[0]
        meds = "; ".join(" ".join(str(m.get(k) or "") for k in ("form", "name", "strength", "frequency", "duration")).strip() for m in e.data.get("medications", []))
        return {"answer": f"Your most recent prescription ({e.event_date or 'undated'}) lists: {meds}.", "grounded": True, "method": "structured_meds",
                "sources": [{"document_id": e.document_id, "page": None, "snippet": e.title}]}
    if re.search(r"follow[\s-]?up|next visit|review date", ql):
        ev = db.execute(select(Event).where(Event.patient_id == patient_id, Event.type == "follow_up").order_by(Event.event_date.desc())).scalars().all()
        if ev:
            e = ev[0]
            return {"answer": f"Follow-up noted: {e.data.get('text')}" + (f" (about {e.event_date})" if e.event_date else "") + ".", "grounded": True,
                    "method": "structured_followup", "sources": [{"document_id": e.document_id, "page": None, "snippet": e.title}]}
        return {"answer": NO_SUPPORT, "sources": [], "grounded": False, "method": "structured_followup"}
    # ---- retrieval
    ch = _chunks(db, patient_id)
    if not ch:
        return {"answer": NO_SUPPORT, "sources": [], "grounded": False, "method": "retrieval"}
    vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english")
    try:
        m = vec.fit_transform([c["text"] for c in ch] + [qn])
    except ValueError:
        return {"answer": NO_SUPPORT, "sources": [], "grounded": False, "method": "retrieval"}
    sims = cosine_similarity(m[-1], m[:-1]).ravel()
    order = sims.argsort()[::-1][:top_k]
    hits = [(ch[i], float(sims[i])) for i in order if sims[i] >= THRESHOLD]
    if not hits:
        return {"answer": NO_SUPPORT, "sources": [], "grounded": False, "method": "retrieval"}
    srcs = [{"document_id": c["doc"], "page": c["page"], "snippet": c["text"][:240], "score": round(s, 3)} for c, s in hits]
    answer = "Here is what your records say that relates to your question:\n" + "\n".join(f"- {s['snippet']}" for s in srcs)
    method = "retrieval_extractive"
    if llm.available():
        try:
            answer = llm.complete("Answer ONLY from the provided record excerpts. If they do not answer the question say so. Never diagnose or advise treatment.",
                                  "Question: " + qn + "\nExcerpts:\n" + "\n".join(s["snippet"] for s in srcs))
            method = "retrieval_llm"
        except Exception:
            pass
    return {"answer": answer, "sources": srcs, "grounded": True, "method": method}
