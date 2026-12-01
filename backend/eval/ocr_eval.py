"""OCR + lab-parsing evaluation against ground-truth JSON (synthetic samples).

Reports, per document and aggregated:
  * text token recall (ground-truth words found in the extracted text)
  * lab row recall / precision / F1 on (test, value) pairs
  * field accuracy: value, unit, reference range, status
  * SILENT errors  = wrong field presented as confidence 'high' without a dispute flag
  * FLAGGED errors = wrong field correctly marked medium/low confidence or disputed
Usage: python eval/ocr_eval.py [--dir sample_docs] [--only s01,s05] [--out eval/results]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.ocr import process_document  # noqa: E402
from app.labs import catalog as C  # noqa: E402


def nu(u):
    if not u:
        return None
    n, _ = C.canon_unit(C.norm_unit(u))
    return n.lstrip("x")


def toks(text):
    return re.findall(r"[A-Za-z0-9.%/\-]+", text.lower())


def feq(a, b):
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) < 1e-6


def evaluate_doc(path: Path, gt: dict) -> dict:
    t0 = time.time()
    res = process_document(path, include_words=False)
    sec = time.time() - t0
    # text recall
    gt_tokens = Counter(toks(" ".join(gt["text"])))
    got_tokens = Counter(toks(res["full_text"]))
    hit = sum(min(c, got_tokens[t]) for t, c in gt_tokens.items())
    text_recall = hit / max(1, sum(gt_tokens.values()))
    # pair rows by test code (first unused match)
    pred = {}
    for r in res["lab_results"]:
        if r["test_code"]:
            pred.setdefault(r["test_code"], []).append(r)
    rows = []
    tp = fn = 0
    fields = {k: [0, 0] for k in ("value", "unit", "range", "status")}
    silent = flagged = 0
    details = []
    for g in gt["tests"]:
        cand = pred.get(g["code"], [])
        r = cand.pop(0) if cand else None
        if r is None:
            fn += 1
            details.append({"test": g["name"], "error": "MISSING"})
            continue
        ok_val = r["value"] is not None and feq(r["value"], g["value"])
        ok_unit = nu(r["unit"]) == nu(g["unit"])
        ok_rng = feq(r["ref_low"], g["ref_low"]) and feq(r["ref_high"], g["ref_high"])
        ok_st = r["status"] == g["status"]
        tp += ok_val
        fn += (not ok_val)
        for k, ok in (("value", ok_val), ("unit", ok_unit), ("range", ok_rng), ("status", ok_st)):
            fields[k][0] += ok
            fields[k][1] += 1
        wrong = [k for k, ok in (("value", ok_val), ("unit", ok_unit), ("range", ok_rng), ("status", ok_st)) if not ok]
        if wrong:
            is_flagged = r["confidence_level"] != "high" or bool(r.get("alternatives"))
            if is_flagged:
                flagged += 1
            else:
                silent += 1
            details.append({"test": g["name"], "wrong": wrong, "expected": [g["value"], g["unit"], g["ref_low"], g["ref_high"], g["status"]],
                            "got": [r["value_raw"], r["unit"], r["ref_low"], r["ref_high"], r["status"]],
                            "confidence_level": r["confidence_level"], "flagged": is_flagged})
    extra = sum(len(v) for v in pred.values())  # rows with a code that were not matched to ground truth
    unmapped = sum(1 for r in res["lab_results"] if not r["test_code"])
    fp = extra + unmapped
    n = len(gt["tests"])
    hdr_ok = {}
    p = gt["patient"]
    h = res["header"]
    hdr_ok["name"] = (h.get("patient_name") or {}).get("value", "").lower() == p["name"].lower()
    hdr_ok["age"] = (h.get("age") or {}).get("value") == p["age"]
    hdr_ok["sex"] = (h.get("sex") or {}).get("value") == p["sex"]
    hdr_ok["id"] = (h.get("patient_identifier") or {}).get("value") == p["id"]
    return {
        "doc": path.name, "kind": gt.get("kind"), "detected_kind": res["kind"], "pages": res["page_count"], "seconds": round(sec, 1),
        "text_token_recall": round(text_recall, 4), "gt_rows": n, "value_correct": tp, "missing_or_wrong_value": n - tp,
        "extra_rows": fp, "field_acc": {k: f"{a}/{b}" for k, (a, b) in fields.items()},
        "field_counts": fields,
        "silent_errors": silent, "flagged_errors": flagged, "header_correct": hdr_ok,
        "needs_review": res["needs_review"], "warnings": res["warnings"][:5], "errors": res["errors"], "details": details,
        "tests_ordered": [t["raw"] for t in res["tests_ordered"]], "meds": [m["name"] for m in res["medications"]],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(ROOT / "sample_docs"))
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default=str(ROOT / "eval" / "results"))
    a = ap.parse_args()
    d = Path(a.dir)
    only = [x for x in a.only.split(",") if x]
    out = []
    for gtf in sorted((d / "ground_truth").glob("*.json")):
        gt = json.loads(gtf.read_text())
        if not gt["tests"] and not only:
            continue
        if only and not any(gt["name"].startswith(o) for o in only):
            continue
        cands = [p for p in d.glob(gt["name"] + ".*") if p.suffix != ".json"]
        if not cands:
            continue
        r = evaluate_doc(cands[0], gt)
        out.append(r)
        print(f"{r['doc']:<28} {r['detected_kind']:<12} text={r['text_token_recall']:.3f} value={r['value_correct']}/{r['gt_rows']} "
              f"extra={r['extra_rows']} silent={r['silent_errors']} flagged={r['flagged_errors']} {r['seconds']}s", flush=True)
    tot = {k: sum(r["field_counts"][k][0] for r in out) for k in ("value", "unit", "range", "status")}
    den = {k: sum(r["field_counts"][k][1] for r in out) for k in ("value", "unit", "range", "status")}
    gt_rows = sum(r["gt_rows"] for r in out)
    tp = sum(r["value_correct"] for r in out)
    fp = sum(r["extra_rows"] for r in out)
    prec = tp / max(1, tp + fp)
    rec = tp / max(1, gt_rows)
    summ = {"documents": len(out), "gt_rows": gt_rows, "value_precision": round(prec, 4), "value_recall": round(rec, 4),
            "value_f1": round(2 * prec * rec / max(1e-9, prec + rec), 4),
            "field_accuracy": {k: f"{tot[k]}/{den[k]} = {tot[k]/max(1,den[k]):.3f}" for k in tot},
            "silent_errors_total": sum(r["silent_errors"] for r in out), "flagged_errors_total": sum(r["flagged_errors"] for r in out),
            "mean_text_token_recall": round(sum(r["text_token_recall"] for r in out) / max(1, len(out)), 4)}
    print(json.dumps(summ, indent=1))
    Path(a.out).mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    (Path(a.out) / f"ocr_eval_{stamp}.json").write_text(json.dumps({"summary": summ, "documents": out}, indent=1))


if __name__ == "__main__":
    main()
