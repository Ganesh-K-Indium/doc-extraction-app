"""
What differs between two Word documents, paragraph by paragraph and word by word.

Each side is read in one of its two versions (views.py): normally "final" against "final" (what each draft would say if every change were
accepted), but "original" is available too, because two reviewers' files are often branches of one base text rather than one after the other.

Alignment is by text, not by position: paragraphs are matched in order (difflib); where a stretch differs, paragraphs that are close enough are
paired as one edited paragraph and the rest are added or removed; text that was removed in one place and added in another is reported as moved.
For an edited paragraph the changed words are listed, and so are the dates, amounts, percentages and so on that differ, because those are the
differences that cost money. Table rows are compared cell by cell.
"""
import difflib
import re
from typing import Any, Dict, List, Optional, Tuple

from app.services.docx import views
from app.services.extraction.structure import _ENTITIES as ENTITY_PATTERNS

PAIR_RATIO = 0.55           # two differing paragraphs this alike are one paragraph, edited
PAIR_WINDOW = 12            # ...looked for among this many following ones
MOVE_MIN_CHARS = 40         # shorter text that appears in two places is a coincidence, not a move
_TOKEN = re.compile(r"\s+|\w+|[^\w\s]", re.UNICODE)


def _key(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _items(doc: Dict[str, Any], view: str) -> List[Dict[str, Any]]:
    sections = doc.get("sections") or []
    out = []
    for i in views.flatten(doc["blocks"], view):
        if i["kind"] == "p" and i.get("toc"):
            continue
        if i["kind"] == "p" and not i["text"].strip():
            continue
        if i["kind"] == "row" and not any(c.strip() for c in i["cells"]):
            continue
        sec = i["block"].get("section")
        out.append({"kind": i["kind"], "id": i["ids"][0], "text": i["text"], "cells": i.get("cells"), "label": i.get("label"),
                    "level": i.get("level"), "table": i.get("table"), "section": sec,
                    "path": sections[sec]["path"] if sec is not None and sec < len(sections) else [], "_key": _key(i["text"])})
    return out


def word_diff(a: str, b: str) -> List[Dict[str, str]]:
    """The edit from a to b as segments of "same", "del" (only in a) and "ins" (only in b)."""
    ta, tb = _TOKEN.findall(a), _TOKEN.findall(b)
    out: List[Dict[str, str]] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if op == "equal":
            parts = [("same", "".join(ta[i1:i2]))]
        elif op == "delete":
            parts = [("del", "".join(ta[i1:i2]))]
        elif op == "insert":
            parts = [("ins", "".join(tb[j1:j2]))]
        else:
            parts = [("del", "".join(ta[i1:i2])), ("ins", "".join(tb[j1:j2]))]
        for k, t in parts:
            if out and out[-1]["k"] == k:
                out[-1]["t"] += t
            else:
                out.append({"k": k, "t": t})
    return out


def _entities(text: str) -> List[Tuple[str, str]]:
    return [(kind, m.group(0).strip()) for kind, rx in ENTITY_PATTERNS for m in rx.finditer(text)]


def _values(a: str, b: str) -> Dict[str, List[Dict[str, str]]]:
    """Dates, amounts, percentages, phone numbers and links that are in one text and not the other."""
    ea, eb = _entities(a), _entities(b)
    ca, cb = list(ea), list(eb)
    for e in ea:
        if e in cb:
            cb.remove(e)
    for e in eb:
        if e in ca:
            ca.remove(e)
    return {"removed": [{"type": k, "value": v} for k, v in ca], "added": [{"type": k, "value": v} for k, v in cb]}


def _side(i: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if i is None:
        return None
    return {k: i[k] for k in ("kind", "id", "text", "label", "section", "path", "table") if k in i} | ({"cells": i["cells"]} if i["kind"] == "row" else {})


def _modified(a: Dict[str, Any], b: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"status": "modified", "a": _side(a), "b": _side(b), "words": word_diff(a["text"], b["text"]), "values": _values(a["text"], b["text"])}
    if a["kind"] == "row" and b["kind"] == "row" and len(a["cells"]) == len(b["cells"]):
        out["cells"] = [{"a": x, "b": y, "changed": _key(x) != _key(y), "words": word_diff(x, y) if _key(x) != _key(y) else None} for x, y in zip(a["cells"], b["cells"])]
    if a.get("label") != b.get("label") and (a.get("label") or b.get("label")):
        out["label"] = {"a": a.get("label"), "b": b.get("label")}
    return out


def _pair_block(a: List[Dict[str, Any]], b: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Differing stretches of the two documents: pair up the paragraphs that are edits of each other, the rest are removed or added."""
    out: List[Dict[str, Any]] = []
    j = 0
    for x in a:
        best, best_r = None, 0.0
        for k in range(j, min(len(b), j + PAIR_WINDOW)):
            y = b[k]
            if x["kind"] != y["kind"]:
                continue
            sm = difflib.SequenceMatcher(None, x["_key"], y["_key"], autojunk=False)
            if sm.real_quick_ratio() < PAIR_RATIO or sm.quick_ratio() < PAIR_RATIO:
                continue
            r = sm.ratio()
            if r > best_r:
                best, best_r = k, r
        if best is not None and best_r >= PAIR_RATIO:
            for y in b[j:best]:
                out.append({"status": "added", "a": None, "b": _side(y)})
            out.append(_modified(x, b[best]))
            j = best + 1
        else:
            out.append({"status": "removed", "a": _side(x), "b": None})
    for y in b[j:]:
        out.append({"status": "added", "a": None, "b": _side(y)})
    return out


def _moves(changes: List[Dict[str, Any]]) -> None:
    """Text removed in one place and added in another, word for word, is a move."""
    added: Dict[str, List[int]] = {}
    for n, c in enumerate(changes):
        if c["status"] == "added" and len(_key(c["b"]["text"])) >= MOVE_MIN_CHARS:
            added.setdefault(_key(c["b"]["text"]), []).append(n)
    for n, c in enumerate(changes):
        if c["status"] == "removed":
            hit = added.get(_key(c["a"]["text"]))
            if hit:
                m = hit.pop(0)
                c["status"], changes[m]["status"] = "moved_out", "moved_in"
                c["moved_to"], changes[m]["moved_from"] = m, n


def compare(a: Dict[str, Any], b: Dict[str, Any], a_view: str = views.FINAL, b_view: str = views.FINAL) -> Dict[str, Any]:
    """`a` and `b` are docx results. Everything reported is from a's point of view to b's: "added" is in b only, "removed" in a only."""
    ia, ib = _items(a, a_view), _items(b, b_view)
    ka, kb = [i["_key"] + ("\x00row" if i["kind"] == "row" else "") for i in ia], [i["_key"] + ("\x00row" if i["kind"] == "row" else "") for i in ib]
    changes: List[Dict[str, Any]] = []
    same = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ka, kb, autojunk=False).get_opcodes():
        if op == "equal":
            same += i2 - i1
        elif op == "delete":
            changes += [{"status": "removed", "a": _side(x), "b": None} for x in ia[i1:i2]]
        elif op == "insert":
            changes += [{"status": "added", "a": None, "b": _side(y)} for y in ib[j1:j2]]
        else:
            changes += _pair_block(ia[i1:i2], ib[j1:j2])
    _moves(changes)
    for n, c in enumerate(changes):
        c["n"] = n
        c["section"] = (c["b"] or c["a"])["section"] if (c["b"] or c["a"]) else None
        c["path"] = (c["b"] or c["a"])["path"]
    counts = {s: sum(1 for c in changes if c["status"] == s) for s in ("added", "removed", "modified", "moved_in", "moved_out")}
    by_section: Dict[str, Dict[str, Any]] = {}
    for c in changes:
        title = " › ".join(c["path"]) or "(before the first heading)"
        e = by_section.setdefault(title, {"title": title, "added": 0, "removed": 0, "modified": 0, "moved": 0})
        e["moved" if c["status"].startswith("moved") else c["status"]] += 1
    value_changes = sum(1 for c in changes if c["status"] == "modified" and (c["values"]["removed"] or c["values"]["added"]))
    return {"a_view": a_view, "b_view": b_view, "unchanged": same, "counts": counts, "total": len(changes), "value_changes": value_changes,
            "sections": list(by_section.values()), "changes": changes}
