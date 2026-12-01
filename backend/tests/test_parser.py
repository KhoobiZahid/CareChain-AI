"""Unit tests for the lab-row parser: numeric safety and validation behaviour."""
from app.labs.parser import parse_line, parse_lab_lines
from app.ocr.types import Line, Word


def mk(text, conf=95.0, disputed_tokens=()):
    ws, x = [], 0
    for tok in text.split():
        w = Word(tok, conf, x, 0, x + 10 * len(tok), 20)
        if tok in disputed_tokens:
            w.disputed, w.alt = True, ["18.5"]
        ws.append(w)
        x += 10 * len(tok) + 10
    return Line(ws)


def test_hemoglobin_low_exact_value():
    r = parse_line(mk("Hemoglobin 8.5 g/dL 12.0 - 15.5 L"), sex="female")
    assert r["value"] == 8.5 and r["status"] == "LOW" and r["unit_raw"] == "g/dL"
    assert (r["ref_low"], r["ref_high"]) == (12.0, 15.5) and r["confidence_level"] == "high"


def test_value_never_silently_changed_to_18_5():
    # value is kept exactly as read; a disputed reading is flagged LOW confidence and carries the alternative
    r = parse_line(mk("Hemoglobin 8.5 g/dL 12.0 - 15.5 L", disputed_tokens=("8.5",)), sex="female")
    assert r["value"] == 8.5 and r["confidence_level"] == "low" and "18.5" in r["alternatives"]


def test_printed_flag_mismatch_is_flagged():
    r = parse_line(mk("Hemoglobin 18.5 g/dL 12.0 - 15.5 L"), sex="female")  # L printed but 18.5 is HIGH
    assert r["status"] == "HIGH" and r["confidence_level"] == "low"
    assert any("disagrees" in i for i in r["issues"])


def test_lost_decimal_is_flagged_not_applied():
    r = parse_line(mk("Hemoglobin 85 g/dL 12.0 - 15.5"), sex="female")
    assert r["value"] == 85.0 and r["confidence_level"] == "low" and "8.5" in r["suggestions"]


def test_letter_digit_confusion_not_converted():
    r = parse_line(mk("Hemoglobin 1O.5 g/dL 12 - 15"))
    assert r["value"] is None and r["confidence_level"] == "low"


def test_range_start_not_mistaken_for_result():
    r = parse_line(mk("Mean Corpuscular Volume 80 - 100"))
    assert r["value"] is None and r["confidence_level"] == "low"


def test_sex_specific_ranges_resolved_by_sex():
    f = parse_line(mk("Creatinine 1.2 mg/dL M: 0.7-1.3 F: 0.6-1.1"), sex="female")
    m = parse_line(mk("Creatinine 1.2 mg/dL M: 0.7-1.3 F: 0.6-1.1"), sex="male")
    assert f["status"] == "HIGH" and m["status"] == "NORMAL"
    u = parse_line(mk("Creatinine 1.2 mg/dL M: 0.7-1.3 F: 0.6-1.1"), sex=None)
    assert u["status"] == "UNKNOWN"


def test_limit_range_less_than():
    r = parse_line(mk("Total Cholesterol 248 mg/dL < 200 H"))
    assert r["status"] == "HIGH" and r["ref_high"] == 200


def test_unit_conversion_wbc_cumm():
    r = parse_line(mk("Total Leucocyte Count 11,200 /cumm 4000 - 11000"))
    assert r["value"] == 11200 and r["status"] == "HIGH" and abs(r["canonical_value"] - 11.2) < 1e-9


def test_critical_flag():
    r = parse_line(mk("Potassium 6.8 mmol/L 3.5 - 5.1 H"))
    assert r["critical"] is True
    r2 = parse_line(mk("Hemoglobin 6.1 g/dL 12.0 - 15.5 L"), sex="female")
    assert r2["critical"] is True


def test_rows_not_mixed_across_lines():
    lines = [mk("Hemoglobin 8.5 g/dL 12.0 - 15.5 L"), mk("Platelet Count 385 x10^3/uL 150 - 450")]
    res, _, _ = parse_lab_lines(lines, sex="female")
    d = {r["test_code"]: r for r in res}
    assert d["HGB"]["value"] == 8.5 and d["PLT"]["value"] == 385 and d["PLT"]["ref_low"] == 150


def test_reverse_column_order():
    lines = [mk("Test Name Reference Range Result Unit Flag"), mk("Total Cholesterol < 200 248 mg/dL H")]
    res, _, _ = parse_lab_lines(lines)
    assert res[0]["value"] == 248 and res[0]["ref_high"] == 200


def test_non_result_lines_are_kept_unparsed():
    res, unp, _ = parse_lab_lines([mk("Page 1 of 2"), mk("Collected: 12/03/2026")])
    assert res == [] and len(unp) == 2


def test_fallback_range_used_and_labelled():
    r = parse_line(mk("Hemoglobin 8.5 g/dL"), sex="female")
    assert r["status"] == "LOW" and r["ref_source"] == "catalog_fallback"


def test_single_letter_abbreviation_potassium_is_parsed():
    r = parse_line(mk("K 4.2 mmol/L 3.5 - 5.1"))
    assert r["test_code"] == "K" and r["value"] == 4.2 and r["status"] == "NORMAL"


def test_ambiguous_abbreviation_not_mapped_to_calcium():
    r = parse_line(mk("CA 125 35 U/mL < 35"))  # tumour marker, not calcium
    assert r["test_code"] is None and r["confidence_level"] == "low"
    assert any("could not be confirmed" in i for i in r["issues"])
