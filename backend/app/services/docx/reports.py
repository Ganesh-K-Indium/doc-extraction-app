"""Flat exports of a docx result for people who work in a spreadsheet: the change log and the comments."""
import csv
import io
from typing import Any, Dict, Iterator, List

from app.services.docx import views

KIND = {"ins": "Insertion", "del": "Deletion", "move_from": "Moved from here", "move_to": "Moved to here", "fmt": "Formatting", "para_fmt": "Paragraph formatting",
        "para_ins": "Paragraph break added", "para_del": "Paragraph break removed", "row_ins": "Table row added", "row_del": "Table row deleted",
        "cell_ins": "Table cell added", "cell_del": "Table cell deleted", "cell_merge": "Table cells merged", "table_fmt": "Table formatting",
        "row_fmt": "Table row formatting", "cell_fmt": "Table cell formatting", "other": "Other"}


def _safe(v: Any) -> Any:
    """A spreadsheet runs a cell that starts with = + - or @ as a formula. Document text can start with any of them."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def _paragraphs(blocks: List[Dict[str, Any]]) -> Iterator[Dict[str, Any]]:
    for b in blocks:
        if b["type"] == "p":
            yield b
            for box in b["textboxes"]:
                yield from _paragraphs(box)
        else:
            for row in b["rows"]:
                for cell in row["cells"]:
                    yield from _paragraphs(cell["blocks"])


def _write(header: List[str], rows: Iterator[List[Any]]) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        w.writerow([_safe(c) for c in r])
    return "﻿" + out.getvalue()          # the byte-order mark makes Excel read it as UTF-8


def changes_csv(result: Dict[str, Any]) -> str:
    by_id = {p["id"]: p for p in _paragraphs(result["blocks"])}
    sections = result.get("sections", [])

    def rows() -> Iterator[List[Any]]:
        for c in result["changes"]:
            p = by_id.get(c["block"])
            sec = sections[c["section"]] if c.get("section") is not None else None
            yield [c["id"] + 1, KIND.get(c["kind"], c["kind"]), c["author"], c["date"] or "", " › ".join(sec["path"]) if sec else "", c["text"],
                   (p["text"] if p else "")[:300], "yes" if c.get("in_ins") is not None else "", c.get("move") or ""]
    return _write(["#", "Type", "Author", "Date (UTC where Word recorded it)", "Section", "Text", "Paragraph as it reads now", "Inserted then deleted", "Move"], rows())


def comments_csv(result: Dict[str, Any]) -> str:
    sections = result.get("sections", [])
    by_id = {c["id"]: c for c in result["comments"]}

    def rows() -> Iterator[List[Any]]:
        for c in result["comments"]:
            sec = sections[c["section"]] if c.get("section") is not None else None
            parent = by_id.get(c["parent"]) if c["parent"] else None
            yield [c["id"], c["thread"], parent["author"] if parent else "", c["author"], c["date"] or "", "Resolved" if c["done"] else "Open", c["text"], c["anchor"]["text"],
                   " › ".join(sec["path"]) if sec else ""]
    return _write(["Comment", "Thread", "In reply to", "Author", "Date", "Status", "Comment text", "Text commented on", "Section"], rows())


def text(result: Dict[str, Any], view: str) -> str:
    return views.render(result["blocks"], view)
