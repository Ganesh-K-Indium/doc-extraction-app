"""
Helpers shared by the extraction routes, whatever the kind of file: finding an extraction, where its file is kept, how it is summarised and which kind of file an upload is.
"""
import io
import logging
import re
import zipfile

from fastapi import HTTPException

from app import config, db
from app.services.documents import classify, workspace_types
from app.services.documents import registry




logger = logging.getLogger("app.api.extractions")
MAX_EDIT_CHARS = 1000            # a hand-typed correction of a figure or a picture is cut at this


def _summary(ex) -> dict:
    return {"id": ex.id, "filename": ex.filename, "status": ex.status, "stage": ex.stage,
            "kind": ex.kind or "pdf", "progress": {"done": ex.progress_done, "total": ex.progress_total}, "error": ex.error,
            "template_choice": ex.template_choice, "read_rest": bool(ex.read_rest), "created_at": ex.created_at.isoformat(), "stats": (ex.result or {}).get("stats"), "reading": (ex.result or {}).get("reading"),
            # what the file turned out to be: the discovered title, else the classified label, for the first few documents
            "labels": _labels(ex)}


def _labels(ex) -> list:
    res = ex.result or {}
    if getattr(ex, "kind", None) == "docx":
        return list(res.get("labels") or [])
    titles = {f["doc_index"]: f.get("label") for f in res.get("forms", []) if f.get("label") and not f.get("remainder")}
    out: list = []
    for d in res.get("documents", []):
        label = titles.get(d["doc_index"]) or d.get("label")
        if label and label not in classify.GENERIC_LABELS and label not in out:
            out.append(label)
    return out[:3]


def _get(s, workspace_id: str, extraction_id: str):
    ex = s.get(db.Extraction, extraction_id)
    if not ex or ex.workspace_id != workspace_id:
        raise HTTPException(404, "Extraction not found.")
    return ex


def _templates(workspace_id: str) -> dict:
    """Every template this workspace can use, by document type (built-in and its own)."""
    out = {}
    with workspace_types.use(workspace_id):
        for doc_type, name in registry.type_templates().items():
            try:
                out[doc_type] = registry.load_template(name)
            except FileNotFoundError:
                pass
    return out


def pdf_file(extraction_id: str):
    return config.UPLOAD_DIR / f"{extraction_id}.pdf"


def docx_file(extraction_id: str):
    return config.UPLOAD_DIR / f"{extraction_id}.docx"


def source_file(extraction_id: str, kind: str = "pdf"):
    """The uploaded file as it was received."""
    return docx_file(extraction_id) if kind == "docx" else pdf_file(extraction_id)


def remove_files(extraction_id: str) -> None:
    """Every file kept for one extraction (the upload, and the PDF reading's working copy)."""
    for f in (pdf_file(extraction_id), pdf_file(extraction_id).with_suffix(".work.pdf"), docx_file(extraction_id)):
        f.unlink(missing_ok=True)


def _get_pdf(s, workspace_id: str, extraction_id: str):
    """An extraction of a PDF. Reading again, figures, fields and templates are things a PDF has and a Word document does not."""
    ex = _get(s, workspace_id, extraction_id)
    if ex.kind == "docx":
        raise HTTPException(409, "This is a Word document. It is read from its own text, so there are no pages, fields or figures to read again; "
                                 "see its changes, comments and comparison instead.")
    return ex


def _get_docx(s, workspace_id: str, extraction_id: str):
    ex = _get(s, workspace_id, extraction_id)
    if ex.kind != "docx":
        raise HTTPException(409, "This is a PDF, not a Word document.")
    if ex.status != "done":
        raise HTTPException(409, "This document is still being read." if ex.status != "failed" else "This document could not be read.")
    return ex


def _file_kind(data: bytes, filename: str) -> str:
    """"pdf" or "docx" from what the bytes are, not what the file is called; raises 415 for anything else."""
    if data.startswith(b"%PDF"):
        return "pdf"
    if data.startswith(b"PK"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                types = z.read("[Content_Types].xml") if "[Content_Types].xml" in z.namelist() else b""
        except (zipfile.BadZipFile, OSError, KeyError):
            types = b""
        if b"wordprocessingml.document.main" in types or b"wordprocessingml.template.main" in types:
            return "docx"
        if b"wordprocessingml.document.macroEnabled" in types:
            raise HTTPException(415, "Macro-enabled Word files (.docm) are not read. Save a copy as .docx and upload that.")
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        raise HTTPException(415, "Old Word files (.doc) and password-protected files cannot be read. In Word, remove the password if there is one, then use Save As and choose .docx.")
    raise HTTPException(415, "Upload a PDF or a Word (.docx) file.")


def _attachment(filename: str, suffix: str) -> str:
    """A download name made from the file's own: its name without the extension, plus what the download is. Header-safe."""
    stem = re.sub(r"\.(docx|pdf)$", "", filename, flags=re.I)
    safe = re.sub(r"[^A-Za-z0-9._ -]", "_", stem).strip() or "document"
    return f'attachment; filename="{safe}.{suffix}"'


# ---- reading a file in the background: what is the same for every kind, and a place for each kind to say how it reads ----------------

RUNNERS: dict = {}       # kind of file -> async run(extraction_id, progress, ws_id, choice, rest, override) -> (result, status, error); each kind's module registers its own


async def run_extraction(extraction_id: str) -> None:
    """Read one uploaded file in the background and store what came out. What reading means depends on the kind of file (a PDF or a Word file)."""
    def progress(stage: str, done: int, total: int) -> None:
        with db.session() as s:
            ex = s.get(db.Extraction, extraction_id)
            if ex is None:
                return
            ex.stage, ex.progress_done, ex.progress_total = stage, done, total
            s.commit()

    with db.session() as s:
        ex = s.get(db.Extraction, extraction_id)
        if ex is None:  # the workspace was deleted while this was queued
            return
        ex.status = "processing"
        choice, ws_id, rest = ex.template_choice or "auto", ex.workspace_id, bool(ex.read_rest)
        override = dict(ex.reading or {})
        kind = ex.kind or "pdf"
        s.commit()
    run = RUNNERS[kind]
    result, status, error = await run(extraction_id, progress, ws_id, choice, rest, override)
    with db.session() as s:
        ex = s.get(db.Extraction, extraction_id)
        if ex is None:
            return
        ex.status, ex.error, ex.result = status, error, result
        s.commit()
