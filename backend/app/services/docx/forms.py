"""
The forms in a Word document: what a person is meant to fill in, and what they filled in.

Word has several ways to make a form, and all of them are read here, exactly (they are in the file as data, not as a picture):

    content controls   text boxes, drop-down lists, combo boxes, date pickers, check boxes and pictures (w:sdt)
    legacy form fields text inputs, check boxes and drop-downs made with the Forms toolbar (w:ffData, or the FORMTEXT / FORMCHECKBOX shorthand)
    check box glyphs   "☐ Yes  ☒ No" typed as text
    fill-in lines      "Name: ______" and runs of "Label: value" lines
    label cells        a table cell that ends in a colon, with its value in the cell beside it

Every field comes out in the shape a PDF's fields have (value, status, type, options, section, page), so review, correction, validation and
export work on it unchanged. A field that still shows its placeholder or blank line is `empty` and reported as not filled in.
When the document is of a known type (a template), the fields are matched to the template's by label and checked against its rules.
"""
import difflib
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from app.services.docx import views
from app.services.docx.outputs import _grid, page_of, table_block
from app.services.docx.reports import _paragraphs
from app.services.common import boxes, keys as fieldkeys

BLANK = re.compile(r"^[\s_.—–-]*$")
FILL_LINE = re.compile(r"^\s*[_.—–-]{3,}\s*$")            # "Name: ________": a line left to write on (an empty cell is not one)
FILL_RUN = re.compile(r"([A-Z#][^:|_\n]{0,48}?)\s*:\s*_{3,}")         # "Received by: ____": a label and the line left to write on (a paragraph can hold several)
MAX_LONE_VALUE = 40                                                    # a "Label: value" line standing alone is a field only when its value is this short and not a sentence
MIN_EVIDENCE = 2                                                       # a document is a form when it has this many controls, check boxes or fill-in lines
LABEL_CHARS = 60
MAX_PAIR_VALUE = 80
MATCH = 0.84                    # two labels this alike are the same field
_GLYPHS = "☐☒☑☓✔✓■□"


def _raw(p: Dict[str, Any]) -> str:
    return "".join(s["t"] for s in p["segments"] if s["k"] in ("same", "ins"))


def _canon(s: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _is_prose(value: str) -> bool:
    """A value that is a clause rather than an answer: it starts in lower case and runs to several words ("the amount you pay before the plan pays")."""
    v = value.strip()
    return bool(v) and v[0].islower() and len(v.split()) >= 4


def _clean_label(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip(" \t:*·•-–—_.")
    return t[-LABEL_CHARS:].strip() if len(t) > LABEL_CHARS else t


def _tail_label(before: str) -> str:
    """The label a field has in the text before it: what follows the last sentence end or line break ("Please give your name: " -> "Please give your name")."""
    parts = re.split(r"[\n\f]|(?<=[.!?])\s+", before.rstrip())
    return _clean_label(parts[-1]) if parts and parts[-1].strip() else ""


class Index:
    """Where each paragraph sits: top level, or in a table cell (table, row, column), and the section it is under."""

    def __init__(self, blocks: List[Dict[str, Any]]):
        self.par: Dict[str, Dict[str, Any]] = {}
        self.where: Dict[str, Tuple[str, int, int]] = {}
        self.prev: Dict[str, Optional[Dict[str, Any]]] = {}
        self.cells: Dict[str, List[Dict[str, Any]]] = {}
        last: Optional[Dict[str, Any]] = None
        for b in blocks:
            if b["type"] == "p":
                self.par[b["id"]] = b
                self.prev[b["id"]] = last
                last = b
                continue
            last = None
            for r, row in enumerate(b["rows"]):
                for c, cell in enumerate(row["cells"]):
                    cell_last: Optional[Dict[str, Any]] = None
                    for p in _paragraphs(cell["blocks"]):
                        self.par[p["id"]] = p
                        self.where[p["id"]] = (b["id"], r, c)
                        self.prev[p["id"]] = cell_last
                        self.cells.setdefault(f"{b['id']}:{r}:{c}", []).append(p)
                        cell_last = p


def _label_for_control(c: Dict[str, Any], ix: Index, tables: Dict[str, Dict[str, Any]]) -> str:
    """What to call a control: its title (alias) or tag if it has one, else the text before it, else the cell to its left, else the line above."""
    if c.get("alias"):
        return _clean_label(c["alias"])
    p = ix.par.get(c["block"])
    if p is None:
        return _clean_label(c.get("tag") or c.get("name") or "")
    raw = _raw(p)
    start, end = c.get("start", 0), c.get("end") if c.get("end") is not None else len(raw)
    if c["kind"] == "checkbox":                                       # "[ ] I agree": the label follows the box
        after = re.sub(f"^[{re.escape(_GLYPHS)}\\s]+", "", raw[end:]).split("\n")[0]
        if _clean_label(after):
            return _clean_label(after)
    before = _tail_label(raw[:start])
    if before:
        return before
    if c.get("tag") or c.get("name"):
        return _clean_label(c.get("tag") or c.get("name"))
    where = ix.where.get(p["id"])
    if where:                                                          # a control in a table cell: the cell to its left names it
        t, r, col = where
        for left in range(col - 1, -1, -1):
            text = " ".join(_raw(q) for q in ix.cells.get(f"{t}:{r}:{left}", [])).strip()
            if text:
                return _clean_label(text)
    prev = ix.prev.get(p["id"])
    if prev is not None and _raw(prev).strip() and len(_raw(prev)) <= 100:
        return _clean_label(_raw(prev))
    return ""


def _cell(value: Any, page: int, label: str, kind: str, section: Optional[str], method: str, block: Optional[str], **extra: Any) -> Dict[str, Any]:
    empty = value is None or value == "" or value == []
    c: Dict[str, Any] = {"value": None if empty else value, "status": "empty" if empty else "agreed", "alternatives": [], "method": method, "bbox": None, "page": page, "label": label,
                         "type": kind, "section": section, "block": block}
    c.update({k: v for k, v in extra.items() if v is not None})
    return c


def _unique(keys: List[str]) -> List[str]:
    return fieldkeys.unique(keys)


def extract(result: Dict[str, Any]) -> Dict[str, Any]:
    """The form fields of a document: {"fields": {key: cell}, "findings": [...], "groups": {...}}. Empty `fields` when the document has no form in it."""
    blocks = result["blocks"]
    sections = result.get("sections", [])
    ix = Index(blocks)
    tables = {b["id"]: b for b in blocks if b["type"] == "table"}
    items: List[Dict[str, Any]] = []                                    # (label, cell) in document order, keys made afterwards
    control_blocks: Set[str] = {c["block"] for c in result.get("controls", [])}

    def sec_of(block_id: Optional[str]) -> Tuple[Optional[int], Optional[str]]:
        p = ix.par.get(block_id or "")
        sid = None
        if p is not None:
            sid = p.get("section")
        elif block_id in tables:
            sid = tables[block_id].get("section")
        return sid, (sections[sid]["title"] if sid is not None and sid < len(sections) else None)

    # 1. content controls and legacy form fields
    for c in sorted(result.get("controls", []), key=lambda x: x["seq"]):
        if c["kind"] == "picture" or c.get("container"):
            continue
        label = _label_for_control(c, ix, tables) or f"Field {len(items) + 1}"
        sid, title = sec_of(c["block"])
        page = page_of(sid)
        if c["kind"] == "checkbox":
            cell = _cell(bool(c["checked"]), page, label, "checkbox", title, "content-control" if c["source"] == "content_control" else "form-field", c["block"])
            cell["status"] = "agreed"
        elif c["kind"] in ("dropdown", "combo", "legacy_dropdown") and c["options"]:
            value = c.get("selected") or c.get("value")
            labels = {o["value"]: o["label"] for o in c["options"]}
            cell = _cell(labels.get(value, value) if value else None, page, label, "enum", title, "content-control" if c["source"] == "content_control" else "form-field", c["block"],
                         options=[o["label"] for o in c["options"]])
        else:
            kind = "date" if c["kind"] == "date" else "text"
            cell = _cell(c.get("value"), page, label, kind, title, "content-control" if c["source"] == "content_control" else "form-field", c["block"], iso=c.get("date"))
        cell["control"] = {"kind": c["kind"], "name": c.get("name"), "locked": c["locked"], "source": c["source"]}
        if c.get("placeholder") and cell["value"] is None:
            cell["control"]["placeholder"] = c["placeholder"]
            cell["reason"] = "Still shows its placeholder text: not filled in."
        items.append({"label": label, "cell": cell, "control": True, "section": sid})

    # 2. check box glyphs typed as text (not those that belong to a check box control)
    for p in ix.par.values():
        if p.get("toc") or p["id"] in control_blocks:
            continue
        text = views.text_of(p, views.FINAL)
        if not boxes.GLYPH.search(text):
            continue
        sid, title = sec_of(p["id"])
        found = boxes.box_items(text)
        group = found[0].get("group") if found else None
        if group and len(found) >= 2:
            # "Plan: ☐ Bronze ☐ Silver ☒ Gold" is ONE question with its options: one field, the chosen option as its value
            chosen = [i["label"] for i in found if i["checked"]]
            cell = _cell(chosen if len(chosen) > 1 else (chosen[0] if chosen else None), page_of(sid), group, "multi_enum" if len(chosen) > 1 else "enum", title, "text-glyph", p["id"],
                         options=[i["label"] for i in found])
            items.append({"label": group, "cell": cell, "section": sid})
            continue
        for it in found:
            cell = _cell(bool(it["checked"]), page_of(sid), it["label"], "checkbox", title, "text-glyph", p["id"])
            items.append({"label": it["label"], "cell": cell, "group": it.get("group"), "section": sid})

    # 3. a label cell with its value in the cell beside it
    for t in tables.values():
        grid = _grid(t)[0]
        sid, title = sec_of(t["id"])
        for r, row in enumerate(grid):
            c = 0
            while c < len(row) - 1:
                text = row[c].strip()
                if text.endswith(":") and 0 < len(text) <= LABEL_CHARS and "\n" not in text:
                    n = c + 1
                    nxt = row[n].strip()
                    holder = ix.cells.get(f"{t['id']}:{r}:{n}", [])
                    if nxt.endswith(":") or any(q["id"] in control_blocks for q in holder):
                        c += 1
                        continue
                    value = None if BLANK.match(nxt) else nxt
                    items.append({"label": _clean_label(text), "cell": _cell(value, page_of(sid), _clean_label(text), "text", title, "label-cell", t["id"], fill_line=True if FILL_LINE.match(nxt) else None), "section": sid})
                    c = n + 1
                    continue
                c += 1

    # 4. "Label: value" lines: a run of two or more, or one that is a blank to fill in
    run: List[Tuple[Dict[str, Any], str, str]] = []
    pair_blocks: Set[str] = set()

    def flush() -> None:
        if not run:
            return
        for p, label, value in run:
            blank = BLANK.match(value) is not None
            if _is_prose(value):
                continue                                                # "Deductible: the amount you pay before..." defines a term, it does not hold an answer
            if len(run) >= 2 or blank or (len(value) <= MAX_LONE_VALUE and len(value.split()) <= 5):
                pair_blocks.add(p["id"])
                sid, title = sec_of(p["id"])
                items.append({"label": label, "cell": _cell(None if blank else value, page_of(sid), label, "text", title, "label-pair", p["id"], fill_line=True if FILL_LINE.match(value) else None), "section": sid})
        run.clear()

    for b in blocks:
        if b["type"] == "table":
            flush()                                                     # a table ends a run of lines
            continue
        text = views.text_of(b, views.FINAL).strip()
        if not text:
            continue                                                    # a blank line between two lines of a form does not end the run
        pair = boxes.label_value(text) if "\n" not in text and not b.get("toc") and not b.get("level") and b["id"] not in control_blocks and not boxes.GLYPH.search(text) and len(FILL_RUN.findall(text)) < 2 else None   # a line of check boxes is read as check boxes (2), not also as text
        if pair and (len(pair[1]) <= MAX_PAIR_VALUE or BLANK.match(pair[1])) and not re.search(r"[.!?]\s+[A-Z]", pair[1]):
            run.append((b, _clean_label(pair[0]), pair[1].strip()))
        else:
            flush()
    flush()

    # 5. lines to write on that step 4 did not take: several on one line ("Received by: ____   Entered by: ____"), or one next to a control ("Signature: ____   Date: [picker]")
    for p in ix.par.values():
        if p.get("toc") or p["id"] in pair_blocks:
            continue
        text = views.text_of(p, views.FINAL)
        for m in FILL_RUN.finditer(text):
            label = _clean_label(m.group(1))
            if label:
                sid, title = sec_of(p["id"])
                items.append({"label": label, "cell": _cell(None, page_of(sid), label, "text", title, "label-pair", p["id"], fill_line=True), "section": sid})

    # A contract is full of "Term: definition" lines and label cells whose neighbour is another column. Those are fields only in a document that is a form:
    # one with real controls, check boxes or lines to write on. Elsewhere only controls are kept.
    heuristic = ("label-cell", "label-pair")
    evidence = sum(1 for i in items if i["cell"]["method"] not in heuristic) + sum(1 for i in items if i["cell"]["method"] in heuristic and i["cell"].get("fill_line"))
    if evidence < MIN_EVIDENCE:
        items = [i for i in items if i.get("control")]
    # keys: made from the label, in the section's group when the form spans several sections
    multi = len({i["section"] for i in items}) > 1
    keys = _unique([((fieldkeys.slug(i["cell"].get("section")) + ".") if multi and i["cell"].get("section") else "")
                    + (fieldkeys.slug((i.get("group") + " " if i.get("group") and i["cell"]["type"] == "checkbox" else "") + i["label"]) or "field") for i in items])
    fields = {k: i["cell"] for k, i in zip(keys, items)}
    for c in fields.values():
        c.pop("fill_line", None)
    findings = [{"rule": "unfilled_field", "severity": "warn", "field": k, "detail": f"'{c['label']}' has not been filled in."} for k, c in fields.items()
                if c["status"] == "empty" and c["method"] in ("content-control", "form-field")]
    return {"fields": fields, "findings": findings}


# ---- templates --------------------------------------------------------------------------------------------------------------------

def _words(label: Optional[str]) -> Set[str]:
    return set(re.findall(r"[a-z0-9]+", (label or "").lower()))


def _best(label: str, pool: List[Tuple[str, Dict[str, Any]]], used: Set[str], template_labels: List[str]) -> Optional[str]:
    """The extracted field that is the template field `label`: the same label, else the most alike (at least MATCH), else one whose words are all in the other
    ("Name" for "Full name") when that is unambiguous: no other template field also contains them, and no other extracted field does."""
    c, cw = _canon(label), _words(label)
    best, score = None, 0.0
    partial: List[str] = []
    for key, cell in pool:
        if key in used:
            continue
        other = cell.get("label") or key
        o, ow = _canon(other), _words(other)
        if not o or not c:
            continue
        r = 1.0 if o == c else difflib.SequenceMatcher(None, c, o).ratio()
        if r > score:
            best, score = key, r
        if r < MATCH and ow and cw and (ow < cw or cw < ow):
            partial.append(key)
    if score >= MATCH:
        return best
    for key in partial:
        ow = _words(pool_label(pool, key))
        if ow < cw:                                    # the form's label is the shorter: only this template field may contain it
            if sum(1 for l in template_labels if ow <= _words(l)) == 1:
                return key
        elif cw < ow:                                  # the template's label is the shorter: only this extracted field may contain it
            if sum(1 for k2, c2 in pool if k2 not in used and cw <= _words(c2.get("label") or k2)) == 1:
                return key
    return None


def pool_label(pool: List[Tuple[str, Dict[str, Any]]], key: str) -> str:
    return next((c.get("label") or k for k, c in pool if k == key), key)


def apply_template(tpl: Dict[str, Any], found: Dict[str, Dict[str, Any]], result: Dict[str, Any]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, List[Dict[str, Any]]], Dict[str, Dict[str, Any]]]:
    """The document's fields under the template's keys. Returns (fields, tables, left over): what matched, the template's tables read from the document's tables,
    and the extracted fields no template field claimed (kept, so nothing the document says is lost)."""
    pool = list(found.items())
    used: Set[str] = set()
    fields: Dict[str, Dict[str, Any]] = {}
    template_labels = [f["label"] for sec in tpl.get("sections", []) for f in sec.get("fields", [])]
    for sec in tpl.get("sections", []):
        for f in sec.get("fields", []):
            key = _best(f["label"], pool, used, template_labels) or (f["key"] if f["key"] in found and f["key"] not in used else None)
            if key is None:
                fields[f["key"]] = {"value": None, "status": "empty", "alternatives": [], "method": "docx-xml", "bbox": None, "page": 1, "label": f["label"], "type": f["type"],
                                    "section": sec.get("header"), **({"options": f["options"]} if f.get("options") else {})}
                continue
            used.add(key)
            c = dict(found[key])
            c.update({"label": f["label"], "type": f["type"], "section": sec.get("header") or c.get("section")})
            if f.get("options"):
                c["options"] = f["options"]
                v = c.get("value")
                if isinstance(v, str):
                    hit = next((o for o in f["options"] if _canon(o) == _canon(v)), None)
                    c["value"] = hit or v
            fields[f["key"]] = c
    # a group of check boxes sharing one label is one choice in the template
    for sec in tpl.get("sections", []):
        for f in sec.get("fields", []):
            if f["type"] in ("enum", "multi_enum") and fields[f["key"]]["status"] == "empty":
                boxes = [(k, c) for k, c in found.items() if k not in used and c["type"] == "checkbox" and _canon(c.get("label")) in {_canon(o) for o in f.get("options", [])}]
                if boxes:
                    chosen = [c["label"] for k, c in boxes if c["value"]]
                    used.update(k for k, _ in boxes)
                    fields[f["key"]].update({"value": (chosen if f["type"] == "multi_enum" else (chosen[0] if chosen else None)) or None, "status": "agreed" if chosen else "empty", "method": "text-glyph"})
    tables: Dict[str, List[Dict[str, Any]]] = {}
    doc_tables = [table_block(b) for b in result["blocks"] if b["type"] == "table"]
    for tt in tpl.get("tables", []):
        want = [c["label"] for c in tt["columns"]]
        for tb in doc_tables:
            have = tb["columns"] if tb["header"] else []
            cols = {}
            for c in tt["columns"]:
                m = next((i for i, h in enumerate(have) if _canon(h) == _canon(c["label"]) or difflib.SequenceMatcher(None, _canon(h), _canon(c["label"])).ratio() >= MATCH), None)
                if m is not None:
                    cols[c["key"]] = m
            if want and len(cols) / len(want) >= 0.6 and tb["rows"]:
                tables[tt["key"]] = [{k: {"value": (row[i].strip() or None) if i < len(row) else None, "status": "agreed" if i < len(row) and row[i].strip() else "empty", "alternatives": [],
                                          "method": "docx-table", "bbox": None, "page": 1} for k, i in cols.items()} for row in tb["rows"]]
                break
    return fields, tables, {k: c for k, c in found.items() if k not in used}
