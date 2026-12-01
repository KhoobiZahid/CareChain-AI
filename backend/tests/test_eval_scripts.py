"""Verifies the MECHANICS of the dataset evaluation scripts on tiny synthetic fixtures.
(These do not evaluate LabQAR or the Xue et al. dataset; those must be downloaded manually.)"""
import json
import subprocess
import sys
from pathlib import Path

import cv2
import fitz
import numpy as np

ROOT = Path(__file__).resolve().parent.parent


def run(*args):
    r = subprocess.run([sys.executable, *args], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout[r.stdout.index("{"):])


def test_labqar_script_mechanics(tmp_path):
    f = tmp_path / "fixture.csv"
    f.write_text("test_name,unit,low,high\nHemoglobin,g/dL,12,15.5\nPlatelet Count,x10^3/uL,150,450\nMadeUpTest,mg/dL,1,2\nSodium,mmol/L,135,145\n")
    res = run("eval/labqar_eval.py", "--file", str(f), "--out", str(tmp_path))
    assert res["rows"] == 4 and res["resolved"] == 3 and "MadeUpTest" in res["unresolved_examples"]
    assert res["range_comparable"] == 3 and res["range_overlap_ge_50pct"] == 3


def test_pubmedqa_script_majority_baseline(tmp_path):
    d = tmp_path / "pq.json"
    d.write_text(json.dumps({"1": {"QUESTION": "q", "CONTEXTS": ["c"], "final_decision": "yes"}, "2": {"QUESTION": "q", "CONTEXTS": ["c"], "final_decision": "no"}}))
    res = run("eval/pubmedqa_eval.py", "--data", str(d), "--out", str(tmp_path))
    assert res["accuracy"] == 0.5 and res["n"] == 2


def test_medlab_script_mechanics(tmp_path):
    img_dir = tmp_path / "VOCdevkit2007" / "VOC2007" / "JPEGImages"
    img_dir.mkdir(parents=True)
    pix = fitz.open(str(ROOT / "sample_docs" / "s01_digital_cbc.pdf"))[0].get_pixmap(dpi=150)
    cv2.imwrite(str(img_dir / "000001.jpg"), cv2.imdecode(np.frombuffer(pix.tobytes("png"), np.uint8), 1))
    (tmp_path / "VOCdevkit2007" / "VOC2007" / "labels_src.json").write_text(json.dumps({"000001": [{"text": "Hemoglobin"}, {"text": "Platelet Count"}]}))
    res = run("eval/medlab_ocr_eval.py", "--root", str(tmp_path), "--limit", "1", "--out", str(tmp_path))
    assert res["images_evaluated"] == 1 and res["mean_token_recall"] >= 0.9
