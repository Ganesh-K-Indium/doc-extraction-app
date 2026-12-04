"""
The extraction routes only a Word file has: its overview, the change and comment exports, the text, comparing two drafts, and its pictures.
"""
import asyncio
import logging
import copy
import re
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel

from app import config, db
from app.api.extraction_common import MAX_EDIT_CHARS, RUNNERS, _attachment, _get, _get_docx, docx_file, source_file
from app.engines.strategy import plan as plans
from app.services.common import vision
from app.services.documents import workspace_types
from app.services.docx import compare as docx_compare, extract as docx_extract, images as docx_images, ooxml, reports as docx_reports
from app.services.usage_tracker import track_usage



logger = logging.getLogger("app.api.extractions")

router = APIRouter()      # the routes only a Word file has; included under /extractions by extractions.py


async def run_docx(extraction_id: str, progress, ws_id: str, choice: str, rest: bool, override: dict) -> tuple:
    """Read a Word file from its XML: no pages and no OCR, so it runs in a worker thread and costs nothing. Its pictures are read by a model only when the upload
    asked for it (as for a PDF's figures); its form fields are matched to a document type of the workspace when one fits. Returns (result, status, error)."""
    read_images = bool(override.get("read_figures"))
    with db.session() as s:
        ex = s.get(db.Extraction, extraction_id)
        name = docx_stem(ex.filename) if ex else "Word document"
    try:
        with workspace_types.use(ws_id):
            result = await asyncio.to_thread(docx_extract.process, str(docx_file(extraction_id)), progress, choice, name)
        if read_images and config.llm_enabled():
            models = plans.for_workspace(ws_id).extract_models
            wanted = [i for i in result["images"] if i["readable"] and not i["small"]]
            if models and wanted:
                progress("images", 0, len(wanted))
                await _read_images_into(result, str(docx_file(extraction_id)), wanted, models[0], False, extraction_id)
        status, error = "done", None
    except ooxml.DocxError as e:
        result, status, error = None, "failed", str(e)
    except Exception:
        logger.exception("Extraction %s failed", extraction_id)
        result, status, error = None, "failed", "Extraction failed unexpectedly. See server logs."
    return result, status, error


RUNNERS["docx"] = run_docx


def docx_stem(filename: str) -> str:
    return re.sub(r"\.docx$", "", filename or "", flags=re.I) or "Word document"


async def _read_images_into(result: dict, path: str, wanted: list, model: str, force: bool, extraction_id: str) -> dict:
    """Read the pictures `wanted` (records of result["images"]) with the model, once per distinct picture, and give every placement of it the reading."""
    with track_usage(f"images:{extraction_id[:8]}") as usage:
        got = await docx_images.read(path, wanted, model, force)
    for r in result["images"]:
        reading = got["readings"].get(r["sha256"])
        if reading is not None:
            r["reading"] = copy.deepcopy(reading)
    tokens = usage.summary()["total_tokens"]
    stats = dict(result.get("stats", {}))
    u = dict(stats.get("usage") or {"calls": 0, "tokens": 0, "by_stage": {}})
    u["calls"], u["tokens"] = u.get("calls", 0) + len(usage.entries), u.get("tokens", 0) + tokens
    u["by_stage"] = {**u.get("by_stage", {}), "images": u.get("by_stage", {}).get("images", 0) + tokens}
    stats["usage"], stats["images_read"] = u, sum(1 for i in result["images"] if i.get("reading"))
    result["stats"] = stats
    got["tokens"] = tokens
    return got


@router.get("/{extraction_id}/document.json")
def download_document(workspace_id: str, extraction_id: str):
    """A Word document in full: its body with every tracked change marked, the change log, the comments, sections, tables and the audit."""
    with db.session() as s:
        ex = _get_docx(s, workspace_id, extraction_id)
        return {"extraction_id": ex.id, "filename": ex.filename, **(ex.result or {})}


@router.get("/{extraction_id}/changes.csv")
def download_changes(workspace_id: str, extraction_id: str):
    with db.session() as s:
        ex = _get_docx(s, workspace_id, extraction_id)
        body, name = docx_reports.changes_csv(ex.result or {}), ex.filename
    return Response(body, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": _attachment(name, "changes.csv")})


@router.get("/{extraction_id}/comments.csv")
def download_comments(workspace_id: str, extraction_id: str):
    with db.session() as s:
        ex = _get_docx(s, workspace_id, extraction_id)
        body, name = docx_reports.comments_csv(ex.result or {}), ex.filename
    return Response(body, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": _attachment(name, "comments.csv")})


@router.get("/{extraction_id}/text.txt")
def download_text(workspace_id: str, extraction_id: str, view: str = "final"):
    """The document as plain text: `final` (changes accepted), `original` (changes rejected) or `markup` ({+inserted+} and [-deleted-])."""
    if view not in ("final", "original", "markup"):
        raise HTTPException(422, "view must be final, original or markup.")
    with db.session() as s:
        ex = _get_docx(s, workspace_id, extraction_id)
        body, name = docx_reports.text(ex.result or {}, view), ex.filename
    return PlainTextResponse(body, headers={"Content-Disposition": _attachment(name, f"{view}.txt")})


@router.get("/{extraction_id}/source")
def get_source(workspace_id: str, extraction_id: str):
    """The file as it was uploaded."""
    with db.session() as s:
        ex = _get(s, workspace_id, extraction_id)
        kind, name = ex.kind or "pdf", ex.filename
    p = source_file(extraction_id, kind)
    if not p.is_file():
        raise HTTPException(404, "The original file is no longer available.")
    media = "application/pdf" if kind == "pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return FileResponse(p, media_type=media, filename=name)


@router.get("/{extraction_id}/compare/{other_id}")
def compare_documents(workspace_id: str, extraction_id: str, other_id: str, a_view: str = "final", b_view: str = "final"):
    """What differs between this Word document (a) and another in the same workspace (b), paragraph by paragraph and word by word.
    Each side is read as `final` (changes accepted) or `original` (changes rejected)."""
    if a_view not in ("final", "original") or b_view not in ("final", "original"):
        raise HTTPException(422, "Each view must be final or original.")
    with db.session() as s:
        a = _get_docx(s, workspace_id, extraction_id)
        b = _get_docx(s, workspace_id, other_id)
        out = docx_compare.compare(a.result or {}, b.result or {}, a_view, b_view)
        out["a"], out["b"] = {"id": a.id, "filename": a.filename}, {"id": b.id, "filename": b.filename}
    return out


@router.get("/{extraction_id}/images/{index}")
def get_image(workspace_id: str, extraction_id: str, index: int):
    """One of the document's pictures as it is stored in the file."""
    with db.session() as s:
        ex = _get_docx(s, workspace_id, extraction_id)
        rec = next((i for i in (ex.result or {}).get("images", []) if i["index"] == index), None)
    if rec is None or not docx_file(extraction_id).is_file():
        raise HTTPException(404, "No such image.")
    data = ooxml.Package(str(docx_file(extraction_id))).read(rec["part"])
    return Response(data, media_type=docx_images.media_type(rec["file"]), headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


class ImageRead(BaseModel):
    index: Optional[int] = None         # one picture...
    all: bool = False                   # ...or every picture that is not an icon and has not been read
    force: bool = False                 # read again one that already has a reading


@router.post("/{extraction_id}/images/read")
async def read_images(workspace_id: str, extraction_id: str, body: ImageRead):
    """Read pictures with a vision model, on request: what each shows, a chart's values, the text printed on it. A picture used in several places is read once. Icons
    (bullets, ticks, rules) are left out of "all"; ask for one by number to read it anyway."""
    with db.session() as s:
        _get_docx(s, workspace_id, extraction_id)
    if not config.llm_enabled():
        raise HTTPException(503, "Reading a picture needs a vision model, and none is configured on this server.")
    models = plans.for_workspace(workspace_id).extract_models
    if not models:
        raise HTTPException(503, "No model is set up to read pictures.")
    with db.session() as s:
        result = copy.deepcopy(_get_docx(s, workspace_id, extraction_id).result or {})
    images = result.get("images", [])
    if body.all:
        wanted = [i for i in images if not i["small"]]
    else:
        wanted = [i for i in images if i["index"] == body.index]
        if not wanted:
            raise HTTPException(404, "No such image.")
    unreadable = sum(1 for i in wanted if not i["readable"])
    wanted = [i for i in wanted if i["readable"] and (body.force or not i.get("reading"))]
    if not wanted:
        return {"read": 0, "failed": 0, "skipped": unreadable, "tokens": 0, "images": []}
    got = await _read_images_into(result, str(docx_file(extraction_id)), wanted, models[0], body.force, extraction_id)
    if got["failed"] and not got["read"]:
        raise HTTPException(502, "The picture could not be read just now. Try again in a minute.")
    with db.session() as s:
        ex = _get_docx(s, workspace_id, extraction_id)
        ex.result = result
        s.commit()
    return {"read": got["read"], "failed": got["failed"], "skipped": unreadable, "tokens": got["tokens"],
            "images": [{"index": i["index"], "kind": (i.get("reading") or {}).get("kind")} for i in images if i["sha256"] in got["readings"]]}


class ImageEdit(BaseModel):
    index: int
    field: str
    value: Optional[str] = None
    remove: bool = False


@router.patch("/{extraction_id}/images")
def edit_image(workspace_id: str, extraction_id: str, body: ImageEdit):
    """Correct what a model read off a picture, by hand (no model call). Every placement of the same picture gets the correction."""
    text = (body.value or "").strip()[:MAX_EDIT_CHARS]
    if body.remove:
        if not vision.REMOVE_FIELD.match(body.field):
            raise HTTPException(422, "Only a part, a connection or a chart point can be removed.")
    elif not vision.EDIT_FIELD.match(body.field):
        raise HTTPException(422, "That part of a picture cannot be edited.")
    elif not text:
        raise HTTPException(422, "Type a value.")
    with db.session() as s:
        ex = _get_docx(s, workspace_id, extraction_id)
        result = copy.deepcopy(ex.result or {})
        rec = next((i for i in result.get("images", []) if i["index"] == body.index), None)
        if rec is None or not rec.get("reading"):
            raise HTTPException(404, "No such image, or it has not been read yet.")
        done = vision.remove_from_reading(rec["reading"], body.field) if body.remove else vision.edit_reading(rec["reading"], body.field, text)
        if not done:
            raise HTTPException(404, "No such part on this picture.")
        for i in result["images"]:
            if i["sha256"] == rec["sha256"] and i is not rec:
                i["reading"] = copy.deepcopy(rec["reading"])
        ex.result = result
        s.commit()
        return {"ok": True}
