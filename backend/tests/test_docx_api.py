"""Uploading, reading and downloading Word documents through the API, and what a Word document may not be asked to do (read again, figures, fields)."""
import glob
import os

import pytest

from tests.make_docx import build, comment, dele, ins, para, run
from tests.test_api import H, client, mk, pdf, reload_app, up, wait  # noqa: F401  (fixtures and helpers shared with the PDF tests)

BASE = "/api/workspaces/{w}/extractions"


def put(client, w, data, name="contract.docx"):
    return client.post(BASE.format(w=w), files={"file": (name, data, "application/octet-stream")}, headers=H)


@pytest.fixture()
def contract():
    body = (para(run("Costs"), style="Heading1") + para(run("The copay is "), dele("$10", 1), ins("$20", 2), run(" per visit."))
            + para('<w:commentRangeStart w:id="0"/>', run("Ask about this"), '<w:commentRangeEnd w:id="0"/>', '<w:r><w:commentReference w:id="0"/></w:r>'))
    return build(body, comments=comment(0, "Please confirm", para_id="AAAA0001"))


def test_a_word_document_is_read_without_pages_or_models(client, contract):
    w = mk(client)
    r = put(client, w, contract)
    assert r.status_code == 202
    got = wait(client, w, r.json()["id"])
    assert got["status"] == "done" and got["kind"] == "docx"
    assert got["stats"]["revisions"]["insertions"] == 1 and got["stats"]["comments"]["open"] == 1 and got["stats"]["needs_review"] == 1
    assert got["docx"]["audit"]["ok"] and got["docx"]["sections"][0]["title"] == "Costs"
    assert "pages" not in got                                   # a PDF's page-by-page result does not apply (the three output files are served on their own)
    assert got["fields"]["forms"][-1]["extras"]                 # the document's facts, tables and logs are in fields.json
    assert got["labels"] == ["Word document with tracked changes"]
    assert any(x["kind"] == "docx" for x in client.get(BASE.format(w=w), headers=H).json())


def test_downloads(client, contract):
    w = mk(client)
    eid = put(client, w, contract).json()["id"]
    wait(client, w, eid)
    u = BASE.format(w=w) + "/" + eid
    doc = client.get(u + "/document.json", headers=H).json()
    assert doc["filename"] == "contract.docx" and len(doc["changes"]) == 2 and doc["comments"][0]["anchor"]["text"] == "Ask about this"
    assert client.get(u + "/text.txt?view=final", headers=H).text.splitlines()[1] == "The copay is $20 per visit."
    assert client.get(u + "/text.txt?view=original", headers=H).text.splitlines()[1] == "The copay is $10 per visit."
    assert "The copay is [-$10-]{+$20+} per visit." in client.get(u + "/text.txt?view=markup", headers=H).text
    assert client.get(u + "/text.txt?view=nope", headers=H).status_code == 422
    csv = client.get(u + "/changes.csv", headers=H)
    assert csv.headers["content-disposition"] == 'attachment; filename="contract.changes.csv"' and "Insertion" in csv.text and "$20" in csv.text
    assert "Please confirm" in client.get(u + "/comments.csv", headers=H).text
    src = client.get(u + "/source", headers=H)
    assert src.status_code == 200 and src.content == contract


def test_csv_cells_that_look_like_formulas_are_defused(client):
    w = mk(client)
    eid = put(client, w, build(para(ins("=HYPERLINK(&quot;http://x&quot;)", 1)))).json()["id"]
    wait(client, w, eid)
    text = client.get(BASE.format(w=w) + f"/{eid}/changes.csv", headers=H).text
    assert "'=HYPERLINK" in text and ",=HYPERLINK" not in text


def test_two_documents_can_be_compared(client, contract):
    w = mk(client)
    a = put(client, w, contract, "a.docx").json()["id"]
    b = put(client, w, build(para(run("Costs"), style="Heading1") + para(run("The copay is $30 per visit.")))).json()["id"]
    wait(client, w, a), wait(client, w, b)
    got = client.get(BASE.format(w=w) + f"/{a}/compare/{b}", headers=H).json()
    assert got["a"]["id"] == a and got["counts"]["modified"] >= 1 and got["value_changes"] == 1
    assert client.get(BASE.format(w=w) + f"/{a}/compare/{b}?a_view=bad", headers=H).status_code == 422
    other = mk(client, "Other")
    assert client.get(BASE.format(w=other) + f"/{a}/compare/{b}", headers=H).status_code == 404


def test_comparing_needs_two_word_documents(client, contract, pdf):
    w = mk(client)
    a = put(client, w, contract).json()["id"]
    p = up(client, w, pdf).json()["id"]
    wait(client, w, a), wait(client, w, p)
    assert client.get(BASE.format(w=w) + f"/{a}/compare/{p}", headers=H).status_code == 409
    assert client.get(BASE.format(w=w) + f"/{p}/document.json", headers=H).status_code == 409
    assert client.get(BASE.format(w=w) + f"/{p}/summary", headers=H).json()["kind"] == "pdf"


def test_things_only_a_pdf_has_are_refused_for_a_word_document(client, contract):
    w = mk(client)
    eid = put(client, w, contract).json()["id"]
    wait(client, w, eid)
    u = BASE.format(w=w) + "/" + eid
    assert client.get(u + "/pdf", headers=H).status_code == 409
    assert client.post(u + "/reread", json={}, headers=H).status_code == 409
    assert client.post(u + "/figures/read", json={"all": True}, headers=H).status_code == 409
    # corrections are allowed for a Word file as for a PDF (see the forms tests); a field that is not there is simply not found
    assert client.patch(u + "/fields", json={"doc_index": 0, "key": "x", "value": "y"}, headers=H).status_code == 404
    assert client.post(u + "/documents/0/rest", headers=H).status_code == 409


def test_files_that_are_not_readable_are_refused_or_failed_with_a_reason(client):
    w = mk(client)
    assert put(client, w, b"plain text", "a.docx").status_code == 415
    assert "Save As" in put(client, w, b"\xd0\xcf\x11\xe0 old word file", "a.doc").json()["detail"]
    # a zip that is not a Word file
    import io, zipfile
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("hello.txt", "x")
    assert put(client, w, z.getvalue(), "a.docx").status_code == 415
    # looks like a Word file but its body is damaged: accepted, then failed with a reason a person can read
    broken = build("<w:p><w:r>")                       # not well-formed once wrapped
    eid = put(client, w, broken).json()["id"]
    got = wait(client, w, eid)
    assert got["status"] == "failed" and "damaged" in got["error"]


def test_the_same_word_file_is_not_read_twice_and_deleting_removes_it(client, contract, monkeypatch):
    w = mk(client)
    first = put(client, w, contract).json()
    wait(client, w, first["id"])
    again = put(client, w, contract).json()
    assert again == {"id": first["id"], "status": "done", "reused": True}
    uploads = [f for f in os.listdir(os.environ["DATA_DIR"] + "/uploads")]
    assert uploads == [first["id"] + ".docx"]
    # a file read by an older extractor is read again, not served from the cache
    from app.api import extractions
    monkeypatch.setattr(extractions.docx_extract, "VERSION", "a-newer-extractor")
    newer = put(client, w, contract).json()
    assert newer["id"] != first["id"] and newer["status"] == "queued"
    wait(client, w, newer["id"])
    assert client.delete(BASE.format(w=w) + "/" + newer["id"], headers=H).status_code == 204
    assert client.delete(BASE.format(w=w) + "/" + first["id"], headers=H).status_code == 204
    assert os.listdir(os.environ["DATA_DIR"] + "/uploads") == []


def test_deleting_a_workspace_removes_its_word_files(client, contract):
    w = mk(client)
    wait(client, w, put(client, w, contract).json()["id"])
    assert client.delete(f"/api/workspaces/{w}", headers=H).status_code == 204
    assert os.listdir(os.environ["DATA_DIR"] + "/uploads") == []


def test_a_database_from_before_word_support_gets_the_kind_column(tmp_path, monkeypatch):
    import sqlite3
    from fastapi.testclient import TestClient
    with TestClient(reload_app(tmp_path, monkeypatch)) as c:
        w = mk(c)
        wait(c, w, up(c, w, _tiny_pdf(tmp_path)).json()["id"])
    con = sqlite3.connect(tmp_path / "extractions.db")
    con.execute("ALTER TABLE extractions DROP COLUMN kind")                  # the database as it was before this feature
    con.commit(); con.close()
    with TestClient(reload_app(tmp_path, monkeypatch)) as c:
        rows = c.get(BASE.format(w=w), headers=H).json()
        assert [r["kind"] for r in rows] == ["pdf"]                          # existing files are PDFs, and still list


def _tiny_pdf(tmp_path):
    from tests.make_packet import build as build_pdf
    p = tmp_path / "p.pdf"
    build_pdf(str(p))
    return p


SAMPLES = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "..", "..", "sample_data", "blue_docs", "*.docx")))


@pytest.mark.skipif(len(SAMPLES) < 2, reason="the client's sample documents are not in this checkout")
def test_the_client_documents_are_read_completely(client):
    """The two real redlined contracts: every character and every tracked change is accounted for, and the numbers are the ones in the file."""
    w = mk(client)
    ids = [put(client, w, open(f, "rb").read(), os.path.basename(f)).json()["id"] for f in SAMPLES]
    got = [wait(client, w, i) for i in ids]
    assert all(g["status"] == "done" and g["docx"]["audit"]["ok"] and g["docx"]["audit"]["chars_unaccounted"] == 0 for g in got)
    first, second = sorted(got, key=lambda g: -g["stats"]["comments"]["total"])        # the one with 52 comments, then the one with 16
    assert (first["stats"]["comments"]["total"], second["stats"]["comments"]["total"]) == (52, 16)
    assert first["stats"]["revisions"]["insertions"] + first["stats"]["revisions"]["deletions"] == 820      # without the regenerated table of contents
    assert first["stats"]["revisions"]["in_contents"] == 824
    assert sum(first["stats"]["revisions"][k] for k in ("insertions", "deletions", "moves", "format", "paragraph_marks", "rows", "cells", "other", "in_contents")) == 2569
    assert second["stats"]["revisions"]["total"] == 854


# ---- pictures, forms and the three output files, through the API --------------------------------------------------------------------------

def _stub_model(monkeypatch, calls):
    """A vision model that answers without a network: every call is counted."""
    from types import SimpleNamespace
    from app import config
    from app.api import extractions
    from app.services.common import vision as figures
    monkeypatch.setattr(config, "llm_enabled", lambda: True)
    monkeypatch.setattr(extractions.plans, "for_workspace", lambda *a, **k: SimpleNamespace(extract_models=["stub-model"], fingerprint=lambda: "stub"))

    async def read_image(jpeg, labels, model, ask=None, fresh=False, legend=None):
        calls.append(len(jpeg))
        return {"kind": "chart", "title": "Sales by quarter", "summary": "Bars rise each quarter.", "chart": {"type": "bar", "x_axis": {"label": "Quarter", "unit": None}, "y_axis": {"label": "Sales", "unit": "$"},
                "series": [{"name": "Sales", "points": [{"x": "Q1", "y": "10", "value": 10.0, "estimated": False}]}]}, "components": None, "connections": None, "text": ["Q1", "Q2"], "limits": None, "model": model}
    monkeypatch.setattr(figures, "read_image", read_image)


@pytest.fixture()
def picture_doc():
    from tests.make_docx import picture, png
    imgs = {"rIdA": ("chart.png", png(300, 200)), "rIdB": ("tick.png", png(16, 16))}
    return build(para(run("Results"), style="Heading1") + para(picture("rIdA", "Sales")) + para(picture("rIdB", "tick")) + para(picture("rIdA", "Sales again")), images=imgs)


def test_pictures_can_be_read_by_a_model_once_each_and_corrected(client, picture_doc, monkeypatch):
    w = mk(client)
    eid = put(client, w, picture_doc).json()["id"]
    wait(client, w, eid)
    u = BASE.format(w=w) + "/" + eid
    assert client.post(u + "/images/read", json={"all": True}, headers=H).status_code == 503              # no model is configured here
    img = client.get(u + "/images/0", headers=H)
    assert img.status_code == 200 and img.headers["content-type"] == "image/png" and img.content[:4] == b"\x89PNG"
    assert client.get(u + "/images/99", headers=H).status_code == 404
    calls: list = []
    _stub_model(monkeypatch, calls)
    got = client.post(u + "/images/read", json={"all": True}, headers=H).json()
    assert got["read"] == 1 and len(calls) == 1 and [i["index"] for i in got["images"]] == [0, 2]          # the picture used twice is read once; the icon is skipped
    doc = client.get(u + "/document.json", headers=H).json()
    assert [bool(i["reading"]) for i in doc["images"]] == [True, False, True] and doc["stats"]["images_read"] == 2
    assert client.post(u + "/images/read", json={"all": True}, headers=H).json()["read"] == 0               # nothing left to read
    assert client.post(u + "/images/read", json={"index": 1}, headers=H).json()["read"] == 1                # an icon, when asked for by number
    # the readings are in the three output files
    figs = [b for p in client.get(u + "/pages.json", headers=H).json()["pages"] for b in p["structure"]["blocks"] if b["type"] == "figure"]
    assert [f["kind"] for f in figs] == ["chart", "chart", "chart"] and figs[0]["reading"]["title"] == "Sales by quarter"
    table = client.get(u + "/fields.json", headers=H).json()["forms"][-1]["tables"]["images"]
    assert table[0]["Summary"]["value"] == "Bars rise each quarter." and table[0]["Kind"]["value"] == "chart"
    # a hand correction goes to every place the picture is used
    assert client.patch(u + "/images", json={"index": 0, "field": "title", "value": "Quarterly sales"}, headers=H).status_code == 200
    doc = client.get(u + "/document.json", headers=H).json()
    assert doc["images"][0]["reading"]["title"] == doc["images"][2]["reading"]["title"] == "Quarterly sales"
    assert client.patch(u + "/images", json={"index": 0, "field": "nonsense", "value": "x"}, headers=H).status_code == 422
    assert client.patch(u + "/images", json={"index": 3, "field": "title", "value": "x"}, headers=H).status_code == 404


def test_pictures_are_read_at_upload_when_asked(client, picture_doc, monkeypatch):
    calls: list = []
    _stub_model(monkeypatch, calls)
    w = mk(client)
    r = client.post(BASE.format(w=w), files={"file": ("p.docx", picture_doc, "x")}, data={"read_figures": "true"}, headers=H)
    got = wait(client, w, r.json()["id"])
    assert got["status"] == "done" and got["stats"]["images_read"] == 2 and len(calls) == 1


def test_the_three_output_files_of_a_word_document(client, contract):
    w = mk(client)
    eid = put(client, w, contract).json()["id"]
    wait(client, w, eid)
    u = BASE.format(w=w) + "/" + eid
    pages = client.get(u + "/pages.json", headers=H).json()
    assert pages["unit"] == "section" and pages["page_count"] == 2 and pages["pages"][1]["title"] == "Costs"
    assert "The copay is $20 per visit." in pages["pages"][1]["text"]
    structure = client.get(u + "/structure.json", headers=H).json()
    assert structure["documents"][0]["pages"][1]["blocks"][1]["redline"]["original_text"] == "The copay is $10 per visit."
    fields = client.get(u + "/fields.json", headers=H).json()
    assert fields["forms"][-1]["extras"] and fields["forms"][-1]["fields"]["comment_threads"]["value"] == 1
    assert client.get(u, headers=H).json()["fields"]["forms"][-1]["tables"]["comments"][0]["Comment"]["value"] == "Please confirm"


def _form_docx(name="Ada Lovelace", plan="Gold"):
    from tests.make_docx import items, sdt
    return build(para(run("Member application"), style="Heading1") + para(run("Full name: "), sdt("text", name, alias="Full name"))
                 + para(run("Plan: "), sdt("dropdown", plan, alias="Plan", extra=items("Bronze", "Silver", "Gold")))
                 + para(run("Date of birth: "), sdt("text", "Click to enter a date", alias="Date of birth", placeholder=True)))


def test_a_word_form_is_reviewed_corrected_and_promoted_to_a_document_type(client):
    w = mk(client)
    eid = put(client, w, _form_docx(), "form-1.docx").json()["id"]
    got = wait(client, w, eid)
    form = got["fields"]["forms"][0]
    assert got["labels"][0] == "Word form" and form["fields"]["full_name"]["value"] == "Ada Lovelace" and form["fields"]["date_of_birth"]["status"] == "empty"
    assert got["stats"]["unfilled_fields"] == 1 and any(v["rule"] == "unfilled_field" for v in got["fields"]["validation"])
    u = BASE.format(w=w) + "/" + eid
    # the reviewer fills in the blank field and corrects another, like a PDF's
    assert client.patch(u + "/fields", json={"doc_index": 0, "key": "date_of_birth", "value": "2 Feb 1990"}, headers=H).json()["ok"]
    assert client.patch(u + "/fields", json={"doc_index": 0, "key": "plan", "value": "Silver"}, headers=H).json()["ok"]
    after = client.get(u + "/fields.json", headers=H).json()["forms"][0]["fields"]
    assert after["date_of_birth"]["value"] == "2 Feb 1990" and after["date_of_birth"]["status"] == "corrected" and after["plan"]["value"] == "Silver"
    assert client.patch(u + "/fields", json={"doc_index": 0, "key": "nope", "value": "x"}, headers=H).status_code == 404
    # promote it to a type: the next copy of this form is recognised and read against it
    promoted = client.post(u + "/forms/0/promote", json={"title": "Member application"}, headers=H)
    assert promoted.status_code == 200 and promoted.json()["doc_type"] == "member_application"
    second = put(client, w, _form_docx("Grace Hopper", "Bronze"), "form-2.docx").json()["id"]
    got2 = wait(client, w, second)
    f2 = got2["fields"]["forms"][0]
    assert f2["doc_type"] == "member_application" and not f2.get("discovered") and got2["labels"] == ["Member application"]
    by_label = {c["label"]: c for c in f2["fields"].values()}
    assert by_label["Full name"]["value"] == "Grace Hopper" and by_label["Plan"]["value"] == "Bronze"


def test_the_document_type_chosen_at_upload_applies_to_a_word_file(client):
    w = mk(client)
    assert client.post(BASE.format(w=w), files={"file": ("f.docx", _form_docx(), "x")}, data={"template": "no_such_type"}, headers=H).status_code == 422
    got = wait(client, w, client.post(BASE.format(w=w), files={"file": ("f.docx", _form_docx(), "x")}, data={"template": "discover"}, headers=H).json()["id"])
    assert got["fields"]["forms"][0]["discovered"]
