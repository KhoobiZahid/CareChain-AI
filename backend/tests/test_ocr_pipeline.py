"""OCR pipeline tests on synthetic documents (ground truth in sample_docs/ground_truth)."""
import json

import pytest

from conftest import sample, SAMPLES
from app.ocr import process_document


def gt(name):
    return json.loads((SAMPLES / "ground_truth" / f"{name}.json").read_text())


def check_exact(res, name, min_correct=None, allow_flagged=True):
    """Every wrong value must be flagged (no SILENT errors); optionally require a minimum number correct."""
    g = gt(name)
    by = {}
    for r in res["lab_results"]:
        if r["test_code"]:
            by.setdefault(r["test_code"], []).append(r)
    correct = 0
    for t in g["tests"]:
        cand = by.get(t["code"])
        if not cand:
            continue
        r = cand[0]
        ok = r["value"] is not None and abs(r["value"] - float(t["value"])) < 1e-9
        correct += ok
        if not ok:
            assert allow_flagged and (r["confidence_level"] != "high" or r["alternatives"]), \
                f"SILENT value error {t['name']}: expected {t['value']} got {r['value_raw']}"
    if min_correct is not None:
        assert correct >= min_correct, f"{name}: only {correct} correct values"
    return correct


def test_digital_pdf_all_values_exact():
    res = process_document(sample("s01_digital_cbc.pdf"))
    assert res["kind"] == "digital_pdf" and res["doc_type"] == "lab_report"
    assert check_exact(res, "s01_digital_cbc") == 12
    hgb = next(r for r in res["lab_results"] if r["test_code"] == "HGB")
    assert hgb["value"] == 8.5 and hgb["status"] == "LOW" and hgb["confidence_level"] == "high"
    assert res["header"]["patient_name"]["value"] == "Ayesha Khan" and res["header"]["sex"]["value"] == "female"
    assert not res["errors"]


def test_digital_multipage_preserves_all_pages():
    res = process_document(sample("s02_digital_multipage.pdf"))
    assert res["page_count"] == 3 and check_exact(res, "s02_digital_multipage") == 27
    assert "LIVER FUNCTION" in res["full_text"] and "LIPID PROFILE" in res["full_text"]


def test_ruled_tables_and_reverse_columns():
    assert check_exact(process_document(sample("s03_digital_ruled.pdf")), "s03_digital_ruled") == 15
    assert check_exact(process_document(sample("s04_digital_reverse_cols.pdf")), "s04_digital_reverse_cols") == 7


def test_docx_extraction():
    res = process_document(sample("s15_docx_cbc.docx"))
    assert res["kind"] == "docx" and check_exact(res, "s15_docx_cbc") == 12


def test_unsupported_and_corrupt_files_report_errors_not_success():
    r = process_document(b"hello world, not a document", filename="x.bin")
    assert r["errors"] and r["page_count"] == 0
    r = process_document(b"%PDF-1.4 this is not really a pdf", filename="x.pdf")
    assert r["errors"] and not r["lab_results"]


def test_prescription_and_consultation_extraction():
    p = process_document(sample("c04_prescription.pdf"))
    assert p["doc_type"] == "prescription" and {m["name"].split()[0] for m in p["medications"]} >= {"Ferrous", "Folic", "Vitamin"}
    assert all(m["needs_review"] for m in p["medications"])
    c = process_document(sample("c01_consultation.pdf"))
    assert c["doc_type"] == "consultation_note"
    assert {t["raw"] for t in c["tests_ordered"]} >= {"CBC", "LFT", "Ferritin"}


@pytest.mark.slow
def test_scanned_pdf_no_silent_errors():
    res = process_document(sample("s05_scanned_cbc.pdf"))
    assert res["kind"] == "scanned_pdf" and res["pages"][0]["method"] == "ocr"
    assert check_exact(res, "s05_scanned_cbc", min_correct=9) >= 9


@pytest.mark.slow
def test_photo_and_rotated_images_no_silent_errors():
    for name, minimum in (("s07_photo_cbc.jpg", 9), ("s08_rotated_90.png", 9), ("s09_rotated_180.png", 9), ("s10_skew_6deg.png", 9)):
        res = process_document(sample(name))
        assert res["kind"] == "image"
        check_exact(res, name.rsplit(".", 1)[0], min_correct=minimum)


@pytest.mark.slow
def test_difficult_images_flag_instead_of_fabricating():
    for name in ("s11_blurry.png", "s13_difficult.jpg"):
        res = process_document(sample(name))
        check_exact(res, name.rsplit(".", 1)[0])  # any wrong value must be flagged
        assert res["needs_review"] is True


@pytest.mark.slow
def test_multipage_scanned_pdf_keeps_all_pages():
    res = process_document(sample("s06_scanned_multipage.pdf"))
    assert res["page_count"] == 3 and all(p["method"] == "ocr" for p in res["pages"])
    check_exact(res, "s06_scanned_multipage", min_correct=18)
