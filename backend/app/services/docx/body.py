"""
The content of one Word part (the document, a header, the footnotes): paragraphs and tables, with every tracked change kept.

A paragraph is a list of segments, each one stretch of text with its state:
    k  "same"   text that is in both the original and the final version
       "ins"    inserted by a person (in the final version only)
       "del"    deleted by a person (in the original only)
       "insdel" inserted by one person and then deleted by another (in neither version, but it was typed, and the reviewer saw it)
    c  the id of the change it belongs to (an entry of the change log), when it has one
    f  the id of a formatting change on it (bold, font...), when it has one
    h  1 when the text is hidden text

The original text is the segments of kind same and del; the final text is same and ins. Nothing is merged, guessed or dropped without
being counted: the characters the XML holds in w:t / w:delText must equal what was `emitted` plus what is listed in `dropped` (plus the
mc:Fallback copies, which repeat something read once); reading_check() at the bottom proves it.
"""
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Any, Dict, List, Optional, Set, Tuple

from app.services.docx import ooxml
from app.services.docx.numbering import Numbering, Styles
from app.services.docx.ooxml import A_NS, MC, R, W, W14, W16DU_NS, WP_NS, attr, local, on, val

M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
VML = "{urn:schemas-microsoft-com:vml}"
OFFICE = "{urn:schemas-microsoft-com:office:office}"
WP = "{%s}" % WP_NS
A = "{%s}" % A_NS

# Fields whose shown value is worked out by Word (a page number), not written by a person. Their cached result is left out of the text.
DERIVED_FIELDS = {"PAGE", "NUMPAGES", "SECTIONPAGES", "PAGEREF", "NUMWORDS", "NUMCHARS", "SECTION", "NUMPAGE"}

_SYMBOLS = {0xF0B7: "•", 0xF0A7: "▪", 0xF0D8: "➢", 0xF0FC: "✓", 0xF076: "❖", 0xF0A8: "◦", 0xF06E: "■", 0xF09F: "•", 0xF0B2: "◦",
            0xF0E0: "→", 0xF0E8: "→", 0xF0AE: "→", 0xF0DE: "⇒", 0xF0FB: "✗", 0xF0FE: "☑", 0xF071: "❑"}

CHANGE_ELEMENTS = {"ins", "del", "moveFrom", "moveTo", "rPrChange", "pPrChange", "tblPrChange", "trPrChange", "tcPrChange", "sectPrChange",
                   "tblGridChange", "cellIns", "cellDel", "cellMerge", "numberingChange", "tblPrExChange"}


class ChangeLog:
    """Every tracked change in a part, one entry per XML element (what Word's reviewing pane lists), in document order."""

    def __init__(self) -> None:
        self.items: List[Dict[str, Any]] = []
        self._by_elem: Dict[int, int] = {}

    def add(self, el: ET.Element, kind: str, part: str, block: Optional[str], **extra: Any) -> int:
        key = id(el)
        if key in self._by_elem:
            return self._by_elem[key]
        raw = el.get(W + "date")
        utc = el.get(f"{{{W16DU_NS}}}dateUtc")
        item = {"id": len(self.items), "kind": kind, "author": (el.get(W + "author") or "Unknown").strip() or "Unknown",
                "date": utc or raw, "date_is_utc": bool(utc), "rev": el.get(W + "id"), "tag": local(el.tag), "text": "", "block": block, "part": part,
                **extra}
        self.items.append(item)
        self._by_elem[key] = item["id"]
        return item["id"]

    def known(self, el: ET.Element) -> bool:
        return id(el) in self._by_elem


class State:
    """How the text being read is marked: its revision (kind and change id), a formatting change, hidden or not."""
    __slots__ = ("kind", "cid", "fmt", "hidden")

    def __init__(self, kind: Optional[str] = None, cid: Optional[int] = None, fmt: Optional[int] = None, hidden: bool = False):
        self.kind, self.cid, self.fmt, self.hidden = kind, cid, fmt, hidden

    def but(self, **kw: Any) -> "State":
        s = State(self.kind, self.cid, self.fmt, self.hidden)
        for k, v in kw.items():
            setattr(s, k, v)
        return s


PLAIN = State()


class BodyParser:
    def __init__(self, pkg: ooxml.Package, part: str, styles: Styles, numbering: Numbering, log: ChangeLog, prefix: str = "b"):
        self.pkg, self.part, self.styles, self.numbering, self.log, self.prefix = pkg, part, styles, numbering, log, prefix
        self.rels = pkg.rels(part)
        self.n = 0
        self.fields: List[Dict[str, Any]] = []
        self.open_comments: List[str] = []
        self.anchors: Dict[str, Dict[str, Any]] = {}
        self.move_names: Dict[str, List[str]] = {"from": [], "to": []}
        self.move_ranges: Dict[str, Tuple[str, str]] = {}
        self.last_move: Dict[str, Optional[str]] = {"from": None, "to": None}
        self.last_par: Optional[str] = None
        self.controls: List[Dict[str, Any]] = []             # form controls, in the order they begin (see _control)
        self.active: List[Dict[str, Any]] = []                # content controls whose content is being read now
        self.ctl_seq = 0
        self.emitted = 0
        self.dropped: Counter = Counter()
        self.skipped_fallback: List[ET.Element] = []
        self.symbols_unmapped = 0
        self.unreadable_images = 0

    # ---- containers --------------------------------------------------------------------------------------------------------

    def blocks(self, container: ET.Element) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for c in container:
            t = c.tag
            if t == W + "p":
                out.append(self.paragraph(c))
            elif t == W + "tbl":
                out.append(self.table(c))
            elif t == W + "sdt":
                out += self._sdt(c, PLAIN, None)
            elif t in (W + "customXml", W + "ins", W + "del", W + "moveFrom", W + "moveTo"):
                out += self.blocks(c)
            elif t == MC + "AlternateContent":
                out += self.blocks(self._choice(c))
            elif t.startswith(W) and self._marker(c, None):
                pass
        return out

    def _next_id(self) -> str:
        self.n += 1
        return f"{self.prefix}{self.n}"

    def _choice(self, alt: ET.Element) -> ET.Element:
        """mc:AlternateContent holds the same thing twice, for newer and older readers. Read the first choice, never both."""
        choice = alt.find(MC + "Choice")
        fallback = alt.find(MC + "Fallback")
        if choice is not None:
            if fallback is not None:
                self.skipped_fallback.append(fallback)
            return choice
        return fallback if fallback is not None else alt

    # ---- paragraphs --------------------------------------------------------------------------------------------------------

    def paragraph(self, p: ET.Element) -> Dict[str, Any]:
        bid = self._next_id()
        par: Dict[str, Any] = {"id": bid, "type": "p", "style": None, "label": None, "segments": [], "mark": None, "toc": False,
                               "changes": [], "comments": [], "links": [], "images": [], "notes": [], "textboxes": [], "objects": [],
                               "_numpr": None, "_outline": None, "_old": None, "_para_ids": [attr(p, "paraId", W14[1:-1])]}
        self.last_par = bid
        for cid in self.open_comments:           # a comment that began in an earlier paragraph covers this one too
            par["comments"].append(cid)
            self.anchors[cid]["start_block"] = self.anchors[cid]["start_block"] or bid
        ppr = p.find(W + "pPr")
        if ppr is not None:
            self._paragraph_properties(ppr, par)
        style = par["style"]
        if style and (style.upper().startswith("TOC") or (self.styles.name(style) or "").lower().startswith("toc")):
            par["toc"] = True
        if any(f["instr"].split()[:1] == ["TOC"] for f in self.fields):
            par["toc"] = True
        self._walk(p, PLAIN, par)
        for cid in par.get("_mark_changes", []):          # a moved paragraph mark is written before the range that names the move
            item = self.log.items[cid]
            if item["kind"] in ("move_from", "move_to") and not item.get("move"):
                item["move"] = self.last_move["from" if item["kind"] == "move_from" else "to"]
        # a change anywhere in the paragraph is listed on it once, in the order it appears
        seen: Set[int] = set(par["changes"])
        for s in par["segments"]:
            for key in ("c", "f"):
                if s.get(key) is not None and s[key] not in seen:
                    seen.add(s[key])
                    par["changes"].append(s[key])
        par["comments"] = list(dict.fromkeys(par["comments"]))
        return par

    def _paragraph_properties(self, ppr: ET.Element, par: Dict[str, Any]) -> None:
        bid = par["id"]
        par["style"] = val(ppr.find(W + "pStyle"))
        num = ppr.find(W + "numPr")
        if num is not None:
            par["_numpr"] = (val(num.find(W + "numId")), val(num.find(W + "ilvl")))
        ol = val(ppr.find(W + "outlineLvl"))
        par["_outline"] = int(ol) if ol is not None and ol.isdigit() else None
        mark_kinds: List[str] = []
        rpr = ppr.find(W + "rPr")
        if rpr is not None:
            for ch in rpr:
                n = local(ch.tag) if ch.tag.startswith(W) else ""
                if n in ("ins", "moveTo"):
                    par.setdefault("_mark_changes", []).append(self.log.add(ch, "para_ins" if n == "ins" else "move_to", self.part, bid, move=self._move_name("to") if n == "moveTo" else None))
                    mark_kinds.append("ins")
                elif n in ("del", "moveFrom"):
                    par.setdefault("_mark_changes", []).append(self.log.add(ch, "para_del" if n == "del" else "move_from", self.part, bid, move=self._move_name("from") if n == "moveFrom" else None))
                    mark_kinds.append("del")
                elif n == "rPrChange":
                    self.log.add(ch, "fmt", self.part, bid)
        par["mark"] = "insdel" if len(set(mark_kinds)) == 2 else (mark_kinds[0] if mark_kinds else None)
        par["changes"] += par.get("_mark_changes", [])
        ch = ppr.find(W + "pPrChange")
        if ch is not None:
            par["changes"].append(self.log.add(ch, "para_fmt", self.part, bid))
            old = ch.find(W + "pPr")
            if old is not None:
                onum = old.find(W + "numPr")
                oo = val(old.find(W + "outlineLvl"))
                par["_old"] = {"style": val(old.find(W + "pStyle")), "_numpr": (val(onum.find(W + "numId")), val(onum.find(W + "ilvl"))) if onum is not None else None,
                               "_outline": int(oo) if oo is not None and oo.isdigit() else None}
        sect = ppr.find(W + "sectPr")
        if sect is not None:
            for c in sect.iter():
                if c.tag == W + "sectPrChange":
                    self.log.add(c, "other", self.part, bid)

    # ---- inline content ----------------------------------------------------------------------------------------------------

    def _walk(self, node: ET.Element, st: State, par: Dict[str, Any]) -> None:
        for c in node:
            t = c.tag
            if t == W + "r":
                self._run(c, st, par)
            elif t in (W + "ins", W + "del", W + "moveFrom", W + "moveTo"):
                self._revision(c, local(t), st, par)
            elif t == W + "hyperlink":
                rid = c.get(R + "id")
                target = self.rels.get(rid or "", (None, None, None))[1] if rid else None
                link = {"target": target or ("#" + c.get(W + "anchor") if c.get(W + "anchor") else None)}
                if link["target"]:
                    par["links"].append(link)
                self._walk(c, st, par)
            elif t in (W + "smartTag", W + "customXml", W + "dir", W + "bdo", W + "ruby", W + "rubyBase"):
                self._walk(c, st, par)
            elif t == W + "sdt":
                self._sdt(c, st, par)
            elif t == W + "fldSimple":
                word = (c.get(W + "instr") or "").split()[:1]
                ctl = self._legacy(c.find(W + "ffData"), par) if c.find(W + "ffData") is not None else None
                self.fields.append({"phase": "result", "instr": c.get(W + "instr") or "", "hide": bool(word) and word[0].upper() in DERIVED_FIELDS, "ctl": ctl})
                self._walk(c, st, par)
                self.fields.pop()
                if ctl is not None:
                    self._finish_legacy(ctl, par)
            elif t == MC + "AlternateContent":
                self._walk(self._choice(c), st, par)
            elif t.startswith(M) and local(t) in ("oMath", "oMathPara"):
                text = "".join(x.text or "" for x in c.iter(M + "t"))
                self._emit(par, text, st, counted=False)
            elif t.startswith(W):
                self._marker(c, par)

    def _marker(self, c: ET.Element, par: Optional[Dict[str, Any]]) -> bool:
        """Range markers that carry no text: where a comment starts and ends, where a move starts and ends. True when `c` was one."""
        t = c.tag
        if t == W + "commentRangeStart":
            cid = c.get(W + "id") or ""
            self.open_comments.append(cid)
            self.anchors.setdefault(cid, {"start_block": None, "end_block": None, "segs": [], "point": False})
            if par is not None:
                self.anchors[cid]["start_block"] = self.anchors[cid]["start_block"] or par["id"]
                par["comments"].append(cid)
            return True
        if t == W + "commentRangeEnd":
            cid = c.get(W + "id") or ""
            if cid in self.open_comments:
                self.open_comments.remove(cid)
            a = self.anchors.setdefault(cid, {"start_block": None, "end_block": None, "segs": [], "point": False})
            a["end_block"] = par["id"] if par is not None else (self.last_par or a["end_block"])
            return True
        if t in (W + "moveFromRangeStart", W + "moveToRangeStart"):
            side = "from" if "From" in t else "to"
            name = c.get(W + "name") or ""
            self.move_ranges[c.get(W + "id") or ""] = (side, name)
            self.move_names[side].append(name)
            self.last_move[side] = name
            return True
        if t in (W + "moveFromRangeEnd", W + "moveToRangeEnd"):
            side, name = self.move_ranges.get(c.get(W + "id") or "", ("from" if "From" in t else "to", ""))
            if name in self.move_names[side]:
                self.move_names[side].remove(name)
            return True
        return t in (W + "bookmarkStart", W + "bookmarkEnd", W + "proofErr", W + "permStart", W + "permEnd")

    def _move_name(self, side: str) -> Optional[str]:
        return self.move_names[side][-1] if self.move_names[side] else None

    def _revision(self, c: ET.Element, name: str, st: State, par: Dict[str, Any]) -> None:
        seg_kind = "ins" if name in ("ins", "moveTo") else "del"
        kind = {"ins": "ins", "del": "del", "moveFrom": "move_from", "moveTo": "move_to"}[name]
        move = self._move_name("from") if name == "moveFrom" else self._move_name("to") if name == "moveTo" else None
        cid = self.log.add(c, kind, self.part, par["id"], **({"move": move} if move else {}))
        if st.kind == "ins" and seg_kind == "del":
            self.log.items[cid]["in_ins"] = st.cid
            new = st.but(kind="insdel", cid=cid)
        elif st.kind in ("del", "insdel"):
            new = st                       # whatever else was done to text that is already deleted, it stays deleted
        else:
            new = st.but(kind=seg_kind, cid=cid)
        self._walk(c, new, par)

    def _run(self, run: ET.Element, st: State, par: Dict[str, Any]) -> None:
        rpr = run.find(W + "rPr")
        if rpr is not None:
            ch = rpr.find(W + "rPrChange")
            if ch is not None:
                st = st.but(fmt=self.log.add(ch, "fmt", self.part, par["id"]))
            if on(rpr.find(W + "vanish")):
                st = st.but(hidden=True)
        self._run_items(run, st, par)

    def _run_items(self, node: ET.Element, st: State, par: Dict[str, Any]) -> None:
        for c in node:
            t = c.tag
            if t in (W + "t", W + "delText"):
                text = c.text or ""
                self._emit(par, text, st, counted=True)
            elif t in (W + "tab", W + "ptab"):
                self._emit(par, "\t", st, counted=False)
            elif t == W + "br":
                self._emit(par, "\f" if c.get(W + "type") in ("page", "column") else "\n", st, counted=False)
            elif t == W + "cr":
                self._emit(par, "\n", st, counted=False)
            elif t == W + "noBreakHyphen":
                self._emit(par, "-", st, counted=False)        # Word shows it as a hyphen that will not break a line; as text it is a hyphen (searchable, comparable)
            elif t == W + "sym":
                code = (c.get(W + "char") or "").strip()
                try:
                    cp = int(code, 16)
                except ValueError:
                    cp = 0
                ch = _SYMBOLS.get(cp) or (chr(cp) if cp and not 0xE000 <= cp <= 0xF8FF else "")
                if ch:
                    self._emit(par, ch, st, counted=False)
                else:
                    self.symbols_unmapped += 1
            elif t == W + "fldChar":
                self._field_char(c, par)
            elif t in (W + "instrText", W + "delInstrText"):
                text = c.text or ""
                if self.fields and self.fields[-1]["phase"] == "code":
                    self.fields[-1]["instr"] += text
            elif t == W + "commentReference":
                cid = c.get(W + "id") or ""
                a = self.anchors.setdefault(cid, {"start_block": None, "end_block": None, "segs": [], "point": True})
                a["ref_block"] = par["id"]
                par["comments"].append(cid)
            elif t in (W + "footnoteReference", W + "endnoteReference"):
                par["notes"].append({"kind": "footnote" if "foot" in t else "endnote", "id": c.get(W + "id")})
            elif t == W + "drawing":
                self._drawing(c, par)
            elif t in (W + "pict", W + "object"):
                self._pict(c, par)
            elif t == MC + "AlternateContent":
                self._run_items(self._choice(c), st, par)
            elif t in (MC + "Choice", MC + "Fallback"):
                self._run_items(c, st, par)

    def _field_char(self, c: ET.Element, par: Dict[str, Any]) -> None:
        kind = c.get(W + "fldCharType")
        if kind == "begin":
            ff = c.find(W + "ffData")
            self.fields.append({"phase": "code", "instr": "", "hide": False, "ctl": self._legacy(ff, par) if ff is not None else None})
        elif kind == "separate" and self.fields:
            f = self.fields[-1]
            f["phase"] = "result"
            word = f["instr"].split()[:1]
            f["hide"] = bool(word) and word[0].upper() in DERIVED_FIELDS
            if word and word[0].upper() == "TOC":
                par["toc"] = True
        elif kind == "end" and self.fields:
            f = self.fields.pop()
            if f.get("ctl") is not None:
                self._finish_legacy(f["ctl"], par)

    def _hidden_reason(self) -> Optional[str]:
        for f in self.fields:
            if f["phase"] == "code":
                return "field_code"
        for f in self.fields:
            if f["hide"]:
                return "derived_field"
        return None

    def _emit(self, par: Dict[str, Any], text: str, st: State, counted: bool) -> None:
        if not text:
            return
        reason = self._hidden_reason()
        if reason:
            if counted:
                self.dropped[reason] += len(text)
            return
        if counted:
            self.emitted += len(text)
        kind = st.kind or "same"
        segs = par["segments"]
        h = 1 if st.hidden else 0
        # Word writes one insertion as several (it starts a new one when the author, a second, or the formatting changes). When a change begins
        # exactly where another one ends, with no unchanged text between, it carries on the same edit: say so, so they can be read as one.
        if st.cid is not None and kind in ("ins", "del") and segs and segs[-1]["k"] in ("ins", "del") and segs[-1].get("c") not in (None, st.cid):
            self.log.items[st.cid].setdefault("joins", segs[-1]["c"])
        if segs and segs[-1]["k"] == kind and segs[-1].get("c") == st.cid and segs[-1].get("f") == st.fmt and segs[-1].get("h", 0) == h:
            segs[-1]["t"] += text
        else:
            seg: Dict[str, Any] = {"t": text, "k": kind}
            if st.cid is not None:
                seg["c"] = st.cid
            if st.fmt is not None:
                seg["f"] = st.fmt
            if h:
                seg["h"] = 1
            segs.append(seg)
        if st.cid is not None and kind != "same":
            self.log.items[st.cid]["text"] += text
        if st.fmt is not None:
            self.log.items[st.fmt]["text"] += text
        for cid in self.open_comments:
            self.anchors[cid]["segs"].append((text, kind))
        if kind in ("same", "ins"):                           # what a control shows is the final text between its ends
            for ctl in self.active:
                ctl["_text"] += text
            for f in self.fields:
                if f.get("ctl") is not None and f["phase"] == "result":
                    f["ctl"]["_text"] += text

    # ---- form controls -----------------------------------------------------------------------------------------------------

    @staticmethod
    def _typed(par: Optional[Dict[str, Any]]) -> int:
        return sum(len(x["t"]) for x in par["segments"] if x["k"] in ("same", "ins")) if par is not None else 0

    def _control(self, sdt: ET.Element, par: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """A content control (w:sdt) that is a form control: text, drop-down, combo box, date, check box or picture. A control that only wraps
        content (a cover page, the table of contents, a plain wrapper with no name) is not a field."""
        pr = sdt.find(W + "sdtPr")
        if pr is None or pr.find(W + "docPartObj") is not None or pr.find(W + "docPartList") is not None:
            return None
        alias, tag = val(pr.find(W + "alias")), val(pr.find(W + "tag"))
        kind: Optional[str] = None
        options: List[Dict[str, str]] = []
        checked: Optional[bool] = None
        date: Optional[str] = None
        cb = pr.find(W14 + "checkbox")
        if cb is not None:
            kind = "checkbox"
            ch = cb.find(W14 + "checked")
            checked = ch is not None and (ch.get(W14 + "val") or "1").lower() in ("1", "true", "on")
        elif pr.find(W + "dropDownList") is not None or pr.find(W + "comboBox") is not None:
            box = pr.find(W + "dropDownList") if pr.find(W + "dropDownList") is not None else pr.find(W + "comboBox")
            kind = "dropdown" if box.tag == W + "dropDownList" else "combo"
            options = [{"label": i.get(W + "displayText") or i.get(W + "value") or "", "value": i.get(W + "value") or i.get(W + "displayText") or ""} for i in box.findall(W + "listItem")]
            options = [o for o in options if o["label"] or o["value"]]
        elif pr.find(W + "date") is not None:
            kind = "date"
            date = pr.find(W + "date").get(W + "fullDate")
        elif pr.find(W + "text") is not None:
            kind = "text"
        elif pr.find(W + "picture") is not None:
            kind = "picture"
        elif pr.find(W + "richText") is not None or alias or tag or pr.find(W + "placeholder") is not None:
            kind = "richtext"
        if kind is None:
            return None
        self.ctl_seq += 1
        lock = val(pr.find(W + "lock"))
        ctl = {"seq": self.ctl_seq, "kind": kind, "name": alias or tag, "alias": alias, "tag": tag, "options": options, "checked": checked, "date": date,
               "placeholder_shown": pr.find(W + "showingPlcHdr") is not None, "locked": lock in ("sdtLocked", "sdtContentLocked", "contentLocked"),
               "block": par["id"] if par is not None else f"{self.prefix}{self.n + 1}", "start": self._typed(par), "_text": "", "source": "content_control"}
        return ctl

    def _sdt(self, sdt: ET.Element, st: State, par: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Read a content control's content (blocks when it stands between paragraphs, inline when it is inside one), noting it if it is a form control."""
        content = sdt.find(W + "sdtContent")
        if content is None:
            return []
        ctl = self._control(sdt, par)
        if ctl is not None:
            self.active.append(ctl)
        out: List[Dict[str, Any]] = []
        try:
            if par is None:
                out = self.blocks(content)
            else:
                self._walk(content, st, par)
        finally:
            if ctl is not None:
                self.active.pop()
        if ctl is not None:
            ctl["end"] = self._typed(par) if par is not None else None
            if par is None and out:
                ctl["block"] = out[0]["id"]
                ctl["container"] = any(b["type"] == "table" for b in out)          # a control around a whole table holds the table, not a value: its cells are the values
            self._close(ctl)
        return out

    def _close(self, ctl: Dict[str, Any]) -> None:
        text = ctl.pop("_text").replace("\f", "").strip()
        if ctl["kind"] == "checkbox":
            text = ""
            if ctl["checked"] is None:
                ctl["checked"] = False
        if ctl["placeholder_shown"] and ctl["kind"] != "checkbox":
            ctl["placeholder"], text = text, ""
        if ctl["kind"] in ("dropdown", "combo") and text:
            hit = next((o for o in ctl["options"] if o["label"] == text), None)
            ctl["selected"] = hit["value"] if hit else text
        ctl["value"] = text or None
        self.controls.append(ctl)

    def _legacy(self, ff: ET.Element, par: Dict[str, Any]) -> Dict[str, Any]:
        """A legacy form field (the kind made with the Forms toolbar): text input, check box or drop-down list, from its ffData."""
        self.ctl_seq += 1
        ctl: Dict[str, Any] = {"seq": self.ctl_seq, "name": val(ff.find(W + "name")), "alias": None, "tag": None, "options": [], "checked": None, "date": None, "placeholder_shown": False,
                               "locked": False, "block": par["id"], "start": self._typed(par), "_text": "", "source": "form_field", "kind": "legacy_text"}
        cb, dd, ti = ff.find(W + "checkBox"), ff.find(W + "ddList"), ff.find(W + "textInput")
        if cb is not None:
            ctl["kind"] = "checkbox"
            on_ = cb.find(W + "checked")
            default = cb.find(W + "default")
            ctl["checked"] = (on_ is not None and (on_.get(W + "val") or "1").lower() not in ("0", "false")) if on_ is not None else (default is not None and (default.get(W + "val") or "1").lower() not in ("0", "false"))
        elif dd is not None:
            ctl["kind"] = "dropdown"
            ctl["options"] = [{"label": e.get(W + "val") or "", "value": e.get(W + "val") or ""} for e in dd.findall(W + "listEntry")]
            res = val(dd.find(W + "result"))
            if res is not None and res.isdigit() and int(res) < len(ctl["options"]):
                ctl["selected"] = ctl["options"][int(res)]["value"]
        elif ti is not None:
            ctl["default"] = val(ti.find(W + "default"))
            ctl["text_type"] = val(ti.find(W + "type"))
            ml = val(ti.find(W + "maxLength"))
            ctl["max_length"] = int(ml) if ml and ml.isdigit() else None
        return ctl

    def _finish_legacy(self, ctl: Dict[str, Any], par: Dict[str, Any]) -> None:
        ctl["end"] = self._typed(par)
        text = ctl.pop("_text").replace("\f", "").strip()
        if ctl["kind"] == "checkbox":
            text = ""
        if text and set(text) <= set("_ \u00a0\u2002\u2003"):          # an empty text field shows its blank: a run of spaces or underscores
            text = ""
        if ctl["kind"] == "dropdown" and text:
            ctl.setdefault("selected", text)
        ctl["value"] = text or None
        self.controls.append(ctl)

    def _drawing(self, d: ET.Element, par: Dict[str, Any]) -> None:
        info = d.find(f".//{WP}docPr")
        blip = d.find(f".//{A}blip")
        target = None
        if blip is not None:
            rid = blip.get(R + "embed") or blip.get(R + "link")
            target = self.rels.get(rid or "", (None, None, None))[1]
        if target:
            par["images"].append({"name": info.get("name") if info is not None else None,
                                  "alt": (info.get("descr") or info.get("title")) if info is not None else None,
                                  "file": target.rsplit("/", 1)[-1], "part": target})
        self._textboxes(d, par)

    def _pict(self, p: ET.Element, par: Dict[str, Any]) -> None:
        img = p.find(f".//{VML}imagedata")
        if img is not None:
            rid = img.get(R + "id")
            target = self.rels.get(rid or "", (None, None, None))[1]
            if target:
                par["images"].append({"name": None, "alt": img.get(OFFICE + "title"), "file": target.rsplit("/", 1)[-1], "part": target})
        ole = p.find(f".//{OFFICE}OLEObject")
        if ole is not None:
            rid = ole.get(R + "id")
            target = self.rels.get(rid or "", (None, None, None))[1]
            par["objects"].append({"progid": ole.get("ProgID"), "file": target.rsplit("/", 1)[-1] if target else None})
        self._textboxes(p, par)

    def _textboxes(self, node: ET.Element, par: Dict[str, Any]) -> None:
        def top_level(e: ET.Element):
            for ch in e:
                if ch.tag == W + "txbxContent":
                    yield ch
                elif ch.tag != MC + "Fallback":
                    yield from top_level(ch)
        for box in top_level(node):
            par["textboxes"].append(self.blocks(box))

    # ---- tables ------------------------------------------------------------------------------------------------------------

    def table(self, tbl: ET.Element) -> Dict[str, Any]:
        bid = self._next_id()
        out: Dict[str, Any] = {"id": bid, "type": "table", "rows": [], "changes": [], "comments": []}
        pr = tbl.find(W + "tblPr")
        if pr is not None and pr.find(W + "tblPrChange") is not None:
            out["changes"].append(self.log.add(pr.find(W + "tblPrChange"), "table_fmt", self.part, bid))
        grid = tbl.find(W + "tblGrid")
        if grid is not None:
            for ch in grid:
                if ch.tag == W + "tblGridChange":
                    out["changes"].append(self.log.add(ch, "table_fmt", self.part, bid))
            out["grid"] = len(grid.findall(W + "gridCol"))
        for tr in _through_controls(tbl, "tr"):                    # a repeating section wraps its rows in w:sdt
            out["rows"].append(self._row(tr, bid))
        self._spans(out)
        return out

    def _row(self, tr: ET.Element, table_id: str) -> Dict[str, Any]:
        row: Dict[str, Any] = {"status": None, "changes": [], "cells": [], "header": False}
        pr = tr.find(W + "trPr")
        before = 0
        if pr is not None:
            kinds = []
            for ch in pr:
                n = local(ch.tag) if ch.tag.startswith(W) else ""
                if n == "ins":
                    row["changes"].append(self.log.add(ch, "row_ins", self.part, table_id))
                    kinds.append("ins")
                elif n == "del":
                    row["changes"].append(self.log.add(ch, "row_del", self.part, table_id))
                    kinds.append("del")
                elif n == "trPrChange":
                    row["changes"].append(self.log.add(ch, "row_fmt", self.part, table_id))
                elif n == "gridBefore":
                    before = int(val(ch) or 0) if (val(ch) or "0").isdigit() else 0
                elif n == "tblHeader":
                    row["header"] = on(ch)
            row["status"] = "insdel" if len(set(kinds)) == 2 else (kinds[0] if kinds else None)
        ex = tr.find(W + "tblPrEx")
        if ex is not None and ex.find(W + "tblPrExChange") is not None:
            row["changes"].append(self.log.add(ex.find(W + "tblPrExChange"), "row_fmt", self.part, table_id))
        col = before
        for tc in _through_controls(tr, "tc"):                     # a cell can sit in a content control too
            cell: Dict[str, Any] = {"col": col, "colspan": 1, "rowspan": 1, "vmerge": None, "status": None, "changes": [], "blocks": []}
            cpr = tc.find(W + "tcPr")
            if cpr is not None:
                span = val(cpr.find(W + "gridSpan"))
                if span and span.isdigit():
                    cell["colspan"] = max(1, int(span))
                vm = cpr.find(W + "vMerge")
                if vm is not None:
                    cell["vmerge"] = "restart" if val(vm) == "restart" else "continue"
                for ch in cpr:
                    n = local(ch.tag) if ch.tag.startswith(W) else ""
                    if n == "tcPrChange":
                        cell["changes"].append(self.log.add(ch, "cell_fmt", self.part, table_id))
                    elif n in ("cellIns", "cellDel", "cellMerge"):
                        cell["changes"].append(self.log.add(ch, {"cellIns": "cell_ins", "cellDel": "cell_del", "cellMerge": "cell_merge"}[n], self.part, table_id))
                        if n != "cellMerge":
                            cell["status"] = "ins" if n == "cellIns" else "del"
            cell["blocks"] = self.blocks(tc)
            col += cell["colspan"]
            row["cells"].append(cell)
        return row

    @staticmethod
    def _spans(table: Dict[str, Any]) -> None:
        """A cell that continues the one above it (vMerge) is part of that cell: the cell above gets its height."""
        rows = table["rows"]
        for r, row in enumerate(rows):
            for cell in row["cells"]:
                if cell["vmerge"] != "restart":
                    continue
                span = 1
                for below in rows[r + 1:]:
                    nxt = next((c for c in below["cells"] if c["col"] == cell["col"]), None)
                    if nxt is None or nxt["vmerge"] != "continue":
                        break
                    span += 1
                cell["rowspan"] = span


def _through_controls(parent: ET.Element, name: str):
    """The `name` children of `parent`, in order, including those inside content controls (w:sdt / w:sdtContent) that wrap rows or cells."""
    for ch in parent:
        if ch.tag == W + name:
            yield ch
        elif ch.tag == W + "sdt":
            content = ch.find(W + "sdtContent")
            if content is not None:
                yield from _through_controls(content, name)


def reading_check(root: ET.Element, parser: BodyParser) -> Dict[str, Any]:
    """Prove the reading is complete. Every character the XML holds in w:t / w:delText was either put in a paragraph, or left out for a
    stated reason, or sat in an mc:Fallback copy of something read once; and every tracked-change element was entered in the log."""
    chars_xml = sum(len(e.text or "") for tag in ("t", "delText") for e in root.iter(W + tag))
    fallback = sum(len(e.text or "") for fb in parser.skipped_fallback for tag in ("t", "delText") for e in fb.iter(W + tag))
    accounted = parser.emitted + sum(parser.dropped.values()) + fallback
    skipped_ids = {id(x) for fb in parser.skipped_fallback for x in fb.iter()}
    # what a *PrChange holds is the properties from BEFORE the change: markup inside it is history, not a change made now
    for e in root.iter():
        if e.tag.startswith(W) and local(e.tag).endswith("PrChange"):
            skipped_ids.update(id(x) for x in e.iter() if x is not e)
    elements = [e for e in root.iter() if e.tag.startswith(W) and local(e.tag) in CHANGE_ELEMENTS and id(e) not in skipped_ids]
    missing = [e for e in elements if not parser.log.known(e)]
    return {"chars_in_xml": chars_xml, "chars_emitted": parser.emitted, "chars_dropped": dict(parser.dropped), "chars_in_fallback_copies": fallback,
            "chars_unaccounted": chars_xml - accounted, "change_elements": len(elements), "change_elements_missing": len(missing),
            "symbols_unmapped": parser.symbols_unmapped}
