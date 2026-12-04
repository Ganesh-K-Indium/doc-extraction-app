"""
List labels. A clause's number ("3.2", "(a)", a bullet) is not in its text: Word works it out from numbering.xml and the paragraph's
style. Contracts are cited by those numbers, so they are computed here, the way Word does, for the final text and, separately,
for the original (a paragraph that was inserted or deleted changes every number after it, and a changed list level changes its own).
"""
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Set, Tuple

from app.services.docx.ooxml import W, on, val

MAX_LEVELS = 9
_BULLETS = {"": "•", "": "▪", "": "➢", "": "✓", "": "❖", "": "◦", "": "■", "": "•", "": "◦"}


def _roman(n: int) -> str:
    out = ""
    for v, s in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while n >= v:
            out, n = out + s, n - v
    return out


def _letters(n: int) -> str:
    """a..z, then aa, bb, cc (Word repeats the letter: 27 is "aa", 28 is "bb")."""
    n = max(n, 1)
    return chr(ord("a") + (n - 1) % 26) * ((n - 1) // 26 + 1)


def format_number(n: int, fmt: str) -> str:
    if fmt == "decimalZero":
        return f"{n:02d}"
    if fmt == "lowerLetter":
        return _letters(n)
    if fmt == "upperLetter":
        return _letters(n).upper()
    if fmt == "lowerRoman":
        return _roman(n)
    if fmt == "upperRoman":
        return _roman(n).upper()
    if fmt == "ordinal":
        return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
    if fmt == "none":
        return ""
    return str(n)


class Styles:
    """What styles.xml says about each style: its name, parent, outline level and list."""

    def __init__(self, root: Optional[ET.Element]):
        self.by_id: Dict[str, Dict[str, Any]] = {}
        self.default_char_hidden = False
        if root is None:
            return
        for s in root.findall(W + "style"):
            sid = s.get(W + "styleId")
            if not sid or s.get(W + "type") not in ("paragraph", None):
                continue
            ppr = s.find(W + "pPr")
            num = ppr.find(W + "numPr") if ppr is not None else None
            outline = val(ppr.find(W + "outlineLvl")) if ppr is not None else None
            self.by_id[sid] = {"name": val(s.find(W + "name")) or sid, "based": val(s.find(W + "basedOn")),
                               "outline": int(outline) if outline is not None and outline.isdigit() else None,
                               "num_id": val(num.find(W + "numId")) if num is not None else None,
                               "ilvl": val(num.find(W + "ilvl")) if num is not None else None}

    def chain(self, sid: Optional[str]):
        seen: Set[str] = set()
        while sid and sid in self.by_id and sid not in seen:
            seen.add(sid)
            yield sid, self.by_id[sid]
            sid = self.by_id[sid]["based"]

    def name(self, sid: Optional[str]) -> Optional[str]:
        return self.by_id[sid]["name"] if sid in self.by_id else sid

    def heading_level(self, sid: Optional[str], direct_outline: Optional[int] = None) -> Optional[int]:
        """1 for a top heading. From the paragraph's own outline level, else its style's (or a parent style's), else a style called Heading N."""
        if direct_outline is not None:
            return direct_outline + 1 if direct_outline < MAX_LEVELS else None
        for _id, st in self.chain(sid):
            if st["outline"] is not None:
                return st["outline"] + 1 if st["outline"] < MAX_LEVELS else None
            nm = (st["name"] or "").lower()
            if nm.startswith("heading ") and nm[8:].strip().isdigit():
                return int(nm[8:].strip())
            if nm == "title":
                return 1
        return None

    def numbering(self, sid: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
        """(numId, ilvl) the style gives its paragraphs, looking through parent styles; either may be None."""
        num_id: Optional[str] = None
        ilvl: Optional[str] = None
        for _id, st in self.chain(sid):
            if num_id is None and st["num_id"] is not None:
                num_id = st["num_id"]
            if ilvl is None and st["ilvl"] is not None:
                ilvl = st["ilvl"]
            if num_id is not None and ilvl is not None:
                break
        return num_id, ilvl


class Numbering:
    def __init__(self, root: Optional[ET.Element], styles: Styles):
        self.styles = styles
        self.abstract: Dict[str, Dict[int, Dict[str, Any]]] = {}
        self.style_link: Dict[str, str] = {}
        self.nums: Dict[str, Dict[str, Any]] = {}
        if root is None:
            return
        for a in root.findall(W + "abstractNum"):
            aid = a.get(W + "abstractNumId") or ""
            levels: Dict[int, Dict[str, Any]] = {}
            for lv in a.findall(W + "lvl"):
                i = int(lv.get(W + "ilvl") or 0)
                levels[i] = self._level(lv)
            self.abstract[aid] = levels
            if val(a.find(W + "numStyleLink")):
                self.style_link[aid] = val(a.find(W + "numStyleLink")) or ""
        for n in root.findall(W + "num"):
            nid = n.get(W + "numId") or ""
            overrides: Dict[int, int] = {}
            for o in n.findall(W + "lvlOverride"):
                so = val(o.find(W + "startOverride"))
                if so is not None and so.lstrip("-").isdigit():
                    overrides[int(o.get(W + "ilvl") or 0)] = int(so)
            self.nums[nid] = {"abs": val(n.find(W + "abstractNumId")) or "", "overrides": overrides}

    @staticmethod
    def _level(lv: ET.Element) -> Dict[str, Any]:
        start = val(lv.find(W + "start"))
        restart = val(lv.find(W + "lvlRestart"))
        return {"start": int(start) if start and start.lstrip("-").isdigit() else 1, "fmt": val(lv.find(W + "numFmt")) or "decimal",
                "text": val(lv.find(W + "lvlText")) or "", "restart": int(restart) if restart and restart.isdigit() else None,
                "legal": on(lv.find(W + "isLgl")), "pstyle": val(lv.find(W + "pStyle"))}

    def _levels(self, abs_id: str, depth: int = 0) -> Dict[int, Dict[str, Any]]:
        levels = self.abstract.get(abs_id) or {}
        if not levels and abs_id in self.style_link and depth < 4:
            nid, _ = self.styles.numbering(self.style_link[abs_id])
            target = self.nums.get(nid or "")
            if target:
                return self._levels(target["abs"], depth + 1)
        return levels

    def resolve(self, style_id: Optional[str], direct: Optional[Tuple[Optional[str], Optional[str]]]) -> Tuple[Optional[str], int]:
        """The (numId, level) a paragraph is numbered with, from its own numPr (which wins, and "0" switches the list off) or its style's."""
        s_num, s_lvl = self.styles.numbering(style_id)
        d_num, d_lvl = direct if direct else (None, None)
        num_id = d_num if d_num is not None else s_num
        if num_id in (None, "0", ""):
            return None, 0
        lvl = d_lvl if d_lvl is not None else s_lvl
        if lvl is None:
            levels = self._levels(self.nums.get(num_id, {}).get("abs", ""))
            lvl = next((str(i) for i, l in levels.items() if l["pstyle"] and l["pstyle"] == style_id), "0")
        return num_id, min(int(lvl) if str(lvl).isdigit() else 0, MAX_LEVELS - 1)

    def new_state(self) -> Dict[str, Any]:
        return {"counters": {}, "seen": set(), "starts": {}}

    def label(self, state: Dict[str, Any], num_id: Optional[str], ilvl: int) -> Optional[str]:
        """This paragraph's list label, advancing the list's counters. None when the paragraph is not in a list."""
        num = self.nums.get(num_id or "")
        if not num:
            return None
        levels = self._levels(num["abs"])
        lvl = levels.get(ilvl)
        if lvl is None:
            return None
        counters: List[Optional[int]] = state["counters"].setdefault(num["abs"], [None] * MAX_LEVELS)
        if num_id not in state["seen"]:
            state["seen"].add(num_id)
            for l, s in num["overrides"].items():
                counters[l] = None
                state["starts"][(num["abs"], l)] = s
        if counters[ilvl] is None:
            counters[ilvl] = state["starts"].pop((num["abs"], ilvl), lvl["start"])
        else:
            counters[ilvl] += 1
        for deeper in range(ilvl + 1, MAX_LEVELS):
            r = levels.get(deeper, {}).get("restart")
            if r is None or ilvl <= r - 1:
                if r != 0:
                    counters[deeper] = None
        if lvl["fmt"] == "bullet":
            text = lvl["text"]
            return "".join(_BULLETS.get(c, c if ord(c) < 0xE000 else "•") for c in text) or "•"
        if lvl["fmt"] == "none":
            return ""
        out = lvl["text"]
        for n in range(MAX_LEVELS, 0, -1):
            token = f"%{n}"
            if token in out:
                ref = levels.get(n - 1) or lvl
                c = counters[n - 1] if counters[n - 1] is not None else ref["start"]
                out = out.replace(token, format_number(c, "decimal" if lvl["legal"] else ref["fmt"]))
        return out
