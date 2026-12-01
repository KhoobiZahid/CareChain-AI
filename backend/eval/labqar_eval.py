"""LabQAR evaluation: coverage and reference-range agreement of the built-in lab catalogue.

LabQAR (doi:10.6084/m9.figshare.29189894) must be downloaded manually (figshare is not reachable from the
build sandbox, so this script was only tested on a tiny SYNTHETIC fixture to verify its mechanics, NOT on LabQAR).
Check the dataset licence on its figshare page before use.

The script is schema-tolerant: it looks for columns whose names contain
  test/name/analyte, unit, low/min/lower, high/max/upper, sex/gender
in a CSV or JSON-lines/JSON-array file and reports:
  * coverage      - share of dataset test names that resolve to a catalogue test (exact alias or fuzzy >= 90)
  * range agreement - for resolved tests with numeric low/high and a compatible unit: share where the catalogue's
                      generic adult range overlaps the dataset range by >= 50% (a sanity check, NOT validation)
Usage: python eval/labqar_eval.py --file path/to/labqar.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.labs import catalog as C  # noqa: E402


def load_rows(path: Path):
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    txt = path.read_text(encoding="utf-8")
    try:
        d = json.loads(txt)
        return d if isinstance(d, list) else list(d.values())
    except json.JSONDecodeError:
        return [json.loads(l) for l in txt.splitlines() if l.strip()]


def find_col(row: dict, *needles):
    for k in row:
        kl = k.lower()
        if any(n in kl for n in needles):
            return k
    return None


def overlap(a, b):
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    return max(0.0, hi - lo) / max(1e-9, min(a[1] - a[0], b[1] - b[0]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--out", default=str(ROOT / "eval" / "results"))
    a = ap.parse_args()
    rows = load_rows(Path(a.file))
    if not rows:
        sys.exit("no rows found")
    r0 = rows[0]
    cn, cu = find_col(r0, "test", "analyte", "name"), find_col(r0, "unit")
    cl, ch = find_col(r0, "low", "min", "lower"), find_col(r0, "high", "max", "upper")
    if not cn:
        sys.exit(f"cannot find a test-name column in {list(r0)}; adapt find_col() to the real schema")
    resolved = agree = comparable = 0
    unresolved = []
    for r in rows:
        name = str(r[cn]).strip()
        m = C.match_alias_prefix(name)
        entry = m[0] if m and m[1] >= len(name) - 2 else None
        if entry is None:
            f = C.fuzzy_match(name, 90)
            entry = f[0] if f else None
        if entry is None:
            unresolved.append(name)
            continue
        resolved += 1
        try:
            lo, hi = float(r[cl]), float(r[ch])
        except (TypeError, ValueError, KeyError):
            continue
        un = C.canon_unit(C.norm_unit(str(r.get(cu, ""))))[0] if cu else None
        sc = entry["unit_scales"].get(un) if un else None
        if sc is None:
            continue
        comparable += 1
        ref = entry["ref"].get("all") or entry["ref"].get("female")
        ref = [ref[0] / sc, ref[1] / sc]
        agree += overlap((lo, hi), ref) >= 0.5
    res = {"file": Path(a.file).name, "rows": len(rows), "coverage": round(resolved / len(rows), 4), "resolved": resolved,
           "range_comparable": comparable, "range_overlap_ge_50pct": agree,
           "range_agreement": round(agree / comparable, 4) if comparable else None, "unresolved_examples": sorted(set(unresolved))[:25]}
    print(json.dumps(res, indent=1))
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / "labqar_eval.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
