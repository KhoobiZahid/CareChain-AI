"""Line grouping and table reconstruction from positioned words."""
from __future__ import annotations

import statistics
from .types import Line


def group_lines(words: list, page: int = 1) -> list:
    """Cluster words into text lines by vertical centre; sort left-to-right."""
    words = [w for w in words if w.text.strip()]
    if not words:
        return []
    med_h = statistics.median(w.h for w in words)
    words = sorted(words, key=lambda w: (w.cy, w.x0))
    groups: list = []
    for w in words:
        placed = False
        if groups:
            g = groups[-1]
            gc = sum(x.cy for x in g) / len(g)
            gh = statistics.median(x.h for x in g)
            if abs(w.cy - gc) <= 0.55 * max(gh, med_h * 0.6):
                g.append(w)
                placed = True
        if not placed:
            groups.append([w])
    lines = []
    for g in groups:
        g.sort(key=lambda w: w.x0)
        lines.append(Line(words=g, page=page))
    lines.sort(key=lambda ln: (sum(w.cy for w in ln.words) / len(ln.words)))
    return lines


def split_cells(line: Line, gap_factor: float = 1.6) -> list:
    """Split a line into cells wherever the horizontal gap is large."""
    ws = line.words
    if not ws:
        return []
    med_h = statistics.median(w.h for w in ws)
    cells, cur = [], [ws[0]]
    for prev, w in zip(ws, ws[1:]):
        if (w.x0 - prev.x1) > gap_factor * med_h:
            cells.append(" ".join(x.text for x in cur))
            cur = [w]
        else:
            cur.append(w)
    cells.append(" ".join(x.text for x in cur))
    return cells


def reconstruct_tables(lines: list, min_cells: int = 3, min_rows: int = 2) -> list:
    """Group consecutive multi-cell lines into table candidates.

    Layout heuristic (gap based), not a ruled-grid detector. Used for display
    and cross-checking; lab rows are parsed line by line so values of
    different rows are never merged.
    """
    tables, cur = [], []
    for ln in lines:
        cells = ln.cells or split_cells(ln)
        if len(cells) >= min_cells:
            cur.append(cells)
        else:
            if len(cur) >= min_rows:
                tables.append({"source": "layout", "rows": cur})
            cur = []
    if len(cur) >= min_rows:
        tables.append({"source": "layout", "rows": cur})
    return tables


def page_text(lines: list) -> str:
    out = []
    for ln in lines:
        cells = ln.cells or split_cells(ln)
        out.append("   ".join(cells) if len(cells) > 1 else ln.text)
    return "\n".join(out)
