"""AI Medical Insights: possible causes and clinical considerations (provider-only).

Clinical decision support, NOT diagnosis. Extracted facts and generated
interpretation are kept in separate sections. Unverified low-confidence values
are not interpreted. Content comes from a curated, unvalidated knowledge base
(labs/knowledge.py); an optional LLM may add a narrative summary of that content.
"""
from __future__ import annotations

from typing import Optional

from ..labs.knowledge import KB, CRITICAL_NOTE
from ..labs.knowledge_extra import GLOBAL_LIMITATIONS, T as TREAT, TREATMENT_NOTE, W as WARN
from ..labs import catalog as C
from . import llm

DISCLAIMER = ("AI-generated clinical decision support for qualified clinicians. Possible causes are differential considerations, "
              "not diagnoses, and are not confirmed by these laboratory values. Interpret with history, examination, other "
              "results and the laboratory's own reference ranges. The treating clinician remains responsible for all decisions. "
              "This content has not been clinically validated.")

PREG_SENSITIVE = {"HGB", "HCT", "PLT", "TSH", "FT4", "ALP", "WBC", "CREAT", "ESR", "ALB", "CHOL", "TG", "GLU_F", "FERR"}


RISKY_ISSUES = ("fuzzy", "not expected", "garbled", "adjacent lines", "disagrees", "implausible", "unit not found",
                "not in the built-in", "could not be confirmed", "readings of the result disagree")


def _patient_notes(code: str, age: Optional[float], sex: Optional[str], pregnant: Optional[bool]) -> list:
    n = []
    if age is not None and age < 18:
        n.append("Patient is under 18: use age-specific paediatric reference ranges.")
    if pregnant:
        if code in PREG_SENSITIVE:
            n.append("Patient is pregnant: reference limits and causes differ in pregnancy; use trimester-specific ranges.")
    elif pregnant is None and sex == "female" and code in PREG_SENSITIVE and (age is None or 12 <= age <= 50):
        n.append("Pregnancy status unknown: this test is affected by pregnancy.")
    if sex is None and C.by_code().get(code, {}).get("ref") and "all" not in C.by_code()[code]["ref"]:
        n.append("Patient sex not recorded: the reference range is sex-specific.")
    return n


def _patterns(by_code: dict) -> list:
    st = lambda k: by_code.get(k, {}).get("status")
    out = []

    def add(title, basis, text):
        out.append({"pattern": title, "based_on": basis, "consideration": text})

    if st("HGB") == "LOW" and st("MCV") == "LOW":
        sup = " Ferritin is also low, which supports iron deficiency." if st("FERR") == "LOW" else ""
        add("Microcytic anaemia pattern", ["HGB", "MCV"] + (["FERR"] if st("FERR") == "LOW" else []),
            "Low haemoglobin with low MCV is commonly seen in iron deficiency and thalassaemia trait; iron studies and, if indicated, haemoglobin electrophoresis can separate them." + sup)
    if st("HGB") == "LOW" and st("MCV") == "HIGH":
        add("Macrocytic anaemia pattern", ["HGB", "MCV"], "Consider B12/folate deficiency, alcohol, liver disease, hypothyroidism or drugs.")
    if st("HGB") == "LOW" and st("MCV") == "NORMAL":
        add("Normocytic anaemia pattern", ["HGB", "MCV"], "Consider chronic disease/inflammation, early iron deficiency, renal disease, haemolysis or acute blood loss; reticulocyte count helps.")
    if st("ALT") == "HIGH" or st("AST") == "HIGH":
        if st("ALP") == "HIGH" or st("BIL_T") == "HIGH":
            add("Mixed liver-enzyme abnormality", [k for k in ("ALT", "AST", "ALP", "BIL_T") if st(k) == "HIGH"],
                "Raised transaminases with raised ALP/bilirubin: consider mixed hepatocellular-cholestatic injury (drugs, biliary disease, hepatitis); imaging and fractionated bilirubin may help.")
        else:
            add("Hepatocellular pattern", [k for k in ("ALT", "AST") if st(k) == "HIGH"], "Isolated transaminase rise: consider fatty liver, viral hepatitis, alcohol, drugs.")
    elif st("ALP") == "HIGH" and (st("BIL_T") == "HIGH" or st("BIL_D") == "HIGH"):
        add("Cholestatic pattern", ["ALP", "BIL_T"], "Raised ALP with bilirubin suggests considering biliary obstruction/cholestasis; ultrasound is a usual next step.")
    if st("GLU_F") == "HIGH" and st("HBA1C") == "HIGH":
        add("Raised glucose and HbA1c", ["GLU_F", "HBA1C"], "Both markers raised: assess against guideline thresholds for diabetes/prediabetes with a clinician; consider iron-deficiency effects on HbA1c.")
    if st("CREAT") == "HIGH" and (st("UREA") == "HIGH" or st("BUN") == "HIGH"):
        renal_basis = ["CREAT"] + [k for k in ("UREA", "BUN") if st(k) == "HIGH"]
        add("Reduced renal function pattern", renal_basis,
           "Raised creatinine and urea/BUN: consider pre-renal, renal or post-renal causes; compare with baseline, hydration and medications.")
    if st("TSH") == "HIGH" and st("FT4") == "LOW":
        add("Primary hypothyroid pattern", ["TSH", "FT4"], "High TSH with low free T4 is the typical pattern of primary hypothyroidism; consider TPO antibodies.")
    if st("TSH") == "LOW" and st("FT4") == "HIGH":
        add("Thyrotoxic pattern", ["TSH", "FT4"], "Suppressed TSH with high free T4 suggests considering hyperthyroidism.")
    if st("CHOL") == "HIGH" and (st("LDL") == "HIGH" or st("TG") == "HIGH"):
        add("Dyslipidaemia pattern", [k for k in ("CHOL", "LDL", "TG", "HDL") if st(k) in ("HIGH", "LOW")], "Atherogenic lipid pattern; assess overall cardiovascular risk and secondary causes (TSH, glucose, renal, liver).")
    return out


def build_insights(lab_rows: list, patient: dict, doc_warnings: list = None, all_reviewed: bool = False) -> dict:
    """lab_rows: list of dicts with keys name,test_code,value,unit,ref_low,ref_high,ref_source,status,critical,
    confidence_level,review_status."""
    age, sex, pregnant = patient.get("age"), patient.get("sex"), patient.get("pregnant")
    items, skipped, by_code = [], [], {}
    unreviewed = 0
    for r in lab_rows:
        if r.get("review_status") == "rejected":
            continue
        code = r.get("test_code")
        if r.get("review_status") == "pending":
            unreviewed += 1
        concerning = [i for i in (r.get("issues") or []) if any(k in i for k in RISKY_ISSUES)]
        reviewed = r.get("review_status") in ("accepted", "edited")
        if not reviewed and (r["confidence_level"] != "high" or concerning):
            skipped.append({"name": r["name"], "reason": "Not yet reviewed and extraction is not high-confidence"
                            + (f" ({'; '.join(concerning)[:160]})" if concerning else "") + "; not interpreted until confirmed."})
            continue
        if not code:
            skipped.append({"name": r["name"], "reason": "Test name was not recognised in the catalogue; not interpreted."})
            continue
        if r.get("value") is None:
            skipped.append({"name": r["name"], "reason": "No numeric value available."})
            continue
        if r["status"] not in ("LOW", "NORMAL", "HIGH"):
            skipped.append({"name": r["name"], "reason": "Status could not be determined (missing range/unit)."})
            continue
        if code:
            by_code[code] = r
        kb = KB.get(code) if code else None
        entry = {
            "extracted_fact": {  # what the document says
                "test": r["name"], "result": r["value"], "unit": r.get("unit"),
                "reference_range": {"low": r.get("ref_low"), "high": r.get("ref_high"), "source": r.get("ref_source")},
                "status": r["status"], "critical": bool(r.get("critical")), "review_status": r.get("review_status"),
                "confidence_level": r["confidence_level"]},
            "ai_generated": {"what_it_measures": kb["measures"] if kb else "No curated explanation is available for this test.",
                             "possible_causes": [], "investigations_a_doctor_may_consider": [], "clinical_context": [], "uncertainty": None,
                             "general_treatment_approaches": {"note": TREATMENT_NOTE, "items": []}, "warning_signs_and_urgency": []},
        }
        ai = entry["ai_generated"]
        if r["status"] in ("LOW", "HIGH") and kb:
            key = "low" if r["status"] == "LOW" else "high"
            ai["possible_causes"] = [{"consideration": x["cause"], "why_it_may_be_relevant": x["why"]} for x in kb[key]]
            ai["investigations_a_doctor_may_consider"] = kb["inv_" + key]
            if not kb[key]:
                ai["uncertainty"] = "No clinically significant causes are listed for this direction; correlate clinically."
            else:
                ai["uncertainty"] = ("Causes are listed as possibilities to weigh against history and other results; "
                                     "this abnormal value alone does not confirm any condition.")
        elif r["status"] in ("LOW", "HIGH"):
            ai["uncertainty"] = "This test has no curated knowledge entry; clinician judgement is required."
        if r["status"] in ("LOW", "HIGH") and code:
            key = "low" if r["status"] == "LOW" else "high"
            ai["general_treatment_approaches"] = {"note": TREATMENT_NOTE, "items": TREAT.get(code, {}).get(key, [])}
            ai["warning_signs_and_urgency"] = WARN.get(code, {}).get(key, [])
        if concerning and reviewed:
            ai["clinical_context"].append("Accepted by the reviewer despite extraction warnings: " + "; ".join(concerning)[:200])
        if kb and kb.get("context"):
            ai["clinical_context"].append(kb["context"])
        ai["clinical_context"] += _patient_notes(code or "", age, sex, pregnant)
        if r.get("ref_source") == "catalog_fallback":
            ai["clinical_context"].append("Status uses a generic adult range because the report printed none; verify against the laboratory's range.")
        if r.get("critical"):
            ai["clinician_review"] = CRITICAL_NOTE
        elif r["status"] in ("LOW", "HIGH"):
            ai["clinician_review"] = "Abnormal result: review in clinical context."
        else:
            ai["clinician_review"] = None
        items.append(entry)
    result = {
        "disclaimer": DISCLAIMER,
        "basis": {"unreviewed_fields_included": unreviewed, "all_fields_reviewed": all_reviewed,
                  "note": None if all_reviewed else "Some values are not yet reviewed/confirmed by the patient or a clinician; treat interpretation as provisional."},
        "critical_results": [i["extracted_fact"]["test"] for i in items if i["extracted_fact"]["critical"]],
        "tests": items, "not_interpreted": skipped, "limitations": GLOBAL_LIMITATIONS, "patterns": _patterns(by_code), "engine": "knowledge_base_v1",
        "document_warnings": doc_warnings or [],
    }
    if llm.available():
        try:
            brief = [{"test": i["extracted_fact"]["test"], "result": i["extracted_fact"]["result"], "unit": i["extracted_fact"]["unit"],
                      "status": i["extracted_fact"]["status"], "considerations": [c["consideration"] for c in i["ai_generated"]["possible_causes"]]}
                     for i in items if i["extracted_fact"]["status"] != "NORMAL"]
            if brief:
                result["ai_narrative"] = llm.complete(
                    "You summarise laboratory findings for a clinician. Use ONLY the provided data. Never state a diagnosis, never "
                    "prescribe, express uncertainty, keep under 150 words.", str(brief))
                result["engine"] += "+llm"
        except Exception as e:  # LLM failure must not break the feature
            result["ai_narrative_error"] = f"LLM unavailable: {type(e).__name__}"
    return result
