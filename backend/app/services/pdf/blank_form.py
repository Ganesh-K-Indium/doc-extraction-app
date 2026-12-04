"""
Templates from a blank PDF: read an empty form page by page with a model and draft a template from it, then find where each drafted field's label sits
on the page so the draft screen can show it. (Turning a reviewed extraction into a template is shared with Word: documents/template_draft.py.)
"""
import asyncio
from typing import Any, Dict, List

from app.services.common.keys import canon as _canon
from app.services.documents.template_draft import _entry, build
from app.services.pdf.extraction import discover
from app.services.pdf.reading import ocr, pdf_pages


async def draft_from_blank(path: str, models: List[str], reader=None) -> Dict[str, Any]:
    """Read every page of a blank form with the first (stronger) model and draft a template."""
    n = await asyncio.to_thread(pdf_pages.page_count, path)
    reader = reader or discover._read
    fields: List[Dict[str, Any]] = []
    groups: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    title = None
    seen: "set[str]" = set()
    for page in range(1, n + 1):
        jpeg = await asyncio.to_thread(pdf_pages.render_jpeg, path, page)
        got = discover.parse(await asyncio.wait_for(reader(models[0], jpeg, discover.BLANK_PROMPT), ocr.ENGINE_TIMEOUT_SECONDS + 5))
        title = title or got["title"]
        # a block printed at the top of every page (patient name, record number, date) is one field of the form, listed once
        new_fields = [f for f in got["fields"] if _canon(f["label"]) not in seen]
        new_groups = [g for g in got["choice_groups"] if _canon(g["label"]) not in seen]
        seen |= {_canon(x["label"]) for x in got["fields"] + got["choice_groups"]}
        fields += new_fields
        groups += new_groups
        tables += [{"title": t["title"], "columns": [{"label": c, "required": False} for c in t["columns"]]} for t in got["tables"]]
    asked = {_canon(g["label"]) for g in groups}
    fields = [f for f in fields if _canon(f["label"]) not in asked]            # a question with boxes is a choice, not also a blank to write in
    tpl = build(title or "Untitled document", fields, groups, tables, single_page=(n == 1))
    return {"template": tpl, "entry": _entry(tpl["doc_type"], tpl["title"])}


def locate_fields(path: str, template: Dict[str, Any]) -> None:
    """Add `page` and `bbox` (where its label sits on the blank form) to each drafted field, so the draft screen can show
    exactly what was found. Section headings narrow the search, so "First Name" in the member block and in the provider
    block land in their own places. Fields it cannot place are left without a location."""
    import tempfile
    from pathlib import Path
    from app.services.pdf.extraction import form_extractor
    from app.services.pdf.reading import locate

    n = pdf_pages.page_count(path)
    with tempfile.TemporaryDirectory() as tmp:
        work = str(Path(tmp) / "blank.work.pdf")
        pdf_pages.build_work_pdf(path, work, pdf_pages.scanned_pages(path))
        bands = {p: form_extractor._bands(work, p, template) for p in range(1, n + 1)}
        for sec in template["sections"]:
            for f in sec["fields"]:
                for page in range(1, n + 1):
                    if sec.get("header") and sec["id"] not in bands[page]:
                        continue                                  # this section's heading is not on this page
                    band = bands[page].get(sec["id"], (0.0, 1e9))
                    hit = locate.find_with_text(work, page, f["label"], None, band)
                    if hit and hit[2] >= 0.85:
                        f["page"], f["bbox"] = page, hit[0]
                        break
