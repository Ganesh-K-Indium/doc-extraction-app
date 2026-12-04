"""
The extraction routes only a PDF has: the file itself, reading again under another strategy, the rest of the pages, and figures (found by code, read by a model on request).
"""
import asyncio
import logging
import copy
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from app import config, db
from app.api.extraction_common import MAX_EDIT_CHARS, RUNNERS, _get, _get_pdf, pdf_file, run_extraction
from app.engines.strategy import plan as plans
from app.services import export
from app.services.documents import workspace_types
from app.services.documents import registry
from app.services.pdf import pipeline
from app.services.pdf.extraction import figures, remainder
from app.services.pdf.reading import ocr, pdf_pages
from app.services.usage_tracker import track_usage



logger = logging.getLogger("app.api.extractions")

router = APIRouter()      # the routes only a PDF has; included under /extractions by extractions.py


async def run_pdf(extraction_id: str, progress, ws_id: str, choice: str, rest: bool, override: dict) -> tuple:
    """Read a PDF: pages, OCR where needed, fields. Returns (result, status, error); the caller saves it (see run_extraction)."""
    try:
        plan = plans.for_workspace(ws_id, {"strategy": override.get("strategy")})
        with workspace_types.use(ws_id), track_usage(f"extraction:{extraction_id[:8]}") as usage:
            result = await pipeline.process(str(pdf_file(extraction_id)), progress, template_choice=choice, read_rest=rest, plan=plan,
                                            force_vision=override.get("force_vision") or ())
        summary = usage.summary()
        result["stats"]["usage"] = {"calls": len(usage.entries), "tokens": summary["total_tokens"],
                                    "by_stage": {k: v["tokens"] for k, v in summary["by_stage"].items()}}
        if override.get("read_figures") and config.llm_enabled() and plan.extract_models:
            # asked for at upload: every chart and picture is read now, as the Read all button would, so the file opens with them read
            wanted = [(p, b) for p, b in _figure_blocks(result) if not b.get("reading")][:config.figure_read_max() or None]
            if wanted:
                progress("figures", 0, len(wanted))
                await _read_into(result, str(pdf_file(extraction_id)), wanted, plan.extract_models[0], False, extraction_id)
        result["pipeline_version"] = config.PIPELINE_VERSION
        status, error = "done", None
    except ocr.OcrError as e:
        result, status, error = None, "failed", str(e)
    except Exception:
        logger.exception("Extraction %s failed", extraction_id)
        result, status, error = None, "failed", "Extraction failed unexpectedly. See server logs."
    return result, status, error


RUNNERS["pdf"] = run_pdf


@router.get("/{extraction_id}/pdf")
def get_pdf(workspace_id: str, extraction_id: str):
    with db.session() as s:
        _get_pdf(s, workspace_id, extraction_id)
    p = pdf_file(extraction_id)
    if not p.is_file():
        raise HTTPException(404, "PDF is no longer available.")
    return FileResponse(p, media_type="application/pdf")


class Reread(BaseModel):
    strategy: str = ""                  # economy | balanced | accuracy | custom; empty keeps the workspace's setting
    pages: List[int] = []               # pages to send straight to the vision models; empty means the whole document


@router.post("/{extraction_id}/reread", status_code=202)
async def reread(workspace_id: str, extraction_id: str, body: Reread, background: BackgroundTasks):
    """Read this file again with a different reading strategy, or send some pages to the vision models. The original
    extraction is left as it is: this creates a second one to compare with."""
    with db.session() as s:
        _get_pdf(s, workspace_id, extraction_id)               # first: what kind of file this is decides what can be asked of it
    if body.strategy and body.strategy not in {s["id"] for s in plans.STRATEGIES}:
        raise HTTPException(422, "Choose Economy, Balanced, Accuracy or Custom.")
    strategy = body.strategy or ("" if body.pages else "accuracy")
    if (strategy != "economy" or body.pages) and not config.llm_enabled():
        raise HTTPException(503, "A better reading needs a vision model, and none is configured on this server.")
    with db.session() as s:
        src = _get_pdf(s, workspace_id, extraction_id)
        if not pdf_file(extraction_id).is_file():
            raise HTTPException(404, "The original PDF is no longer available.")
        filename, sha, choice, rest = src.filename, src.sha256, src.template_choice, src.read_rest
        figs = bool((src.reading or {}).get("read_figures"))
    n_pages = await asyncio.to_thread(pdf_pages.page_count, str(pdf_file(extraction_id)))
    if any(p < 1 or p > n_pages for p in body.pages):
        raise HTTPException(422, f"Pages must be between 1 and {n_pages}.")
    reading: dict = {}
    if strategy:
        reading["strategy"] = strategy
    if body.pages:
        reading["force_vision"] = sorted(set(body.pages))
    if figs:
        reading["read_figures"] = True
    with db.session() as s:
        ex = db.Extraction(workspace_id=workspace_id, filename=filename, sha256=sha, template_choice=choice, read_rest=rest, reading=reading)
        s.add(ex)
        s.commit()
        new_id = ex.id
    await asyncio.to_thread(lambda: pdf_file(new_id).write_bytes(pdf_file(extraction_id).read_bytes()))
    background.add_task(run_extraction, new_id)
    return {"id": new_id, "status": "queued"}


@router.get("/{extraction_id}/truth.json")
def download_truth(workspace_id: str, extraction_id: str):
    """The current (reviewed) values as an answer key for eval/score.py. Review the extraction first: what you
    download is only as right as your corrections."""
    with db.session() as s:
        return export.truth_json(_get(s, workspace_id, extraction_id))


@router.post("/{extraction_id}/documents/{doc_index}/rest")
async def read_the_rest(workspace_id: str, extraction_id: str, doc_index: int):
    """Read what a templated document's template does not cover (text around the form, other fields and tables), on
    demand. Adds a separate "Other content" entry; the form's own fields are never touched."""
    with db.session() as s:
        _get_pdf(s, workspace_id, extraction_id)
    if not config.llm_enabled():
        raise HTTPException(503, "Reading the rest of a page needs a vision model, and none is configured on this server.")
    with db.session() as s:
        ex = _get_pdf(s, workspace_id, extraction_id)
        result = ex.result or {}
        forms = result.get("forms", [])
        form = next((f for f in forms if f["doc_index"] == doc_index), None)
        if form is None:
            raise HTTPException(404, "No such document.")
        if form.get("discovered"):
            raise HTTPException(409, "This document was already read without a template, so there is no rest to read.")
        if doc_index in result.get("rest_checked", []):
            raise HTTPException(409, "The rest of this document has already been read.")
    with workspace_types.use(workspace_id):
        name = registry.type_templates().get(form["doc_type"])
        if name is None:
            raise HTTPException(409, "This document's type no longer exists in the workspace.")
        template = registry.load_template(name)
    work = pipeline.work_path(str(pdf_file(extraction_id)))
    try:
        extra = await remainder.remainder_form(work, form, template, plans.for_workspace(workspace_id).extract_models)
    except Exception:
        logger.exception("Reading the rest of %s failed", extraction_id)
        raise HTTPException(502, "The pages could not be read just now. Try again in a minute.")
    with db.session() as s:
        ex = _get(s, workspace_id, extraction_id)
        result = dict(ex.result or {})
        result["rest_checked"] = sorted(set(result.get("rest_checked", [])) | {doc_index})
        added = 0
        if extra:
            idx = 1 + max([f["doc_index"] for f in result["forms"]] + [d["doc_index"] for d in result["documents"]])
            extra["doc_index"] = idx
            result["forms"] = [*result["forms"], extra]
            result["validation"] = [*result["validation"], *({**v, "doc_index": idx} for v in extra["validation"])]
            added = len(extra["fields"]) + sum(len(r) for r in extra["tables"].values())
            result["stats"] = {**result.get("stats", {}), "needs_review": export.review_count(result, ex.corrections or {})}
        ex.result = result
        s.commit()
    return {"added": bool(extra), "doc_index": extra["doc_index"] if extra else None, "items": added}


def _figure_blocks(result: dict):
    """(page, block) of every figure in an extraction's pages, in reading order."""
    for p in result.get("pages", []):
        for b in (p.get("structure") or {}).get("blocks", []):
            if b.get("type") == "figure":
                yield p, b


def _figure_box(page: dict, block: dict) -> list:
    size = page.get("size") or {}
    w, h = size.get("width") or 0, size.get("height") or 0
    x0, y0, x1, y1 = block["bbox"]
    return [x0 * w, y0 * h, x1 * w, y1 * h]


class FigureRead(BaseModel):
    page: int = 0                       # which figure: its page and its number on the page...
    index: int = 0
    all: bool = False                   # ...or every figure not yet read
    force: bool = False                 # read again a figure that already has a reading


@router.post("/{extraction_id}/figures/read")
async def read_figures(workspace_id: str, extraction_id: str, body: FigureRead):
    """Read figures (charts, diagrams, drawings, pictures) with a vision model, on request. One crop and one reply per figure, from
    the workspace's first extraction model; a figure that already has a reading is not read again unless asked. The number of
    figures read has no limit unless the server sets FIGURE_READ_MAX (each figure is a model call)."""
    with db.session() as s:
        _get_pdf(s, workspace_id, extraction_id)
    if not config.llm_enabled():
        raise HTTPException(503, "Reading a figure needs a vision model, and none is configured on this server.")
    with db.session() as s:
        ex = _get_pdf(s, workspace_id, extraction_id)
        result = copy.deepcopy(ex.result or {})
    if not pdf_file(extraction_id).is_file():
        raise HTTPException(404, "The original PDF is no longer available.")
    every = list(_figure_blocks(result))
    if not body.all and not any(p["page"] == body.page and b.get("index") == body.index for p, b in every):
        raise HTTPException(404, "No such figure.")
    wanted = [(p, b) for p, b in every if (body.all or (p["page"] == body.page and b.get("index") == body.index)) and (body.force or not b.get("reading"))]
    already = sum(1 for _, b in every if b.get("reading"))
    cap = config.figure_read_max()
    room = len(wanted) if not cap else max(0, cap - (0 if body.force else already)) if body.all else cap
    skipped = max(0, len(wanted) - room)
    wanted = wanted[:room]
    if not wanted:
        return {"read": 0, "failed": 0, "skipped": skipped, "tokens": 0, "figures": []}
    models = plans.for_workspace(workspace_id).extract_models
    if not models:
        raise HTTPException(503, "No model is set up to read figures.")
    done, failed, tokens = await _read_into(result, str(pdf_file(extraction_id)), wanted, models[0], body.force, extraction_id)
    if failed and not done:
        raise HTTPException(502, "The figure could not be read just now. Try again in a minute.")
    with db.session() as s:
        ex = _get(s, workspace_id, extraction_id)
        ex.result = result
        s.commit()
    return {"read": len(done), "failed": failed, "skipped": skipped, "tokens": tokens, "figures": done}


async def _read_into(result: dict, path: str, wanted: list, model: str, force: bool, extraction_id: str) -> tuple:
    """Read the figure blocks `wanted` (pairs of page and block, inside `result`) with one model call each, two at a time, writing each
    reading into its block and its tokens into the result's usage. Returns (figures read, failures, tokens)."""
    sem = asyncio.Semaphore(2)
    done: list = []
    failed = 0

    async def one(p: dict, b: dict) -> None:
        nonlocal failed
        async with sem:
            try:
                reading = await figures.read(path, p["page"], _figure_box(p, b), b.get("labels") or [], model, fresh=force,
                                             legend=b.get("legend"))
            except Exception:
                logger.exception("Reading figure %s of page %s failed", b.get("index"), p["page"])
                failed += 1
                return
        b["reading"], b["kind"] = reading, reading.get("kind")
        b["decorative"] = reading.get("kind") == "logo"
        done.append({"page": p["page"], "index": b.get("index"), "kind": reading.get("kind")})

    with track_usage(f"figures:{extraction_id[:8]}") as usage:
        await asyncio.gather(*[one(p, b) for p, b in wanted])
    tokens = usage.summary()["total_tokens"]
    stats = dict(result.get("stats", {}))
    u = dict(stats.get("usage") or {"calls": 0, "tokens": 0, "by_stage": {}})
    u["calls"], u["tokens"] = u.get("calls", 0) + len(usage.entries), u.get("tokens", 0) + tokens
    u["by_stage"] = {**u.get("by_stage", {}), "figures": u.get("by_stage", {}).get("figures", 0) + tokens}
    stats["usage"], stats["figures_read"] = u, sum(1 for _, b in _figure_blocks(result) if b.get("reading"))
    result["stats"] = stats
    return sorted(done, key=lambda d: (d["page"], d["index"])), failed, tokens


@router.get("/{extraction_id}/figures/{page}/{index}.jpg")
async def figure_image(workspace_id: str, extraction_id: str, page: int, index: int):
    """The figure as cropped from its page: what a reader would be sent, for showing next to its reading."""
    with db.session() as s:
        result = _get_pdf(s, workspace_id, extraction_id).result or {}
    hit = next(((p, b) for p, b in _figure_blocks(result) if p["page"] == page and b.get("index") == index), None)
    if hit is None or not pdf_file(extraction_id).is_file():
        raise HTTPException(404, "No such figure.")
    jpeg = await asyncio.to_thread(figures.crop_jpeg, str(pdf_file(extraction_id)), page, _figure_box(*hit))
    return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


class FigureEdit(BaseModel):
    page: int
    index: int
    # What to change: summary, title, limits; xaxis.label, xaxis.unit, yaxis.label, yaxis.unit; s0.name (a series' name); s0.p2.x, s0.p2.y (a chart
    # point); c3.name, c3.role (a part); l5.from, l5.to, l5.label (a connection). With `remove`, an item as a whole: c3, l5 or s0.p2.
    field: str
    value: Optional[str] = None
    remove: bool = False


@router.patch("/{extraction_id}/figures")
def edit_figure(workspace_id: str, extraction_id: str, body: FigureEdit):
    """Correct what a model read off a figure, by hand. No model is called, so it costs nothing. The value is changed where it is stored
    (so pages.json and structure.json carry it) and the item is marked manually_corrected; a wrong part, connection or chart point can
    be removed. A chart value a person has set is no longer an estimate. Reading the figure again replaces the reading, edits included."""
    text = (body.value or "").strip()[:MAX_EDIT_CHARS]
    if body.remove:
        if not figures.REMOVE_FIELD.match(body.field):
            raise HTTPException(422, "Only a part, a connection or a chart point can be removed.")
    elif not figures.EDIT_FIELD.match(body.field):
        raise HTTPException(422, "That part of a figure cannot be edited.")
    elif not text:
        raise HTTPException(422, "Type a value.")
    with db.session() as s:
        ex = _get_pdf(s, workspace_id, extraction_id)
        result = copy.deepcopy(ex.result or {})
        hit = next(((p, b) for p, b in _figure_blocks(result) if p["page"] == body.page and b.get("index") == body.index), None)
        if hit is None or not hit[1].get("reading"):
            raise HTTPException(404, "No such figure, or it has not been read yet.")
        done = figures.remove_from_reading(hit[1]["reading"], body.field) if body.remove else figures.edit_reading(hit[1]["reading"], body.field, text)
        if not done:
            raise HTTPException(404, "No such part on this figure.")
        ex.result = result
        s.commit()
        return {"ok": True}
