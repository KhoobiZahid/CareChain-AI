"""Recompute status of a (possibly user-corrected) lab field. Server-side, deterministic."""
from __future__ import annotations

from . import catalog as C


def recompute(data: dict, sex=None) -> dict:
    d = dict(data)
    v = d.get("value")
    if v is None:
        d["status"], d["critical"] = "UNKNOWN", False
        return d
    lo, hi = d.get("ref_low"), d.get("ref_high")
    code = d.get("test_code")
    entry = C.by_code().get(code) if code else None
    unit_norm = C.canon_unit(C.norm_unit(d["unit"]))[0] if d.get("unit") else None
    canon, ok = (C.convert_to_canonical(entry, float(v), unit_norm) if entry else (None, False))
    d["canonical_value"] = canon if ok else None
    if lo is not None or hi is not None:
        if d.get("ref_source") != "catalog_fallback":
            d["ref_source"] = d.get("ref_source") or "report"
        d["status"] = "LOW" if (lo is not None and v < lo) else "HIGH" if (hi is not None and v > hi) else "NORMAL"
    elif entry and ok:
        rng, _ = C.fallback_range(entry, sex)
        if rng:
            d["ref_low"], d["ref_high"], d["ref_source"] = rng[0], rng[1], "catalog_fallback"
            d["status"] = "LOW" if canon < rng[0] else "HIGH" if canon > rng[1] else "NORMAL"
        else:
            d["status"] = "UNKNOWN"
    else:
        d["status"] = "UNKNOWN"
    crit = entry.get("critical") if entry else None
    d["critical"] = bool(crit and ok and (canon <= crit[0] or canon >= crit[1]) and entry["plausible"][0] <= canon <= entry["plausible"][1])
    return d
