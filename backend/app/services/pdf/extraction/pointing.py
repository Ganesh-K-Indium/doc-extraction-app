"""
Where handwritten values sit on a page, found by pointing rather than by reading coordinates.

A value read from handwriting by a vision model is not in the page's OCR text (local OCR cannot read the hand), so the
usual search for it fails and its highlight is missing, or lands on a printed word that happens to match. Vision models
are poor at giving pixel coordinates, but good at choosing among marked places. So:

    1. code finds every piece of writing on the page: text lines from a local detector (finding text works on handwriting
       even where reading it does not), plus any ink left over once the form's ruling lines are taken out;
    2. those places are numbered on a copy of the page image;
    3. one model call is shown that image and the values, and answers with the numbers that hold each value.

The highlight is then the union of the chosen boxes, in PDF points. Cost: two image reads per handwritten page (compared), with a
reply of a few numbers per value. Pages with no handwriting never reach this module. A failed call changes nothing.
"""
import json
import logging
import os
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from app import config

logger = logging.getLogger("app.services.pointing")

DPI = 150                 # the marked image: sharp enough to read the numbers, small enough to be cheap
MAX_MARKS = 160           # more places than this on one page are too many to tell apart in one picture
MAX_ITEMS = 80            # values asked about in one call
COVERED = 0.5             # leftover ink this much inside a detected line is part of it
MIN_INK_H, MIN_INK_W = 12, 12        # pixels: smaller specks are dust, dots or a stray tick
SLIVER = 10               # pixels: a piece thinner than this either way is what is left of a ruling line
MIN_INK_PX = 60           # pixels of ink: less is a speck, not writing
ASKS = 2                  # answers compared (see place)
SPREAD = 0.3              # chosen boxes spanning more than this share of the page height, for a short value, are a wrong pick
SHORT = 40                # characters
AGREE = 0.6               # how closely a box's text must match part of its value
READ_MATCH = 0.7          # a local reading this close to a value places it with no model call...
READ_MARGIN = 0.15        # ...when no other line on the page comes within this of it

Box = Tuple[float, float, float, float]
PALETTE = [(214, 39, 40), (31, 119, 180), (44, 160, 44), (148, 103, 189), (255, 127, 14), (23, 190, 207)]     # RGB, dark enough for white digits

PROMPT = """This page has numbered coloured boxes drawn on it. Each box marks a piece of writing or print on the page.

For each value below, find where that value is written on the page and give the numbers of the boxes that hold it.
- Point at the value itself, not at its printed label. If one box holds the label and the value together, give that box.
- A value written across several boxes (a long phrase, two lines) takes all of them, in reading order.
- The number of a box is printed in white on a tag of the box's own colour, on the middle of the box's bottom edge. Boxes close together are numbered close together: check the tag's colour matches the box.
- For each box you give, copy what is written in that box, so the number can be checked.
- If the value is not inside any box, give [].

Values:
{items}

Return JSON only: {{"items": {{"<n>": [{{"box": <number>, "text": "<what is written in that box>"}}]}}}}"""


def enabled() -> bool:
    return os.getenv("POINT_HANDWRITING", "1").lower() not in ("0", "false", "no")


def _render(path: str, page_num: int):
    import numpy as np
    from app.services.pdf.reading import pdf_pages
    with pdf_pages.FITZ_LOCK, pdf_pages.open_pdf(path) as pdf:
        page = pdf[page_num - 1]
        pix = page.get_pixmap(dpi=DPI)
        size = (page.rect.width, page.rect.height)
        img = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, pix.n)[:, :, :3].copy()
    return img, size


def _overlap(a: Box, b: Box) -> float:
    """Share of `a` that lies inside `b`."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    area = max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
    return max(0.0, w) * max(0.0, h) / area


def _ink(img) -> List[Box]:
    """Pieces of ink, words joined, with the form's long ruling lines taken out first."""
    import cv2
    grey = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    ink = cv2.threshold(grey, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    h, w = ink.shape
    rules = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, w // 12), 1)))
    rules |= cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(20, h // 12))))
    ink = cv2.subtract(ink, cv2.dilate(rules, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))))
    ink = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2)))         # specks
    joined = cv2.dilate(ink, cv2.getStructuringElement(cv2.MORPH_RECT, (max(9, w // 90), 5)))              # letters into words
    n, _, stats, _ = cv2.connectedComponentsWithStats(joined)
    out = []
    for x, y, bw, bh, area in stats[1:n]:
        if bh >= MIN_INK_H and bw >= MIN_INK_W and bh < h * 0.2 and bw < w * 0.9 and min(bw, bh) >= SLIVER \
                and int(ink[y:y + bh, x:x + bw].sum() // 255) >= MIN_INK_PX:
            out.append((float(x), float(y), float(x + bw), float(y + bh)))
    return out


Mark = Tuple[Box, Optional[str]]       # a place, and what the local detector read there (None for leftover ink)


def marks(img) -> List[Mark]:
    """Every place on the page that holds writing or print, in reading order: (pixel box, local reading or None)."""
    from app.engines.ocr import local
    found: List[Mark] = []
    engine = local.get("rapidocr")
    try:
        if engine is not None and engine.available():
            found = [(b, t) for b, t in engine.lines(img)]
    except Exception as e:                                           # no detector: the leftover ink alone still marks the writing
        logger.warning("Text lines could not be found: %s", e)
    for b in _ink(img):
        if not any(_overlap(b, f[0]) >= COVERED for f in found):
            found.append((b, None))
    found.sort(key=lambda m: (round(m[0][1] / 14), m[0][0]))
    if len(found) > MAX_MARKS:                                        # keep the larger places: tiny ones are marks, not values
        size = lambda m: (m[0][2] - m[0][0]) * (m[0][3] - m[0][1])    # noqa: E731
        keep = set(sorted(range(len(found)), key=lambda i: -size(found[i]))[:MAX_MARKS])
        found = [m for i, m in enumerate(found) if i in keep]
    return found


def by_reading(cells: List[Dict[str, Any]], found: List[Mark]) -> Dict[int, int]:
    """Values the local detector read closely enough to place without a model: {cell index: mark index}. A value takes the one
    line whose reading is clearly nearest to it, and each line goes to at most one value (the closest)."""
    from difflib import SequenceMatcher
    from app.services.pdf.reading import locate
    scored = []
    for ci, c in enumerate(cells):
        v = locate.alnum(str(c["value"]))
        if len(v) < 3:
            continue                                                  # "A", "0": too short to tell one place from another by reading
        rs = sorted(((SequenceMatcher(None, locate.alnum(t), v, autojunk=False).ratio(), mi)
                     for mi, (_b, t) in enumerate(found) if t and len(locate.alnum(t)) >= 2), reverse=True)
        if rs and rs[0][0] >= READ_MATCH and (len(rs) == 1 or rs[0][0] - rs[1][0] >= READ_MARGIN):
            scored.append((rs[0][0], ci, rs[0][1]))
    out: Dict[int, int] = {}
    taken = set()
    for _s, ci, mi in sorted(scored, reverse=True):
        if mi not in taken:
            out[ci] = mi
            taken.add(mi)
    return out


def _without_labels(path: str, page_num: int, boxes: List[Mark], labels: List[str], sx: float, sy: float) -> List[Mark]:
    """`boxes` less those holding nothing but a field's printed label ("ALT.", "NAME"): a value is never there, and a numbered
    label next to its value is what a model points at by mistake. A box holding a label and its value together is kept."""
    from app.services.pdf.reading import locate
    names = {locate.alnum(l) for l in labels if len(locate.alnum(l)) >= 2}
    if not names:
        return boxes
    words = locate.page_words(path, page_num)
    out = []
    for m in boxes:
        b = m[0]
        x0, y0, x1, y1 = b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy
        inside = [w for w in words if x0 - 2 <= (w[0] + w[2]) / 2 <= x1 + 2 and y0 - 2 <= (w[1] + w[3]) / 2 <= y1 + 2]
        text = locate.alnum("".join(w[4] for w in inside))
        if text and any(text == n or (len(text) >= 3 and text in n) for n in names):
            continue
        out.append(m)
    return out


def overlay(img, boxes: Sequence[Box]) -> bytes:
    """A copy of the page with each place boxed and numbered on the middle of its bottom edge. Neighbouring boxes take different colours, and
    each number sits on a solid tag of its box's colour, so a number cannot be read as belonging to the box beside it."""
    import cv2
    out = img.copy()
    font, scale = cv2.FONT_HERSHEY_DUPLEX, 0.6         # the provider shrinks the image (to 768 px across for OpenAI): digits must survive it
    for i, (x0, y0, x1, y1) in enumerate(boxes, 1):
        colour = PALETTE[i % len(PALETTE)]
        cv2.rectangle(out, (int(x0), int(y0)), (int(x1), int(y1)), colour, 2)
        label = str(i)
        (tw, th), _ = cv2.getTextSize(label, font, scale, 1)
        tx, ty = int((x0 + x1) / 2 - tw / 2 - 2), int(y1) - th // 2 - 2           # on the middle of its bottom edge: no neighbour shares that spot
        cv2.rectangle(out, (tx, ty), (tx + tw + 4, ty + th + 4), colour, -1)
        cv2.putText(out, label, (tx + 2, ty + th + 2), font, scale, (255, 255, 255), 1, cv2.LINE_AA)
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(out, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes() if ok else b""


def parse(text: str) -> Dict[str, List[int]]:
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        m = re.search(r"\{.*\}", text or "", re.S)
        try:
            data = json.loads(m.group(0)) if m else {}
        except ValueError:
            data = {}
    items = data.get("items", data) if isinstance(data, dict) else {}
    out: Dict[str, List[Tuple[int, Optional[str]]]] = {}
    for k, v in (items.items() if isinstance(items, dict) else []):
        picks = []
        for n in (v if isinstance(v, list) else [v]):
            if isinstance(n, dict):
                num, text = n.get("box"), n.get("text")
            else:
                num, text = n, None
            if isinstance(num, (int, float)) or (isinstance(num, str) and num.strip().isdigit()):
                picks.append((int(num), str(text) if text is not None else None))
        out[str(k)] = picks
    return out


def _agrees(text: Optional[str], value: str) -> bool:
    """Does what the model says is in a box belong to the value? A box it read as something else is a misread number."""
    from difflib import SequenceMatcher
    from app.services.pdf.reading import locate
    if text is None:
        return True
    t, v = locate.alnum(text), locate.alnum(value)
    if not t or not v:
        return False
    if t in v or v in t:
        return True
    k = len(t)                                          # the best stretch of the value the box's text could be
    best = max(SequenceMatcher(None, t, v[i:i + k], autojunk=False).ratio() for i in range(max(1, len(v) - k + 1)))
    return best >= AGREE


async def read(model: str, jpeg: bytes, prompt: str) -> Dict[str, List[Tuple[int, Optional[str]]]]:
    from app.engines.providers import llm
    return parse(await llm.complete(model, prompt, jpeg, stage="locate"))


def _describe(n: int, cell: Dict[str, Any]) -> str:
    label = cell.get("label") or "(no label)"
    return f"{n}. {json.dumps(str(label), ensure_ascii=False)}: {json.dumps(str(cell.get('value')), ensure_ascii=False)}"


async def place(path: str, page_num: int, cells: List[Dict[str, Any]], reader: Optional[Callable] = None) -> int:
    """Point each of `cells` (handwritten values with a string value) at where it is written. Returns how many were placed."""
    import asyncio
    todo = [c for c in cells if isinstance(c.get("value"), str) and c["value"].strip()][:MAX_ITEMS]
    if not todo or not enabled():
        return 0
    model = config.adjudicator_model()
    if reader is None and model:
        reader = read                  # with no model, the values read plainly by the local detector are still placed (step 1)
    img, (pw, ph) = await asyncio.to_thread(_render, path, page_num)
    sx, sy = pw / img.shape[1], ph / img.shape[0]
    found = await asyncio.to_thread(marks, img)
    found = await asyncio.to_thread(_without_labels, path, page_num, found, [str(c.get("label") or "") for c in todo], sx, sy)
    if not found:
        return 0

    def put(cell: Dict[str, Any], picks: List[Box]) -> None:
        x0, y0 = min(b[0] for b in picks), min(b[1] for b in picks)
        x1, y1 = max(b[2] for b in picks), max(b[3] for b in picks)
        cell["bbox"] = [round(x0 * sx, 2), round(y0 * sy, 2), round(x1 * sx, 2), round(y1 * sy, 2)]
        cell.pop("bbox_from", None)

    # 1. what the local detector read plainly enough: placed by code
    read_here = by_reading(todo, found)
    for ci, mi in read_here.items():
        put(todo[ci], [found[mi][0]])
    placed = len(read_here)

    # 2. the rest: the model points at the places still free
    rest = [c for ci, c in enumerate(todo) if ci not in read_here]
    taken = set(read_here.values())
    boxes = [m[0] for mi, m in enumerate(found) if mi not in taken]
    if not rest or not boxes or reader is None:
        return placed
    jpeg = await asyncio.to_thread(overlay, img, boxes)
    prompt = PROMPT.format(items="\n".join(_describe(n, c) for n, c in enumerate(rest, 1)))
    # two answers to the same question: a number misread in one is rarely misread the same way in the other, so a box both
    # chose is kept and one only a single answer chose is not
    got = await asyncio.gather(*(reader(model or "locator", jpeg, prompt) for _ in range(ASKS)), return_exceptions=True)
    answers = [a for a in got if isinstance(a, dict)]
    if not answers:                    # those highlights stay as they were: nothing about the values changes
        logger.warning("Pointing at handwritten values failed: %s", next((a for a in got if isinstance(a, Exception)), "no answer"))
        return placed
    for n, cell in enumerate(rest, 1):
        chosen = [[i for i, text in (a.get(str(n)) or []) if 1 <= i <= len(boxes) and _agrees(text, str(cell["value"]))] for a in answers]
        both = [i for i in chosen[0] if all(i in c for c in chosen[1:])]
        picks = [boxes[i - 1] for i in dict.fromkeys(both)]
        if not picks:
            continue
        if (max(b[3] for b in picks) - min(b[1] for b in picks)) > SPREAD * img.shape[0] and len(str(cell["value"])) < SHORT:
            continue                                                  # boxes far apart for a short value: a wrong pick
        put(cell, picks)
        placed += 1
    return placed
