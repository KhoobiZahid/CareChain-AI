"""OCR evaluation on 'OCR-for-Medical-Laboratory-Reports' (Xue et al.) images.

The GitHub repository holds code only; the IMAGE DATASET is distributed through Google Drive (see its README),
which is not reachable from the build sandbox. Download it manually to eval/datasets/medlab/ so that
  eval/datasets/medlab/VOCdevkit2007/VOC2007/JPEGImages/*.jpg  and  .../labels_src.json  exist.
Licence: the repository contains MIT-licensed third-party components, but the dataset itself carries NO explicit licence
in the repository - obtain the authors' permission / confirm terms before using it beyond private evaluation.

Because the annotation schema was not inspectable here, this script collects every string found anywhere in the
annotation entry for an image and reports OCR token recall against them. Review/adapt after inspecting the real file.
Mechanics were verified only on a synthetic fixture (tests/test_eval_scripts.py).
Usage: python eval/medlab_ocr_eval.py --root eval/datasets/medlab --limit 20
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.ocr import process_document  # noqa: E402


def strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from strings(v)


def toks(t):
    return [x for x in re.findall(r"[a-z0-9.%/\-]+", t.lower()) if len(x) > 1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--out", default=str(ROOT / "eval" / "results"))
    a = ap.parse_args()
    root = Path(a.root)
    imgs = sorted(root.rglob("JPEGImages/*.jpg"))[: a.limit]
    labels_files = list(root.rglob("labels_src.json"))
    if not imgs or not labels_files:
        sys.exit("Dataset not found. See the docstring for download instructions.")
    labels = json.loads(labels_files[0].read_text())
    recs, per = 0, []
    for p in imgs:
        key = next((k for k in (p.stem, p.name) if isinstance(labels, dict) and k in labels), None)
        if key is None:
            continue
        gt = [t for s in strings(labels[key]) for t in toks(s)]
        if not gt:
            continue
        got = set(toks(process_document(p, include_words=False)["full_text"]))
        rec = sum(t in got for t in gt) / len(gt)
        per.append({"image": p.name, "gt_tokens": len(gt), "recall": round(rec, 4)})
    res = {"images_evaluated": len(per), "mean_token_recall": round(sum(x["recall"] for x in per) / max(1, len(per)), 4), "per_image": per}
    print(json.dumps(res, indent=1))
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / "medlab_ocr_eval.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
