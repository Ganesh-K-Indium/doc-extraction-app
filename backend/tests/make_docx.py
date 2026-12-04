"""Build small Word files for tests: a body written as WordprocessingML, plus optional comments, numbering and styles. The expected answer
for each construct is known exactly, which is what lets the tests be strict."""
import io
import zipfile

NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" '
      'xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml" '
      'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
      'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:w16du="http://schemas.microsoft.com/office/word/2023/wordml/word16du"')

CONTENT_TYPES = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                 '<Default Extension="xml" ContentType="application/xml"/><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                 '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

STYLES = ('<w:styles %s><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style>'
          '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Heading1"/><w:pPr><w:outlineLvl w:val="1"/></w:pPr></w:style>'
          '<w:style w:type="paragraph" w:styleId="TOC1"><w:name w:val="toc 1"/></w:style>'
          '<w:style w:type="paragraph" w:styleId="Clause"><w:name w:val="Clause"/><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr></w:style></w:styles>') % NS

NUMBERING = ('<w:numbering %s><w:abstractNum w:abstractNumId="0">'
             '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%%1."/></w:lvl>'
             '<w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="lowerLetter"/><w:lvlText w:val="(%%2)"/></w:lvl>'
             '<w:lvl w:ilvl="2"><w:start w:val="1"/><w:numFmt w:val="lowerRoman"/><w:lvlText w:val="%%1.%%2.%%3"/></w:lvl></w:abstractNum>'
             '<w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="&#xF0B7;"/></w:lvl></w:abstractNum>'
             '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num><w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>'
             '<w:num w:numId="3"><w:abstractNumId w:val="0"/><w:lvlOverride w:ilvl="0"><w:startOverride w:val="5"/></w:lvlOverride></w:num></w:numbering>') % NS


def A(who="Ann", when="2026-01-02T10:00:00Z", i=1) -> str:
    return f'w:id="{i}" w:author="{who}" w:date="{when}"'


def run(text: str, rpr: str = "") -> str:
    return f'<w:r>{"<w:rPr>" + rpr + "</w:rPr>" if rpr else ""}<w:t xml:space="preserve">{text}</w:t></w:r>'


def ins(text: str, i=1, who="Ann", when="2026-01-02T10:00:00Z") -> str:
    return f'<w:ins {A(who, when, i)}>{run(text)}</w:ins>'


def dele(text: str, i=1, who="Ann", when="2026-01-02T10:00:00Z") -> str:
    return f'<w:del {A(who, when, i)}><w:r><w:delText xml:space="preserve">{text}</w:delText></w:r></w:del>'


def para(*content: str, style: str = "", ppr: str = "", mark: str = "") -> str:
    p = (f'<w:pStyle w:val="{style}"/>' if style else "") + ppr + (f"<w:rPr>{mark}</w:rPr>" if mark else "")
    return f'<w:p>{"<w:pPr>" + p + "</w:pPr>" if p else ""}{"".join(content)}</w:p>'


def comment(cid: int, text: str, who="Bea", para_id="", initials="B") -> str:
    pid = f' w14:paraId="{para_id}"' if para_id else ""
    return f'<w:comment w:id="{cid}" w:author="{who}" w:initials="{initials}" w:date="2026-02-01T09:00:00Z"><w:p{pid}><w:r><w:t>{text}</w:t></w:r></w:p></w:comment>'


def png(width: int, height: int, colour=(200, 30, 30, 255)) -> bytes:
    """A real PNG of one colour (transparent where the alpha is 0)."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA", (width, height), colour).save(buf, "PNG")
    return buf.getvalue()


def picture(rid: str, alt: str = "", name: str = "Picture 1") -> str:
    """A run holding a picture whose file is the relationship `rid` (see build(images=...))."""
    return (f'<w:r><w:drawing><wp:inline><wp:docPr id="1" name="{name}" descr="{alt}"/><a:graphic><a:graphicData><pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<pic:blipFill><a:blip r:embed="{rid}"/></pic:blipFill></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')


def build(body: str, comments: str = "", extended: str = "", styles: bool = True, numbering: bool = True, extra: dict = None, images: dict = None) -> bytes:
    """A .docx as bytes. `comments` is a list of w:comment elements; `extended` is a list of w15:commentEx elements."""
    parts = {"[Content_Types].xml": CONTENT_TYPES,
             "_rels/.rels": f'<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="word/document.xml"/></Relationships>',
             "word/document.xml": f'<?xml version="1.0" encoding="UTF-8"?><w:document {NS}><w:body>{body}</w:body></w:document>'}
    rels = []
    if styles:
        parts["word/styles.xml"] = STYLES
        rels.append(("rIdS", "styles", "styles.xml"))
    if numbering:
        parts["word/numbering.xml"] = NUMBERING
        rels.append(("rIdN", "numbering", "numbering.xml"))
    if comments:
        parts["word/comments.xml"] = f"<w:comments {NS}>{comments}</w:comments>"
        rels.append(("rIdC", "comments", "comments.xml"))
    if extended:
        parts["word/commentsExtended.xml"] = f"<w15:commentsEx {NS}>{extended}</w15:commentsEx>"
        rels.append(("rIdE", "commentsExtended", "commentsExtended.xml"))
    for k, v in (extra or {}).items():
        parts[k] = v
    for rid, (filename, data) in (images or {}).items():             # {"rIdImg1": ("logo.png", bytes)}
        parts[f"word/media/{filename}"] = data
        rels.append((rid, "image", f"media/{filename}"))
    parts["word/_rels/document.xml.rels"] = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                             + "".join(f'<Relationship Id="{i}" Type="{REL}/{t}" Target="{target}"/>' for i, t, target in rels) + "</Relationships>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return buf.getvalue()


def write(path, *args, **kw):
    path.write_bytes(build(*args, **kw))
    return str(path)


# ---- forms ------------------------------------------------------------------------------------------------------------------------

def sdt(kind: str, content: str, alias: str = "", tag: str = "", extra: str = "", placeholder: bool = False, inline: bool = True, lock: str = "") -> str:
    """A content control. `kind` is text, dropdown, combo, date, checkbox, picture or rich; `extra` is the kind's own element content."""
    inner = {"text": "<w:text/>", "dropdown": f"<w:dropDownList>{extra}</w:dropDownList>", "combo": f"<w:comboBox>{extra}</w:comboBox>", "date": f'<w:date w:fullDate="{extra}"><w:dateFormat w:val="d MMM yyyy"/></w:date>',
             "checkbox": f'<w14:checkbox><w14:checked w14:val="{extra or 0}"/></w14:checkbox>', "picture": "<w:picture/>", "rich": "<w:richText/>"}[kind]
    pr = (f'<w:alias w:val="{alias}"/>' if alias else "") + (f'<w:tag w:val="{tag}"/>' if tag else "") + (f'<w:lock w:val="{lock}"/>' if lock else "") + ("<w:showingPlcHdr/>" if placeholder else "") + inner
    body = run(content) if inline else para(run(content))
    return f"<w:sdt><w:sdtPr>{pr}</w:sdtPr><w:sdtContent>{body}</w:sdtContent></w:sdt>"


def items(*labels: str) -> str:
    return "".join(f'<w:listItem w:displayText="{l}" w:value="{l.lower()}"/>' for l in labels)


def legacy_text(name: str, value: str = "") -> str:
    return (f'<w:r><w:fldChar w:fldCharType="begin"><w:ffData><w:name w:val="{name}"/><w:enabled/><w:textInput/></w:ffData></w:fldChar></w:r>'
            '<w:r><w:instrText xml:space="preserve"> FORMTEXT </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f'{run(value or "   ")}<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def legacy_check(name: str, checked: bool) -> str:
    return (f'<w:r><w:fldChar w:fldCharType="begin"><w:ffData><w:name w:val="{name}"/><w:checkBox><w:default w:val="0"/>{"<w:checked/>" if checked else ""}</w:checkBox></w:ffData></w:fldChar></w:r>'
            '<w:r><w:instrText xml:space="preserve"> FORMCHECKBOX </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>')


def legacy_drop(name: str, entries: list, result: int) -> str:
    lst = "".join(f'<w:listEntry w:val="{e}"/>' for e in entries)
    return (f'<w:r><w:fldChar w:fldCharType="begin"><w:ffData><w:name w:val="{name}"/><w:ddList><w:result w:val="{result}"/>{lst}</w:ddList></w:ffData></w:fldChar></w:r>'
            '<w:r><w:instrText xml:space="preserve"> FORMDROPDOWN </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f'{run(entries[result])}<w:r><w:fldChar w:fldCharType="end"/></w:r>')
