"""Multi-stage document extraction pipeline.

identify -> (text layer | rasterise+OCR | DOCX native) -> preprocess ->
OCR (Tesseract, fallback chain) -> numeric re-read validation -> layout ->
lab parsing -> classification. Nothing is silently corrected.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import time
import zipfile
from pathlib import Path
from typing import Optional, Union

import cv2
import numpy as np

from .engines import TesseractEngine, PaddleEngine, norm_numeric
from .layout import group_lines, page_text, reconstruct_tables
from .preprocess import load_images, preprocess
from .types import Line, PageResult, Word
from ..labs import doc_info
from ..labs.parser import parse_lab_lines

TESS = TesseractEngine()
PADDLE = PaddleEngine()
PURE_NUM = re.compile(r"^[<>≤≥]?\d[\d,.\-–]*$")
MIN_TEXT_CHARS = 25


# ------------------------------------------------------------ identification
def identify(data: bytes, filename: str = "") -> str:
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" in z.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            pass
        return "unsupported"
    if data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff" or data[:4] in (b"II*\x00", b"MM\x00*") \
            or data[:2] == b"BM" or (data[:4] == b"RIFF" and data[8:12] == b"WEBP") or data[:3] == b"GIF":
        return "image"
    if filename.lower().endswith((".txt",)):
        return "text"
    return "unsupported"


# ------------------------------------------------------------------ OCR core
def _quick_score(gray: np.ndarray) -> float:
    try:
        words = TESS.recognize(gray, psm=6)
    except Exception:
        return 0.0
    return float(sum(w.conf for w in words if w.conf >= 60 and len(w.text) >= 3 and w.text.isalpha()))


def _score(words: list) -> float:
    return float(sum(w.conf for w in words if w.conf >= 50))


def _mean_conf(words: list) -> float:
    return sum(w.conf for w in words) / len(words) if words else 0.0


def _same_text(a: str, b: str) -> bool:
    f = lambda t: t.replace("–", "-").replace(",", "").replace(" ", "")
    return f(a) == f(b)


def _align_check(primary: list, other: list):
    """Flag numeric words whose independent readings differ (variant comparison)."""
    if not other:
        return
    for w in primary:
        if not PURE_NUM.match(w.text):
            continue
        best, bd = None, 1e9
        for o in other:
            d = abs(o.cx - w.cx) + abs(o.cy - w.cy)
            if d < bd:
                best, bd = o, d
        if best is not None and bd < 0.8 * w.h and PURE_NUM.match(best.text) and _differs(w.text, best.text) and _differs(best.text, w.text):
            w.disputed = True
            w.alt.append(best.text)


def _differs(primary: str, reread: str) -> bool:
    """True if the isolated re-read contradicts the primary reading.

    A re-read that merely lacks a decimal point the primary has is ignored
    (isolated crops often drop it); a re-read that HAS a decimal point the
    primary lacks is a real disagreement (8.5 read as 85).
    """
    a = primary.replace("–", "-").replace(",", "").replace(" ", "")
    b = reread.replace("–", "-").replace(",", "").replace(" ", "")
    if a == b:
        return False
    if "." in a and "." not in b and a.replace(".", "") == b:
        return False
    return True


def _verify_numbers(gray: np.ndarray, words: list):
    """Independent second reading of each pure-numeric token (cell re-read)."""
    for w in words:
        if not PURE_NUM.match(w.text) or w.h < 8:
            continue
        try:
            txt, conf = TESS.read_cell(gray, (w.x0, w.y0, w.x1, w.y1))
        except Exception:
            continue
        if txt and conf >= 50 and _differs(w.text, txt):
            w.disputed = True
            if txt not in w.alt:
                w.alt.append(txt)


def ocr_image(img: np.ndarray, page_no: int = 1, enable_orientation: bool = True,
              preview_path: Optional[str] = None, method: str = "ocr") -> PageResult:
    warnings: list = []
    t0 = time.time()
    variants, meta = preprocess(img, ocr_score_fn=_quick_score if enable_orientation else None,
                                enable_orientation=enable_orientation)
    enh, binv = variants["enhanced"], variants["binary"]
    engine_used = "tesseract"
    cand = {}
    cand["enhanced/psm6"] = (TESS.recognize(enh, 6, page_no), enh)
    w1 = cand["enhanced/psm6"][0]
    need_second = (_mean_conf(w1) < 88) or len(w1) < 40
    if need_second:
        cand["binary/psm6"] = (TESS.recognize(binv, 6, page_no), binv)
    best_key = max(cand, key=lambda k: _score(cand[k][0]))
    words, gray = cand[best_key]
    # weak result: try alternative page-segmentation modes
    if _mean_conf(words) < 65 or len(words) < 10:
        for psm in (4, 11, 3):
            try:
                alt = TESS.recognize(gray, psm, page_no)
            except Exception:
                continue
            if _score(alt) > _score(words):
                words, best_key = alt, f"{best_key.split('/')[0]}/psm{psm}"
        meta["psm_fallback"] = best_key
    # optional PaddleOCR fallback when Tesseract stays weak (untested in sandbox)
    if (_mean_conf(words) < 55 or len(words) < 6) and PADDLE.available():
        try:
            pw = PADDLE.recognize(gray, page=page_no)
            if _score(pw) > _score(words):
                words, engine_used = pw, "paddleocr"
                warnings.append("Tesseract result was weak; PaddleOCR fallback used")
        except Exception as e:  # model weights missing etc.
            warnings.append(f"PaddleOCR fallback unavailable: {type(e).__name__}")
    other = [c for k, c in cand.items() if k != best_key]
    if other and engine_used == "tesseract":
        _align_check(words, other[0][0])
    if engine_used == "tesseract":
        _verify_numbers(gray, words)
    for w in words:
        w.page = page_no
    lines = group_lines(words, page_no)
    mc = _mean_conf(words) / 100.0
    low_share = sum(1 for w in words if w.conf < 50) / max(1, len(words))
    if len(words) < 10:
        warnings.append("Very little text was recognised on this page; it may be blank, too blurry or unreadable.")
    if mc < 0.6:
        warnings.append(f"Low OCR confidence ({mc:.0%}); results need careful manual review.")
    if low_share > 0.15:
        warnings.append(f"{low_share:.0%} of words were read with low confidence.")
    n_disp = sum(1 for w in words if w.disputed)
    if n_disp:
        warnings.append(f"{n_disp} numeric value(s) were read differently by independent passes; flagged for review.")
    meta["selected_pass"] = best_key
    meta["seconds"] = round(time.time() - t0, 1)
    if preview_path:
        small = enh
        if max(small.shape) > 2400:
            s = 2400 / max(small.shape)
            small = cv2.resize(small, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            meta["preview_scale"] = round(s, 4)
        cv2.imwrite(preview_path, small, [cv2.IMWRITE_JPEG_QUALITY, 72])
    return PageResult(page_no=page_no, method=method, engine=engine_used, lines=lines,
                      text=page_text(lines), confidence=mc, tables=reconstruct_tables(lines),
                      warnings=warnings, preprocessing=meta, width=int(gray.shape[1]), height=int(gray.shape[0]))


# --------------------------------------------------------------------- PDF
def _is_digital(page, text: str) -> tuple:
    chars = len(re.sub(r"\s", "", text))
    garbled = text.count("\ufffd") / max(1, len(text))
    imgs = page.get_images(full=True)
    big_img = False
    if imgs:
        try:
            area = page.rect.width * page.rect.height
            for im in imgs:
                for r in page.get_image_rects(im[0]):
                    if r.width * r.height > 0.5 * area:
                        big_img = True
        except Exception:
            pass
    if garbled > 0.1:
        return False, "garbled text layer"
    if chars < MIN_TEXT_CHARS:
        return False, "no usable text layer"
    if big_img and chars < 200:
        return False, "page is a large image with little text"
    return True, "text layer"


def _pdf_pages(data: bytes, dpi: int, preview_dir: Optional[str], enable_orientation: bool,
               cross_check: bool, errors: list):
    import fitz
    import pdfplumber
    doc = fitz.open(stream=data, filetype="pdf")
    if doc.needs_pass:
        errors.append("PDF is password-protected; it cannot be read without the password.")
        return [], "pdf_encrypted", None
    plumb = None
    try:
        plumb = pdfplumber.open(io.BytesIO(data))
    except Exception:
        plumb = None
    pages, kinds, cross = [], [], {}
    for i, page in enumerate(doc, start=1):
        text = page.get_text()
        digital, why = _is_digital(page, text)
        prev = os.path.join(preview_dir, f"page_{i}.jpg") if preview_dir else None
        if digital:
            kinds.append("digital")
            words = [Word(text=w[4], conf=100.0, x0=w[0], y0=w[1], x1=w[2], y1=w[3], page=i)
                     for w in page.get_text("words") if w[4].strip()]
            lines = group_lines(words, i)
            tables = []
            if plumb is not None:
                try:
                    for t in plumb.pages[i - 1].extract_tables():
                        rows = [[(c or "").strip() for c in r] for r in t if any(c for c in r)]
                        if rows:
                            tables.append({"source": "pdf_ruled", "rows": rows})
                except Exception:
                    pass
            if not tables:
                tables = reconstruct_tables(lines)
            pw = []
            if len(words) < 10:
                pw.append("Very little text on this page.")
            pr = PageResult(page_no=i, method="text_layer", engine="pymupdf", lines=lines, text=page_text(lines),
                            confidence=1.0, tables=tables, warnings=pw, preprocessing={},
                            width=int(page.rect.width), height=int(page.rect.height))
            if prev:
                pix = page.get_pixmap(dpi=110)
                pix.save(prev)
            if cross_check:
                pm = page.get_pixmap(dpi=dpi)
                img = cv2.imdecode(np.frombuffer(pm.tobytes("png"), np.uint8), cv2.IMREAD_COLOR)
                ocr_pr = ocr_image(img, i, enable_orientation=enable_orientation)
                layer = sorted(norm_numeric(w.text) for w in words if re.search(r"\d", w.text))
                got = sorted(norm_numeric(w.text) for w in ocr_pr.words if re.search(r"\d", w.text))
                from collections import Counter
                cl, cg = Counter(layer), Counter(got)
                cross[i] = {"numeric_tokens_in_text_layer": sum(cl.values()), "numeric_tokens_in_ocr": sum(cg.values()),
                            "missing_in_ocr": sorted((cl - cg).elements()), "extra_in_ocr": sorted((cg - cl).elements())}
            pages.append(pr)
        else:
            kinds.append("scanned")
            pix = page.get_pixmap(dpi=dpi)
            img = cv2.imdecode(np.frombuffer(pix.tobytes("png"), np.uint8), cv2.IMREAD_COLOR)
            pr = ocr_image(img, i, enable_orientation=enable_orientation, preview_path=prev)
            pr.warnings.insert(0, f"Page rasterised at {dpi} dpi and OCR'd ({why}).")
            pages.append(pr)
    if all(k == "digital" for k in kinds):
        kind = "digital_pdf"
    elif all(k == "scanned" for k in kinds):
        kind = "scanned_pdf"
    else:
        kind = "mixed_pdf"
    return pages, kind, (cross or None)


# -------------------------------------------------------------------- DOCX
def _docx_pages(data: bytes, preview_dir, enable_orientation, errors: list):
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    d = docx.Document(io.BytesIO(data))
    lines, y = [], 0.0

    def add_line(cells: list, is_table: bool):
        nonlocal y
        words, x = [], 0.0
        for c in cells:
            for tok in c.split():
                words.append(Word(tok, 100.0, x, y, x + 8 * len(tok), y + 14, 1))
                x += 8 * len(tok) + 8
            x += 40
        if words:
            lines.append(Line(words=words, page=1, cells=cells if is_table else None))
        y += 20

    def walk(parent):
        for child in parent.element.body.iterchildren():
            if child.tag.endswith("}p"):
                add_line([Paragraph(child, d).text.strip()], False) if Paragraph(child, d).text.strip() else None
            elif child.tag.endswith("}tbl"):
                t = Table(child, d)
                for row in t.rows:
                    cells, seen = [], set()
                    for c in row.cells:
                        if id(c._tc) in seen:
                            continue
                        seen.add(id(c._tc))
                        cells.append(re.sub(r"\s+", " ", c.text).strip())
                    add_line([c for c in cells if c] or [""], True)

    for sec in d.sections:
        for p in list(sec.header.paragraphs):
            if p.text.strip():
                add_line([p.text.strip()], False)
    walk(d)
    for sec in d.sections:
        for p in list(sec.footer.paragraphs):
            if p.text.strip():
                add_line([p.text.strip()], False)
    pages = []
    if lines:
        pages.append(PageResult(page_no=1, method="docx_text", engine="python-docx", lines=lines,
                                text=page_text(lines), confidence=1.0, tables=[], warnings=[]))
    # embedded images (e.g. a pasted scan) are OCR'd as extra pages
    seen = set()
    n = len(pages)
    for rel in d.part.rels.values():
        if "image" in rel.reltype:
            blob = rel.target_part.blob
            h = hashlib.sha1(blob).hexdigest()
            if h in seen:
                continue
            seen.add(h)
            try:
                frames = load_images(blob)
            except Exception:
                continue
            for img in frames:
                if min(img.shape[:2]) < 250:  # logos/icons
                    continue
                n += 1
                prev = os.path.join(preview_dir, f"page_{n}.jpg") if preview_dir else None
                pr = ocr_image(img, n, enable_orientation=enable_orientation, preview_path=prev, method="docx_image_ocr")
                pr.warnings.insert(0, "Text recovered by OCR from an image embedded in the DOCX file.")
                pages.append(pr)
    return pages


# -------------------------------------------------------------------- main
def process_document(source: Union[str, bytes, Path], filename: str = "", sex_hint: Optional[str] = None,
                     preview_dir: Optional[str] = None, dpi: int = 300, enable_orientation: bool = True,
                     cross_check: bool = False, include_words: bool = True) -> dict:
    t0 = time.time()
    if isinstance(source, (str, Path)):
        filename = filename or str(source)
        data = Path(source).read_bytes()
    else:
        data = source
    errors: list = []
    warnings: list = []
    if preview_dir:
        os.makedirs(preview_dir, exist_ok=True)
    kind = identify(data, filename)
    pages: list = []
    cross = None
    try:
        if kind == "pdf":
            pages, kind, cross = _pdf_pages(data, dpi, preview_dir, enable_orientation, cross_check, errors)
        elif kind == "image":
            frames = load_images(data)
            for i, img in enumerate(frames, start=1):
                prev = os.path.join(preview_dir, f"page_{i}.jpg") if preview_dir else None
                pages.append(ocr_image(img, i, enable_orientation=enable_orientation, preview_path=prev))
        elif kind == "docx":
            pages = _docx_pages(data, preview_dir, enable_orientation, errors)
        elif kind == "text":
            txt = data.decode("utf-8", errors="replace")
            lines = []
            for j, ln in enumerate(txt.splitlines()):
                words = [Word(t, 100.0, 8 * k, 20 * j, 8 * k + 6, 20 * j + 14, 1) for k, t in enumerate(ln.split())]
                if words:
                    lines.append(Line(words=words, page=1))
            pages = [PageResult(1, "text_layer", "plain", lines, txt, 1.0)]
        else:
            errors.append("Unsupported or unrecognised file type. Supported: PDF, JPG/PNG/TIFF/BMP/WEBP, DOCX.")
    except Exception as e:  # never report success on failure
        errors.append(f"Extraction failed: {type(e).__name__}: {e}")
    if not pages and not errors:
        errors.append("No readable content was extracted from this file.")

    all_lines = [ln for p in pages for ln in p.lines]
    full_text = "\n\n".join(f"--- Page {p.page_no} ---\n{p.text}" for p in pages)
    header = doc_info.extract_header(all_lines) if all_lines else {}
    sex = sex_hint or (header.get("sex") or {}).get("value")
    lab_results, unparsed, headings = parse_lab_lines(all_lines, sex=sex) if all_lines else ([], [], [])
    for u in unparsed:
        u["has_numbers"] = bool(re.search(r"\d", u["text"]))
    doc_type, type_scores = doc_info.classify(full_text, len(lab_results))
    medications = doc_info.extract_medications(all_lines) if doc_type in ("prescription", "consultation_note", "unknown") else []
    tests_ordered = doc_info.extract_tests_ordered(all_lines) if doc_type != "lab_report" else []
    consult = doc_info.extract_consult_fields(all_lines) if doc_type in ("consultation_note", "prescription") else {}
    panels = doc_info.infer_panels(lab_results, headings) if lab_results else []

    for p in pages:
        for w in p.warnings:
            warnings.append(f"Page {p.page_no}: {w}")
    if doc_type == "lab_report" and not lab_results and pages:
        warnings.append("Document looks like a laboratory report but no result rows could be parsed. Review the extracted text.")
    header_like = re.compile(r"patient|collected|reported|referred|page\s*\d+\s*of|age\s*/?\s*sex|\bdate\b|\bid\b|\bph\b|\bphone\b", re.I)
    num_lines = [u for u in unparsed if u["has_numbers"] and len(u["text"]) > 6 and not header_like.search(u["text"])]
    if lab_results and num_lines:
        warnings.append(f"{len(num_lines)} line(s) containing numbers were not parsed as lab results; see unparsed lines.")
    page_confs = [p.confidence for p in pages]
    field_confs = [r["confidence"] for r in lab_results]
    overall = (sum(field_confs) / len(field_confs)) if field_confs else (sum(page_confs) / len(page_confs) if page_confs else 0.0)
    needs_review = bool(errors) or any(r["confidence_level"] != "high" for r in lab_results) or \
        any(m["needs_review"] for m in medications) or any("confidence" in w.lower() or "differently" in w.lower() for w in warnings)

    return {
        "file": {"name": os.path.basename(filename), "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()},
        "kind": kind, "doc_type": doc_type, "doc_type_scores": type_scores, "page_count": len(pages),
        "pages": [p.to_dict(include_words=include_words) for p in pages],
        "full_text": full_text, "header": header, "lab_results": lab_results, "panels": panels,
        "headings": headings, "unparsed_lines": unparsed, "medications": medications,
        "tests_ordered": tests_ordered, "consultation": consult, "warnings": warnings, "errors": errors,
        "overall_confidence": round(overall, 3), "needs_review": needs_review, "cross_check": cross,
        "processing_seconds": round(time.time() - t0, 1),
    }
