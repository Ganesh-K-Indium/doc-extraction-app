"""Word comments: who said what, when, on which words, in reply to whom, and whether the thread is resolved."""
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional

from app.services.docx import ooxml
from app.services.docx.ooxml import W, W14, W15, W16CEX_NS, W16CID_NS, attr

MAX_ANCHOR_CHARS = 2000


def _text(c: ET.Element) -> List[str]:
    out = []
    for p in c.iter(W + "p"):
        parts = []
        for e in p.iter():
            if e.tag == W + "t":
                parts.append(e.text or "")
            elif e.tag in (W + "tab", W + "br", W + "cr"):
                parts.append(" ")
        out.append("".join(parts).strip())
    return out


def read(pkg: ooxml.Package, main_part: str, anchors: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    part = pkg.related(main_part, "/comments")
    root = pkg.xml(part) if part else None
    if root is None:
        return []
    ext = pkg.xml(pkg.related(main_part, "/commentsExtended") or "") if pkg.related(main_part, "/commentsExtended") else None
    ids = pkg.xml(pkg.related(main_part, "/commentsIds") or "") if pkg.related(main_part, "/commentsIds") else None
    cex = pkg.xml(pkg.related(main_part, "/commentsExtensible") or "") if pkg.related(main_part, "/commentsExtensible") else None

    extended: Dict[str, Dict[str, Any]] = {}
    if ext is not None:
        for e in ext:
            pid = attr(e, "paraId", W15[1:-1])
            if pid:
                extended[pid] = {"parent": attr(e, "paraIdParent", W15[1:-1]), "done": (attr(e, "done", W15[1:-1]) or "0") in ("1", "true")}
    durable: Dict[str, str] = {}
    if ids is not None:
        for e in ids:
            pid, d = attr(e, "paraId", W16CID_NS), attr(e, "durableId", W16CID_NS)
            if pid and d:
                durable[pid] = d
    utc: Dict[str, str] = {}
    if cex is not None:
        for e in cex:
            d, when = attr(e, "durableId", W16CEX_NS), attr(e, "dateUtc", W16CEX_NS)
            if d and when:
                utc[d] = when

    comments: List[Dict[str, Any]] = []
    by_para: Dict[str, str] = {}
    for c in root.findall(W + "comment"):
        cid = c.get(W + "id") or ""
        para_ids = [attr(p, "paraId", W14[1:-1]) for p in c.iter(W + "p")]
        para_ids = [p for p in para_ids if p]
        for p in para_ids:
            by_para[p] = cid
        last = para_ids[-1] if para_ids else None
        info = extended.get(last or "", {}) or next((extended[p] for p in para_ids if p in extended), {})
        when_utc = next((utc[durable[p]] for p in reversed(para_ids) if p in durable and durable[p] in utc), None)
        paragraphs = _text(c)
        a = anchors.get(cid) or {}
        comments.append({"id": cid, "author": (c.get(W + "author") or "Unknown").strip() or "Unknown", "initials": c.get(W + "initials"),
                         "date": when_utc or c.get(W + "date"), "date_is_utc": bool(when_utc), "text": "\n".join(p for p in paragraphs if p) or "",
                         "parent_para": info.get("parent"), "done": bool(info.get("done")), "para_ids": para_ids,
                         "block": a.get("start_block") or a.get("ref_block"), "end_block": a.get("end_block") or a.get("start_block") or a.get("ref_block"),
                         "_segs": a.get("segs", []), "point": bool(a.get("point")) and not a.get("segs")})
    # threads: a reply points at its parent's paragraph; its root decides whether the whole thread is resolved
    by_id = {c["id"]: c for c in comments}
    for c in comments:
        parent = by_para.get(c.pop("parent_para") or "")
        c["parent"] = parent if parent in by_id and parent != c["id"] else None
    for c in comments:
        root_c, hops = c, 0
        while root_c["parent"] and hops < 50:
            root_c, hops = by_id[root_c["parent"]], hops + 1
        c["thread"] = root_c["id"]
    for c in comments:
        c["done"] = by_id[c["thread"]]["done"]
        c["replies"] = [r["id"] for r in comments if r["parent"] == c["id"]]
    for c in comments:                                                  # each comment's own anchor first...
        segs = c.pop("_segs")
        live = "".join(t for t, k in segs if k in ("same", "ins"))
        gone = "".join(t for t, k in segs if k in ("del", "insdel"))
        text = (live or gone).replace("\f", "")
        c["anchor"] = {"text": text[:MAX_ANCHOR_CHARS], "truncated": len(text) > MAX_ANCHOR_CHARS, "on_deleted_text": bool(gone) and not live}
    for c in comments:                                                  # ...then a reply with none takes its thread's
        src = by_id[c["thread"]]
        if c is not src and not c["anchor"]["text"]:
            c["anchor"] = dict(src["anchor"])
        if c is not src and not c["block"]:
            c["block"], c["end_block"] = src["block"], src["end_block"]
    return comments
