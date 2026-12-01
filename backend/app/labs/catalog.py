"""Laboratory test catalogue: names, aliases, units, generic adult ranges.

Generic ranges here are FALLBACKS only. The range printed on the report
(laboratory-specific) always takes precedence. Values are typical adult
ranges and must not be applied to children or pregnancy without review.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).parent / "data" / "lab_catalog.json"

SUPERSCRIPTS = {"³": "^3", "⁶": "^6", "⁹": "^9", "¹²": "^12", "×": "x"}


def norm_unit(u: str) -> str:
    u = u.strip().lower()
    for k, v in SUPERSCRIPTS.items():
        u = u.replace(k, v)
    u = u.replace("µ", "u").replace("μ", "u")
    u = re.sub(r"\s+", "", u)
    u = re.sub(r"(?<=/d)i$", "l", u)  # g/dI -> g/dl
    u = u.replace("/di", "/dl").replace("/ml", "/ml")
    u = u.replace("1sthr", "1sthr").replace("mm3", "cumm")
    return u


_UNIT_PATTERNS = [
    r"(?:x\s*)?10\s*[\^*“”\"'‘’`´]?\s*\d{0,2}\s*/\s*(?:[uµμ]\s*[lLI]|[lLI]|cumm|mm3)",
    r"million\s*/\s*(?:cumm|[uµμ][lLI]|mm3)",
    r"lakhs?\s*/\s*(?:cumm|mm3)",
    r"(?:cells|thou|k|m)\s*/\s*(?:cumm|[uµμ][lLI]|mm3)",
    r"/\s*(?:cumm|[uµμ][lLI]|mm3)",
    r"mm\s*/\s*(?:1st\s*)?(?:hr|h|hour)",
    r"(?:mg|g|[uµμn]g|pg|mmol|[uµμ]mol|mEq|mIU|[uµμ]IU|IU|U|ng|pmol|nmol)\s*/\s*(?:d\s*[lLI]|m\s*[lLI]|[lLI])",
    r"f[lL]\b",
    r"\bpg\b",
    r"%",
]
UNIT_RE = re.compile("(?:" + "|".join(_UNIT_PATTERNS) + ")", re.IGNORECASE)


def canon_unit(u: str):
    """Canonicalise OCR-garbled 10^n/L style units. Returns (unit, garbled)."""
    m = re.match(r"^x?10([^\d/]*)(\d{0,2})/(ul|l|cumm)$", u)
    if not m:
        return u, False
    junk, d, den = m.groups()
    exp = "12" if d.endswith("12") else (d[-1] if d and d[-1] in "369" else None)
    if exp is None:
        return u, True
    garbled = junk not in ("", "^") or (len(d) > 1 and d != "12")
    return f"10^{exp}/{den}", garbled


def find_unit(text: str):
    """Return (surface, start, end, normalized, garbled) of the first unit in text."""
    for m in UNIT_RE.finditer(text):
        n = norm_unit(m.group(0))
        n, garbled = canon_unit(n)
        return m.group(0), m.start(), m.end(), n, garbled
    return None


def fuzzy_unit(token: str, entry: dict):
    """Best fuzzy match of a garbled token to the units valid for this test."""
    from rapidfuzz import process, fuzz
    t = norm_unit(token)
    if len(t) < 2 or re.search(r"\d", t):
        return None
    res = process.extractOne(t, list(entry["unit_scales"].keys()), scorer=fuzz.ratio, score_cutoff=58)
    return (res[0], res[1]) if res else None


def _norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())


@lru_cache(maxsize=1)
def load_catalog() -> list:
    return json.loads(DATA.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def by_code() -> dict:
    return {e["code"]: e for e in load_catalog()}


@lru_cache(maxsize=1)
def alias_table() -> list:
    """[(alias, entry, compiled_prefix_regex)] longest alias first."""
    rows = []
    for e in load_catalog():
        for a in e["aliases"]:
            parts = [re.escape(p) for p in a.split()]
            rx = re.compile(r"^[\W_]*(?:\d{1,2}[.)]\s+)?" + r"\s*".join(parts) + r"(?=[\s:.,(\-/]|$)", re.IGNORECASE)
            rows.append((a, e, rx))
    rows.sort(key=lambda r: -len(r[0]))
    return rows


@lru_cache(maxsize=1)
def alias_norm_map() -> dict:
    m = {}
    for e in load_catalog():
        for a in e["aliases"]:
            m[_norm_name(a)] = e
    return m


def match_alias_prefix(line: str):
    for alias, e, rx in alias_table():
        m = rx.match(line)
        if m:
            return e, m.end(), alias
    return None


def fuzzy_match(name: str, cutoff: int = 86):
    from rapidfuzz import process, fuzz
    n = _norm_name(name)
    if len(n) < 3:
        return None
    mp = alias_norm_map()
    res = process.extractOne(n, list(mp.keys()), scorer=fuzz.ratio, score_cutoff=cutoff)
    if res:
        return mp[res[0]], res[1]
    return None


def convert_to_canonical(entry: dict, value: float, unit_norm):
    """Convert value to the catalogue's canonical unit. Returns (value, ok)."""
    if unit_norm is None:
        return value, False
    sc = entry["unit_scales"].get(unit_norm)
    if sc is None:
        return value, False
    return value * sc, True


def fallback_range(entry: dict, sex):
    """Generic adult range for sex (or None if sex-specific and sex unknown)."""
    ref = entry["ref"]
    if "all" in ref:
        return ref["all"], "all"
    if sex in ("male", "female"):
        return ref[sex], sex
    return None, "sex_unknown"


PANEL_HEADINGS = {
    "CBC": r"complete blood count|\bcbc\b|haematology|hematology|full blood count",
    "LFT": r"liver function|\blft\b|hepatic",
    "RENAL": r"renal function|kidney function|\brft\b|\bkft\b|urea.{0,4}electrolytes|\bu\s*&\s*e\b",
    "LIPID": r"lipid profile|lipid panel",
    "GLUCOSE": r"glucose|blood sugar|diabetes|hba1c",
    "THYROID": r"thyroid",
    "IRON": r"iron studies|iron profile|iron panel",
    "VITAMINS": r"vitamin",
    "ELECTROLYTES": r"electrolytes",
    "INFLAMMATION": r"inflammat|c-reactive",
}
