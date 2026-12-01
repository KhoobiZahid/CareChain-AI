"""Generate SYNTHETIC medical documents (with ground truth) for OCR testing.

All patient data is invented. Variants: digital PDF, multi-page, ruled tables,
reverse column order, scanned PDF, photograph, rotated, blurred, low-resolution,
noisy/low-contrast, DOCX, plus a consultation->orders->reports->prescription chain.
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import cv2
import fitz
import img2pdf
import numpy as np
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle

OUT = Path(__file__).resolve().parent.parent / "sample_docs"
GT = OUT / "ground_truth"
random.seed(7)
np.random.seed(7)

PATIENT = {"name": "Ayesha Khan", "age": "34", "sex": "female", "id": "CC-10428", "doctor": "Dr. Imran Shah"}

# code, display name, value, unit, ref text, ref_low, ref_high, printed flag
CBC = [
    ("HGB", "Hemoglobin", "8.5", "g/dL", "12.0 - 15.5", 12.0, 15.5, "L"),
    ("RBC", "RBC Count", "3.6", "10^6/uL", "4.1 - 5.1", 4.1, 5.1, "L"),
    ("HCT", "Hematocrit", "28.4", "%", "36 - 46", 36, 46, "L"),
    ("MCV", "MCV", "72.5", "fL", "80 - 100", 80, 100, "L"),
    ("MCH", "MCH", "23.6", "pg", "27 - 33", 27, 33, "L"),
    ("MCHC", "MCHC", "32.5", "g/dL", "32 - 36", 32, 36, ""),
    ("RDW", "RDW-CV", "16.8", "%", "11.5 - 14.5", 11.5, 14.5, "H"),
    ("WBC", "Total Leucocyte Count", "7.2", "x10^3/uL", "4.0 - 11.0", 4.0, 11.0, ""),
    ("PLT", "Platelet Count", "385", "x10^3/uL", "150 - 450", 150, 450, ""),
    ("NEUT_PCT", "Neutrophils", "58", "%", "40 - 70", 40, 70, ""),
    ("LYMPH_PCT", "Lymphocytes", "32", "%", "20 - 40", 20, 40, ""),
    ("ESR", "ESR", "38", "mm/hr", "0 - 20", 0, 20, "H"),
]
LFT = [
    ("ALT", "ALT (SGPT)", "28", "U/L", "7 - 56", 7, 56, ""),
    ("AST", "AST (SGOT)", "142", "U/L", "8 - 48", 8, 48, "H"),
    ("ALP", "Alkaline Phosphatase", "310", "U/L", "44 - 147", 44, 147, "H"),
    ("BIL_T", "Bilirubin Total", "2.4", "mg/dL", "0.1 - 1.2", 0.1, 1.2, "H"),
    ("BIL_D", "Bilirubin Direct", "0.9", "mg/dL", "0.0 - 0.3", 0.0, 0.3, "H"),
    ("ALB", "Albumin", "3.1", "g/dL", "3.5 - 5.0", 3.5, 5.0, "L"),
    ("TP", "Total Protein", "6.4", "g/dL", "6.0 - 8.3", 6.0, 8.3, ""),
]
LIPID = [
    ("CHOL", "Total Cholesterol", "248", "mg/dL", "< 200", None, 200, "H"),
    ("TG", "Triglycerides", "210", "mg/dL", "< 150", None, 150, "H"),
    ("HDL", "HDL Cholesterol", "38", "mg/dL", "50 - 100", 50, 100, "L"),
    ("LDL", "LDL Cholesterol", "168", "mg/dL", "< 100", None, 100, "H"),
]
MISC = [
    ("GLU_F", "Fasting Blood Sugar", "112", "mg/dL", "70 - 99", 70, 99, "H"),
    ("HBA1C", "HbA1c", "6.1", "%", "4.0 - 5.6", 4.0, 5.6, "H"),
    ("CREAT", "Creatinine", "0.9", "mg/dL", "0.6 - 1.1", 0.6, 1.1, ""),
    ("K", "Potassium", "4.2", "mmol/L", "3.5 - 5.1", 3.5, 5.1, ""),
    ("NA", "Sodium", "139", "mmol/L", "135 - 145", 135, 145, ""),
    ("FERR", "Ferritin", "6", "ng/mL", "11 - 307", 11, 307, "L"),
    ("VITD", "Vitamin D", "14", "ng/mL", "30 - 100", 30, 100, "L"),
    ("B12", "Vitamin B12", "180", "pg/mL", "200 - 900", 200, 900, "L"),
]


def status_of(v, lo, hi):
    v = float(v)
    if lo is not None and v < lo:
        return "LOW"
    if hi is not None and v > hi:
        return "HIGH"
    return "NORMAL"


def gt_tests(rows):
    return [{"code": c, "name": n, "value": v, "unit": u, "ref_low": lo, "ref_high": hi,
             "status": status_of(v, lo, hi)} for (c, n, v, u, rt, lo, hi, f) in rows]


class Doc:
    def __init__(self, path):
        self.c = canvas.Canvas(str(path), pagesize=A4)
        self.W, self.H = A4
        self.text = []

    def t(self, x, y, s, size=10, bold=False):
        self.c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        self.c.drawString(x, y, s)
        self.text.append(s)

    def header(self, p, title, lab="Al-Shifa Diagnostic Laboratory, Peshawar", date="12/03/2026"):
        self.t(40, self.H - 45, lab, 15, True)
        self.t(40, self.H - 62, title, 11, True)
        self.c.line(40, self.H - 68, self.W - 40, self.H - 68)
        self.t(40, self.H - 86, f"Patient Name: {p['name']}     Age/Sex: {p['age']} Y / {'F' if p['sex']=='female' else 'M'}     Patient ID: {p['id']}")
        self.t(40, self.H - 100, f"Collected: {date}     Reported: {date}     Referred By: {p['doctor']}")
        self.c.line(40, self.H - 108, self.W - 40, self.H - 108)
        return self.H - 128

    def table_simple(self, y, rows, section, reverse=False):
        self.t(40, y, section, 11, True)
        y -= 16
        if reverse:
            heads = [("Test Name", 40), ("Reference Range", 215), ("Result", 330), ("Unit", 395), ("Flag", 480)]
        else:
            heads = [("Test Name", 40), ("Result", 215), ("Flag", 270), ("Unit", 310), ("Reference Range", 400)]
        for h, x in heads:
            self.t(x, y, h, 9, True)
        y -= 14
        for (c, n, v, u, rt, lo, hi, f) in rows:
            if reverse:
                self.t(40, y, n); self.t(215, y, rt); self.t(330, y, v); self.t(395, y, u); self.t(480, y, f)
            else:
                self.t(40, y, n); self.t(215, y, v); self.t(270, y, f); self.t(310, y, u); self.t(400, y, rt)
            y -= 15
        return y - 10

    def table_ruled(self, y, rows, section):
        self.t(40, y, section, 11, True)
        data = [["Test Name", "Result", "Flag", "Unit", "Reference Range"]]
        for (c, n, v, u, rt, lo, hi, f) in rows:
            data.append([n, v, f, u, rt])
            self.text.extend([n, v, f, u, rt])
        self.text.extend(data[0])
        t = Table(data, colWidths=[170, 60, 40, 80, 110], rowHeights=15)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.6, colors.black), ("FONTSIZE", (0, 0), (-1, -1), 9),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.Color(0.94, 0.94, 0.94)])]))
        w, h = t.wrapOn(self.c, self.W, self.H)
        t.drawOn(self.c, 40, y - 8 - h)
        return y - 8 - h - 20

    def foot(self, n=None, total=None):
        self.t(40, 40, "*** End of report ***  Results should be correlated clinically." if n == total else "Continued on next page", 8)
        if n:
            self.t(self.W - 110, 40, f"Page {n} of {total}", 8)

    def new_page(self):
        self.c.showPage()

    def save(self):
        self.c.save()


def write_gt(name, tests, text, extra=None, p=PATIENT, kind=""):
    d = {"name": name, "patient": p, "tests": tests, "text": text, "kind": kind}
    d.update(extra or {})
    (GT / f"{name}.json").write_text(json.dumps(d, indent=1))


def lab_pdf(name, panels, layout="simple", p=PATIENT, date="12/03/2026", title=None):
    path = OUT / f"{name}.pdf"
    d = Doc(path)
    allrows = []
    total = len(panels)
    for i, (section, rows) in enumerate(panels, start=1):
        y = d.header(p, title or "LABORATORY REPORT", date=date)
        if layout == "ruled":
            d.table_ruled(y, rows, section)
        else:
            d.table_simple(y, rows, section, reverse=(layout == "reverse"))
        d.foot(i, total)
        allrows += rows
        if i < total:
            d.new_page()
    d.save()
    write_gt(name, gt_tests(allrows), d.text, kind="digital_pdf" if layout != "ruled" else "digital_pdf_ruled", p=p)
    return path


def pdf_to_pngs(pdf, dpi=200):
    doc = fitz.open(str(pdf))
    out = []
    for pg in doc:
        pix = pg.get_pixmap(dpi=dpi)
        out.append(cv2.imdecode(np.frombuffer(pix.tobytes("png"), np.uint8), cv2.IMREAD_COLOR))
    return out


# ------------------------------------------------------------ degradations
def rotate_img(img, angle, fill=255):
    h, w = img.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
    c, s = abs(M[0, 0]), abs(M[0, 1])
    nw, nh = int(h * s + w * c), int(h * c + w * s)
    M[0, 2] += nw / 2 - w / 2
    M[1, 2] += nh / 2 - h / 2
    return cv2.warpAffine(img, M, (nw, nh), borderValue=(fill, fill, fill), flags=cv2.INTER_LINEAR)


def add_noise(img, sigma=10, sp=0.0):
    n = np.random.normal(0, sigma, img.shape).astype(np.float32)
    out = np.clip(img.astype(np.float32) + n, 0, 255).astype(np.uint8)
    if sp:
        m = np.random.rand(*img.shape[:2])
        out[m < sp / 2] = 0
        out[m > 1 - sp / 2] = 255
    return out


def photo(img):
    h, w = img.shape[:2]
    canvas_ = np.full((int(h * 1.25), int(w * 1.3), 3), (35, 48, 62), np.uint8)
    canvas_ = add_noise(canvas_, 8)
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    ox, oy = int(w * 0.12), int(h * 0.1)
    dst = np.float32([[ox + 30, oy + 12], [ox + w * 0.93, oy - 8], [ox + w * 0.97, oy + h * 0.96], [ox + 5, oy + h * 0.99]])
    M = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(img, M, (canvas_.shape[1], canvas_.shape[0]), borderValue=(0, 0, 0))
    mask = cv2.warpPerspective(np.full((h, w), 255, np.uint8), M, (canvas_.shape[1], canvas_.shape[0]))
    canvas_[mask > 0] = warped[mask > 0]
    # uneven lighting
    gx = np.tile(np.linspace(0.72, 1.05, canvas_.shape[1], dtype=np.float32), (canvas_.shape[0], 1))
    canvas_ = np.clip(canvas_.astype(np.float32) * gx[..., None], 0, 255).astype(np.uint8)
    canvas_ = cv2.GaussianBlur(canvas_, (0, 0), 1.1)
    return add_noise(canvas_, 5)


def save_png(img, name):
    p = OUT / f"{name}.png"
    cv2.imwrite(str(p), img)
    return p


def save_jpg(img, name, q=60):
    p = OUT / f"{name}.jpg"
    cv2.imwrite(str(p), img, [cv2.IMWRITE_JPEG_QUALITY, q])
    return p


def clone_gt(src, name, kind):
    g = json.loads((GT / f"{src}.json").read_text())
    g["name"], g["kind"] = name, kind
    (GT / f"{name}.json").write_text(json.dumps(g, indent=1))


def main():
    OUT.mkdir(exist_ok=True)
    GT.mkdir(exist_ok=True)
    # 1 digital single page
    lab_pdf("s01_digital_cbc", [("COMPLETE BLOOD COUNT (CBC)", CBC)])
    # 2 digital multi-page (3 pages)
    lab_pdf("s02_digital_multipage", [("COMPLETE BLOOD COUNT (CBC)", CBC), ("LIVER FUNCTION TESTS (LFT)", LFT),
                                       ("LIPID PROFILE", LIPID + MISC[:4])])
    # 3 ruled complex table
    lab_pdf("s03_digital_ruled", [("BIOCHEMISTRY AND IRON STUDIES", MISC), ("LIVER FUNCTION TESTS (LFT)", LFT)], layout="ruled")
    # 4 reversed column order
    lab_pdf("s04_digital_reverse_cols", [("LIPID PROFILE", LIPID + MISC[:3])], layout="reverse")
    # 5 scanned PDF (image-only) of the CBC page, slight skew + noise
    base = pdf_to_pngs(OUT / "s01_digital_cbc.pdf", 200)[0]
    sc = add_noise(rotate_img(base, 1.2), 7)
    tmp = save_png(sc, "_tmp_scan")
    (OUT / "s05_scanned_cbc.pdf").write_bytes(img2pdf.convert(str(tmp)))
    tmp.unlink()
    clone_gt("s01_digital_cbc", "s05_scanned_cbc", "scanned_pdf")
    # 6 scanned multi-page PDF (3 pages)
    pages = pdf_to_pngs(OUT / "s02_digital_multipage.pdf", 200)
    tmps = []
    for i, pg in enumerate(pages):
        tmps.append(str(save_png(add_noise(rotate_img(pg, [0.6, -0.9, 1.5][i]), 6), f"_tmp{i}")))
    (OUT / "s06_scanned_multipage.pdf").write_bytes(img2pdf.convert(tmps))
    for t in tmps:
        Path(t).unlink()
    clone_gt("s02_digital_multipage", "s06_scanned_multipage", "scanned_pdf_multipage")
    # 7 photograph of the report
    save_jpg(photo(base), "s07_photo_cbc", 60)
    clone_gt("s01_digital_cbc", "s07_photo_cbc", "photo")
    # 8 rotated 90, 9 upside-down, 10 skewed 6 degrees
    save_png(np.rot90(base, 1).copy(), "s08_rotated_90"); clone_gt("s01_digital_cbc", "s08_rotated_90", "rotated_90")
    save_png(np.rot90(base, 2).copy(), "s09_rotated_180"); clone_gt("s01_digital_cbc", "s09_rotated_180", "rotated_180")
    save_png(rotate_img(base, 6.0), "s10_skew_6deg"); clone_gt("s01_digital_cbc", "s10_skew_6deg", "skew")
    # 11 blurry
    save_png(cv2.GaussianBlur(base, (0, 0), 2.2), "s11_blurry"); clone_gt("s01_digital_cbc", "s11_blurry", "blurry")
    # 12 low resolution (~90 dpi)
    save_png(cv2.resize(base, None, fx=0.45, fy=0.45, interpolation=cv2.INTER_AREA), "s12_low_res"); clone_gt("s01_digital_cbc", "s12_low_res", "low_res")
    # 13 difficult: noisy, low contrast, uneven light, skew
    d = cv2.convertScaleAbs(rotate_img(base, -3.0), alpha=0.62, beta=85)
    d = add_noise(d, 14, 0.01)
    gx = np.tile(np.linspace(0.65, 1.0, d.shape[1], dtype=np.float32), (d.shape[0], 1))
    d = np.clip(d.astype(np.float32) * gx[..., None], 0, 255).astype(np.uint8)
    save_jpg(d, "s13_difficult", 45); clone_gt("s01_digital_cbc", "s13_difficult", "difficult")
    # 14 photo of a ruled table (single page, photographed)
    lab_pdf("_s14src", [("BIOCHEMISTRY AND IRON STUDIES", MISC)], layout="ruled")
    rb = pdf_to_pngs(OUT / "_s14src.pdf", 200)[0]
    save_jpg(photo(rb), "s14_photo_ruled", 65)
    clone_gt("_s14src", "s14_photo_ruled", "photo_ruled")
    (OUT / "_s14src.pdf").unlink(); (GT / "_s14src.json").unlink()
    # 15 DOCX
    import docx
    dd = docx.Document()
    dd.add_heading("Al-Shifa Diagnostic Laboratory, Peshawar", 1)
    dd.add_paragraph(f"Patient Name: {PATIENT['name']}     Age/Sex: 34 Y / F     Patient ID: {PATIENT['id']}")
    dd.add_paragraph("Collected: 12/03/2026     Reported: 12/03/2026     Referred By: Dr. Imran Shah")
    dd.add_paragraph("COMPLETE BLOOD COUNT (CBC)")
    tb = dd.add_table(rows=1, cols=5)
    for i, h in enumerate(["Test Name", "Result", "Flag", "Unit", "Reference Range"]):
        tb.rows[0].cells[i].text = h
    txt = []
    for (c, n, v, u, rt, lo, hi, f) in CBC:
        r = tb.add_row().cells
        for i, val in enumerate([n, v, f, u, rt]):
            r[i].text = val
        txt += [n, v, f, u, rt]
    dd.save(str(OUT / "s15_docx_cbc.docx"))
    write_gt("s15_docx_cbc", gt_tests(CBC), txt, kind="docx")
    # ---- care chain documents (digital)
    chain_docs()
    print("generated", len(list(OUT.glob('*.*'))), "files")


def simple_doc(path, p, title, lines, date):
    d = Doc(path)
    y = d.header(p, title, date=date)
    for ln in lines:
        d.t(40, y, ln)
        y -= 16
    d.save()
    return d.text


def chain_docs():
    """consultation -> test order -> CBC & LFT reports -> prescription -> follow-up."""
    p = PATIENT
    t = simple_doc(OUT / "c01_consultation.pdf", p, "OUTPATIENT CONSULTATION NOTE", [
        "Chief Complaint: fatigue and breathlessness on exertion for 2 months",
        "History: heavy menstrual periods, no known chronic illness",
        "Examination: pallor present, BP 110/70, pulse 96/min",
        "Diagnosis: ?anaemia - for evaluation",
        "Tests advised: CBC, LFT, Ferritin",
        "Advice: iron-rich diet, review with reports",
        "Follow up after 2 weeks"], "10/03/2026")
    write_gt("c01_consultation", [], t, {"tests_ordered": ["CBC", "LFT", "Ferritin"]}, kind="consultation")
    lab_pdf("c02_cbc_report", [("COMPLETE BLOOD COUNT (CBC)", CBC)], date="12/03/2026")
    lab_pdf("c03_lft_report", [("LIVER FUNCTION TESTS (LFT)", LFT)], date="12/03/2026")
    t = simple_doc(OUT / "c04_prescription.pdf", p, "PRESCRIPTION", [
        "Rx",
        "1. Tab. Ferrous Sulfate 200 mg BD x 30 days",
        "2. Tab. Folic Acid 5 mg OD x 30 days",
        "3. Cap. Vitamin B12 500 mcg OD x 30 days",
        "Follow up after 4 weeks with repeat CBC"], "14/03/2026")
    write_gt("c04_prescription", [], t, {"medications": ["Ferrous Sulfate", "Folic Acid", "Vitamin B12"]}, kind="prescription")
    # a repeat CBC 6 weeks later with improved values (for comparison tests)
    CBC2 = [list(r) for r in CBC]
    for r in CBC2:
        if r[0] == "HGB":
            r[2], r[7] = "10.8", "L"
        if r[0] == "MCV":
            r[2] = "78.4"
    lab_pdf("c05_cbc_repeat", [("COMPLETE BLOOD COUNT (CBC)", [tuple(r) for r in CBC2])], date="23/04/2026")
    # an LFT-titled report uploaded when CBC was expected (mismatch scenario) and a conflicting same-date CBC
    CBC3 = [list(r) for r in CBC]
    for r in CBC3:
        if r[0] == "HGB":
            r[2], r[7] = "12.2", ""
    lab_pdf("c06_cbc_conflict_same_date", [("COMPLETE BLOOD COUNT (CBC)", [tuple(r) for r in CBC3])], date="12/03/2026")


if __name__ == "__main__":
    main()
