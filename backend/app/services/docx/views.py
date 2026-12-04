"""
The two versions of a redlined document, read out of the same blocks.

    final     every insertion accepted, every deletion applied
    original  every insertion rejected, every deletion put back

A paragraph's text is its own segments; what is in a version also depends on the paragraph MARK (the break after it). A deleted mark
joins the paragraph to the one after it in the final version; an inserted mark does not exist in the original. Word keeps the later
paragraph's properties when two are joined, and so does this. Rows and cells that were inserted or deleted are in one version only.
"""
from typing import Any, Dict, Iterator, List, Optional

FINAL, ORIGINAL = "final", "original"
_ABSENT = {FINAL: ("del", "insdel"), ORIGINAL: ("ins", "insdel")}
_KINDS = {FINAL: ("same", "ins"), ORIGINAL: ("same", "del")}


def present(status: Optional[str], view: str) -> bool:
    """Whether something marked inserted ("ins"), deleted ("del"), both ("insdel") or not at all (None) is in this version."""
    return status not in _ABSENT[view]


def text_of(par: Dict[str, Any], view: str) -> str:
    kinds = _KINDS[view]
    return "".join(s["t"] for s in par["segments"] if s["k"] in kinds).replace("\f", "")


def merged(blocks: List[Dict[str, Any]], view: str) -> List[Dict[str, Any]]:
    """The blocks of one container as this version shows them: paragraphs joined where a mark is missing, tables kept whole.
    Entries: {"table": block} or {"ids": [paragraph ids], "text", "label", "level", "style", "toc", "block": the surviving paragraph}."""
    out: List[Dict[str, Any]] = []
    pending: List[Dict[str, Any]] = []

    def flush() -> None:
        if not pending:
            return
        last = pending[-1]
        label_key = "label" if view == FINAL else "label_original"
        level_key = "level" if view == FINAL else "level_original"
        out.append({"ids": [p["id"] for p in pending], "text": "".join(text_of(p, view) for p in pending),
                    "label": last.get(label_key, last.get("label")) if view == ORIGINAL else last.get("label"),
                    "level": last.get(level_key, last.get("level")) if view == ORIGINAL else last.get("level"),
                    "style": last.get("style_name"), "toc": last.get("toc", False), "block": last})
        pending.clear()

    for b in blocks:
        if b["type"] == "table":
            flush()
            out.append({"table": b})
            continue
        pending.append(b)
        if present(b.get("mark"), view):
            flush()
    flush()
    return out


def cell_text(cell: Dict[str, Any], view: str) -> str:
    parts: List[str] = []
    for e in merged(cell["blocks"], view):
        if "table" in e:
            parts.append(" | ".join(cell_text(c, view) for r in e["table"]["rows"] if present(r.get("status"), view) for c in r["cells"] if c["vmerge"] != "continue" and present(c.get("status"), view)))
        else:
            parts.append(e["text"])
    return "\n".join(p for p in parts if p.strip() or len(parts) == 1)


def flatten(blocks: List[Dict[str, Any]], view: str, _table: Optional[Dict[str, Any]] = None) -> Iterator[Dict[str, Any]]:
    """What a version says, as a flat list of items in reading order. A paragraph is {"kind": "p", ...}; a table row is {"kind": "row", "cells": [...]}
    (the row is skipped in a version it is not in)."""
    for e in merged(blocks, view):
        if "table" in e:
            t = e["table"]
            for r, row in enumerate(t["rows"]):
                if not present(row.get("status"), view):
                    continue
                cells = [cell_text(c, view) for c in row["cells"] if c["vmerge"] != "continue" and present(c.get("status"), view)]
                yield {"kind": "row", "ids": [f"{t['id']}.r{r}"], "table": t["id"], "row": r, "cells": cells, "text": " | ".join(cells), "label": None, "level": None,
                       "block": t}
        else:
            yield {"kind": "p", **e}


def _marked(p: Dict[str, Any]) -> str:
    return "".join(("{+%s+}" % x["t"]) if x["k"] == "ins" else ("[-%s-]" % x["t"]) if x["k"] in ("del", "insdel") else x["t"] for x in p["segments"]).replace("\f", "")


def _markup(blocks: List[Dict[str, Any]], out: List[str]) -> None:
    """Every paragraph and every table row, each on its own, with nothing left out: a deleted paragraph or row is the thing a redline is for."""
    for b in blocks:
        if b["type"] == "p":
            body = _marked(b)
            if not body.strip():
                continue
            label = b.get("label") or (("[-%s-]" % b["label_original"]) if b.get("label_original") else "")
            out.append((label + " " if label else "") + body)
        else:
            for row in b["rows"]:
                cells = []
                for c in row["cells"]:
                    if c["vmerge"] == "continue":
                        continue
                    inner: List[str] = []
                    _markup(c["blocks"], inner)
                    cells.append(" / ".join(inner))
                if any(x.strip() for x in cells):
                    note = {"ins": "{row added} ", "del": "[row deleted] ", "insdel": "[row deleted] "}.get(row.get("status") or "", "")
                    out.append(note + "\t".join(cells))


def render(blocks: List[Dict[str, Any]], view: str) -> str:
    """The document as plain text. `markup` shows insertions as {+text+} and deletions as [-text-], so a redline survives being pasted anywhere."""
    lines: List[str] = []
    if view == "markup":
        _markup(blocks, lines)
        return "\n".join(lines) + "\n"
    for item in flatten(blocks, view):
        if item["kind"] == "row":
            lines.append("\t".join(c.replace("\n", " / ") for c in item["cells"]))
            continue
        if not item["text"].strip():
            continue
        lines.append(((item["label"] + " ") if item.get("label") else "") + item["text"])
    return "\n".join(lines) + "\n"
