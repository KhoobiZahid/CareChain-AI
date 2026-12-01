"""OCR engine abstraction with fallback chain.

Tesseract is the primary engine. PaddleOCR and TrOCR (handwriting) are
optional adapters that activate only when their packages and model weights are
installed; they are NOT exercised by the automated tests in the build sandbox
(model hosts are unreachable there) and are documented as untested.
"""
from __future__ import annotations

import re
import shutil
import cv2
import numpy as np
import pytesseract

from .types import Word


class OCREngine:
    name = "base"

    def available(self) -> bool:
        return False

    def recognize(self, gray: np.ndarray, psm: int = 6, page: int = 1) -> list:
        raise NotImplementedError


class TesseractEngine(OCREngine):
    name = "tesseract"

    def available(self) -> bool:
        return shutil.which("tesseract") is not None

    def recognize(self, gray: np.ndarray, psm: int = 6, page: int = 1, extra: str = "") -> list:
        cfg = f"--oem 1 --psm {psm} -c preserve_interword_spaces=1 {extra}".strip()
        d = pytesseract.image_to_data(gray, lang="eng", config=cfg, output_type=pytesseract.Output.DICT)
        words = []
        for i, t in enumerate(d["text"]):
            t = (t or "").strip()
            try:
                conf = float(d["conf"][i])
            except (TypeError, ValueError):
                conf = -1
            if not t or conf < 0:
                continue
            x, y, w, h = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
            words.append(Word(text=t, conf=conf, x0=x, y0=y, x1=x + w, y1=y + h, page=page))
        return words

    def read_cell(self, gray: np.ndarray, box: tuple, whitelist: str = "0123456789.,<>-") -> tuple:
        """Re-read a single token in isolation (digit whitelist, psm 8 and 7).

        Independent second reading used to validate numeric tokens.
        Returns (text, confidence 0-100) of the more confident reading.
        """
        x0, y0, x1, y1 = [int(v) for v in box]
        pad = max(8, int(0.5 * (y1 - y0)))
        h, w = gray.shape
        crop = gray[max(0, y0 - pad):min(h, y1 + pad), max(0, x0 - pad * 2):min(w, x1 + pad * 2)]
        if crop.size == 0:
            return "", 0.0
        f = max(1.5, min(5.0, 70.0 / max(1, (y1 - y0))))
        crop = cv2.resize(crop, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
        crop = cv2.copyMakeBorder(crop, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255)
        best = ("", 0.0)
        for psm in (8, 7):
            cfg = f"--oem 1 --psm {psm} -c tessedit_char_whitelist={whitelist}"
            d = pytesseract.image_to_data(crop, lang="eng", config=cfg, output_type=pytesseract.Output.DICT)
            toks, confs = [], []
            for t, c in zip(d["text"], d["conf"]):
                t = (t or "").strip()
                if t:
                    toks.append(t)
                    try:
                        confs.append(float(c))
                    except ValueError:
                        pass
            txt, conf = "".join(toks), (sum(confs) / len(confs) if confs else 0.0)
            if conf > best[1]:
                best = (txt, conf)
        return best

class PaddleEngine(OCREngine):
    """Optional fallback. Requires `paddleocr` + downloaded models (untested here)."""
    name = "paddleocr"

    def __init__(self):
        self._ocr = None

    def available(self) -> bool:
        try:
            import paddleocr  # noqa: F401
            return True
        except Exception:
            return False

    def recognize(self, gray: np.ndarray, psm: int = 6, page: int = 1) -> list:
        from paddleocr import PaddleOCR
        if self._ocr is None:
            self._ocr = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
        res = self._ocr.ocr(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR), cls=True)
        words = []
        for line in (res[0] or []):
            box, (text, conf) = line
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            toks = text.split()
            if not toks:
                continue
            x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
            wlen = (x1 - x0) / max(1, sum(len(t) for t in toks) + len(toks) - 1)
            cx = x0
            for t in toks:  # distribute line box proportionally over its words
                tw = wlen * len(t)
                words.append(Word(text=t, conf=float(conf) * 100, x0=cx, y0=y0, x1=cx + tw, y1=y1, page=page))
                cx += tw + wlen
        return words


class TrOCRHandwriting:
    """Optional handwriting recogniser for cropped text lines (untested here)."""
    name = "trocr"

    def __init__(self, model_name: str = "microsoft/trocr-base-handwritten"):
        self.model_name = model_name
        self._proc = None
        self._model = None

    def available(self) -> bool:
        try:
            import transformers, torch  # noqa: F401
            return True
        except Exception:
            return False

    def recognize_line(self, gray_crop: np.ndarray) -> tuple:
        from PIL import Image
        if self._model is None:
            from transformers import TrOCRProcessor, VisionEncoderDecoderModel
            self._proc = TrOCRProcessor.from_pretrained(self.model_name)
            self._model = VisionEncoderDecoderModel.from_pretrained(self.model_name)
        img = Image.fromarray(gray_crop).convert("RGB")
        pix = self._proc(images=img, return_tensors="pt").pixel_values
        out = self._model.generate(pix, return_dict_in_generate=True, output_scores=True, max_new_tokens=64)
        text = self._proc.batch_decode(out.sequences, skip_special_tokens=True)[0]
        # TrOCR gives no calibrated confidence; callers must treat output as LOW confidence.
        return text, 40.0


NUMERIC_RE = re.compile(r"^[<>≤≥]?[\d][\d,.]*$")


def is_numericish(t: str) -> bool:
    return bool(re.search(r"\d", t)) and len(t) <= 12


def norm_numeric(t: str) -> str:
    return re.sub(r"[^\d.<>]", "", t.replace(",", ""))
