"""Line-based laboratory result parser with validation.

Each report line is parsed on its own, so values from different rows are
never merged. Nothing is silently corrected: doubtful readings are kept as
read, flagged with issues, and given a LOW confidence level for human review.
"""
from __future__ import annotations

import re
from typing import Optional

from . import catalog as C

VAL_RE = re.compile(
    r"(?<![\w.])(?P<cmp>[<>≤≥]=?)?\s*(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<att>[HL]|\*|↑|↓)?(?![A-Za-z0-9])"
)
CONFUSABLE_TOKEN = re.compile(r"^[<>]?(?=[\dOolISBZ.,]*\d)(?=[\dOolISBZ.,]*[OolISBZ])[\dOolISBZ][\dOolISBZ.,]*$")
PURE_NUM_TOK = re.compile(r"^[<>≤≥]?[\d.,\-–]+$")
RANGE_DASH = re.compile(r"(?P<lo>\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(?P<hi>\d+(?:\.\d+)?)", re.IGNORECASE)
RANGE_LT = re.compile(r"(?:<=?|≤|up\s*to|upto|less\s*than|below)\s*(?P<hi>\d+(?:\.\d+)?)", re.IGNORECASE)
RANGE_GT = re.compile(r"(?:>=?|≥|more\s*than|greater\s*than|above)\s*(?P<lo>\d+(?:\.\d+)?)", re.IGNORECASE)
FLAG_TRAIL = re.compile(r"(?:^|\s)(?P<f>HH|LL|H|L|HIGH|LOW|CRITICAL|ABNORMAL|\(H\)|\(L\)|\*|↑|↓)\s*$", re.IGNORECASE)
FLAG_LEAD = re.compile(r"^\s*(?P<f>HH|LL|H|L|HIGH|LOW|\(H\)|\(L\)|\*|↑|↓)(?=\s|$)", re.IGNORECASE)
SEX_LABEL = re.compile(r"\b(?P<s>M|F|Male|Female)\b\s*[:=\-]?\s*", re.IGNORECASE)
HEADER_WORDS = re.compile(r"\b(test|investigation|parameter|analyte|description)\b", re.IGNORECASE)


def _flag_norm(f: Optional[str]):
    if not f:
        return None
    f = f.strip("() ").upper()
    return {"H": "HIGH", "HIGH": "HIGH", "↑": "HIGH", "HH": "CRITICAL", "L": "LOW", "LOW": "LOW",
            "↓": "LOW", "LL": "CRITICAL", "CRITICAL": "CRITICAL", "ABNORMAL": "ABNORMAL", "*": "ABNORMAL"}.get(f)


def _to_float(num: str) -> float:
    return float(num.replace(",", ""))


def parse_ranges(text: str, sex: Optional[str]):
    """Return (low, high, ref_text, notes). Sex-specific ranges are resolved by sex."""
    notes = []
    text = text.strip()
    if not text:
        return None, None, "", notes

    def one(seg: str):
        m = RANGE_DASH.search(seg)
        if m:
            return float(m.group("lo")), float(m.group("hi"))
        m = RANGE_LT.search(seg)
        if m:
            return None, float(m.group("hi"))
        m = RANGE_GT.search(seg)
        if m:
            return float(m.group("lo")), None
        return None

    labels = list(SEX_LABEL.finditer(text))
    if len(labels) >= 2:
        segs = {}
        for i, m in enumerate(labels):
            end = labels[i + 1].start() if i + 1 < len(labels) else len(text)
            key = "male" if m.group("s").lower().startswith("m") else "female"
            r = one(text[m.end():end])
            if r:
                segs[key] = r
        if segs:
            if sex in segs:
                lo, hi = segs[sex]
                return lo, hi, text, notes
            notes.append("sex-specific ranges printed; patient sex unknown, status not computed from them")
            return None, None, text, notes
    r = one(text)
    if r:
        return r[0], r[1], text, notes
    return None, None, text, notes


def detect_header(line_text: str):
    """Return column order hint ('result_first'|'range_first') if this is a table header."""
    t = line_text.lower()
    if not HEADER_WORDS.search(t):
        return None
    ri = re.search(r"\b(result|value|observed)\b", t)
    gi = re.search(r"\b(reference|range|normal|biological|ref)\b", t)
    if ri and gi:
        return "range_first" if gi.start() < ri.start() else "result_first"
    if ri or gi or re.search(r"\bunits?\b", t):
        return "result_first"
    return None


def _spans(line):
    s, spans = "", []
    for w in line.words:
        start = len(s)
        s += w.text
        spans.append((start, len(s), w))
        s += " "
    return s.rstrip(), spans


def _conf_in(spans, a: int, b: int):
    ws = [w for (s, e, w) in spans if s < b and e > a]
    return ws


def _suggest_decimal(raw: str, plaus):
    """Possible intended readings if a decimal point may have been lost (never applied)."""
    digits = raw.replace(",", "")
    if "." in digits or len(digits) < 2 or not digits.isdigit():
        return []
    out = []
    for i in range(1, len(digits)):
        cand = digits[:i] + "." + digits[i:]
        v = float(cand)
        if plaus[0] <= v <= plaus[1]:
            out.append(cand)
    return out[:2]


def parse_line(line, sex=None, col_order="result_first", pending_name: Optional[str] = None):
    s, spans = _spans(line)
    if not s.strip():
        return None
    issues: list = []
    score_cap_unit = False
    force_low = False
    wrapped = False
    if pending_name and not re.match(r"^\W*[A-Za-z]{2,}", s):
        s = pending_name + " " + s
        # rebuild spans cheaply: prefix offset
        off = len(pending_name) + 1
        spans = [(a + off, b + off, w) for (a, b, w) in spans]
        wrapped = True
    entry = None
    fuzzy_score = None
    name_end = None
    name_text = None
    m = C.match_alias_prefix(s)
    matched_alias = None
    if m:
        entry, name_end, matched_alias = m
        name_text = s[:name_end].strip(" :.-")
    # ranges first if the table lists reference before result
    pre_range = None
    search_from = name_end or 0
    if col_order == "range_first" and name_end is not None:
        rm = RANGE_DASH.search(s, name_end) or RANGE_LT.search(s, name_end) or RANGE_GT.search(s, name_end)
        if rm:
            pre_range = rm
            search_from = rm.end()
    val = None
    if name_end is not None:
        val = VAL_RE.search(s, search_from)
    else:
        for vm in VAL_RE.finditer(s):
            before = s[:vm.start()]
            if len(re.findall(r"[A-Za-z]", before)) >= 2:
                val = vm
                break
        if val is not None:
            name_text = s[:val.start()].strip(" :.-|")
            fz = C.fuzzy_match(name_text)
            if fz:
                entry, fuzzy_score = fz
                issues.append(f"test name '{name_text}' fuzzy-matched to '{entry['name']}' ({fuzzy_score:.0f}%)")
    if name_end is not None:
        for (a, b, w) in spans:
            if a >= name_end and (val is None or a < val.start()) and CONFUSABLE_TOKEN.match(w.text):
                return _unreadable(line, s, entry, name_text, w, spans)
    if val is None:
        # numeric token with letters that look like digits (O/l/I/S/B/Z)?
        if name_end is not None or True:
            for (a, b, w) in spans:
                if (name_end is None or a >= name_end) and CONFUSABLE_TOKEN.match(w.text) and name_end is not None:
                    return _unreadable(line, s, entry, name_text, w, spans)
        return None
    name_text = (name_text or s[:val.start()]).strip(" :.-|")
    if entry is None and len(re.findall(r"[A-Za-z]", name_text)) < 2:
        return None

    cmp_ = val.group("cmp")
    num_raw = val.group("num")
    try:
        value = _to_float(num_raw)
    except ValueError:
        return None
    rem_start = val.end()
    rem = s[rem_start:]
    printed_flag = _flag_norm(val.group("att"))
    # flag right after the value, before the unit
    fl = FLAG_LEAD.match(rem)
    if fl:
        printed_flag = printed_flag or _flag_norm(fl.group("f"))
        rem = rem[fl.end():]
        rem_start += fl.end()
    # a number directly followed by '-<number>' is the start of a range, not a result
    if re.match(r"\s*(?:-|–|—|\bto\b)\s*\d", rem) and val.group("cmp") is None:
        return _unreadable(line, s, entry, name_text, None, spans,
                           msg=f"no result value found on this row (only a range '{num_raw}...' was read); the result may be missing in the OCR - enter manually")
    unit_hit = C.find_unit(rem)
    unit_raw = unit_norm = None
    unit_span = None
    if unit_hit:
        unit_raw, ua, ub, unit_norm, garbled_unit = unit_hit
        if garbled_unit:
            issues.append(f"unit text '{unit_raw}' looks garbled by OCR; interpreted as '{unit_norm}' - verify")
            score_cap_unit = True
        unit_span = (rem_start + ua, rem_start + ub)
        rem_wo_unit = rem[:ua] + " " * (ub - ua) + rem[ub:]
    else:
        rem_wo_unit = rem
        if entry is not None:
            for tok in rem.split():
                if PURE_NUM_TOK.match(tok) or tok in ("-", "–", "H", "L", "HIGH", "LOW"):
                    continue
                fu = C.fuzzy_unit(tok, entry)
                if fu:
                    unit_raw, unit_norm = tok, fu[0]
                    ua = rem.find(tok)
                    unit_span = (rem_start + ua, rem_start + ua + len(tok))
                    rem_wo_unit = rem[:ua] + " " * len(tok) + rem[ua + len(tok):]
                    issues.append(f"unit text '{tok}' fuzzy-matched to '{fu[0]}' - verify against original")
                    score_cap_unit = True
                    break
    tail = rem_wo_unit
    tf = FLAG_TRAIL.search(tail)
    if tf:
        printed_flag = printed_flag or _flag_norm(tf.group("f"))
        tail = tail[:tf.start()]
    ref_text_src = s[pre_range.start():pre_range.end()] if pre_range else tail
    ref_lo, ref_hi, ref_raw, notes = parse_ranges(ref_text_src, sex)
    issues.extend(notes)
    has_range = ref_lo is not None or ref_hi is not None

    # require evidence that this is a result row
    if entry is None and not (unit_raw or has_range or printed_flag):
        return None
    if wrapped:
        issues.append("name and values were on adjacent lines; verify row pairing")

    # ---- confidence per component
    val_words = _conf_in(spans, val.start(), val.end())
    name_words = _conf_in(spans, 0, val.start() if name_end is None else name_end)
    unit_words = _conf_in(spans, *unit_span) if unit_span else []
    rng_words = _conf_in(spans, rem_start + (tail.find(ref_raw) if ref_raw and ref_raw in tail else 0),
                         rem_start + len(rem)) if has_range else []
    comp = [min([w.conf for w in val_words] or [0]), min([w.conf for w in name_words] or [0])]
    comp.append(min([w.conf for w in unit_words] or [100 if not unit_raw else 0]) if unit_raw else 100)
    comp.append(min([w.conf for w in rng_words] or [100]) if has_range else 100)
    score = (2 * comp[0] + comp[1] + comp[2] + comp[3]) / 5 / 100.0
    alternatives = []
    disputed = [w for w in val_words if w.disputed]
    if disputed:
        for w in disputed:
            alternatives.extend(w.alt)
        issues.append(f"independent readings of the result disagree (read '{num_raw}', alternative(s) {sorted(set(alternatives))}); verify against original")
        score = min(score, 0.4)
    if any(w.disputed for w in rng_words):
        issues.append("reference range digits read inconsistently; verify against original")
        score = min(score, 0.5)

    # short abbreviations (Ca, K, Na, Hb, TG...) are ambiguous (e.g. tumour marker 'CA 125'): only map them
    # when the unit is compatible with the test, otherwise leave the row unmapped instead of guessing
    if entry is not None and matched_alias and len(matched_alias) <= 3 and fuzzy_score is None:
        _, _compatible = C.convert_to_canonical(entry, value, unit_norm)
        if not _compatible:
            issues.append(f"abbreviation '{matched_alias}' could not be confirmed as {entry['name']} (unit '{unit_raw}' not compatible); test left unmapped")
            entry = None
            score = min(score, 0.45)  # likely a different test (e.g. 'CA 125'): needs manual review
            force_low = True
    # ---- catalog-based validation
    code = entry["code"] if entry else None
    canon_value = None
    unit_ok = None
    ref_source = None
    status = "UNKNOWN"
    critical = False
    suggestions = []
    if entry:
        if unit_norm is None:
            issues.append("unit not found on this row")
            score *= 0.88
        canon_value, unit_ok = C.convert_to_canonical(entry, value, unit_norm)
        if unit_norm is not None and not unit_ok:
            issues.append(f"unit '{unit_raw}' is not expected for {entry['name']}; verify (value not range-checked)")
            score *= 0.8
        plaus = entry["plausible"]
        if unit_ok and not (plaus[0] <= canon_value <= plaus[1]):
            suggestions = _suggest_decimal(num_raw, plaus)
            issues.append(f"value {num_raw} is physiologically implausible for {entry['name']}"
                          + (f"; a lost decimal point is possible (e.g. {suggestions}) - NOT applied" if suggestions else "; possible OCR digit error or unit mismatch"))
            score = min(score, 0.45)
        crit = entry.get("critical")
        if crit and unit_ok and cmp_ is None and plaus[0] <= canon_value <= plaus[1]:
            critical = canon_value <= crit[0] or canon_value >= crit[1]
    else:
        issues.append("test is not in the built-in catalogue; reference-range/AI analysis limited to the report's own range")
        score *= 0.9

    # ---- status
    if has_range and cmp_ is None:
        ref_source = "report"
        if ref_lo is not None and value < ref_lo:
            status = "LOW"
        elif ref_hi is not None and value > ref_hi:
            status = "HIGH"
        else:
            status = "NORMAL"
    elif entry and unit_ok and cmp_ is None:
        rng, which = C.fallback_range(entry, sex)
        if rng:
            ref_source = "catalog_fallback"
            lo, hi = rng
            status = "LOW" if canon_value < lo else "HIGH" if canon_value > hi else "NORMAL"
            issues.append("no reference range on the row; generic adult range used - verify against laboratory range")
            ref_lo, ref_hi = lo, hi  # expressed in canonical unit
        else:
            issues.append("sex-specific generic range needs patient sex; status not computed")
    if cmp_ is not None:
        issues.append(f"result is a limit value ('{cmp_}{num_raw}'); status not computed automatically")
    if status == "UNKNOWN" and printed_flag in ("HIGH", "LOW"):
        status = printed_flag
    if printed_flag and status in ("LOW", "HIGH", "NORMAL") and ref_source:
        pf = printed_flag if printed_flag in ("LOW", "HIGH") else None
        if (pf and status != pf) or (not pf and printed_flag == "ABNORMAL" and status == "NORMAL") or (pf is None and printed_flag not in ("CRITICAL", "ABNORMAL") and status != "NORMAL"):
            issues.append(f"printed flag ({printed_flag}) disagrees with computed status ({status}); value, range or flag may be misread")
            score = min(score, 0.5)
    elif not printed_flag and status in ("LOW", "HIGH") and ref_source == "report":
        pass  # many reports print no flags; not an issue

    if score_cap_unit:
        score = min(score, 0.8)
    level = "high" if score >= 0.85 and not issues_major(issues) else "medium" if score >= 0.65 else "low"
    if issues_major(issues) and level == "high":
        level = "medium"
    if disputed or force_low or any("implausible" in i or "disagrees" in i for i in issues):
        level = "low"
    x0, y0, x1, y1 = line.bbox
    return {
        "page": line.page,
        "line_text": s,
        "name_raw": name_text,
        "test_code": code,
        "name": entry["name"] if entry else name_text,
        "value_raw": (cmp_ or "") + num_raw,
        "value": value if cmp_ is None else None,
        "comparator": cmp_,
        "unit_raw": unit_raw,
        "unit": unit_raw,
        "ref_raw": ref_raw or None,
        "ref_low": ref_lo,
        "ref_high": ref_hi,
        "ref_source": ref_source,
        "printed_flag": printed_flag,
        "status": status,
        "critical": bool(critical),
        "confidence": round(max(0.0, min(1.0, score)), 3),
        "confidence_level": level,
        "issues": issues,
        "alternatives": sorted(set(alternatives)),
        "suggestions": suggestions,
        "bbox": [round(v, 1) for v in (x0, y0, x1, y1)],
        "canonical_value": canon_value if (canon_value is not None and unit_ok) else None,
    }


def issues_major(issues) -> bool:
    return any(k in i for i in issues for k in ("fuzzy", "adjacent lines", "not expected", "unit not found", "garbled"))


def _unreadable(line, s, entry, name_text, w, spans, msg=None):
    raw = w.text if w is not None else ""
    return {
        "page": line.page, "line_text": s, "name_raw": name_text, "test_code": entry["code"] if entry else None,
        "name": entry["name"] if entry else name_text, "value_raw": raw, "value": None, "comparator": None,
        "unit_raw": None, "unit": None, "ref_raw": None, "ref_low": None, "ref_high": None, "ref_source": None,
        "printed_flag": None, "status": "UNKNOWN", "critical": False, "confidence": 0.2, "confidence_level": "low",
        "issues": [msg or f"numeric token '{raw}' contains letters that look like digits (O/l/I/S/B); not converted - enter value manually"],
        "alternatives": [], "suggestions": [], "bbox": [round(v, 1) for v in line.bbox], "canonical_value": None,
    }


def is_heading(text: str) -> bool:
    t = text.strip()
    if not t or re.search(r"\d", t) or len(t) > 70:
        return False
    letters = [c for c in t if c.isalpha()]
    if len(letters) < 4:
        return False
    return sum(c.isupper() for c in letters) / len(letters) > 0.7 or any(
        re.search(p, t, re.IGNORECASE) for p in C.PANEL_HEADINGS.values())


def parse_lab_lines(lines: list, sex: Optional[str] = None):
    """Parse all lines. Returns (results, unparsed_lines, headings)."""
    results, unparsed, headings = [], [], []
    col_order = "result_first"
    pending = None
    section = None
    for i, ln in enumerate(lines):
        text = ln.text
        hdr = detect_header(text)
        if hdr:
            col_order = hdr
            pending = None
            continue
        if is_heading(text):
            headings.append({"text": text.strip(), "page": ln.page})
            section = text.strip()
            pending = None
            continue
        r = parse_line(ln, sex=sex, col_order=col_order)
        if r is None and pending is not None:
            r = parse_line(ln, sex=sex, col_order=col_order, pending_name=pending)
        if r is not None:
            r["section"] = section
            results.append(r)
            pending = None
            continue
        # remember a name-only line (possible wrapped row)
        pm = C.match_alias_prefix(text)
        if pm and not re.search(r"\d", text[pm[1]:]):
            pending = text[:pm[1]].strip()
        else:
            pending = None
        unparsed.append({"page": ln.page, "text": text.strip()})
    return results, unparsed, headings
