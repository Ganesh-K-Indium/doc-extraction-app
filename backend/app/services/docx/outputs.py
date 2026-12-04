"""
pages.json, structure.json and fields.json for a Word document: the same three files a PDF gives, in the same shapes, built from the stored result.

A Word file has no fixed pages (where a page ends depends on the printer and the fonts), so a "page" here is a SECTION: a heading and everything under it,
up to the next heading. `page_count` is the number of sections and every file says so (`unit: "section"`). Within a section the content is blocks in the
vocabulary the app already uses (heading, paragraph, list, table, figure), in the FINAL version of the text, with the redline attached to each block:
what was inserted, what was deleted, what the original said, which comments are on it. Nothing is lost by choosing the final version: `original_text`
and the change ids are there, and document.json has every segment.

fields.json holds one "discovered" document: the facts about the file (properties, counts, people, plan tags), every table as rows of cells, and the
tracked changes, the comments and the images as tables of their own, so all of it can be read, filtered and exported like any other extracted table.
"""
import re
from collections import Counter
from typing import Any, Dict, Iterator, List, Optional, Tuple

from app.services.docx import views
from app.services.docx.reports import _paragraphs
from app.services.extraction.structure import _ENTITIES as ENTITY_PATTERNS

UNIT = "section"
HEADER_CELL_CHARS = 40          # a first row of cells this short, each a label rather than a sentence, is the table's header
_NUMBERISH = re.compile(r"^[\s$€£(–—-]*[\d.,]+\s*%?\)?$")
MAX_HEADING = 6
_PLAIN_LABEL = re.compile(r"[A-Za-z0-9]")

STATUS_LABEL = {"insert": "Inserted", "delete": "Deleted", "replace": "Replaced", "move_from": "Moved from here", "move_to": "Moved to here", "row_ins": "Table row added",
                "row_del": "Table row deleted", "cell_ins": "Table cell added", "cell_del": "Table cell deleted"}
EDIT_KINDS = ("ins", "del", "move_from", "move_to", "row_ins", "row_del", "cell_ins", "cell_del")


def page_of(section: Optional[int]) -> int:
    """The "page" of a section: 1 is the front matter (what comes before the first heading), then one page per heading, in order."""
    return 1 if section is None else section + 2


def stem(filename: str) -> str:
    return re.sub(r"\.(docx|pdf)$", "", filename or "", flags=re.I) or "Word document"


# ---- redline attached to a block --------------------------------------------------------------------------------------------------

def _redline(paras: List[Dict[str, Any]], changes: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """What happened to this block, or None when nothing did: characters inserted and deleted, the original wording, change and comment ids."""
    ins = sum(len(s["t"]) for p in paras for s in p["segments"] if s["k"] == "ins")
    dele = sum(len(s["t"]) for p in paras for s in p["segments"] if s["k"] in ("del", "insdel"))
    ids = [c for p in paras for c in p["changes"] if not changes[c].get("in_contents")]
    comments = list(dict.fromkeys(c for p in paras for c in p["comments"]))
    if not (ins or dele or ids or comments):
        return None
    out: Dict[str, Any] = {"inserted_chars": ins, "deleted_chars": dele, "changes": list(dict.fromkeys(ids)), "comments": comments}
    if ins or dele:
        out["original_text"] = "".join(views.text_of(p, views.ORIGINAL) for p in paras)
    return out


# ---- blocks -------------------------------------------------------------------------------------------------------------------------

def _grid(t: Dict[str, Any]) -> Tuple[List[List[str]], List[List[str]], List[List[bool]], List[Dict[str, int]], List[Dict[str, Any]]]:
    """A table in the final version as a rectangle of cell texts. Returns (final texts, original texts, changed flags, merged cells, rows deleted).
    A cell spanning columns holds its text in its first column and is blank across the rest; a cell merged down repeats its text in every row it covers."""
    width = max((sum(c["colspan"] for c in r["cells"]) + 0 for r in t["rows"]), default=0)
    width = max(width, t.get("grid") or 0)
    final: List[List[str]] = []
    original: List[List[str]] = []
    changed: List[List[bool]] = []
    merged: List[Dict[str, int]] = []
    deleted: List[Dict[str, Any]] = []
    carry: Dict[int, Tuple[str, str]] = {}                      # column -> (final, original) of the cell merged down through it
    for r in t["rows"]:
        in_final = views.present(r.get("status"), views.FINAL)
        row_f, row_o, row_c = [""] * width, [""] * width, [False] * width
        for c in r["cells"]:
            col = c["col"]
            if col >= width:
                continue
            if c["vmerge"] == "continue":
                f, o = carry.get(col, ("", ""))
            else:
                f, o = views.cell_text(c, views.FINAL), views.cell_text(c, views.ORIGINAL)
                if c["vmerge"] == "restart":
                    carry[col] = (f, o)
                else:
                    carry.pop(col, None)
            if not views.present(c.get("status"), views.FINAL):
                f = ""
            if not views.present(c.get("status"), views.ORIGINAL):
                o = ""
            row_f[col], row_o[col], row_c[col] = f, o, f != o
            if in_final and (c["colspan"] > 1 or c["rowspan"] > 1):
                merged.append({"row": len(final), "col": col, "colspan": c["colspan"], "rowspan": c["rowspan"]})
        if in_final:
            final.append(row_f)
            original.append(row_o)
            changed.append(row_c)
        else:
            deleted.append({"after_row": len(final), "cells": [x for x in row_o if x]})
    return final, original, changed, merged, deleted


def _is_header(first: List[str], second: Optional[List[str]], flagged: bool) -> bool:
    cells = [c for c in first if c.strip()]
    if len(cells) < 2:
        return False
    if flagged:
        return True
    if second is None or any(_NUMBERISH.match(c) for c in cells) or any(len(c) > HEADER_CELL_CHARS or "\n" in c for c in cells):
        return False
    return any(len(c) > 12 or _NUMBERISH.match(c) for c in second)


def _unique(names: List[str]) -> List[str]:
    seen: Counter = Counter()
    out = []
    for n in names:
        seen[n] += 1
        out.append(n if seen[n] == 1 else f"{n}_{seen[n]}")
    return out


def table_block(t: Dict[str, Any]) -> Dict[str, Any]:
    final, original, changed, merged, deleted = _grid(t)
    flagged = bool(t["rows"]) and next((r["header"] for r in t["rows"] if views.present(r.get("status"), views.FINAL)), False)
    header = bool(final) and _is_header(final[0], final[1] if len(final) > 1 else None, flagged)
    columns = _unique([c.replace("\n", " ").strip() or f"Column {i + 1}" for i, c in enumerate(final[0])]) if header else [f"Column {i + 1}" for i in range(len(final[0]) if final else 0)]
    body = final[1:] if header else final
    skip = 1 if header else 0
    cells = [(r, c) for r, row in enumerate(changed[skip:]) for c, x in enumerate(row) if x]
    out: Dict[str, Any] = {"type": "table", "columns": columns, "header": header, "rows": body, "method": "docx"}
    if merged:
        out["merged_cells"] = [dict(m, row=m["row"] - skip) for m in merged if m["row"] >= skip]
    inserted = sum(1 for r in t["rows"] if r.get("status") == "ins")
    if cells or deleted or inserted or t["changes"]:
        out["redline"] = {"changed_cells": [{"row": r, "col": c, "original": original[r + skip][c]} for r, c in cells], "deleted_rows": deleted, "rows_added": inserted,
                          "changes": t["changes"]}
    return out


def _is_list_label(label: Optional[str]) -> bool:
    return bool(label)


def _ordered(labels: List[str]) -> bool:
    return any(_PLAIN_LABEL.search(l) for l in labels)


def _image_blocks(paras: List[Dict[str, Any]], images: Dict[int, Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for p in paras:
        for im in p["images"]:
            rec = images.get(im.get("index", -1))
            if rec is None:
                continue
            reading = rec.get("reading")
            out.append({"type": "figure", "index": rec["index"], "source": "docx", "caption": rec.get("alt") or rec.get("name"), "labels": [], "kind": (reading or {}).get("kind"),
                        "reading": reading, "decorative": bool(rec.get("small")), "file": rec.get("file"), "width": rec.get("width"), "height": rec.get("height"), "at": p["id"]})
    return out


def _block_text(b: Dict[str, Any]) -> str:
    if b["type"] == "table":
        return "\n".join(" | ".join(r) for r in b["rows"])
    if b["type"] == "list":
        return "\n".join(f"{l} {i}".strip() for l, i in zip(b["labels"], b["items"]))
    if b["type"] == "figure":
        return " ".join(((b.get("reading") or {}).get("summary") or "", *((b.get("reading") or {}).get("text") or [])))
    return b.get("text", "")


def _entities(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    for i, b in enumerate(blocks):
        if b["type"] == "figure":
            continue
        seen = set()
        for kind, rx in ENTITY_PATTERNS:
            for m in rx.finditer(_block_text(b)):
                key = (kind, m.group(0).strip())
                if key not in seen:
                    seen.add(key)
                    found.append({"type": kind, "value": key[1], "block": i})
    return found


def units(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The document cut into sections, in order. Each: {"section": id or None, "title", "path", "level", "blocks": [...], "text", "lines", "redline"}."""
    changes = result["changes"]
    by_id = {p["id"]: p for p in _paragraphs(result["blocks"])}
    images = {i["index"]: i for i in result.get("images", [])}
    sections = result.get("sections", [])
    out: List[Dict[str, Any]] = [{"section": None, "title": "Front matter", "path": [], "level": 0, "blocks": [], "lines": [], "redline_paras": []}]
    cur: Optional[Dict[str, Any]] = out[0]                          # always there, so page numbers are the same for every document
    open_list: Optional[Dict[str, Any]] = None

    for entry in views.merged(result["blocks"], views.FINAL):
        src = entry["block"] if "table" not in entry else entry["table"]
        sid = src.get("section")
        if sid != cur["section"]:
            sec = sections[sid] if sid is not None and sid < len(sections) else None
            cur = {"section": sid, "title": sec["title"] if sec else "Front matter", "path": sec["path"] if sec else [], "level": sec["level"] if sec else 0, "blocks": [],
                   "lines": [], "redline_paras": []}
            out.append(cur)
            open_list = None
        if "table" in entry:
            open_list = None
            tb = table_block(entry["table"])
            tb["at"] = entry["table"]["id"]
            cur["blocks"].append(tb)
            cur["lines"] += ([" | ".join(tb["columns"])] if tb["header"] else []) + [" | ".join(r) for r in tb["rows"]]
            continue
        paras = [by_id[i] for i in entry["ids"] if i in by_id]
        text, label = entry["text"], entry["label"]
        if entry["toc"]:
            continue
        figs = _image_blocks(paras, images)
        if not text.strip():
            cur["blocks"] += figs
            open_list = None
            cur["redline_paras"] += paras
            continue
        rl = _redline(paras, changes)
        cur["redline_paras"] += paras
        if entry["level"]:
            open_list = None
            blk: Dict[str, Any] = {"type": "heading", "level": min(entry["level"], MAX_HEADING), "text": text.strip(), "at": entry["ids"][0]}
            if label:
                blk["label"] = label
            if rl:
                blk["redline"] = rl
            cur["blocks"].append(blk)
        elif label:
            if open_list is None:
                open_list = {"type": "list", "ordered": False, "items": [], "labels": [], "items_redline": [], "items_at": []}
                cur["blocks"].append(open_list)
            open_list["items"].append(text.strip())
            open_list["items_at"].append(entry["ids"][0])
            open_list["labels"].append(label)
            open_list["items_redline"].append(rl)
            open_list["ordered"] = _ordered(open_list["labels"])
        else:
            open_list = None
            blk = {"type": "paragraph", "text": text.strip(), "at": entry["ids"][0]}
            if rl:
                blk["redline"] = rl
            cur["blocks"].append(blk)
        cur["blocks"] += figs
        if text.strip():
            cur["lines"].append(((label + " ") if label else "") + text.strip())
    for u in out:
        for b in u["blocks"]:
            if b["type"] == "list" and not any(b["items_redline"]):
                b.pop("items_redline")
        u["text"] = "\n".join(u["lines"])
        paras = u.pop("redline_paras")
        u["redline"] = {"inserted_chars": sum(len(s["t"]) for p in paras for s in p["segments"] if s["k"] == "ins"),
                        "deleted_chars": sum(len(s["t"]) for p in paras for s in p["segments"] if s["k"] in ("del", "insdel")),
                        "changes": [c for c in dict.fromkeys(c for p in paras for c in p["changes"]) if not changes[c].get("in_contents")],
                        "comments": list(dict.fromkeys(c for p in paras for c in p["comments"]))}
    return out


# ---- the three files ------------------------------------------------------------------------------------------------------------------

ROUTE = {"reader": "docx_xml", "extractor": "docx", "reasons": ["A Word document: its text, tables, tracked changes and comments are read from the file's own XML, so there is no OCR "
                                                               "and no model, and the text is exact."]}


def pages_json(ex_id: str, filename: str, result: Dict[str, Any]) -> Dict[str, Any]:
    us = units(result)
    pages = []
    for n, u in enumerate(us, 1):
        pages.append({"page": n, "section": u["section"], "title": u["title"], "path": u["path"], "level": u["level"], "size": None, "source": "docx", "verified": True, "scanned": False,
                      "has_text_layer": True, "handwritten": False, "page_meta": {}, "classification": {"type": "word_section", "label": u["title"], "confidence": 1.0},
                      "text": u["text"], "lines": [{"text": l, "status": "agreed", "alternatives": [], "reason": None} for l in u["lines"]],
                      "structure": {"layout": True, "blocks": u["blocks"], "entities": _entities(u["blocks"])}, "blocks": [], "tables": [], "form_widgets": [], "route": ROUTE,
                      "reading": {"engine": "docx-xml"}, "redline": u["redline"]})
    doc = {"doc_index": 0, "type": "word_document", "label": stem(filename), "pages": [p["page"] for p in pages], "route": ROUTE}
    return {"extraction_id": ex_id, "filename": filename, "unit": UNIT, "page_count": len(pages),
            "note": "A Word file has no fixed pages: each 'page' here is one section (a heading and what is under it).",
            "reading": result.get("reading"), "documents": [doc], "pages": pages}


def structure_json(ex_id: str, filename: str, result: Dict[str, Any]) -> Dict[str, Any]:
    us = units(result)
    pages = [{"page": n, "section": u["section"], "title": u["title"], "path": u["path"], "source": "docx", "layout": True, "positions_from": None, "blocks": u["blocks"],
              "entities": _entities(u["blocks"]), "running": [], "redline": u["redline"]} for n, u in enumerate(us, 1)]
    return {"extraction_id": ex_id, "filename": filename, "unit": UNIT, "reading": result.get("reading"),
            "documents": [{"doc_index": 0, "type": "word_document", "label": stem(filename), "pages": pages}]}


def _cell(value: Any, page: int, label: Optional[str] = None, original: Optional[str] = None, method: str = "docx-xml") -> Dict[str, Any]:
    empty = value is None or value == "" or value == []
    c: Dict[str, Any] = {"value": None if empty else value, "status": "empty" if empty else "agreed", "alternatives": [], "method": method, "bbox": None, "page": page}
    if label:
        c["label"] = label
    if original is not None and original != value:
        c["alternatives"] = [original] if original else []
        c["reason"] = "Changed by a tracked change: the alternative is what it said before."
    return c


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (s or "").lower()).strip("_")[:40] or "x"


def _edits(changes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The text edits as people would list them: a change that begins where the one before it ends is part of that edit (see `joins`)."""
    out: List[Dict[str, Any]] = []
    for c in changes:
        if c["kind"] not in EDIT_KINDS or c.get("in_contents"):
            continue
        last = out[-1] if out else None
        if last and c["kind"] in ("ins", "del") and c.get("joins") in last["ids"] and last["author"] == c["author"] and last["kind"] in ("insert", "delete", "replace"):
            last["ids"].append(c["id"])
            last["inserted" if c["kind"] == "ins" else "deleted"] += c["text"]
            last["kind"] = "replace" if last["inserted"] and last["deleted"] else "insert" if last["inserted"] else "delete"
            continue
        kind = {"ins": "insert", "del": "delete"}.get(c["kind"], c["kind"])
        out.append({"ids": [c["id"]], "kind": kind, "author": c["author"], "date": c["date"], "section": c.get("section"), "block": c.get("block"),
                    "inserted": c["text"] if c["kind"] in ("ins", "move_to") else "", "deleted": c["text"] if c["kind"] in ("del", "move_from") else ""})
    return out


def fields_json(ex_id: str, filename: str, result: Dict[str, Any]) -> Dict[str, Any]:
    us = units(result)
    page_of = {u["section"]: n for n, u in enumerate(us, 1)}
    sections = result.get("sections", [])
    d, s = result.get("document") or {}, result.get("stats") or {}
    rev, com = s.get("revisions") or {}, s.get("comments") or {}
    people = [p["name"] for p in result.get("people", [])]

    def facts() -> Dict[str, Dict[str, Any]]:
        rows = [("title", d.get("title")), ("subject", d.get("subject")), ("author", d.get("creator")), ("last_modified_by", d.get("last_modified_by")), ("created", d.get("created")),
                ("modified", d.get("modified")), ("revision", d.get("revision")), ("application", d.get("application")), ("word_page_count", d.get("pages")),
                ("sections", s.get("sections")), ("paragraphs", s.get("paragraphs")), ("tables", s.get("tables")), ("words_final", s.get("words_final")),
                ("words_original", s.get("words_original")), ("insertions", rev.get("insertions")), ("deletions", rev.get("deletions")), ("moves", rev.get("moves")),
                ("formatting_changes", rev.get("format")), ("paragraph_break_changes", rev.get("paragraph_marks")), ("table_row_changes", rev.get("rows")),
                ("changes_in_table_of_contents", rev.get("in_contents")), ("comment_threads", com.get("threads")), ("open_comment_threads", com.get("open")),
                ("resolved_comment_threads", com.get("resolved")), ("reviewers", people), ("plan_tags", [t["tag"] for t in result.get("variant_tags", [])]),
                ("placeholders", [p["text"] for p in result.get("placeholders", [])]), ("reading_check_passed", (result.get("audit") or {}).get("ok"))]
        return {k: _cell(v, 1, k.replace("_", " ")) for k, v in rows if v is not None}

    fields = facts()
    tables: Dict[str, List[Dict[str, Dict[str, Any]]]] = {}
    columns: Dict[str, List[str]] = {}

    # every table of the document, as rows of cells
    for n, b in enumerate((b for b in result["blocks"] if b["type"] == "table"), 1):
        tb = table_block(b)
        if not tb["rows"]:
            continue
        sec = b.get("section")
        page = page_of.get(sec, 1)
        title = sections[sec]["title"] if sec is not None and sec < len(sections) else "front_matter"
        key = f"table_{n}_{_slug(title)}"
        cols = tb["columns"]
        changed = {(c["row"], c["col"]): c["original"] for c in (tb.get("redline") or {}).get("changed_cells", [])}
        columns[key] = cols
        tables[key] = [{cols[c]: _cell(v, page, cols[c], changed.get((r, c)), "docx-table") for c, v in enumerate(row) if c < len(cols)} for r, row in enumerate(tb["rows"])]

    def table_of(name: str, cols: List[str], rows: List[List[Any]], pages: List[int], originals: Optional[List[List[Optional[str]]]] = None) -> None:
        columns[name] = cols
        tables[name] = [{cols[c]: _cell(v, pages[r], cols[c], originals[r][c] if originals else None, "docx-log") for c, v in enumerate(row)} for r, row in enumerate(rows)]

    edits = _edits(result["changes"])
    if edits:
        table_of("tracked_changes", ["Type", "Author", "Date", "Section", "Inserted text", "Deleted text"],
                 [[STATUS_LABEL.get(e["kind"], e["kind"]), e["author"], e["date"], " › ".join(sections[e["section"]]["path"]) if e["section"] is not None else "", e["inserted"], e["deleted"]] for e in edits],
                 [page_of.get(e["section"], 1) for e in edits])
    cm = result.get("comments", [])
    if cm:
        by_id = {c["id"]: c for c in cm}
        table_of("comments", ["Thread", "In reply to", "Author", "Date", "Status", "Comment", "Text commented on", "Section"],
                 [[c["thread"], by_id[c["parent"]]["author"] if c["parent"] else "", c["author"], c["date"], "Resolved" if c["done"] else "Open", c["text"], c["anchor"]["text"],
                   " › ".join(sections[c["section"]]["path"]) if c["section"] is not None else ""] for c in cm], [page_of.get(c["section"], 1) for c in cm])
    ims = result.get("images", [])
    if ims:
        table_of("images", ["Image", "File", "Alt text", "Kind", "Title", "Summary", "Text in the image", "Section"],
                 [[i["index"] + 1, i.get("file"), i.get("alt") or i.get("name"), (i.get("reading") or {}).get("kind"), (i.get("reading") or {}).get("title"),
                   (i.get("reading") or {}).get("summary"), "\n".join((i.get("reading") or {}).get("text") or []),
                   " › ".join(sections[i["section"]]["path"]) if i.get("section") is not None else ""] for i in ims], [page_of.get(i.get("section"), 1) for i in ims])

    form = {"doc_index": 0, "doc_type": "word_document", "template_id": "docx", "discovered": True, "label": stem(filename), "pages": list(range(1, len(us) + 1)), "readers": ["docx-xml"],
            "fields": fields, "tables": tables, "table_columns": columns, "validation": result.get("validation", [])}
    flat: Dict[str, Any] = {k: c["value"] for k, c in fields.items()}
    for k, rows in tables.items():
        flat[k] = [{col: cell["value"] for col, cell in row.items()} for row in rows]
    form["values"] = flat
    return {"extraction_id": ex_id, "filename": filename, "unit": UNIT, "forms": [form], "other_documents": [], "validation": [{**v, "doc_index": 0} for v in result.get("validation", [])],
            "rest_checked": [], "stats": s}
