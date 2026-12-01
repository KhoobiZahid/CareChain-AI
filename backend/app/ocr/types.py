"""Shared data types for the OCR pipeline."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class Word:
    text: str
    conf: float  # 0-100. Digital text layer / DOCX words are 100.
    x0: float = 0.0
    y0: float = 0.0
    x1: float = 0.0
    y1: float = 0.0
    page: int = 1
    alt: list = field(default_factory=list)  # alternative readings (validation)
    disputed: bool = False  # True when independent readings disagree

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def h(self) -> float:
        return max(1.0, self.y1 - self.y0)

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("x0", "y0", "x1", "y1", "conf"):
            d[k] = round(d[k], 1)
        return d


@dataclass
class Line:
    words: list
    page: int = 1
    cells: Optional[list] = None  # explicit table cells (DOCX / PDF tables)

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def conf(self) -> float:
        if not self.words:
            return 0.0
        return sum(w.conf for w in self.words) / len(self.words)

    @property
    def bbox(self):
        if not self.words:
            return (0, 0, 0, 0)
        return (min(w.x0 for w in self.words), min(w.y0 for w in self.words),
                max(w.x1 for w in self.words), max(w.y1 for w in self.words))

    def to_dict(self) -> dict:
        return {"text": self.text, "conf": round(self.conf, 1), "page": self.page,
                "bbox": [round(v, 1) for v in self.bbox]}


@dataclass
class PageResult:
    page_no: int
    method: str  # text_layer | ocr | docx_text | docx_image_ocr
    engine: str
    lines: list
    text: str
    confidence: float  # 0-1
    tables: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    preprocessing: dict = field(default_factory=dict)
    width: int = 0
    height: int = 0

    @property
    def words(self):
        return [w for ln in self.lines for w in ln.words]

    def to_dict(self, include_words: bool = False) -> dict:
        d = {
            "page_no": self.page_no, "method": self.method, "engine": self.engine,
            "text": self.text, "confidence": round(self.confidence, 3),
            "word_count": len(self.words), "tables": self.tables,
            "warnings": self.warnings, "preprocessing": self.preprocessing,
            "width": self.width, "height": self.height,
            "lines": [ln.to_dict() for ln in self.lines],
        }
        if include_words:
            d["words"] = [w.to_dict() for w in self.words]
        return d
