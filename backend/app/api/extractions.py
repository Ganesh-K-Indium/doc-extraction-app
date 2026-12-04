"""
Extractions: upload a file, follow its reading, review and correct it, download the results.

This module is what is the same for every kind of file (upload, list, get, delete, corrections, promoting a form to a document type, the three JSON files).
What only one kind has lives beside it: extractions_pdf.py (the PDF itself, read again, figures) and extractions_docx.py (a Word file's changes, comments,
comparison and pictures). Helpers they share are in extraction_common.py.
"""
import asyncio
import hashlib
import logging
import re
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from app import config, db
from app.api import extractions_docx as docx_routes, extractions_pdf as pdf_routes
from app.api.deps import require_key, workspace
from app.api.extraction_common import _file_kind, _get, _summary, _templates, remove_files, run_extraction, source_file
from app.api.extractions_pdf import _figure_blocks
from app.engines.strategy import plan as plans
from app.services import export
from app.services.documents import registry, template_draft, workspace_types
from app.services.docx import extract as docx_extract

logger = logging.getLogger("app.api.extractions")


router = APIRouter(prefix="/api/workspaces/{workspace_id}/extractions", tags=["extractions"], dependencies=[Depends(require_key), Depends(workspace)])


@router.post("", status_code=202)
async def upload(workspace_id: str, background: BackgroundTasks, file: UploadFile = File(...), template: str = Form("auto"),
                 read_rest: bool = Form(False), reading: str = Form(""), read_figures: bool = Form(False)):
    data = await file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"The file is larger than {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    kind = _file_kind(data, file.filename or "")
    if kind == "docx":
        read_rest, reading = False, ""                    # a Word file has no scanned pages and no "rest" to read; its document type and picture reading do apply
    with workspace_types.use(workspace_id):
        valid = registry.valid_choice(template)
    if not valid:
        raise HTTPException(422, "That document type is not available. Pick one from the list, or choose automatic detection.")
    if reading and reading not in {s["id"] for s in plans.STRATEGIES}:
        raise HTTPException(422, "Choose Economy, Balanced or Accuracy for how scanned pages are read.")
    digest = hashlib.sha256(data).hexdigest()
    wanted = plans.for_workspace(workspace_id, {"strategy": reading or None}).fingerprint()
    with db.session() as s:
        # Same bytes already read successfully by this version of the pipeline, under the same reading plan: reuse that
        # result instead of paying again. (A page-by-page re-read is never reused: it was a deliberate exception.)
        candidates = s.query(db.Extraction).filter_by(workspace_id=workspace_id, sha256=digest, status="done", template_choice=template, read_rest=read_rest).order_by(db.Extraction.created_at.desc()).all()
        prior = next((c for c in candidates if (c.kind or "pdf") == kind and not (c.reading or {}).get("force_vision")
                      and (kind == "docx" or (c.result or {}).get("reading", {}).get("fingerprint") == wanted)
                      and not (read_figures and (any(not b.get("reading") for _, b in _figure_blocks(c.result or {})) if kind == "pdf"
                                                 else any(i["readable"] and not i["small"] and not i.get("reading") for i in (c.result or {}).get("images", []))))), None)
        fresh = (prior.result or {}).get("pipeline_version") == config.PIPELINE_VERSION and (kind != "docx" or (prior.result or {}).get("docx_version") == docx_extract.VERSION) if prior else False
        if prior and source_file(prior.id, kind).is_file() and fresh:
            return {"id": prior.id, "status": "done", "reused": True}
        ex = db.Extraction(workspace_id=workspace_id, filename=(file.filename or f"document.{kind}")[:255], kind=kind, sha256=digest, template_choice=template, read_rest=read_rest,
                           reading={**({"strategy": reading} if reading else {}), **({"read_figures": True} if read_figures else {})})
        s.add(ex)
        s.commit()
        extraction_id = ex.id
    await asyncio.to_thread(source_file(extraction_id, kind).write_bytes, data)
    background.add_task(run_extraction, extraction_id)
    return {"id": extraction_id, "status": "queued"}


@router.get("")
def list_extractions(workspace_id: str):
    with db.session() as s:
        rows = s.query(db.Extraction).filter_by(workspace_id=workspace_id).order_by(db.Extraction.created_at.desc()).limit(200).all()
        return [_summary(r) for r in rows]


@router.get("/{extraction_id}")
def get_extraction(workspace_id: str, extraction_id: str):
    with db.session() as s:
        ex = _get(s, workspace_id, extraction_id)
        out = _summary(ex)
        if ex.status == "done" and ex.kind == "docx":
            out["docx"] = export.docx_overview(ex)
            out["fields"] = export.fields_json(ex, _templates(workspace_id))
        elif ex.status == "done":
            out["pages"] = export.pages_json(ex)
            out["fields"] = export.fields_json(ex, _templates(workspace_id))
            out["structure"] = export.structure_json(ex)
        return out


@router.get("/{extraction_id}/pages.json")
def download_pages(workspace_id: str, extraction_id: str):
    with db.session() as s:
        return export.pages_json(_get(s, workspace_id, extraction_id))


@router.get("/{extraction_id}/structure.json")
def download_structure(workspace_id: str, extraction_id: str):
    with db.session() as s:
        return export.structure_json(_get(s, workspace_id, extraction_id))


@router.get("/{extraction_id}/fields.json")
def download_fields(workspace_id: str, extraction_id: str):
    with db.session() as s:
        return export.fields_json(_get(s, workspace_id, extraction_id), _templates(workspace_id))


class Correction(BaseModel):
    doc_index: int
    key: str
    value: Any = None


_CELL = re.compile(r"^(?P<t>[^\[\]]+)\[(?P<r>\d+)\]\.(?P<c>.+)$")


def _has_cell(form: dict, key: str) -> bool:
    """A field key, or `table[row].column` (row from 0) naming a cell that exists."""
    if key in form["fields"]:
        return True
    m = _CELL.match(key)
    rows = form["tables"].get(m["t"]) if m else None
    return bool(m) and rows is not None and int(m["r"]) < len(rows) and m["c"] in rows[int(m["r"])]


@router.patch("/{extraction_id}/fields")
def correct_field(workspace_id: str, extraction_id: str, body: Correction):
    """Edit or confirm one value (a field, or a table cell as `table[row].column`). Also refreshes the workspace's
    "to check" count so it falls as values are settled."""
    with db.session() as s:
        ex = _get(s, workspace_id, extraction_id)
        result = ex.result or {}
        if not any(f["doc_index"] == body.doc_index and _has_cell(f, body.key) for f in result.get("forms", [])):
            raise HTTPException(404, "No such field.")
        corrections = {**(ex.corrections or {}), f"{body.doc_index}:{body.key}": body.value}
        ex.corrections = corrections                        # the log of what a person changed
        # ...and the change itself goes into the result, so the stored JSON is the corrected one: whatever reads it sees the edit at once
        edited = export.apply_corrections(next(f for f in result["forms"] if f["doc_index"] == body.doc_index), {f"{body.doc_index}:{body.key}": body.value})
        forms = [edited if f["doc_index"] == body.doc_index else f for f in result["forms"]]
        ex.result = {**result, "forms": forms, "stats": {**result.get("stats", {}), "needs_review": export.needs_review({**result, "forms": forms}, {})}}
        s.commit()
        return {"ok": True, "needs_review": ex.result["stats"]["needs_review"]}


@router.delete("/{extraction_id}", status_code=204)
def delete_extraction(workspace_id: str, extraction_id: str):
    with db.session() as s:
        ex = _get(s, workspace_id, extraction_id)
        s.delete(ex)
        s.commit()
    remove_files(extraction_id)


class Promote(BaseModel):
    title: str = ""


@router.post("/{extraction_id}/forms/{doc_index}/promote")
def promote(workspace_id: str, extraction_id: str, doc_index: int, body: Promote):
    """Turn a reviewed, untemplated extraction into a registered document type, so the next file of that kind is
    recognised, validated and cross-checked."""
    with db.session() as s:
        ex = _get(s, workspace_id, extraction_id)
        form = next((f for f in (ex.result or {}).get("forms", []) if f["doc_index"] == doc_index), None)
        if not form:
            raise HTTPException(404, "No such document.")
        if not form.get("discovered"):
            raise HTTPException(409, "This document already uses a template.")
        draft = template_draft.from_discovery(form, body.title.strip() or None)
        try:
            doc_type = template_draft.save_custom_type(workspace_id, draft["template"])
        except FileExistsError as e:
            raise HTTPException(409, str(e))
        except ValueError as e:
            raise HTTPException(422, str(e))
        return {"doc_type": doc_type, "title": draft["template"]["title"], "fields": sum(len(x["fields"]) for x in draft["template"]["sections"])}


@router.get("/{extraction_id}/summary")
def get_summary(workspace_id: str, extraction_id: str):
    """What the file is and where it stands, without its content: enough to choose the right screen."""
    with db.session() as s:
        return _summary(_get(s, workspace_id, extraction_id))


# the routes of each kind, under the same prefix and with the same checks
router.include_router(pdf_routes.router)
router.include_router(docx_routes.router)
