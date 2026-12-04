"""Forms in Word documents: content controls, legacy form fields, check boxes, fill-in lines and label cells, through templates, validation and correction."""
import pytest

from app.services.docx import extract, forms as forms_mod, outputs, views
from tests.make_docx import comment, dele, ins, items, legacy_check, legacy_drop, legacy_text, para, run, sdt, write


def read(tmp_path, body, choice="discover", **kw):
    return extract.process(write(tmp_path / "f.docx", body, **kw), template_choice=choice, name="Form")


def fields(r):
    return r["forms"][0]["fields"] if r["forms"] else {}


def cell(table_cells):
    return "<w:tc>" + "".join(table_cells) + "</w:tc>"


def table(*rows):
    return "<w:tbl><w:tblGrid/>" + "".join("<w:tr>" + "".join(cell([para(*(c if isinstance(c, tuple) else (run(c),)))]) for c in row) + "</w:tr>" for row in rows) + "</w:tbl>"


# ---- content controls ---------------------------------------------------------------------------------------------------------------

def test_every_kind_of_content_control_becomes_a_typed_field(tmp_path):
    body = (para(run("Full name: "), sdt("text", "Ada Lovelace", alias="Full name"))
            + para(run("Plan: "), sdt("dropdown", "Gold", alias="Plan", extra=items("Bronze", "Silver", "Gold")))
            + para(run("Start: "), sdt("date", "1 Jan 2027", alias="Start date", extra="2027-01-01T00:00:00Z"))
            + para(sdt("checkbox", "☒", alias="", extra="1"), run(" I agree to the terms"))
            + para(run("Notes: "), sdt("text", "Click here to enter text.", alias="Notes", placeholder=True)))
    r = read(tmp_path, body)
    f = fields(r)
    assert [c["label"] for c in f.values()] == ["Full name", "Plan", "Start date", "I agree to the terms", "Notes"]
    name, plan, start, agree, notes = f.values()
    assert (name["value"], name["type"], name["status"], name["method"]) == ("Ada Lovelace", "text", "agreed", "content-control")
    assert (plan["value"], plan["type"], plan["options"]) == ("Gold", "enum", ["Bronze", "Silver", "Gold"])
    assert (start["value"], start["type"], start["iso"]) == ("1 Jan 2027", "date", "2027-01-01T00:00:00Z")
    assert (agree["value"], agree["type"]) == (True, "checkbox")
    assert notes["value"] is None and notes["status"] == "empty" and "not filled in" in notes["reason"]
    assert [v["rule"] for v in r["validation"]] == ["unfilled_field"] and r["stats"]["unfilled_fields"] == 1
    assert r["audit"]["ok"] and r["stats"]["form_fields"] == 5


def test_a_dropdown_shows_the_label_and_keeps_the_stored_value(tmp_path):
    drop = sdt("dropdown", "Premium", alias="Tier", extra='<w:listItem w:displayText="Premium" w:value="P"/><w:listItem w:displayText="Basic" w:value="B"/>')
    c = list(fields(read(tmp_path, para(drop, run("")) + para(sdt("text", "x", alias="Other")))).values())[0]
    assert c["value"] == "Premium" and c["options"] == ["Premium", "Basic"]


def test_a_control_without_a_title_is_named_by_the_text_before_it_or_the_cell_beside_it(tmp_path):
    body = (para(run("Please give your date of birth: "), sdt("text", "2 Feb 1990"))
            + table(["Employer", (sdt("text", "ACME", inline=True),)], ["Address", (sdt("text", "1 Road St"),)]))
    labels = [c["label"] for c in fields(read(tmp_path, body)).values()]
    assert labels == ["Please give your date of birth", "Employer", "Address"]


def test_a_content_control_that_only_wraps_content_is_not_a_field(tmp_path):
    body = para(run("A heading")) + "<w:sdt><w:sdtPr><w:docPartObj><w:docPartGallery w:val=\"Table of Contents\"/></w:docPartObj></w:sdtPr><w:sdtContent>" + para(run("Contents")) + "</w:sdtContent></w:sdt>" \
        + "<w:sdt><w:sdtPr/><w:sdtContent>" + para(run("plain wrapper")) + "</w:sdtContent></w:sdt>"
    r = read(tmp_path, body)
    assert r["forms"] == [] and r["controls"] == []


def test_block_level_controls_are_read_too(tmp_path):
    body = para(run("Comments")) + sdt("rich", "All good here.", alias="Comments", inline=False)
    c = list(fields(read(tmp_path, body)).values())[0]
    assert (c["label"], c["value"]) == ("Comments", "All good here.")


def test_the_final_value_is_what_a_control_shows_after_tracked_changes(tmp_path):
    body = para(run("Fee: "), f'<w:sdt><w:sdtPr><w:alias w:val="Fee"/><w:text/></w:sdtPr><w:sdtContent>{dele("$10", 1)}{ins("$20", 2)}</w:sdtContent></w:sdt>') + para(sdt("text", "x", alias="Other"))
    assert fields(read(tmp_path, body))["fee"]["value"] == "$20"


# ---- legacy form fields and glyphs ---------------------------------------------------------------------------------------------------

def test_legacy_form_fields(tmp_path):
    body = (para(run("Surname: "), legacy_text("surname", "Smith")) + para(run("Member? "), legacy_check("member", True)) + para(run("Smoker? "), legacy_check("smoker", False))
            + para(run("Coverage: "), legacy_drop("coverage", ["Single", "Family"], 1)) + para(run("Phone: "), legacy_text("phone")))
    f = fields(read(tmp_path, body))
    got = {c["control"]["name"]: c for c in f.values()}
    assert got["surname"]["value"] == "Smith" and got["surname"]["method"] == "form-field"
    assert got["member"]["value"] is True and got["smoker"]["value"] is False and got["member"]["type"] == "checkbox"
    assert got["coverage"]["value"] == "Family" and got["coverage"]["options"] == ["Single", "Family"]
    assert got["phone"]["value"] is None and got["phone"]["status"] == "empty"          # a field that still shows its blank is not filled in


def test_check_box_glyphs_in_text_are_fields(tmp_path):
    body = para(run("Smoker: ☒ Yes ☐ No")) + para(run("☐ Employee ☒ Spouse ☐ Child"))
    f = fields(read(tmp_path, body))
    by = {c["label"]: c["value"] for c in f.values()}
    assert by == {"Smoker": "Yes", "Employee": False, "Spouse": True, "Child": False}              # a question with its options is one choice; boxes with no question stay boxes
    assert f["smoker"]["type"] == "enum" and f["smoker"]["options"] == ["Yes", "No"] and f["spouse"]["type"] == "checkbox"
    assert all(c["method"] == "text-glyph" for c in f.values())


# ---- label cells and fill-in lines, and when a document is not a form -------------------------------------------------------------------

def test_label_cells_and_fill_in_lines_are_fields_in_a_document_that_is_a_form(tmp_path):
    body = (para(run("Member application"), style="Heading1")
            + table(["Name:", "Grace Hopper", "Date:", "____________"], ["Address:", "1 Navy Way", "Phone:", ""])
            + para(run("Signature: ____________")) + para(run("Employer: ACME")) + para(run("Agent: Smith")))
    f = fields(read(tmp_path, body))
    by = {c["label"]: (c["value"], c["method"]) for c in f.values()}
    assert by["Name"] == ("Grace Hopper", "label-cell") and by["Date"] == (None, "label-cell") and by["Phone"] == (None, "label-cell")
    assert by["Signature"] == (None, "label-pair") and by["Employer"] == ("ACME", "label-pair") and by["Agent"] == ("Smith", "label-pair")


def test_an_ordinary_document_is_not_turned_into_a_form(tmp_path):
    body = (para(run("Coverage"), style="Heading1") + para(run("Copayment: The fixed dollar amount you pay each visit.")) + para(run("Deductible: What you pay first."))
            + table(["Service:", ""], ["Visit:", ""]))
    r = read(tmp_path, body)
    assert r["forms"] == [] and r["stats"]["form_fields"] == 0


def test_a_form_that_spans_sections_groups_its_fields_by_section(tmp_path):
    body = (para(run("Applicant"), style="Heading1") + para(run("Name: "), sdt("text", "Ada", alias="Name"))
            + para(run("Coverage"), style="Heading1") + para(run("Plan: "), sdt("text", "Gold", alias="Plan")))
    f = fields(read(tmp_path, body))
    assert list(f) == ["applicant.name", "coverage.plan"] and f["coverage.plan"]["section"] == "Coverage"
    assert f["applicant.name"]["page"] == 2 and f["coverage.plan"]["page"] == 3                          # page 1 is the front matter; one page per section


# ---- templates, validation, correction ----------------------------------------------------------------------------------------------

TEMPLATE = {"template_id": "T-App", "doc_type": "member_app", "title": "Member application", "single_page": False,
            "sections": [{"id": "main", "header": None, "fields": [
                {"key": "member.name", "label": "Full name", "type": "text", "required": True},
                {"key": "member.dob", "label": "Date of birth", "type": "date", "required": True},
                {"key": "member.plan", "label": "Plan", "type": "enum", "options": ["Bronze", "Silver", "Gold"]},
                {"key": "member.phone", "label": "Phone", "type": "phone", "required": False}]}],
            "tables": [], "canonical": {}, "rules": []}


@pytest.fixture()
def with_template(monkeypatch):
    from app.services.documents import registry
    monkeypatch.setattr(registry, "type_templates", lambda: {"member_app": "member_app"})
    monkeypatch.setattr(registry, "load_template", lambda name: TEMPLATE)


def test_fields_are_matched_to_a_template_by_label_and_checked_against_its_rules(tmp_path, with_template):
    body = (para(run("Name: "), sdt("text", "Ada Lovelace", alias="Name")) + para(run("Plan: "), sdt("dropdown", "gold", alias="Plan", extra=items("Bronze", "Silver", "Gold")))
            + para(run("Phone: "), sdt("text", "12", alias="Phone")) + para(run("Heard about us: "), sdt("text", "A friend", alias="Heard about us")))
    r = read(tmp_path, body, choice="member_app")
    main, rest = r["forms"]
    assert main["doc_type"] == "member_app" and not main.get("discovered")
    assert main["fields"]["member.name"]["value"] == "Ada Lovelace" and main["fields"]["member.name"]["label"] == "Full name"     # "Name" is the template's "Full name"
    assert main["fields"]["member.plan"]["value"] == "Gold"
    assert main["fields"]["member.dob"]["status"] == "empty"
    rules = {(v["rule"], v.get("field")) for v in r["validation"]}
    assert ("required_missing", "member.dob") in rules and ("format", "member.phone") in rules
    assert rest["remainder"] and rest["remainder_of"] == 0 and [c["label"] for c in rest["fields"].values()] == ["Heard about us"]      # nothing the document says is dropped
    assert r["stats"]["errors"] == 1 and r["labels"] == ["Member application"]


def test_the_template_is_found_automatically_from_the_title(tmp_path, with_template, monkeypatch):
    from app.services.documents import classify
    monkeypatch.setattr(classify, "classify_text", lambda text: {"type": "member_app"} if "Member application" in text else {"type": "unknown"})
    body = para(run("Member application"), style="Heading1") + para(run("Name: "), sdt("text", "Ada", alias="Name")) + para(run("Plan: "), sdt("text", "Gold", alias="Plan"))
    assert read(tmp_path, body, choice="auto")["forms"][0]["doc_type"] == "member_app"
    assert read(tmp_path, body, choice="discover")["forms"][0]["doc_type"] == "unknown"


def test_forms_are_exported_like_a_pdfs_and_can_be_corrected(tmp_path):
    from types import SimpleNamespace
    from app.services import export
    r = read(tmp_path, para(run("Name: "), sdt("text", "Ada", alias="Name")) + para(run("Plan: "), sdt("text", "", alias="Plan", placeholder=True)))
    ex = SimpleNamespace(id="e1", filename="form.docx", kind="docx", result=r, corrections={"0:name": "Ada L."})
    out = export.fields_json(ex)
    form = out["forms"][0]
    assert form["fields"]["name"]["value"] == "Ada L." and form["fields"]["name"]["status"] == "corrected" and form["values"]["name"] == "Ada L."
    assert len(out["forms"]) == 1 and not any(f.get("extras") for f in out["forms"])                  # only detected fields: no file statistics or logs as "fields"
    assert export.needs_review({**r, "forms": r["forms"]}, {}) == r["stats"]["needs_review"]


def test_the_three_output_files_hold_the_documents_content(tmp_path):
    body = (para(run("Applicant"), style="Heading1") + para(run("Name: "), sdt("text", "Ada", alias="Name")) + para(run("Intro "), ins("new", 1), dele("old", 2))
            + para(run("one"), style="Clause") + para(run("two"), style="Clause")
            + "<w:tbl><w:tblGrid/><w:tr><w:tc>" + para(run("Service")) + "</w:tc><w:tc>" + para(run("Cost")) + "</w:tc></w:tr><w:tr><w:tc>" + para(run("Visit")) + "</w:tc><w:tc>" + para(run("$20")) + "</w:tc></w:tr></w:tbl>")
    r = read(tmp_path, body)
    pages, structure, fj = outputs.pages_json("e", "f.docx", r), outputs.structure_json("e", "f.docx", r), outputs.fields_json("e", "f.docx", r)
    assert pages["unit"] == "section" and pages["page_count"] == 2 and [p["title"] for p in pages["pages"]] == ["Front matter", "Applicant"]
    blocks = pages["pages"][1]["structure"]["blocks"]
    assert [b["type"] for b in blocks] == ["heading", "paragraph", "paragraph", "list", "table"]
    para_block = blocks[2]
    assert para_block["text"] == "Intro new" and para_block["redline"]["original_text"] == "Intro old" and para_block["redline"]["inserted_chars"] == 3
    assert blocks[3]["items"] == ["one", "two"] and blocks[3]["labels"] == ["1.", "2."]
    assert blocks[4]["header"] and blocks[4]["columns"] == ["Service", "Cost"] and blocks[4]["rows"] == [["Visit", "$20"]]
    assert structure["documents"][0]["pages"][1]["blocks"] == blocks
    table_key = next(k for k in fj["forms"][0]["tables"] if k.startswith("table_"))
    assert fj["forms"][0]["tables"][table_key][0]["Cost"]["value"] == "$20"
    assert fj["forms"][0]["tables"]["tracked_changes"][0]["Type"]["value"] == "Replaced"
    assert "insertions" not in fj["forms"][0]["fields"] and r["stats"]["revisions"]["insertions"] == 1          # a count is a statistic, kept in stats, not a field


# ---- pictures ------------------------------------------------------------------------------------------------------------------------

def test_pictures_are_listed_with_their_shape_and_icons_are_marked(tmp_path):
    from tests.make_docx import picture, png
    imgs = {"rIdA": ("chart.png", png(300, 200)), "rIdB": ("tick.png", png(16, 16)), "rIdC": ("chart2.png", png(300, 200, (10, 10, 200, 255)))}
    body = para(run("Figure: "), picture("rIdA", "Sales by quarter")) + para(picture("rIdB", "tick")) + para(picture("rIdA", "Sales again")) + para(picture("rIdC", "another picture"))
    r = extract.process(write(tmp_path / "p.docx", body, images=imgs), name="p")
    ims = r["images"]
    assert [(i["file"], i["width"], i["small"], i["readable"]) for i in ims] == [("chart.png", 300, False, True), ("tick.png", 16, True, True), ("chart.png", 300, False, True), ("chart2.png", 300, False, True)]
    assert ims[0]["uses"] == 2 and ims[0]["sha256"] == ims[2]["sha256"] and ims[0]["sha256"] != ims[3]["sha256"] and ims[0]["alt"] == "Sales by quarter"
    assert r["blocks"][0]["images"][0]["index"] == 0 and r["stats"]["images"] == 4 and r["stats"]["images_read"] == 0 and r["audit"]["ok"]
    figs = [b for p in outputs.pages_json("e", "p.docx", r)["pages"] for b in p["structure"]["blocks"] if b["type"] == "figure"]
    assert [f["decorative"] for f in figs] == [False, True, False, False] and figs[0]["reading"] is None


def test_a_picture_in_a_format_a_model_cannot_be_shown_is_listed_but_not_readable(tmp_path):
    from tests.make_docx import picture
    r = extract.process(write(tmp_path / "p.docx", para(picture("rIdA", "vector")), images={"rIdA": ("drawing.emf", b"\x01\x00\x00\x00 not an image")}), name="p")
    assert r["images"][0]["readable"] is False and r["images"][0]["width"] is None


def test_a_line_of_check_boxes_is_one_choice_not_loose_check_boxes(tmp_path):
    body = (para(run("Name: "), sdt("text", "Ada", alias="Name")) + para(run("Plan:  ☐ Bronze   ☒ Gold"))
            + para(run("Add dental?  ☒ Yes   ☐ No")) + para(run("Add vision?  ☐ Yes   ☒ No")))
    f = fields(read(tmp_path, body))
    assert [c["label"] for c in f.values()] == ["Name", "Plan", "Add dental?", "Add vision?"]
    assert (f["plan"]["value"], f["plan"]["type"], f["plan"]["options"]) == ("Gold", "enum", ["Bronze", "Gold"])
    assert f["add_dental"]["value"] == "Yes" and f["add_vision"]["value"] == "No"


def test_definitions_are_not_fields_but_short_lone_answers_and_shared_blank_lines_are(tmp_path):
    body = (para(run("Name: "), sdt("text", "Ada", alias="Name"))
            + para(run("Deductible: the amount you pay before the plan pays.")) + para(run("Copay: a fixed amount you pay for a service."))
            + para(run("Effective date: 01/01/2027"))
            + para(run("Received by: ______   Entered by: ______")))
    f = fields(read(tmp_path, body))
    assert list(f) == ["name", "effective_date", "received_by", "entered_by"]
    assert f["effective_date"]["value"] == "01/01/2027" and f["received_by"]["status"] == "empty" and f["entered_by"]["status"] == "empty"


def test_a_repeating_section_table_is_read_in_full_and_the_control_around_it_is_not_a_field(tmp_path):
    def cell_ctl(alias, text):
        return "<w:tc>" + sdt("text", text, alias=alias, inline=False) + "</w:tc>"
    row = lambda a, b: "<w:tr>" + cell_ctl(a, "1") + cell_ctl(b, "2") + "</w:tr>"
    wrapped = lambda *rows: "<w:sdt><w:sdtPr><w:alias w:val=\"Rows\"/></w:sdtPr><w:sdtContent>" + "".join(rows) + "</w:sdtContent></w:sdt>"
    tbl = "<w:tbl><w:tblGrid/>" + row("A1", "A2") + wrapped(row("B1", "B2"), row("C1", "C2")) + "</w:tbl>"
    body = "<w:sdt><w:sdtPr><w:alias w:val=\"MyTable\"/></w:sdtPr><w:sdtContent>" + tbl + "</w:sdtContent></w:sdt>"
    r = read(tmp_path, body)
    assert r["audit"]["ok"], r["audit"]                                                             # no text of the file is lost
    assert len([b for b in r["blocks"] if b["type"] == "table"][0]["rows"]) == 3                    # the rows inside the wrapper are rows of the table
    assert [c["label"] for c in fields(r).values()] == ["A1", "A2", "B1", "B2", "C1", "C2"]
