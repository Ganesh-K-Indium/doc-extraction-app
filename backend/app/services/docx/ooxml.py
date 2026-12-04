"""The Word package: a zip of XML parts. Reading it safely and finding the parts by relationship, not by assumed name."""
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from typing import Dict, Optional, Tuple

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
W15_NS = "http://schemas.microsoft.com/office/word/2012/wordml"
W16CID_NS = "http://schemas.microsoft.com/office/word/2016/wordml/cid"
W16CEX_NS = "http://schemas.microsoft.com/office/word/2018/wordml/cex"
W16DU_NS = "http://schemas.microsoft.com/office/word/2023/wordml/word16du"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

W = "{%s}" % W_NS
R = "{%s}" % R_NS
MC = "{%s}" % MC_NS
W14 = "{%s}" % W14_NS
W15 = "{%s}" % W15_NS

MAX_PART_BYTES = 256 * 1024 * 1024        # one part, uncompressed
MAX_TOTAL_BYTES = 1024 * 1024 * 1024      # every part, uncompressed
MAX_PARTS = 5000
MAX_RATIO = 400                           # uncompressed / compressed, for one part: beyond this it is a zip bomb, not a document

_DTD = re.compile(rb"<!(DOCTYPE|ENTITY)", re.I)


class DocxError(Exception):
    """The file is not a Word document this reader can open. The message is shown to the person who uploaded it."""


def attr(e: ET.Element, name: str, ns: str = W) -> Optional[str]:
    return e.get(f"{{{ns}}}{name}") if ns else e.get(name)


def val(e: Optional[ET.Element]) -> Optional[str]:
    """w:val of an element, or None when the element or the attribute is missing."""
    return None if e is None else e.get(W + "val")


def on(e: Optional[ET.Element]) -> bool:
    """An on/off property (w:b, w:vanish): present means on unless it says false, 0 or off."""
    return e is not None and (e.get(W + "val") or "true").lower() not in ("0", "false", "off")


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class Package:
    def __init__(self, path: str):
        try:
            self.zip = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError):
            raise DocxError("This is not a Word (.docx) file, or it is damaged. A password-protected file cannot be read: remove the password in Word and upload it again.")
        infos = self.zip.infolist()
        if len(infos) > MAX_PARTS or sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
            raise DocxError("This Word file is too large to read safely.")
        for i in infos:
            if i.file_size > MAX_PART_BYTES or (i.compress_size and i.file_size / i.compress_size > MAX_RATIO and i.file_size > 1_000_000):
                raise DocxError("This Word file is built in a way that cannot be read safely.")
        self.names = {i.filename for i in infos}
        self._rels: Dict[str, Dict[str, Tuple[str, str, str]]] = {}
        self.main = self._main_part()

    def _main_part(self) -> str:
        rels = self.rels("")
        for rid, (typ, target, _mode) in rels.items():
            if typ.endswith("/officeDocument"):
                return target
        if "word/document.xml" in self.names:
            return "word/document.xml"
        raise DocxError("This file has no Word document inside it. Is it a .docx?")

    def has(self, name: str) -> bool:
        return name in self.names

    def read(self, name: str) -> bytes:
        try:
            return self.zip.read(name)
        except KeyError:
            raise DocxError(f"The Word file is missing its part {name}.")

    def xml(self, name: str) -> Optional[ET.Element]:
        """A part as an element tree, or None when the file does not have it. Documents that declare a DTD or entities are refused."""
        if name not in self.names:
            return None
        data = self.read(name)
        if _DTD.search(data[:4096]):
            raise DocxError("This Word file contains instructions that are not allowed.")
        try:
            return ET.fromstring(data)
        except ET.ParseError:
            raise DocxError(f"The Word file's part {name} is damaged.")

    def rels(self, part: str) -> Dict[str, Tuple[str, str, str]]:
        """Relationship id -> (type, target path inside the package or the external address, mode) for one part ('' is the package)."""
        if part in self._rels:
            return self._rels[part]
        folder, base = posixpath.split(part)
        rel_name = posixpath.join(folder, "_rels", base + ".rels") if part else "_rels/.rels"
        out: Dict[str, Tuple[str, str, str]] = {}
        root = self.xml(rel_name)
        if root is not None:
            for r in root:
                target, mode = r.get("Target") or "", r.get("TargetMode") or "Internal"
                if mode != "External":
                    target = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
                out[r.get("Id") or ""] = (r.get("Type") or "", target, mode)
        self._rels[part] = out
        return out

    def related(self, part: str, suffix: str) -> Optional[str]:
        """The first part related to `part` by a relationship whose type ends with `suffix` (e.g. "/comments"), when it exists."""
        for typ, target, mode in self.rels(part).values():
            if typ.endswith(suffix) and mode != "External" and target in self.names:
                return target
        return None

    def related_all(self, part: str, suffix: str):
        return [(rid, t) for rid, (typ, t, mode) in self.rels(part).items() if typ.endswith(suffix) and mode != "External" and t in self.names]
