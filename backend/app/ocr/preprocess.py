"""Image preprocessing for OCR.

Steps: scale normalisation, document-region detection (perspective/crop),
orientation correction (0/90/180/270), deskew, illumination normalisation,
noise removal, sharpening for blur, contrast enhancement, thresholding.
Every decision is recorded in a metadata dict so it can be shown to users.
"""
from __future__ import annotations

import io
import cv2
import numpy as np
from PIL import Image, ImageOps, ImageSequence


# ---------------------------------------------------------------- loading
def _pil_to_bgr(im: Image.Image) -> np.ndarray:
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        bg.alpha_composite(im)
        im = bg
    im = im.convert("RGB")
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)


def load_images(data: bytes) -> list:
    """Load one or more frames (multi-page TIFF supported) as BGR arrays."""
    im = Image.open(io.BytesIO(data))
    frames = []
    for fr in ImageSequence.Iterator(im):
        frames.append(_pil_to_bgr(fr.copy()))
    return frames


def to_gray(img: np.ndarray) -> np.ndarray:
    return img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


# ------------------------------------------------------------------ scale
def normalize_scale(img: np.ndarray, min_long: int = 2200, max_long: int = 4200):
    h, w = img.shape[:2]
    long_side = max(h, w)
    scale = 1.0
    if long_side < min_long:
        scale = min(4.0, min_long / long_side)
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    elif long_side > max_long:
        scale = max_long / long_side
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return img, scale


# ---------------------------------------------------- document region/crop
def _order_pts(pts: np.ndarray) -> np.ndarray:
    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1)
    rect[0], rect[2] = pts[np.argmin(s)], pts[np.argmax(s)]
    rect[1], rect[3] = pts[np.argmin(d)], pts[np.argmax(d)]
    return rect


def detect_document(img: np.ndarray):
    """Find the paper sheet in a photograph and flatten it.

    Skipped for scans (bright border). Returns (img, info).
    """
    gray = to_gray(img)
    h, w = gray.shape
    b = max(4, int(0.02 * min(h, w)))
    border = np.concatenate([gray[:b].ravel(), gray[-b:].ravel(), gray[:, :b].ravel(), gray[:, -b:].ravel()])
    if border.mean() > 150:  # bright border: paper reaches the edges (a scan, possibly unevenly lit)
        return img, {"document_region": "skipped_scan"}
    small_scale = 800 / max(h, w)
    small = cv2.resize(gray, None, fx=small_scale, fy=small_scale, interpolation=cv2.INTER_AREA)
    blur = cv2.GaussianBlur(small, (7, 7), 0)
    _, th = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    th = cv2.morphologyEx(th, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    cnts, _ = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return img, {"document_region": "not_found"}
    c = max(cnts, key=cv2.contourArea)
    ratio = cv2.contourArea(c) / float(small.shape[0] * small.shape[1])
    if not (0.30 < ratio < 0.985):
        return img, {"document_region": "not_found", "area_ratio": round(ratio, 3)}
    # the 'sheet' must be clearly brighter than what surrounds it, otherwise it is just lighting
    mask = np.zeros(small.shape, np.uint8)
    cv2.drawContours(mask, [c], -1, 255, -1)
    inside, outside = small[mask > 0].mean(), small[mask == 0].mean() if (mask == 0).any() else 0
    if inside - outside < 50:
        return img, {"document_region": "not_found", "reason": "no clear sheet/background contrast"}
    peri = cv2.arcLength(c, True)
    approx = cv2.approxPolyDP(c, 0.02 * peri, True)
    if len(approx) == 4:
        pts = approx.reshape(4, 2).astype("float32") / small_scale
        rect = _order_pts(pts)
        (tl, tr, br, bl) = rect
        W = int(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
        H = int(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))
        if W > 200 and H > 200:
            dst = np.array([[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]], dtype="float32")
            M = cv2.getPerspectiveTransform(rect, dst)
            out = cv2.warpPerspective(img, M, (W, H), borderValue=(255, 255, 255))
            return out, {"document_region": "perspective_warp", "area_ratio": round(ratio, 3)}
    x, y, bw, bh = cv2.boundingRect(c)
    x, y, bw, bh = [int(v / small_scale) for v in (x, y, bw, bh)]
    pad = int(0.01 * max(h, w))
    x0, y0 = max(0, x - pad), max(0, y - pad)
    out = img[y0:min(h, y + bh + pad), x0:min(w, x + bw + pad)]
    return out, {"document_region": "bbox_crop", "area_ratio": round(ratio, 3)}


# ------------------------------------------------------------ orientation
def _rotate90(img: np.ndarray, k: int) -> np.ndarray:
    return np.ascontiguousarray(np.rot90(img, k=k))  # k counter-clockwise quarter turns


def detect_orientation(gray: np.ndarray, ocr_score_fn) -> int:
    """Return number of counter-clockwise quarter turns needed (0..3).

    Scores each orientation on a downscaled copy with a quick OCR pass:
    sum of confidence of alphabetic words (len>=3) read with conf>=60.
    """
    h, w = gray.shape
    s = 1100 / max(h, w)
    small = cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else gray
    scores = []
    for k in range(4):
        scores.append(ocr_score_fn(_rotate90(small, k)))
    best = int(np.argmax(scores))
    # keep 0 unless another orientation is clearly better
    if best != 0 and scores[best] < 1.3 * max(scores[0], 1):
        return 0
    return best


# ----------------------------------------------------------------- deskew
def _rotate(img: np.ndarray, angle: float, border=255) -> np.ndarray:
    h, w = img.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(M[0, 0]), abs(M[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    M[0, 2] += nw / 2 - w / 2
    M[1, 2] += nh / 2 - h / 2
    return cv2.warpAffine(img, M, (nw, nh), flags=cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=border)


def estimate_skew(gray: np.ndarray, limit: float = 15.0) -> float:
    """Projection-profile skew estimate in degrees (positive = counter-clockwise fix)."""
    h, w = gray.shape
    s = 900 / max(h, w)
    small = cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else gray
    _, bw = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    def score(a):
        r = _rotate(bw, a, border=0)
        prof = r.sum(axis=1).astype(np.float64)
        return float(np.var(np.diff(prof)))

    base = score(0.0)
    best_a, best_s = 0.0, base
    for a in np.arange(-limit, limit + 0.01, 1.0):
        sc = score(a)
        if sc > best_s:
            best_a, best_s = float(a), sc
    for a in np.arange(best_a - 1.0, best_a + 1.01, 0.2):
        sc = score(a)
        if sc > best_s:
            best_a, best_s = float(a), sc
    if best_s < base * 1.03:  # no meaningful improvement
        return 0.0
    return round(best_a, 2)


# ---------------------------------------------------------- enhancement
def normalize_illumination(gray: np.ndarray) -> np.ndarray:
    dil = cv2.dilate(gray, np.ones((7, 7), np.uint8))
    bg = cv2.medianBlur(dil, 21)
    diff = 255 - cv2.absdiff(gray, bg)
    return cv2.normalize(diff, None, 0, 255, cv2.NORM_MINMAX)


def remove_gridlines(gray: np.ndarray):
    """Whiten long horizontal/vertical ruling lines (table borders) so they do not
    merge with text. Returns (image, removed_line_pixels_fraction)."""
    h, w = gray.shape
    inv = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(60, w // 22), 1))
    vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(60, h // 40)))
    lines = cv2.bitwise_or(cv2.morphologyEx(inv, cv2.MORPH_OPEN, hk), cv2.morphologyEx(inv, cv2.MORPH_OPEN, vk))
    frac = float((lines > 0).mean())
    if frac < 0.0008:
        return gray, 0.0
    lines = cv2.dilate(lines, np.ones((3, 3), np.uint8))
    out = gray.copy()
    out[lines > 0] = 255
    return out, frac


def estimate_noise(gray: np.ndarray) -> float:
    s = 800 / max(gray.shape)
    small = cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else gray
    # robust sigma from the median absolute deviation of a Laplacian-like residual
    lap = cv2.Laplacian(small, cv2.CV_64F)
    return float(np.median(np.abs(lap - np.median(lap))) / 0.6745 / 6.0 ** 0.5)


def blur_score(gray: np.ndarray) -> float:
    s = 1600 / max(gray.shape)
    small = cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else gray
    return float(cv2.Laplacian(small, cv2.CV_64F).var())


def preprocess(img: np.ndarray, ocr_score_fn=None, enable_orientation: bool = True) -> tuple:
    """Return (variants: dict name->gray image, meta dict)."""
    meta: dict = {}
    img, scale = normalize_scale(img)
    meta["scale"] = round(scale, 3)
    img, info = detect_document(img)
    meta.update(info)
    gray = to_gray(img)

    if enable_orientation and ocr_score_fn is not None:
        k = detect_orientation(gray, ocr_score_fn)
        meta["rotation_ccw_deg"] = 90 * k
        if k:
            gray = _rotate90(gray, k)
    else:
        meta["rotation_ccw_deg"] = 0

    angle = estimate_skew(gray)
    meta["deskew_deg"] = angle
    if abs(angle) >= 0.3:
        gray = _rotate(gray, angle, border=int(np.median(gray)))

    gray, grid = remove_gridlines(normalize_illumination(gray)) if True else (gray, 0)
    meta["gridlines_removed"] = bool(grid)
    noise = estimate_noise(gray)
    meta["noise_sigma"] = round(noise, 2)
    blur = blur_score(gray)
    meta["blur_laplacian_var"] = round(blur, 1)

    work = gray
    if noise > 9:
        work = cv2.fastNlMeansDenoising(work, None, h=12, templateWindowSize=7, searchWindowSize=21)
        meta["denoise"] = "nlmeans"
    elif noise > 3:
        work = cv2.medianBlur(work, 3)
        meta["denoise"] = "median3"
    else:
        meta["denoise"] = "none"

    if blur < 60:
        g = cv2.GaussianBlur(work, (0, 0), 1.6)
        work = cv2.addWeighted(work, 1.8, g, -0.8, 0)
        meta["sharpen"] = True
    else:
        meta["sharpen"] = False

    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(work)
    binary = cv2.adaptiveThreshold(enhanced, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                   cv2.THRESH_BINARY, 41, 14)
    binary = cv2.medianBlur(binary, 3)
    meta["output_size"] = [int(enhanced.shape[1]), int(enhanced.shape[0])]
    return {"enhanced": enhanced, "binary": binary}, meta
