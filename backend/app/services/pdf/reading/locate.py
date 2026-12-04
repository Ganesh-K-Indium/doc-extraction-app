"""
Find where a value sits on a page (for highlighting) and whether the page's own text agrees with it.

Works on any PDF with a text layer, including the Tesseract layer of a scan. OCR is imperfect, so after an exact
search fails we slide a window over the page's words and accept a close match, never a loose one.
"""
import re
from difflib import SequenceMatcher
from functools import lru_cache
from typing import List, Optional, Tuple

from app.services.pdf.reading import pdf_pages

FUZZY_MIN = 0.82
_ALNUM = re.compile(r"[^a-z0-9]")


def alnum(s: str) -> str:
    return _ALNUM.sub("", (s or "").lower())


@lru_cache(maxsize=64)
def _words(path: str, mtime: float, page_num: int) -> Tuple[Tuple[float, float, float, float, str], ...]:
    import pymupdf as fitz
    with pdf_pages.FITZ_LOCK, pdf_pages.open_pdf(path) as pdf:
        return tuple((w[0], w[1], w[2], w[3], w[4]) for w in pdf[page_num - 1].get_text("words") if w[4].strip())


def page_words(path: str, page_num: int):
    import os
    return _words(path, os.path.getmtime(path), page_num)


def page_alnum(path: str, page_num: int) -> str:
    return alnum("".join(w[4] for w in page_words(path, page_num)))


def _union(ws) -> List[float]:
    return [round(min(w[0] for w in ws), 2), round(min(w[1] for w in ws), 2),
            round(max(w[2] for w in ws), 2), round(max(w[3] for w in ws), 2)]


def _in_band(w, band: Tuple[float, float]) -> bool:
    return band[0] <= w[1] <= band[1]


def find(path: str, page_num: int, value: str, label: Optional[str] = None,
         band: Tuple[float, float] = (0.0, 1e9)) -> Optional[List[float]]:
    hit = find_with_text(path, page_num, value, label, band)
    return hit[0] if hit else None


def find_with_text(path: str, page_num: int, value: str, label: Optional[str] = None,
                   band: Tuple[float, float] = (0.0, 1e9)) -> Optional[Tuple[List[float], str, float]]:
    """(bbox [x0, y0, x1, y1], the page's own text there, similarity 0-1) for `value` within the vertical `band`, or
    None. When the value occurs more than once (the same Tax ID in two blocks) the occurrence nearest the field's
    `label` wins. The page text is what Tesseract (or the PDF) actually holds, so a caller can tell an exact match
    from a near one."""
    return search(page_words(path, page_num), value, label, band)


def words_from_cells(cells, size) -> List[Tuple[float, float, float, float, str]]:
    """The words of a page laid out as rows of (text, x0, y0, x1, y1) runs, in fractions of the page, as boxes in points. A run is cut
    into its words in proportion to their letters: close enough to put a highlight on one word of a run."""
    w, h = size.get("width") or 0, size.get("height") or 0
    out: List[Tuple[float, float, float, float, str]] = []
    for row in cells or []:
        for text, x0, y0, x1, y1 in row:
            parts = text.split()
            if not parts or not w or not h:
                continue
            total = sum(len(t) for t in parts) + len(parts) - 1
            at = 0
            for t in parts:
                a = x0 + (x1 - x0) * at / total
                at += len(t)
                out.append((a * w, y0 * h, (x0 + (x1 - x0) * at / total) * w, y1 * h, t))
                at += 1
    return out


def search(all_words, value: str, label: Optional[str] = None,
           band: Tuple[float, float] = (0.0, 1e9)) -> Optional[Tuple[List[float], str, float]]:
    """`find_with_text` over any list of words (x0, y0, x1, y1, text), not only a PDF's text layer."""
    words = [w for w in all_words if _in_band(w, band)]
    target = alnum(value)
    if not words or not target:
        return None
    k = max(1, len(value.split()))
    hits: List[Tuple[float, List[float]]] = []
    for size in sorted({max(1, k - 1), k, k + 1}):
        for i in range(0, len(words) - size + 1):
            win = words[i:i + size]
            if abs(win[0][1] - win[-1][1]) > 6 * max(1.0, win[0][3] - win[0][1]):  # words of one value share a line (or two)
                continue
            got = alnum("".join(w[4] for w in win))
            if not got:
                continue
            score = 1.0 if got == target else SequenceMatcher(None, got, target, autojunk=False).ratio()
            if score >= (1.0 if len(target) < 4 else FUZZY_MIN):
                hits.append((score, _union(win), " ".join(w[4] for w in win)))
    if not hits:
        return None
    top = max(h[0] for h in hits)
    best = [h for h in hits if h[0] >= top - 1e-9]
    if label and len(best) > 1:
        lw = [w for w in words if alnum(w[4]) and alnum(w[4]) in alnum(label.split("(")[0])][:6]
        if lw:
            best.sort(key=lambda h: min(abs(h[1][1] - w[1]) * 3 + abs(h[1][0] - w[2]) for w in lw))
    return best[0][1], best[0][2], best[0][0]


def in_order(path: str, page_num: int, region: List[float], values: List[str]) -> List[Optional[List[float]]]:
    """Where each of `values` (a table's cells, row by row) is printed inside `region`. A value is looked for after the
    previous one, so the fifth "0.00" of a table is the fifth one on the page, not the first. A value not found in order
    is looked for anywhere in the region; one not there at all gets None."""
    x0, y0, x1, y1 = region
    ws = [w for w in page_words(path, page_num) if x0 - 2 <= (w[0] + w[2]) / 2 <= x1 + 2 and y0 - 2 <= (w[1] + w[3]) / 2 <= y1 + 2]
    ws.sort(key=lambda w: (round((w[1] + w[3]) / 8), w[0]))
    def norm(t: str) -> str:
        return alnum(t) or "".join(t.split())              # "%" or "-" has no letters or digits: compare it as printed
    toks = [norm(w[4]) for w in ws]
    marks = [not alnum(w[4]) for w in ws]                  # a lone symbol ("×", "·", "–"): the value may or may not spell it

    def match(v: str, start: int) -> Optional[Tuple[List[int], bool]]:
        """The words of the next printed run that spells `v`: (their indexes, whether they are one unbroken run)."""
        target = norm(v)
        if not target:
            return None
        symbolic = not alnum(v)                            # a value made of marks is compared mark for mark
        reach = max(8, 2 * len(v.split()) + 2)             # a long cell is many words
        for i in range(start, len(ws)):
            if marks[i] and not symbolic:
                continue
            acc, used = "", []
            for j in range(i, min(len(ws), i + reach)):
                if marks[j] and not symbolic:
                    continue                               # the page prints a symbol the cell's text drops (or the reverse)
                acc += toks[j]
                used.append(j)
                if acc == target:
                    return used, True
                if not target.startswith(acc):
                    break
        return None

    def scattered(v: str, start: int) -> Optional[List[int]]:
        """A cell of several lines: the words of the line above and the line below are the cell's, with the words of the cells
        beside it between them. Take the cell's words in order, down from its first word, keeping to the column that word starts."""
        want = [norm(t) for t in v.split()]
        want = [t for t in want if t]
        if len(want) < 3:
            return None
        for i in range(start, len(ws)):
            if toks[i] != want[0]:
                continue
            left, got = ws[i][0], [i]
            k = 1
            for j in range(i + 1, min(len(ws), i + 1 + 8 * len(want))):
                if k == len(want):
                    break
                if toks[j] != want[k] or ws[j][0] < left - 3:
                    continue
                if ws[j][1] > ws[got[-1]][3] - 1 and abs(ws[j][0] - left) > 8:
                    continue                               # on a line below, a word of this cell starts at the cell's left edge
                got.append(j)
                k += 1
            if k == len(want):
                return got
        return None

    out: List[Optional[List[float]]] = []
    cursor = 0
    for v in values:
        near = match(v, cursor) if v.strip() else None
        hit = near or (match(v, 0) if v.strip() else None)
        spread = None if hit or not v.strip() else (scattered(v, cursor) or scattered(v, 0))
        if near:
            cursor = near[0][-1] + 1
        elif spread:
            cursor = spread[0] + 1
        pick = hit[0] if hit else spread
        out.append(_union([ws[k] for k in pick]) if pick else None)
    return out


def beside(path: str, page_num: int, label: str, reach: float = 0.45) -> Optional[List[float]]:
    """The strip on the page to the right of the printed `label`, on its line: where its value is written. Used for a value the page's text
    does not contain (handwriting, a mark): the highlight cannot be exact, but it points at the right place. None when the label is not found."""
    box = find(path, page_num, label.rstrip(": ")) if label and len(alnum(label)) >= 3 else None
    ws = page_words(path, page_num)
    if not box or not ws:
        return None
    right = max(w[2] for w in ws)
    left = max(w[0] for w in ws)
    x0 = box[2] + 2
    x1 = min(right, x0 + max(120.0, reach * max(1.0, right - left)))
    return [round(x0, 2), round(box[1] - 1, 2), round(x1, 2), round(box[3] + 1, 2)] if x1 - x0 > 20 else None
