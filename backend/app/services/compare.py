"""Lab comparison: previous vs latest, differences, trend. NO interpretation."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import LabObservation, Document


def _val(o):
    return o.canonical_value if o.canonical_value is not None else o.value


def compare_all(db: Session, patient_id: int, code: str = None) -> list:
    q = select(LabObservation, Document).join(Document, Document.id == LabObservation.document_id).where(
        LabObservation.patient_id == patient_id, LabObservation.value.isnot(None))
    if code:
        q = q.where(LabObservation.test_code == code)
    rows = db.execute(q).all()
    groups = {}
    for o, d in rows:
        key = o.test_code or o.name
        when = o.observed_on or d.uploaded_at.date()
        groups.setdefault(key, []).append((when, o, o.observed_on is None))
    out = []
    for key, lst in groups.items():
        lst.sort(key=lambda t: (t[0], t[1].id))
        series = [{"date": w.isoformat(), "value": o.value, "unit": o.unit, "status": o.status, "ref_low": o.ref_low,
                   "ref_high": o.ref_high, "document_id": o.document_id, "date_missing": miss} for (w, o, miss) in lst]
        item = {"test_code": lst[-1][1].test_code, "name": lst[-1][1].name, "series": series, "latest": series[-1], "previous": None, "change": None}
        if len(lst) >= 2:
            (_, a, _), (_, b, _) = lst[-2], lst[-1]
            item["previous"] = series[-2]
            same_unit = (a.unit or "").lower() == (b.unit or "").lower()
            va, vb = (_val(a), _val(b)) if (a.canonical_value is not None and b.canonical_value is not None) else (a.value, b.value)
            if same_unit or (a.canonical_value is not None and b.canonical_value is not None):
                diff = vb - va
                item["change"] = {"absolute": round(diff, 4), "percent": round(100 * diff / va, 2) if va else None,
                                  "direction": "up" if diff > 0 else "down" if diff < 0 else "unchanged",
                                  "status_change": f"{a.status} -> {b.status}" if a.status != b.status else f"{b.status} (unchanged)"}
            else:
                item["change"] = {"error": "units differ and cannot be converted; values not compared"}
        out.append(item)
    out.sort(key=lambda i: i["name"])
    return out
