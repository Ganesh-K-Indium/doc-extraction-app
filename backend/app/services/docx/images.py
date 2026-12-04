"""
The pictures in a Word document, and reading them with a vision model.

Each picture a paragraph shows is listed (which paragraph, which section, its file, size and shape). A model can read one, as for a PDF's figures: what it shows,
a chart's series and values, the text printed on it. That is only done when asked (a button, or the upload option), because each is a model call. The same
picture used in many places is read once and the reading is shared. Pictures that are icon-sized (bullets, ticks, rules) are marked `small` and left out of
"read all": they say nothing.
"""
import asyncio
import hashlib
import io
from typing import Any, Dict, Iterator, List, Optional

from app.services.docx import ooxml
from app.services.docx.reports import _paragraphs

ICON_BYTES, ICON_SIDE = 6000, 256   # ...or a few KB and no bigger than this: a bullet, a tick, a rule
SMALL_SIDE = 64                 # a picture whose longest side is below this many pixels is an icon, not a figure
MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "bmp": "image/bmp", "tif": "image/tiff", "tiff": "image/tiff",
               "webp": "image/webp", "emf": "image/emf", "wmf": "image/wmf", "svg": "image/svg+xml"}


def media_type(file: Optional[str]) -> str:
    return MEDIA_TYPES.get((file or "").rsplit(".", 1)[-1].lower(), "application/octet-stream")


def describe(pkg: ooxml.Package, blocks: List[Dict[str, Any]], where: Dict[str, Optional[int]]) -> List[Dict[str, Any]]:
    """The raster pictures of the document in reading order, each numbered (and the number written on the paragraph's picture entry)."""
    from PIL import Image
    meta: Dict[str, Dict[str, Any]] = {}
    out: List[Dict[str, Any]] = []
    for p in _paragraphs(blocks):
        for im in p["images"]:
            part = im.get("part")
            if not part or part not in pkg.names:
                continue
            if part not in meta:
                data = pkg.read(part)
                w = h = None
                fmt = part.rsplit(".", 1)[-1].lower()
                try:
                    with Image.open(io.BytesIO(data)) as img:
                        w, h, fmt = img.width, img.height, (img.format or fmt).lower()
                except Exception:                         # a format PIL cannot open (EMF, WMF, SVG): listed, but a model cannot be shown it
                    pass
                meta[part] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "width": w, "height": h, "format": fmt, "readable": w is not None}
            m = meta[part]
            im["index"] = len(out)
            out.append({"index": len(out), "block": p["id"], "section": where.get(p["id"]), "name": im.get("name"), "alt": im.get("alt"), "file": im["file"], "part": part, **m,
                        "small": bool(m["width"] and (max(m["width"], m["height"]) < SMALL_SIDE or (m["bytes"] < ICON_BYTES and max(m["width"], m["height"]) <= ICON_SIDE))), "reading": None})
    uses: Dict[str, int] = {}
    for r in out:
        uses[r["sha256"]] = uses.get(r["sha256"], 0) + 1
    for r in out:
        r["uses"] = uses[r["sha256"]]
    return out


def jpeg(data: bytes, max_side: int) -> bytes:
    """The picture as a model is shown it: flattened onto white (a transparent logo would turn black), no larger than `max_side`."""
    from PIL import Image
    with Image.open(io.BytesIO(data)) as img:
        img.load()
        rgba = img.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.split()[3])
    if max(flat.size) > max_side:
        flat.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    flat.save(buf, "JPEG", quality=82)
    return buf.getvalue()


async def read(pkg_path: str, records: List[Dict[str, Any]], model: str, force: bool = False, ask=None, concurrency: int = 2) -> Dict[str, Any]:
    """Read each distinct picture of `records` once (placements of the same picture share the reading) and write the reading into every record that uses it.
    Returns {"read": n, "failed": n, "readings": {sha: reading}}."""
    from app.services.extraction import figures
    todo: Dict[str, List[Dict[str, Any]]] = {}
    for r in records:
        if r["readable"] and (force or not r.get("reading")):
            todo.setdefault(r["sha256"], []).append(r)
    sem = asyncio.Semaphore(concurrency)
    readings: Dict[str, Dict[str, Any]] = {}
    failed = 0
    pkg = ooxml.Package(pkg_path)

    async def one(sha: str, group: List[Dict[str, Any]]) -> None:
        nonlocal failed
        async with sem:
            try:
                data = await asyncio.to_thread(pkg.read, group[0]["part"])
                shown = await asyncio.to_thread(jpeg, data, figures.MAX_SIDE)
                readings[sha] = await figures.read_image(shown, [], model, ask, force)
            except Exception:
                failed += 1

    await asyncio.gather(*[one(sha, g) for sha, g in todo.items()])
    return {"read": len(readings), "failed": failed, "readings": readings}
