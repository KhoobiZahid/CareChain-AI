"""Document understanding: classification, patient/header fields, ordered tests,
medications, follow-up. All outputs keep the source line and a confidence."""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

from . import catalog as C

TYPE_KEYWORDS = {
    "lab_report": [(r"reference\s*(?:range|interval|value)", 3), (r"\bresults?\b", 1), (r"\bspecimen\b|\bsample\b", 1),
                   (r"haemoglobin|hemoglobin|\bwbc\b|platelet|creatinine|cholesterol|glucose|\btsh\b", 2),
                   (r"\bunits?\b", 1), (r"laborator|pathology|diagnostic", 2), (r"complete blood count|\bcbc\b|\blft\b|lipid profile", 2)],
    "prescription": [(r"\brx\b|℞", 4), (r"\b(?:tab|tabs|tablet|cap|caps|capsule|syp|syrup|inj|injection|susp|oint|drops)\b\.?", 3),
                     (r"\b(?:od|bd|bid|tds|tid|qid|hs|sos)\b|\b\d\s*[-+]\s*\d\s*[-+]\s*\d\b", 3), (r"\bmg\b|\bml\b", 1),
                     (r"prescription|medicine|dispens", 2)],
    "consultation_note": [(r"chief complaint|\bc/o\b|presenting complaint", 3), (r"\bhistory\b|\bh/o\b", 1),
                          (r"\bdiagnosis\b|\bimpression\b|\bassessment\b", 2), (r"\badvice\b|\bplan\b|advised", 2),
                          (r"follow[\s-]?up", 1), (r"\bexamination\b|\bo/e\b|\bvitals?\b|\bb\.?p\b", 2), (r"consultation|clinic note|opd", 2)],
}


def classify(text: str, lab_result_count: int = 0) -> tuple:
    t = text.lower()
    scores = {}
    for k, pats in TYPE_KEYWORDS.items():
        scores[k] = sum(w for p, w in pats if re.search(p, t))
    scores["lab_report"] += min(10, 2 * lab_result_count)
    best = max(scores, key=scores.get)
    if scores[best] < 4:
        return "unknown", scores
    return best, scores


def _line_conf(line) -> float:
    return round(line.conf / 100.0, 3)


STOP = r"(?=\s+(?:age|sex|gender|date|dob|patient\s*id|mrn|lab|ref|referred|doctor|dr\b|sample|collected|reported|report|phone|contact|reg|mr\s*no|specimen|time)\b|\s{2,}|$)"
NAME_RE = re.compile(r"(?:patient\s*name|name\s*of\s*patient|pt\.?\s*name|\bname)\s*[:\-]\s*(?P<v>[A-Za-z][A-Za-z.' \-]{1,50}?)" + STOP, re.IGNORECASE)
AGE_RE = re.compile(r"\bage\b[^\d\n]{0,12}(?P<n>\d{1,3})\s*(?P<u>years?|yrs?|y|months?|mos?|m|days?|d)?\b", re.IGNORECASE)
AGESEX_RE = re.compile(r"(?P<n>\d{1,3})\s*(?:years?|yrs?|y)?\s*[/,]\s*(?P<s>male|female|m|f)\b", re.IGNORECASE)
SEX_RE = re.compile(r"\b(?:sex|gender)\b\s*[:/\-]?\s*(?P<s>male|female|m|f)\b", re.IGNORECASE)
ID_RE = re.compile(r"(?:patient\s*id|p\.?\s*id|mrn|reg(?:istration)?\.?\s*(?:no|number)|lab\s*(?:no|id)|sample\s*id|mr\s*no|cnic)\s*[:#\-]?\s*(?P<v>[A-Za-z0-9][A-Za-z0-9\-/]{2,24})", re.IGNORECASE)
DOC_RE = re.compile(r"(?:referred\s*by|ref\.?\s*by|referring\s*(?:doctor|physician)|consultant|physician|doctor|\bdr\.?)\s*[:\-]?\s*(?P<v>(?:Dr\.?\s*)?[A-Z][A-Za-z.' \-]{2,40}?)" + STOP, re.IGNORECASE)
DATE_RE = re.compile(r"(?P<d>\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]{3,9}\.?,?\s+\d{4})")
MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def parse_date(raw: str) -> Optional[str]:
    """ISO date. Numeric dd/mm/yyyy is assumed day-first (South Asian convention)."""
    raw = raw.strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})$", raw)
    try:
        if m:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        m = re.match(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})$", raw)
        if m:
            d, mo, y = int(m[1]), int(m[2]), int(m[3])
            y += 2000 if y < 100 else 0
            if mo > 12 and d <= 12:
                d, mo = mo, d
            return date(y, mo, d).isoformat()
        m = re.match(r"(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})$", raw)
        if m and m[2][:3].lower() in MONTHS:
            return date(int(m[3]), MONTHS[m[2][:3].lower()], int(m[1])).isoformat()
    except ValueError:
        return None
    return None


def extract_header(lines: list) -> dict:
    out: dict = {}

    def put(key, value, line, extra=None):
        if key not in out and value:
            out[key] = {"value": value, "confidence": _line_conf(line), "line": line.text.strip(), "page": line.page}
            if extra:
                out[key].update(extra)

    for ln in lines[:60] + lines[60:]:
        t = ln.text
        m = NAME_RE.search(t)
        if m:
            put("patient_name", m.group("v").strip(), ln)
        m = AGESEX_RE.search(t)
        if m:
            put("age", m.group("n"), ln, {"unit": "years"})
            put("sex", "female" if m.group("s").lower().startswith("f") else "male", ln)
        m = AGE_RE.search(t)
        if m:
            u = (m.group("u") or "y").lower()
            unit = "months" if u.startswith("m") else "days" if u.startswith("d") else "years"
            put("age", m.group("n"), ln, {"unit": unit})
        m = SEX_RE.search(t)
        if m:
            put("sex", "female" if m.group("s").lower().startswith("f") else "male", ln)
        m = ID_RE.search(t)
        if m:
            put("patient_identifier", m.group("v"), ln)
        m = DOC_RE.search(t)
        if m:
            put("doctor", m.group("v").strip(), ln)
        if re.search(r"pregnan|\bLMP\b|gestation", t, re.IGNORECASE):
            put("pregnancy_mention", t.strip(), ln)
        for dm in DATE_RE.finditer(t):
            label = t[max(0, dm.start() - 25):dm.start()].lower()
            key = ("collection_date" if re.search(r"collect|sample|drawn|received", label) else
                   "report_date" if re.search(r"report|issued|printed", label) else
                   "document_date" if re.search(r"date|dated", label) else None)
            if key:
                put(key, dm.group("d"), ln, {"iso": parse_date(dm.group("d"))})
    # first non-empty line is usually the facility name
    for ln in lines[:4]:
        if len(re.findall(r"[A-Za-z]", ln.text)) >= 6 and not re.search(r":", ln.text):
            put("facility", ln.text.strip(), ln)
            break
    return out


TEST_ALIASES = [
    (r"\bcbc\b|complete blood (?:count|picture)|full blood count|\bfbc\b|hemogram|haemogram", "CBC"),
    (r"\blfts?\b|liver function|liver profile", "LFT"),
    (r"\brfts?\b|\bkfts?\b|renal function|kidney function|\bu\s*&\s*e\b|urea.{0,8}electrolytes|\bs\.?\s*creatinine", "RENAL"),
    (r"lipid (?:profile|panel)", "LIPID"),
    (r"hba1c|glycosylated|glycated", "GLUCOSE"),
    (r"\bfbs\b|\brbs\b|blood sugar|blood glucose|fasting glucose", "GLUCOSE"),
    (r"thyroid|\btsh\b|\bt3\b|\bt4\b", "THYROID"),
    (r"iron studies|iron profile|serum iron|ferritin|\btibc\b", "IRON"),
    (r"vitamin\s*d|vit\.?\s*d\b|b12|folate", "VITAMINS"),
    (r"\bcrp\b|c-reactive|\besr\b", "INFLAMMATION"),
    (r"electrolytes|serum sodium|serum potassium", "ELECTROLYTES"),
]


def normalize_test_name(name: str) -> dict:
    for pat, panel in TEST_ALIASES:
        if re.search(pat, name, re.IGNORECASE):
            return {"raw": name.strip(), "panel": panel}
    hit = C.fuzzy_match(name.strip(), cutoff=90)
    if hit:
        return {"raw": name.strip(), "panel": hit[0]["panel"]}
    return {"raw": name.strip(), "panel": None}


def extract_tests_ordered(lines: list) -> list:
    out = []
    pat = re.compile(r"(?:tests?|investigations?|labs?|workup)\s*(?:ordered|advised|requested|recommended|required)?\s*[:\-]\s*(?P<v>.+)|"
                     r"(?:advised|advice)\s*[:\-]\s*(?P<v2>.*(?:cbc|lft|rft|profile|test|hba1c|tsh|culture).*)", re.IGNORECASE)
    for ln in lines:
        m = pat.search(ln.text)
        if not m:
            continue
        body = m.group("v") or m.group("v2")
        for part in re.split(r"[;,+]|\band\b|&", body):
            part = part.strip(" .")
            if len(part) >= 2 and not re.match(r"^(?:follow|review|rest|diet|avoid)", part, re.IGNORECASE):
                d = normalize_test_name(part)
                d.update({"confidence": _line_conf(ln), "page": ln.page})
                out.append(d)
    return out


MED_RE = re.compile(
    r"^(?:\d+[.)]\s*)?(?P<form>Tab(?:let)?s?|Cap(?:sule)?s?|Syp|Syrup|Inj(?:ection)?|Susp(?:ension)?|Oint(?:ment)?|Cream|Drops?|Gel)\.?\s+"
    r"(?P<name>[A-Za-z][A-Za-z0-9\-]{2,30}(?:\s[A-Za-z][A-Za-z0-9\-]{2,20})?)\s*"
    r"(?P<strength>\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu|%))?\s*"
    r"(?P<freq>\b(?:OD|BD|BID|TDS|TID|QID|HS|SOS|PRN|STAT|once daily|twice daily|\d\s*[-+]\s*\d\s*[-+]\s*\d)\b)?\s*"
    r"(?:(?:x|for)?\s*(?P<dur>\d+\s*(?:days?|weeks?|months?|d|w)\b))?", re.IGNORECASE)


def extract_medications(lines: list) -> list:
    meds = []
    for ln in lines:
        m = MED_RE.match(ln.text.strip())
        if m and m.group("name"):
            conf = _line_conf(ln)
            meds.append({
                "raw": ln.text.strip(), "form": m.group("form"), "name": m.group("name"),
                "strength": m.group("strength"), "frequency": m.group("freq"), "duration": m.group("dur"),
                "confidence": conf, "confidence_level": "high" if conf >= 0.9 else "medium" if conf >= 0.7 else "low",
                "needs_review": True,  # per proposal: medication fields are only 'verified' after manual review
                "page": ln.page})
    return meds


def extract_consult_fields(lines: list) -> dict:
    out = {}
    pats = {
        "complaint": r"(?:chief complaint|presenting complaint|c/o|complaints?)\s*[:\-]\s*(.+)",
        "diagnosis": r"(?:diagnosis|impression|assessment|dx)\s*[:\-]\s*(.+)",
        "advice": r"(?:advice|plan)\s*[:\-]\s*(.+)",
        "follow_up": r"follow[\s-]?up\s*(?:after|in|on|date)?\s*[:\-]?\s*(.+)",
    }
    for ln in lines:
        for k, p in pats.items():
            m = re.search(p, ln.text, re.IGNORECASE)
            if m and k not in out:
                v = m.group(1).strip()
                d = {"text": v, "confidence": _line_conf(ln), "page": ln.page}
                if k == "follow_up":
                    dm = DATE_RE.search(v)
                    if dm:
                        d["iso"] = parse_date(dm.group("d"))
                    wm = re.search(r"(\d+)\s*(day|week|month)s?", v, re.IGNORECASE)
                    if wm:
                        d["interval"] = {"n": int(wm.group(1)), "unit": wm.group(2).lower()}
                out[k] = d
    return out


def infer_panels(results: list, headings: list) -> list:
    panels = {}
    for r in results:
        if r.get("test_code"):
            panel = C.by_code()[r["test_code"]]["panel"]
            panels[panel] = panels.get(panel, 0) + 1
    for h in headings:
        for panel, pat in C.PANEL_HEADINGS.items():
            if re.search(pat, h["text"], re.IGNORECASE):
                panels[panel] = panels.get(panel, 0) + 2
    return [p for p, _ in sorted(panels.items(), key=lambda kv: -kv[1])]
