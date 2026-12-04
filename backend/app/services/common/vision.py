"""
Reading a picture with a model, and correcting a reading by hand. Kind-neutral: a figure cropped from a PDF page and a picture inside a Word document
come here the same way, as one image, and get the same reading back (a chart as values, a diagram as parts and connections, a logo dropped).

One image, one model, one reply. A value the model worked out from the geometry is marked estimated; a value written on the figure is not, and that
claim is checked against the labels found by code. The same picture is never read twice. Finding figures on a PDF page is another job (pdf/extraction/figures.py).
"""
import hashlib
import json
import re
from collections import OrderedDict
from typing import Any, Dict, List, Optional

MAX_LABELS = 80

PROMPT_VERSION = "1"
MAX_SIDE = 1000           # the crop is sent at most this many pixels across: enough to read axes, no more tokens than that needs
MAX_POINTS = 12

PROMPT = """This image is one figure cropped from a document page. Answer with JSON only, in this shape:
{"kind": "chart|diagram|drawing|photo|table|logo|other", "title": string or null, "summary": "one or two sentences on what it shows",
 "chart": null or {"type": "line|bar|pie|scatter|area|other", "x_axis": {"label": string or null, "unit": string or null},
   "y_axis": {"label": string or null, "unit": string or null},
   "series": [{"name": string or null, "points": [{"x": string, "y": string, "printed": true or false}]}]},
 "components": null or [{"name": string, "role": string or null}],
 "connections": null or [{"from": string, "to": string, "label": string or null}],
 "text": [every label you can read on the figure],
 "limits": string or null}
Rules: report only what is visible, and never invent. "printed" is true only when that exact value is written on the figure; a value
you work out from the geometry (the height of a bar, the position of a point against the axis) must have "printed": false. At most
%d points per series (the clearest ones). For a diagram list its components and how they connect. For a logo or decoration use
"kind": "logo" and leave the rest empty. In "limits" say what you could not read.""" % MAX_POINTS

_CACHE: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_CACHE_MAX = 64


_NUM = re.compile(r"[-+−–]?\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> List[str]:
    return [m.replace(",", "").replace("−", "-").replace("–", "-") for m in _NUM.findall(str(text))]


def _scales(numbers: List[str]) -> set:
    """The numbers that make up an axis scale: three or more evenly spaced values (119, 121, 123 ... or 1980, 1984, 1988 ...). Those
    are printed on a chart but are not its data, so a point read as 121 against such an axis was still read from the geometry."""
    vals = sorted({float(n) for n in numbers if re.fullmatch(r"-?\d+(?:\.\d+)?", n)})
    out: set = set()
    i = 0
    while i < len(vals) - 2:
        step, j = vals[i + 1] - vals[i], i + 1
        while j + 1 < len(vals) and abs((vals[j + 1] - vals[j]) - step) <= 1e-6 * max(1.0, abs(step)):
            j += 1
        if j - i >= 2 and step > 0:
            out.update(vals[i:j + 1])
            i = j
        else:
            i += 1
    return {n for n in numbers if re.fullmatch(r"-?\d+(?:\.\d+)?", n) and float(n) in out}


def check_printed(reading: Dict[str, Any], labels: List[str]) -> Dict[str, Any]:
    """Settle which chart values were written on the figure and which were estimated. A value is printed when the model says it read
    it written there and code finds it among the figure's labels; an axis scale is not a label of a value (see _scales). A value the
    model says it worked out from the geometry is estimated even when the same number happens to be printed somewhere. With no labels
    to check against, the model's claim stands but is not counted as confirmed."""
    chart = reading.get("chart") or {}
    numbers = [n for t in labels for n in _numbers(t)]
    have = set(numbers) - _scales(numbers)
    total = confirmed = 0
    for s in chart.get("series") or []:
        for p in s.get("points") or []:
            ys = _numbers(p.get("y"))
            found = bool(ys) and all(n in have for n in ys)
            claimed = bool(p.get("printed", found))
            printed = (found and claimed) if labels else claimed
            p["estimated"] = not printed
            p["value"] = float(ys[0]) if ys else None                        # "about 82" -> 82.0: the number, for whoever uses the JSON
            p.pop("printed", None)
            total += 1
            confirmed += 1 if (printed and labels) else 0
    reading["values_total"], reading["values_confirmed"] = total, confirmed
    return reading


def _clean(reply: Any) -> Dict[str, Any]:
    if isinstance(reply, str):
        try:
            reply = json.loads(reply)
        except ValueError:
            reply = {}
    r = reply if isinstance(reply, dict) else {}
    kind = str(r.get("kind") or "other").lower()
    kind = kind if kind in ("chart", "diagram", "drawing", "photo", "table", "logo", "other") else "other"

    def s(v: Any) -> Optional[str]:
        t = str(v).strip() if v is not None else ""
        return t or None

    chart = r.get("chart") if isinstance(r.get("chart"), dict) else None
    if chart:
        series = []
        for ser in (chart.get("series") or [])[:8]:
            pts = [{"x": s(p.get("x")), "y": s(p.get("y")), "printed": bool(p.get("printed"))} for p in (ser.get("points") or [])[:MAX_POINTS] if isinstance(p, dict)]
            series.append({"name": s(ser.get("name")), "points": pts})
        axis = lambda a: {"label": s((a or {}).get("label")), "unit": s((a or {}).get("unit"))}      # noqa: E731
        chart = {"type": s(chart.get("type")) or "other", "x_axis": axis(chart.get("x_axis")), "y_axis": axis(chart.get("y_axis")), "series": series}
    comps = [{"name": s(c.get("name")), "role": s(c.get("role"))} for c in (r.get("components") or [])[:60] if isinstance(c, dict) and s(c.get("name"))]
    links = [{"from": s(c.get("from")), "to": s(c.get("to")), "label": s(c.get("label"))} for c in (r.get("connections") or [])[:80]
             if isinstance(c, dict) and s(c.get("from")) and s(c.get("to"))]
    return {"kind": kind, "title": s(r.get("title")), "summary": s(r.get("summary")), "chart": chart, "components": comps or None,
            "connections": links or None, "text": [t for t in (s(x) for x in (r.get("text") or [])[:120]) if t], "limits": s(r.get("limits"))}


async def read_image(jpeg: bytes, labels: List[str], model: str, ask=None, fresh: bool = False, legend: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
    """Read one figure from its picture: one image, one model, one reply. `ask(model, jpeg, prompt)` is injectable for tests. The same picture read by the
    same model is answered from memory, unless `fresh`: a person asked to read it again because the first reading was wrong. A Word document's images are read here too."""
    prompt = PROMPT + ("\n\nText that code found printed on this figure (use it for labels and for any value you report as printed):\n"
                       + " | ".join(labels[:MAX_LABELS]) if labels else "")
    if legend:                            # printed elsewhere on the page (one legend under a row of charts), matched to this one by colour
        prompt += ("\n\nThis figure's legend, printed beside it on the page and matched to it by colour: "
                   + "; ".join(f'the {e["colour"]} series is "{e["label"]}"' for e in legend)
                   + ". Name each series from it.")
    key = hashlib.sha256(jpeg + model.encode() + PROMPT_VERSION.encode() + prompt.encode()).hexdigest()
    if key in _CACHE and not fresh:
        _CACHE.move_to_end(key)
        return json.loads(json.dumps(_CACHE[key]))
    if ask is None:
        from app.engines.providers import llm

        async def ask(m: str, img: bytes, p: str) -> str:                # noqa: E306
            return await llm.complete(m, p, img, stage="figures")
    raw = await ask(model, jpeg, prompt)
    reading = check_printed(_clean(raw), labels)
    reading["model"] = model
    _CACHE[key] = reading
    while len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    return json.loads(json.dumps(reading))


# ---- correcting a reading by hand --------------------------------------------------------------------------------------

EDIT_FIELD = re.compile(
    r"^(?:summary|title|limits"
    r"|(?P<ax>[xy])axis\.(?P<af>label|unit)"
    r"|c(?P<c>\d+)\.(?P<cf>name|role)"
    r"|l(?P<l>\d+)\.(?P<lf>from|to|label)"
    r"|s(?P<s>\d+)\.name"
    r"|s(?P<s2>\d+)\.p(?P<p>\d+)\.(?P<pa>[xy]))$")
REMOVE_FIELD = re.compile(r"^(?:c(?P<c>\d+)|l(?P<l>\d+)|s(?P<s>\d+)\.p(?P<p>\d+))$")


def edit_reading(reading: Dict[str, Any], field: str, text: str) -> bool:
    """Put a person's text into one part of a reading, where that part is stored, and mark it manually_corrected. A chart value a person
    set is no longer an estimate. False when the figure has no such part (the caller says so)."""
    m = EDIT_FIELD.match(field)
    if not m:
        return False
    chart = reading.get("chart") or {}
    if field in ("summary", "title", "limits"):
        reading[field] = text
        reading["manually_corrected"] = True
        return True
    if m.group("ax"):
        axis = chart.get(m.group("ax") + "_axis")
        if axis is None:
            return False
        axis[m.group("af")] = text
        axis["manually_corrected"] = True
        return True
    if m.group("c") is not None or m.group("l") is not None:
        items = reading.get("components" if m.group("c") is not None else "connections") or []
        i = int(m.group("c") if m.group("c") is not None else m.group("l"))
        if i >= len(items):
            return False
        items[i][m.group("cf") or m.group("lf")] = text
        items[i]["manually_corrected"] = True
        return True
    series = chart.get("series") or []
    si = int(m.group("s") if m.group("s") is not None else m.group("s2"))
    if si >= len(series):
        return False
    if m.group("s") is not None:
        series[si]["name"] = text
        series[si]["manually_corrected"] = True
        return True
    points = series[si].get("points") or []
    pi = int(m.group("p"))
    if pi >= len(points):
        return False
    point = points[pi]
    point[m.group("pa")] = text
    if m.group("pa") == "y":
        nums = _numbers(text)
        point["value"] = float(nums[0]) if nums else None
        point["estimated"] = False                       # a person set it
    point["manually_corrected"] = True
    return True


def remove_from_reading(reading: Dict[str, Any], field: str) -> bool:
    """Take a wrong part, connection or chart point out of a reading. False when there is no such item."""
    m = REMOVE_FIELD.match(field)
    if not m:
        return False
    if m.group("c") is not None or m.group("l") is not None:
        key = "components" if m.group("c") is not None else "connections"
        items = reading.get(key) or []
        i = int(m.group("c") if m.group("c") is not None else m.group("l"))
        if i >= len(items):
            return False
        del items[i]
        reading[key] = items or None
        return True
    series = (reading.get("chart") or {}).get("series") or []
    si, pi = int(m.group("s")), int(m.group("p"))
    if si >= len(series) or pi >= len(series[si].get("points") or []):
        return False
    del series[si]["points"][pi]
    return True
