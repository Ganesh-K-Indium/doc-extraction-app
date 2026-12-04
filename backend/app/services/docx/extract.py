"""
One Word file -> one result (stored on the Extraction like a PDF's, with "kind": "docx").

    result = {
      "kind": "docx", "document": {...properties...},
      "blocks":   [paragraph | table, ...]          the body in order, every segment marked (see body.py)
      "changes":  [...]                             the change log: one entry per tracked change, with author, date, text, section
      "comments": [...]                             threads: author, date, text, resolved, the words commented on, replies
      "sections": [...]                             the headings, with what changed under each
      "people", "tables", "notes", "headers", "placeholders", "entities", "stats", "audit", "validation"
    }

Nothing here uses OCR or a model: the text is read from the XML, so it is exact. `audit` proves it: every character in the XML is
accounted for, and every tracked-change element is in the log. A mismatch is reported as an error finding, never hidden.
"""
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from app import config
from app.services.docx import comments as comments_mod, forms as forms_mod, images as images_mod, ooxml, outputs, views
from app.services.docx.body import BodyParser, ChangeLog, reading_check
from app.services.docx.numbering import Numbering, Styles
from app.services.docx.ooxml import W, attr, val
from app.services.common.entities import ENTITIES as ENTITY_PATTERNS

Progress = Callable[[str, int, int], None]

# Bump when the extractor's output changes: a file already read by an older version is read again, not served from the cache.
VERSION = "2026.12-docx-v4"

_PLACEHOLDER = re.compile(r"\[[^\[\]\n]{1,160}\]")
# "[std & n-hdhp→]", "[ngf; gf (hcr; buyup) →]": a tag that says which versions of the plan the text after it applies to
_VARIANT_TAG = re.compile(r"\[([^\[\]\n→]{1,120}?)\s*→\s*\]")
_PRIVATE = ("_numpr", "_outline", "_old", "_para_ids", "_mark_changes", "_in")
MAX_ENTITIES = 3000


def process(path: str, progress: Optional[Progress] = None, template_choice: str = "auto", name: Optional[str] = None) -> Dict[str, Any]:
    progress = progress or (lambda *_: None)
    pkg = ooxml.Package(path)
    main = pkg.xml(pkg.main)
    if main is None or main.find(W + "body") is None:
        raise ooxml.DocxError("This file has no Word document inside it. Is it a .docx?")
    steps = 6
    progress("reading", 0, steps)
    styles = Styles(pkg.xml(pkg.related(pkg.main, "/styles") or "") if pkg.related(pkg.main, "/styles") else None)
    numbering = Numbering(pkg.xml(pkg.related(pkg.main, "/numbering") or "") if pkg.related(pkg.main, "/numbering") else None, styles)
    log = ChangeLog()

    body_parser = BodyParser(pkg, pkg.main, styles, numbering, log, "b")
    blocks = body_parser.blocks(main.find(W + "body"))
    parsers: List[Tuple[ET.Element, BodyParser]] = [(main, body_parser)]
    progress("reading", 1, steps)

    notes = _notes(pkg, styles, numbering, log, parsers)
    headers = _headers(pkg, styles, numbering, log, parsers)
    progress("numbering", 2, steps)

    paragraphs = list(_paragraphs(blocks))
    _heading_levels(paragraphs, styles)
    _list_labels(blocks, numbering, styles)
    progress("comments", 3, steps)
    comments = comments_mod.read(pkg, pkg.main, body_parser.anchors)
    progress("structure", 4, steps)

    _pair_moves(log.items)
    sections = _sections(blocks)
    where = _where(blocks)
    contents = {p["id"] for p in paragraphs if p.get("toc")}
    for item in log.items:
        item["section"] = where.get(item["block"]) if item["part"] == pkg.main else None
        # Word regenerates the table of contents, which shows up as hundreds of tracked edits nobody made: kept in the log, but marked
        item["in_contents"] = item["part"] == pkg.main and item["block"] in contents
    for c in comments:
        c["section"] = where.get(c["block"])
    _section_counts(sections, log.items, comments)

    tables = _tables(blocks)
    placeholders = _placeholders(blocks)
    variant_tags = _variant_tags(blocks)
    entities = _entities(blocks)
    people = _people(log.items, comments)
    audit = _audit(parsers, log, comments, main, body_parser)
    document = _properties(pkg)
    stats = _stats(blocks, log.items, comments, sections, tables, people, placeholders, len(variant_tags), document, audit)
    progress("done", steps, steps)

    for p in paragraphs:
        for k in _PRIVATE:
            p.pop(k, None)
    controls = sorted(body_parser.controls, key=lambda c: c["seq"])
    result = {"kind": "docx", "pipeline_version": config.PIPELINE_VERSION, "docx_version": VERSION, "document": document, "blocks": blocks, "changes": log.items,
            "comments": comments, "sections": sections, "tables": tables, "notes": notes, "headers": headers, "people": people,
            "placeholders": placeholders, "variant_tags": variant_tags, "entities": entities, "stats": stats, "audit": audit,
              "controls": controls, "images": images_mod.describe(pkg, blocks, where),
              "validation": _findings(audit, comments, body_parser),
              "labels": _labels(document, blocks),
              # the PDF result's keys, so everything that reads a result by those names keeps working (a Word file has no pages: see outputs.py)
              "pages": [], "documents": [], "forms": [], "other_documents": [], "rest_checked": [],
              "reading": {"strategy": "docx", "mode": "local", "uses_models": False, "notes": ["Read from the Word file's own XML: no OCR and no model, so the text is exact."], "fingerprint": "docx"}}
    _attach_forms(result, template_choice, name or "Word document")
    return result


# ---- forms -------------------------------------------------------------------------------------------------------------------------

def _template_for(result: Dict[str, Any], choice: str) -> Optional[Dict[str, Any]]:
    """The template this document is read against: the one the person chose, or (automatic) the one its title and opening text match. None reads it without one."""
    from app.services.documents import registry
    from app.services.documents import classify
    if choice == registry.DISCOVER:
        return None
    templates = registry.type_templates()
    if choice != registry.AUTO:
        name = templates.get(choice)
        return registry.load_template(name) if name else None
    head = "\n".join([s["title"] for s in result["sections"][:12]] + [views.render(result["blocks"], views.FINAL)[:2500]])
    got = classify.classify_text(head)
    name = templates.get(got["type"]) if got["type"] not in ("unknown", "blank_or_logo") else None
    return registry.load_template(name) if name else None


def _attach_forms(result: Dict[str, Any], choice: str, name: str) -> None:
    """Find the document's form fields, match them to a template when it has one (checking its rules), and set what depends on them: the documents, forms,
    findings, labels and counts."""
    from app.services.quality import validation
    found = forms_mod.extract(result)
    fields, findings = found["fields"], found["findings"]
    pages = list(range(1, len(result["sections"]) + 2))
    tpl = _template_for(result, choice)
    out: List[Dict[str, Any]] = []
    docs: List[Dict[str, Any]] = []
    if tpl is not None:
        mapped, tables, left = forms_mod.apply_template(tpl, fields, result)
        out.append({"doc_index": 0, "doc_type": tpl["doc_type"], "template_id": tpl["template_id"], "pages": pages, "readers": ["docx-xml"], "fields": mapped, "tables": tables,
                    "validation": validation.validate_form(tpl, mapped, tables)})
        docs.append({"doc_index": 0, "type": tpl["doc_type"], "label": tpl.get("title") or tpl["doc_type"], "pages": pages, "route": outputs.ROUTE})
        if left:
            out.append({"doc_index": 1, "doc_type": "unknown", "template_id": "discovered", "discovered": True, "remainder": True, "remainder_of": 0, "label": "Other fields in the document",
                        "pages": pages, "readers": ["docx-xml"], "fields": left, "tables": {}, "table_columns": {}, "validation": []})
    elif fields:
        out.append({"doc_index": 0, "doc_type": "unknown", "template_id": "discovered", "discovered": True, "label": name, "pages": pages, "readers": ["docx-xml"], "fields": fields,
                    "tables": {}, "table_columns": {}, "validation": findings})
        docs.append({"doc_index": 0, "type": "unknown", "label": name, "pages": pages, "route": outputs.ROUTE})
    else:
        docs.append({"doc_index": 0, "type": "unknown", "label": name, "pages": pages, "route": outputs.ROUTE})
    result["forms"], result["documents"] = out, docs
    result["validation"] = result["validation"] + [{**v, "doc_index": f["doc_index"]} for f in out for v in f["validation"]]
    st = result["stats"]
    st["forms"] = len(out)
    st["form_fields"] = len(out[0]["fields"]) if out else 0
    st["unfilled_fields"] = sum(1 for f in out for c in f["fields"].values() if c["status"] == "empty" and (c.get("control") or {}).get("kind"))
    st["images"] = len(result["images"])
    st["images_read"] = sum(1 for i in result["images"] if i.get("reading"))
    st["errors"] = sum(1 for v in result["validation"] if v["severity"] == "error")
    st["needs_review"] = needs_review(result)
    if tpl is not None:
        result["labels"] = [tpl.get("title") or tpl["doc_type"]]
    elif fields:
        result["labels"] = ["Word form"] + result["labels"]


def needs_review(result: Dict[str, Any]) -> int:
    """What a person still has to look at: comment threads still open in Word, and form values flagged for a check."""
    flagged = sum(1 for f in result.get("forms", []) for c in list(f["fields"].values()) + [x for rows in f["tables"].values() for r in rows for x in r.values()]
                  if c.get("status") in ("review", "undetermined"))
    return flagged + ((result.get("stats") or {}).get("comments") or {}).get("open", 0)


# ---- walking blocks ----------------------------------------------------------------------------------------------------------

def _paragraphs(blocks: List[Dict[str, Any]], ctx: Optional[Dict[str, bool]] = None) -> Iterator[Dict[str, Any]]:
    """Every paragraph in document order, those in table cells and text boxes too. Each gets `_in`: whether it is in the final / original version
    (a deleted row, or a paragraph in an inserted table row, is in one only)."""
    ctx = ctx or {"final": True, "original": True}
    for b in blocks:
        if b["type"] == "p":
            b["_in"] = {v: ctx[v] and views.present(b.get("mark"), v) for v in (views.FINAL, views.ORIGINAL)}
            yield b
            for box in b["textboxes"]:
                yield from _paragraphs(box, ctx)
        else:
            for row in b["rows"]:
                for cell in row["cells"]:
                    inner = {v: ctx[v] and views.present(row.get("status"), v) and views.present(cell.get("status"), v) for v in (views.FINAL, views.ORIGINAL)}
                    yield from _paragraphs(cell["blocks"], inner)


def _heading_levels(paragraphs: List[Dict[str, Any]], styles: Styles) -> None:
    for p in paragraphs:
        p["style_name"] = styles.name(p["style"]) if p["style"] else None
        p["text"] = views.text_of(p, views.FINAL)
        p["original_text"] = views.text_of(p, views.ORIGINAL)
        p["level"] = styles.heading_level(p["style"], p["_outline"])
        old = p["_old"]
        lo = styles.heading_level(old["style"], old["_outline"]) if old else p["level"]
        p["level_original"] = lo if lo != p["level"] else None
        if p["level"] is None:
            p.pop("level")
        if p["level_original"] is None:
            p.pop("level_original")
        if old and old["style"] != p["style"]:
            p["style_original"] = styles.name(old["style"]) if old["style"] else None


def _list_labels(blocks: List[Dict[str, Any]], numbering: Numbering, styles: Styles) -> None:
    """The number of every list paragraph, counted over the final version and again over the original (paragraphs in neither are skipped)."""
    paragraphs = list(_paragraphs(blocks))
    labels: Dict[str, Dict[str, Optional[str]]] = {}
    for view in (views.FINAL, views.ORIGINAL):
        state = numbering.new_state()
        for p in paragraphs:
            if not p["_in"][view]:
                continue
            old = p["_old"] if view == views.ORIGINAL else None
            style = old["style"] if old else p["style"]
            direct = old["_numpr"] if old else p["_numpr"]
            num_id, ilvl = numbering.resolve(style, direct)
            labels.setdefault(p["id"], {})[view] = numbering.label(state, num_id, ilvl) if num_id else None
    for p in paragraphs:
        got = labels.get(p["id"], {})
        final, original = got.get(views.FINAL), got.get(views.ORIGINAL)
        if final:
            p["label"] = final
        if original and original != final:
            p["label_original"] = original
        elif original is None and final and views.ORIGINAL in got:
            p["label_original"] = ""            # numbered now, not before


def _where(blocks: List[Dict[str, Any]]) -> Dict[str, Optional[int]]:
    """Block id (every paragraph and table, nested ones too) -> index of the section it is under (None before the first heading)."""
    out: Dict[str, Optional[int]] = {}

    def mark(bs: List[Dict[str, Any]], sec: Optional[int]) -> None:
        for b in bs:
            out[b["id"]] = sec
            b["section"] = sec
            if b["type"] == "p":
                for box in b["textboxes"]:
                    mark(box, sec)
            else:
                for row in b["rows"]:
                    for cell in row["cells"]:
                        mark(cell["blocks"], sec)

    current: Optional[int] = None
    for b in blocks:
        if b["type"] == "p" and "section_id" in b:
            current = b["section_id"]
        mark([b], current)
    return out


def _pair_moves(items: List[Dict[str, Any]]) -> None:
    """A move is two changes, text removed here and put back there. Each lists the other end, so either can be followed."""
    by_name: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for c in items:
        if c["kind"] in ("move_from", "move_to") and c.get("move"):
            by_name[c["move"]].append(c)
    for group in by_name.values():
        for c in group:
            c["pair"] = [o["id"] for o in group if o["kind"] != c["kind"]]


# ---- sections ----------------------------------------------------------------------------------------------------------------

def _sections(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The headings of the body (not of tables or the table of contents), as they stand with markup: a heading that was deleted is still
    listed, so what lies under it is attributed to it."""
    sections: List[Dict[str, Any]] = []
    stack: List[Dict[str, Any]] = []
    for b in blocks:
        if b["type"] != "p" or b.get("toc") or ("level" not in b and "level_original" not in b):
            continue
        final, original = b["text"].strip(), b["original_text"].strip()
        title = final or original
        if not title:
            continue
        level = b.get("level") or b.get("level_original") or 1
        status = "deleted" if not final else "inserted" if not original else "modified" if final != original else None
        while stack and stack[-1]["level"] >= level:
            stack.pop()
        path = [s["title"] for s in stack] + [title]
        sec = {"id": len(sections), "level": level, "title": title, "title_original": original if original and original != final and final else None,
               "label": b.get("label") or b.get("label_original") or None, "block": b["id"], "status": status, "path": path,
               "counts": {"ins": 0, "del": 0, "move": 0, "fmt": 0, "other": 0, "comments": 0, "open_comments": 0}}
        sections.append(sec)
        stack.append(sec)
        b["section_id"] = sec["id"]
    return sections


def _section_counts(sections: List[Dict[str, Any]], changes: List[Dict[str, Any]], comments: List[Dict[str, Any]]) -> None:
    for c in changes:
        if c["section"] is None or c.get("in_contents"):
            continue
        k = c["kind"]
        key = "ins" if k in ("ins", "para_ins", "row_ins", "cell_ins") else "del" if k in ("del", "para_del", "row_del", "cell_del") else "move" if k.startswith("move") \
            else "fmt" if k.endswith("fmt") else "other"
        sections[c["section"]]["counts"][key] += 1
    for c in comments:
        if c["section"] is not None and not c["parent"]:
            sections[c["section"]]["counts"]["comments"] += 1
            sections[c["section"]]["counts"]["open_comments"] += 0 if c["done"] else 1


# ---- tables, placeholders, entities ------------------------------------------------------------------------------------------

def _tables(blocks: List[Dict[str, Any]], where: Optional[Dict[str, Optional[int]]] = None) -> List[Dict[str, Any]]:
    """One line about each top-level table, to list and jump to; the table itself stays in `blocks`."""
    out = []
    for b in blocks:
        if b["type"] != "table":
            continue
        first = next((r for r in b["rows"] if views.present(r.get("status"), views.FINAL)), b["rows"][0] if b["rows"] else None)
        header = [views.cell_text(c, views.FINAL) for c in first["cells"] if c["vmerge"] != "continue"] if first else []
        out.append({"id": b["id"], "rows": len(b["rows"]), "columns": b.get("grid") or max((sum(c["colspan"] for c in r["cells"]) for r in b["rows"]), default=0),
                    "header": [h.replace("\n", " ")[:80] for h in header], "changed_rows": sum(1 for r in b["rows"] if r.get("status") or r["changes"] or any(_cell_changed(c) for c in r["cells"])),
                    "inserted_rows": sum(1 for r in b["rows"] if r.get("status") == "ins"), "deleted_rows": sum(1 for r in b["rows"] if r.get("status") in ("del", "insdel"))})
    return out


def _cell_changed(cell: Dict[str, Any]) -> bool:
    return bool(cell["status"] or cell["changes"] or any(b["type"] == "p" and any(s["k"] != "same" or "f" in s for s in b["segments"]) for b in cell["blocks"]))


def _visible_text(blocks: List[Dict[str, Any]]) -> Iterator[Tuple[str, str]]:
    """(block id, final text) of every non-contents paragraph of the body."""
    for p in _paragraphs(blocks):
        if not p.get("toc") and p["_in"][views.FINAL] and p["text"].strip():
            yield p["id"], p["text"]


def _placeholders(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Drafting placeholders left in the text, like "[Product Name]": text that has to be filled in or removed before the document is issued."""
    found: Dict[str, Dict[str, Any]] = {}
    for bid, text in _visible_text(blocks):
        for m in _PLACEHOLDER.finditer(_VARIANT_TAG.sub("", text)):
            e = found.setdefault(m.group(0), {"text": m.group(0), "count": 0, "block": bid})
            e["count"] += 1
    return sorted(found.values(), key=lambda e: (-e["count"], e["text"]))


def _variant_tags(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Conditional-content tags such as "[std & n-hdhp→]": the plan versions a passage is written for. Listed with how often each is used and
    where it is first used, because a reviewer has to check that every tag is one that exists and that no passage is left untagged by mistake."""
    found: Dict[str, Dict[str, Any]] = {}
    for bid, text in _visible_text(blocks):
        for m in _VARIANT_TAG.finditer(text):
            tag = re.sub(r"\s+", " ", m.group(1)).strip()
            e = found.setdefault(tag, {"tag": tag, "count": 0, "block": bid})
            e["count"] += 1
    return sorted(found.values(), key=lambda e: (-e["count"], e["tag"]))


def _entities(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Dates, amounts, percentages, phone numbers, e-mail addresses and links in the final text, each with the first place it appears."""
    found: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for bid, text in _visible_text(blocks):
        for kind, rx in ENTITY_PATTERNS:
            for m in rx.finditer(text):
                v = m.group(0).strip()
                e = found.setdefault((kind, v), {"type": kind, "value": v, "count": 0, "block": bid})
                e["count"] += 1
    out = sorted(found.values(), key=lambda e: (e["type"], -e["count"], e["value"]))
    return out[:MAX_ENTITIES]


# ---- other parts -------------------------------------------------------------------------------------------------------------

def _notes(pkg: ooxml.Package, styles: Styles, numbering: Numbering, log: ChangeLog, parsers: List[Tuple[ET.Element, BodyParser]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for kind, tag, suffix in (("footnote", "footnote", "/footnotes"), ("endnote", "endnote", "/endnotes")):
        part = pkg.related(pkg.main, suffix)
        root = pkg.xml(part) if part else None
        if root is None:
            continue
        parser = BodyParser(pkg, part, styles, numbering, log, kind[0] + "n")
        parsers.append((root, parser))
        for n in root.findall(W + tag):
            if n.get(W + "type") in ("separator", "continuationSeparator", "continuationNotice"):
                for _ in parser.blocks(n):
                    pass
                continue
            blocks = parser.blocks(n)
            paras = list(_paragraphs(blocks))
            for p in paras:
                p["text"], p["original_text"] = views.text_of(p, views.FINAL), views.text_of(p, views.ORIGINAL)
                for k in _PRIVATE:
                    p.pop(k, None)
            text = "\n".join(p["text"] for p in paras if p["text"].strip())
            if text:
                out.append({"kind": kind, "id": n.get(W + "id"), "text": text, "blocks": blocks})
    return out


def _headers(pkg: ooxml.Package, styles: Styles, numbering: Numbering, log: ChangeLog, parsers: List[Tuple[ET.Element, BodyParser]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for kind in ("header", "footer"):
        for n, (rid, part) in enumerate(pkg.related_all(pkg.main, "/" + kind)):
            root = pkg.xml(part)
            if root is None:
                continue
            parser = BodyParser(pkg, part, styles, numbering, log, f"{kind[0]}{n + 1}.")
            parsers.append((root, parser))
            blocks = parser.blocks(root)
            texts = [views.text_of(p, views.FINAL).strip() for p in _paragraphs(blocks)]
            text = "\n".join(t for t in texts if t)
            if text:
                out.append({"kind": kind, "part": part, "text": text})
    return out


def _properties(pkg: ooxml.Package) -> Dict[str, Any]:
    def text(root: Optional[ET.Element], tag: str) -> Optional[str]:
        if root is None:
            return None
        e = next((x for x in root.iter() if x.tag.endswith("}" + tag)), None)
        return (e.text or "").strip() or None if e is not None else None
    core = pkg.xml("docProps/core.xml")
    app = pkg.xml("docProps/app.xml")
    pages, words = text(app, "Pages"), text(app, "Words")
    return {"title": text(core, "title"), "subject": text(core, "subject"), "creator": text(core, "creator"), "last_modified_by": text(core, "lastModifiedBy"),
            "created": text(core, "created"), "modified": text(core, "modified"), "revision": text(core, "revision"),
            "application": text(app, "Application"), "pages": int(pages) if pages and pages.isdigit() else None,
            "words": int(words) if words and words.isdigit() else None}


def _people(changes: List[Dict[str, Any]], comments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    people: Dict[str, Dict[str, Any]] = {}

    def get(name: str) -> Dict[str, Any]:
        return people.setdefault(name, {"name": name, "changes": Counter(), "comments": 0, "first": None, "last": None})

    def seen(p: Dict[str, Any], date: Optional[str]) -> None:
        if date:
            p["first"] = min(p["first"], date) if p["first"] else date
            p["last"] = max(p["last"], date) if p["last"] else date

    for c in changes:
        p = get(c["author"])
        p["changes"][c["kind"]] += 1
        seen(p, c["date"])
    for c in comments:
        p = get(c["author"])
        p["comments"] += 1
        seen(p, c["date"])
    return sorted(({**p, "changes": dict(p["changes"])} for p in people.values()), key=lambda p: -(sum(p["changes"].values()) + p["comments"]))


# ---- audit and findings ------------------------------------------------------------------------------------------------------

def _audit(parsers: List[Tuple[ET.Element, BodyParser]], log: ChangeLog, comments: List[Dict[str, Any]], main: ET.Element, body: BodyParser) -> Dict[str, Any]:
    parts = [reading_check(root, p) for root, p in parsers]
    totals = {k: sum(x[k] for x in parts) for k in ("chars_in_xml", "chars_emitted", "chars_in_fallback_copies", "chars_unaccounted", "change_elements", "change_elements_missing", "symbols_unmapped")}
    dropped: Counter = Counter()
    for x in parts:
        dropped.update(x["chars_dropped"])
    in_comments = sum(1 for c in comments if not c["block"])
    ok = totals["chars_unaccounted"] == 0 and totals["change_elements_missing"] == 0
    return {"ok": ok, **totals, "chars_dropped": dict(dropped), "change_log_entries": len(log.items), "comments_without_a_place": in_comments,
            "comment_anchors_in_text": len(body.anchors), "comments_in_file": len(comments)}


def _findings(audit: Dict[str, Any], comments: List[Dict[str, Any]], body: BodyParser) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if audit["chars_unaccounted"]:
        out.append({"rule": "text_not_accounted", "severity": "error", "detail": f"{audit['chars_unaccounted']} characters of the file's text were not placed in the result. Do not rely on this extraction; report the file."})
    if audit["change_elements_missing"]:
        out.append({"rule": "changes_not_logged", "severity": "error", "detail": f"{audit['change_elements_missing']} tracked changes in the file are missing from the change log."})
    if audit["symbols_unmapped"]:
        out.append({"rule": "symbols_unmapped", "severity": "warn", "detail": f"{audit['symbols_unmapped']} symbol characters (special font glyphs) could not be turned into text and are left out."})
    stray = [c["id"] for c in comments if not c["block"]]
    if stray:
        out.append({"rule": "comment_without_place", "severity": "warn", "detail": f"{len(stray)} comments are not anchored to any text in the document (ids {', '.join(stray[:10])})."})
    if body.fields:
        out.append({"rule": "field_not_closed", "severity": "warn", "detail": "A Word field was left open at the end of the document."})
    return out


def _labels(document: Dict[str, Any], blocks: List[Dict[str, Any]]) -> List[str]:
    return ["Word document with tracked changes" if any(b["type"] == "p" and b["changes"] for b in blocks[:4000]) else "Word document"]


def _words(text: str) -> int:
    return len(re.findall(r"\S+", text))


def _stats(blocks: List[Dict[str, Any]], changes: List[Dict[str, Any]], comments: List[Dict[str, Any]], sections: List[Dict[str, Any]], tables: List[Dict[str, Any]],
           people: List[Dict[str, Any]], placeholders: List[Dict[str, Any]], variant_tags: int, document: Dict[str, Any], audit: Dict[str, Any]) -> Dict[str, Any]:
    kinds = Counter(c["kind"] for c in changes if not c.get("in_contents"))
    threads = [c for c in comments if not c["parent"]]
    open_threads = [c for c in threads if not c["done"]]
    paras = list(_paragraphs(blocks))
    words_final = sum(_words(p["text"]) for p in paras if p["_in"][views.FINAL] and not p.get("toc"))
    words_original = sum(_words(p["original_text"]) for p in paras if p["_in"][views.ORIGINAL] and not p.get("toc"))
    return {"pages": document.get("pages") or 0, "forms": 0, "needs_review": len(open_threads), "errors": 0 if audit["ok"] else 1, "figures": 0, "failed_pages": 0,
            "digital_pages": 0, "scanned_pages": 0, "local_ocr_pages": 0, "vision_pages": 0, "escalated_pages": 0, "region_pages": 0, "handwritten_pages": 0, "unverified_tables": 0,
            "paragraphs": len(paras), "tables": len(tables), "sections": len(sections), "words_final": words_final, "words_original": words_original,
            "revisions": {"in_contents": sum(1 for c in changes if c.get("in_contents")), "insertions": kinds["ins"], "deletions": kinds["del"], "moves": kinds["move_from"] + kinds["move_to"],
                          "format": kinds["fmt"] + kinds["para_fmt"] + kinds["table_fmt"] + kinds["row_fmt"] + kinds["cell_fmt"],
                          "paragraph_marks": kinds["para_ins"] + kinds["para_del"], "rows": kinds["row_ins"] + kinds["row_del"],
                          "cells": kinds["cell_ins"] + kinds["cell_del"] + kinds["cell_merge"], "other": kinds["other"], "total": len(changes) - sum(1 for c in changes if c.get("in_contents"))},
            "comments": {"total": len(comments), "threads": len(threads), "open": len(open_threads), "resolved": len(threads) - len(open_threads)},
            "authors": len(people), "placeholders": len(placeholders), "variant_tags": variant_tags, "audit_ok": audit["ok"]}
