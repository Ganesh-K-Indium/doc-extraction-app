"""Word documents: tracked changes, comments, numbering, tables, fields and the audit, each against a file whose answer is known."""
import pytest

from app.services.docx import compare, extract, ooxml, views
from tests.make_docx import A, NS, build, comment, dele, ins, para, run, write

LABEL_STYLE = "Clause"


def read(tmp_path, body, **kw):
    return extract.process(write(tmp_path / "t.docx", body, **kw))


def paragraphs(blocks):
    for b in blocks:
        if b["type"] == "p":
            yield b
        else:
            for row in b["rows"]:
                for cell in row["cells"]:
                    yield from paragraphs(cell["blocks"])


# ---- revisions ----------------------------------------------------------------------------------------------------------------

def test_insertions_and_deletions_give_two_versions(tmp_path):
    r = read(tmp_path, para(run("Pay "), ins("$20 ", 1), dele("$10 ", 2, who="Cy"), run("copay")))
    p = r["blocks"][0]
    assert views.text_of(p, "final") == "Pay $20 copay"
    assert views.text_of(p, "original") == "Pay $10 copay"
    assert [s["k"] for s in p["segments"]] == ["same", "ins", "del", "same"]
    ch = {c["kind"]: c for c in r["changes"]}
    assert ch["ins"]["author"] == "Ann" and ch["ins"]["text"] == "$20 "
    assert ch["del"]["author"] == "Cy" and ch["del"]["text"] == "$10 "
    assert r["audit"]["ok"] and r["stats"]["revisions"]["insertions"] == 1 and r["stats"]["revisions"]["deletions"] == 1


def test_text_inserted_by_one_person_and_deleted_by_another_is_in_neither_version(tmp_path):
    body = para(run("A"), f'<w:ins {A("Ann", i=1)}><w:del {A("Cy", i=2)}><w:r><w:delText>XX</w:delText></w:r></w:del></w:ins>', run("B"))
    r = read(tmp_path, body)
    p = r["blocks"][0]
    assert views.text_of(p, "final") == "AB" and views.text_of(p, "original") == "AB"
    seg = next(s for s in p["segments"] if s["k"] == "insdel")
    assert r["changes"][seg["c"]]["author"] == "Cy" and r["changes"][seg["c"]]["in_ins"] is not None
    assert r["audit"]["ok"]


def test_dates_prefer_the_utc_time_word_records(tmp_path):
    body = para(f'<w:ins w:id="1" w:author="Ann" w:date="2026-01-02T10:00:00Z" w16du:dateUtc="2026-01-02T15:00:00Z">{run("x")}</w:ins>',
                f'<w:ins w:id="2" w:author="Ann" w:date="2026-01-03T10:00:00Z">{run("y")}</w:ins>')
    r = read(tmp_path, body)
    a, b = r["changes"][0], r["changes"][1]
    assert (a["date"], a["date_is_utc"]) == ("2026-01-02T15:00:00Z", True)
    assert (b["date"], b["date_is_utc"]) == ("2026-01-03T10:00:00Z", False)


def test_a_missing_author_is_reported_as_unknown_not_dropped(tmp_path):
    r = read(tmp_path, para('<w:ins w:id="1" w:date="2026-01-02T10:00:00Z">' + run("x") + "</w:ins>"))
    assert r["changes"][0]["author"] == "Unknown" and r["people"][0]["name"] == "Unknown"


def test_a_change_that_starts_where_another_ends_says_so(tmp_path):
    body = para(run("A "), ins("Th", 1), ins("e fee", 2), run(" and "), ins("more", 3), dele("old", 4), ins("new", 5, who="Cy"))
    r = read(tmp_path, body)
    joins = {c["text"]: c.get("joins") for c in r["changes"]}
    ids = {c["text"]: c["id"] for c in r["changes"]}
    assert joins["Th"] is None and joins["e fee"] == ids["Th"]            # one insertion, written in two pieces
    assert joins["more"] is None                                          # unchanged text lies between it and the one before
    assert joins["old"] == ids["more"] and joins["new"] == ids["old"]


def test_formatting_changes_are_logged_with_the_text_they_touch(tmp_path):
    r = read(tmp_path, para(f'<w:r><w:rPr><w:b/><w:rPrChange {A(i=7)}><w:rPr/></w:rPrChange></w:rPr><w:t>bold now</w:t></w:r>'))
    c = r["changes"][0]
    assert c["kind"] == "fmt" and c["text"] == "bold now" and r["audit"]["ok"]


def test_deleting_a_paragraph_mark_joins_it_to_the_next_in_the_final_text(tmp_path):
    body = para(run("Hello "), mark=f'<w:del {A(i=1)}/>') + para(run("world"))
    r = read(tmp_path, body)
    assert [e["text"] for e in views.merged(r["blocks"], "final")] == ["Hello world"]
    assert [e["text"] for e in views.merged(r["blocks"], "original")] == ["Hello ", "world"]
    assert r["blocks"][0]["mark"] == "del"


def test_the_redline_text_keeps_every_deleted_paragraph_and_row(tmp_path):
    table = (f'<w:tbl><w:tblGrid/><w:tr><w:tc>{para(run("Kept"))}</w:tc></w:tr>'
             f'<w:tr><w:trPr><w:del {A(i=8)}/></w:trPr><w:tc>{para(dele("Gone row", 9))}</w:tc></w:tr></w:tbl>')
    body = (para(run("Before")) + para(dele("Removed paragraph", 1), mark=f'<w:del {A(i=2)}/>') + para(run("After "), ins("new", 3), dele("old", 4)) + table)
    r = read(tmp_path, body)
    assert views.render(r["blocks"], "markup").splitlines() == ["Before", "[-Removed paragraph-]", "After {+new+}[-old-]", "Kept", "[row deleted] [-Gone row-]"]
    assert views.render(r["blocks"], "final").splitlines() == ["Before", "After new", "Kept"]
    assert views.render(r["blocks"], "original").splitlines() == ["Before", "Removed paragraph", "After old", "Kept", "Gone row"]


def test_an_inserted_paragraph_mark_does_not_exist_in_the_original(tmp_path):
    body = para(run("A"), mark=f'<w:ins {A(i=1)}/>') + para(run("B"))
    r = read(tmp_path, body)
    assert [e["text"] for e in views.merged(r["blocks"], "original")] == ["AB"]
    assert [e["text"] for e in views.merged(r["blocks"], "final")] == ["A", "B"]


def test_moves_are_paired_by_name_even_when_the_paragraph_mark_moved(tmp_path):
    body = (para('<w:moveFromRangeStart w:id="10" w:name="mv1" w:author="Ann" w:date="2026-01-02T10:00:00Z"/>', f'<w:moveFrom {A(i=11)}>{run("Moved text")}</w:moveFrom>', '<w:moveFromRangeEnd w:id="10"/>',
                 mark=f'<w:moveFrom {A(i=12)}/>')
            + para('<w:moveToRangeStart w:id="20" w:name="mv1" w:author="Ann" w:date="2026-01-02T10:00:00Z"/>', f'<w:moveTo {A(i=21)}>{run("Moved text")}</w:moveTo>', '<w:moveToRangeEnd w:id="20"/>'))
    r = read(tmp_path, body)
    moves = [c for c in r["changes"] if c["kind"].startswith("move")]
    assert {c["move"] for c in moves} == {"mv1"}                    # the mark's move is named too
    out = next(c for c in moves if c["kind"] == "move_from" and c["text"])
    assert out["pair"] and all(r["changes"][i]["kind"] == "move_to" for i in out["pair"])
    assert views.text_of(r["blocks"][1], "final") == "Moved text" and views.text_of(r["blocks"][0], "final") == ""
    assert r["audit"]["ok"]


# ---- structure ---------------------------------------------------------------------------------------------------------------------

def test_list_numbers_are_worked_out_for_both_versions(tmp_path):
    def item(text, lvl=0, **kw):
        return para(run(text), style=LABEL_STYLE, ppr=f'<w:numPr><w:ilvl w:val="{lvl}"/><w:numId w:val="1"/></w:numPr>', **kw)
    body = item("one") + item("a", 1) + item("b", 1) + item("two") + item("c", 1) + item("deep", 2)
    labels = [p.get("label") for p in paragraphs(read(tmp_path, body)["blocks"])]
    assert labels == ["1.", "(a)", "(b)", "2.", "(a)", "2.a.i"]       # a level restarts after a higher one counts


def test_a_deleted_paragraph_changes_the_numbers_after_it(tmp_path):
    def item(text, **kw):
        return para(*([run(text)] if not kw.get("gone") else [dele(text, 5)]), style=LABEL_STYLE, mark=kw.get("mark", ""))
    body = item("first") + para(dele("second", 5), style=LABEL_STYLE, mark=f'<w:del {A(i=6)}/>') + item("third")
    ps = list(paragraphs(read(tmp_path, body)["blocks"]))
    assert [p.get("label") for p in ps] == ["1.", None, "2."]
    assert [p.get("label_original") for p in ps] == [None, "2.", "3."]       # the original numbering differs only where it differs


def test_bullets_and_start_overrides(tmp_path):
    body = (para(run("dot"), ppr='<w:numPr><w:ilvl w:val="0"/><w:numId w:val="2"/></w:numPr>')
            + para(run("five"), ppr='<w:numPr><w:ilvl w:val="0"/><w:numId w:val="3"/></w:numPr>'))
    ps = list(paragraphs(read(tmp_path, body)["blocks"]))
    assert ps[0]["label"] == "•" and ps[1]["label"] == "5."


def test_sections_come_from_headings_and_carry_their_changes(tmp_path):
    body = (para(run("Costs"), style="Heading1") + para(run("Fee "), ins("is", 1), style="")
            + para(dele("Old rule", 2), style="Heading2", mark=f'<w:del {A(i=3)}/>')
            + para(run("Text"), style="Heading2") + para(dele("gone", 4)))
    r = read(tmp_path, body, comments=comment(0, "see this"))
    secs = r["sections"]
    assert [(s["level"], s["title"], s["status"]) for s in secs] == [(1, "Costs", None), (2, "Old rule", "deleted"), (2, "Text", None)]
    assert secs[0]["counts"]["ins"] == 1 and secs[1]["counts"]["del"] == 2 and secs[2]["counts"]["del"] == 1
    assert secs[1]["path"] == ["Costs", "Old rule"]
    assert all(b["section"] is not None for b in r["blocks"])


def test_tables_keep_merged_cells_and_rows_that_were_added_or_deleted(tmp_path):
    def cell(text, extra="", content=None):
        return f"<w:tc><w:tcPr>{extra}</w:tcPr>{content or para(run(text))}</w:tc>"
    rows = ("<w:tr>" + cell("Service") + cell("Cost") + "</w:tr>"
            + "<w:tr>" + cell("Visit", '<w:vMerge w:val="restart"/>') + cell("$10") + "</w:tr>"
            + "<w:tr>" + cell("", "<w:vMerge/>") + cell("$20") + "</w:tr>"
            + f"<w:tr><w:trPr><w:ins {A(i=1)}/></w:trPr>" + cell("New", content=para(ins("New", 2))) + cell("$5", content=para(ins("$5", 3))) + "</w:tr>"
            + f"<w:tr><w:trPr><w:del {A(i=4)}/></w:trPr>" + cell("Old", content=para(dele("Old", 5))) + cell("$9", content=para(dele("$9", 6))) + "</w:tr>"
            + "<w:tr>" + cell("Span", '<w:gridSpan w:val="2"/>') + "</w:tr>")
    r = read(tmp_path, f"<w:tbl><w:tblGrid><w:gridCol/><w:gridCol/></w:tblGrid>{rows}</w:tbl>")
    t = r["blocks"][0]
    assert t["rows"][1]["cells"][0]["rowspan"] == 2 and t["rows"][2]["cells"][0]["vmerge"] == "continue"
    assert t["rows"][5]["cells"][0]["colspan"] == 2
    final = [i["text"] for i in views.flatten(r["blocks"], "final")]
    original = [i["text"] for i in views.flatten(r["blocks"], "original")]
    assert "New | $5" in final and "Old | $9" not in final
    assert "Old | $9" in original and "New | $5" not in original
    assert r["tables"][0]["inserted_rows"] == 1 and r["tables"][0]["deleted_rows"] == 1
    assert r["stats"]["revisions"]["rows"] == 2 and r["audit"]["ok"]


# ---- comments ---------------------------------------------------------------------------------------------------------------------

def test_comment_threads_have_replies_a_resolved_state_and_the_words_they_are_on(tmp_path):
    body = (para(run("Before "), '<w:commentRangeStart w:id="0"/>', '<w:commentRangeStart w:id="1"/>', run("the fee"), '<w:commentRangeEnd w:id="0"/>', '<w:commentRangeEnd w:id="1"/>',
                 '<w:r><w:commentReference w:id="0"/></w:r>', '<w:r><w:commentReference w:id="1"/></w:r>', run(" after"))
            + para(run("Loose"), '<w:r><w:commentReference w:id="2"/></w:r>'))
    comments = comment(0, "Is this right?", para_id="AAAA0001") + comment(1, "Yes.", who="Cy", para_id="AAAA0002") + comment(2, "A point comment", para_id="AAAA0003")
    ext = '<w15:commentEx w15:paraId="AAAA0001" w15:done="1"/><w15:commentEx w15:paraId="AAAA0002" w15:paraIdParent="AAAA0001" w15:done="0"/><w15:commentEx w15:paraId="AAAA0003" w15:done="0"/>'
    r = read(tmp_path, body, comments=comments, extended=ext)
    c = {x["id"]: x for x in r["comments"]}
    assert c["1"]["parent"] == "0" and c["0"]["replies"] == ["1"] and c["1"]["thread"] == "0"
    assert c["0"]["done"] and c["1"]["done"] and not c["2"]["done"]            # a reply is resolved with its thread
    assert c["0"]["anchor"]["text"] == "the fee" and c["1"]["anchor"]["text"] == "the fee"
    assert c["2"]["point"] and c["2"]["anchor"]["text"] == "" and c["2"]["block"] == r["blocks"][1]["id"]
    assert r["stats"]["comments"] == {"total": 3, "threads": 2, "open": 1, "resolved": 1} and r["stats"]["needs_review"] == 1
    assert r["blocks"][0]["comments"] == ["0", "1"]


def test_a_comment_on_deleted_text_says_so(tmp_path):
    body = para('<w:commentRangeStart w:id="0"/>', dele("gone words", 1), '<w:commentRangeEnd w:id="0"/>', '<w:r><w:commentReference w:id="0"/></w:r>')
    r = read(tmp_path, body, comments=comment(0, "why?"))
    assert r["comments"][0]["anchor"] == {"text": "gone words", "truncated": False, "on_deleted_text": True}


# ---- fields, boxes, symbols ----------------------------------------------------------------------------------------------------------

def fld(instr, result, i=0):
    return (f'<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> {instr} </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f'{run(result)}<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def test_page_numbers_cached_in_fields_are_left_out_but_link_text_stays(tmp_path):
    body = para(run("Intro"), fld("PAGEREF _Toc1 \\h", "12"), run(" see "), fld('HYPERLINK "http://example.com"', "the site"))
    r = read(tmp_path, body)
    p = r["blocks"][0]
    assert p["text"] == "Intro see the site" if "text" in p else views.text_of(p, "final") == "Intro see the site"
    assert r["audit"]["chars_dropped"] == {"derived_field": 2} and r["audit"]["ok"]


def test_a_table_of_contents_is_marked_and_kept_out_of_sections(tmp_path):
    body = (para('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> TOC \\o "1-3" </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>', run("Costs"), style="TOC1")
            + para(run("Fees"), style="TOC1") + para('<w:r><w:fldChar w:fldCharType="end"/></w:r>') + para(run("Costs"), style="Heading1"))
    r = read(tmp_path, body)
    assert [b["toc"] for b in r["blocks"]] == [True, True, True, False] and [s["title"] for s in r["sections"]] == ["Costs"]


def test_edits_inside_the_table_of_contents_are_marked_and_not_counted(tmp_path):
    toc = (para('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> TOC </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>', ins("Costs", 1), style="TOC1")
           + para('<w:r><w:fldChar w:fldCharType="end"/></w:r>'))
    r = read(tmp_path, toc + para(run("Costs"), style="Heading1") + para(ins("real edit", 2)))
    assert [c["in_contents"] for c in r["changes"]] == [True, False]
    assert r["stats"]["revisions"]["in_contents"] == 1 and r["stats"]["revisions"]["insertions"] == 1 and r["sections"][0]["counts"]["ins"] == 1


def test_alternate_content_is_read_once(tmp_path):
    box = '<w:txbxContent><w:p><w:r><w:t>Boxed</w:t></w:r></w:p></w:txbxContent>'
    alt = ('<w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wp:inline><wp:docPr id="1" name="Box" descr="a box"/><a:graphic><wps:wsp><wps:txbx>' + box
           + '</wps:txbx></wps:wsp></a:graphic></wp:inline></w:drawing></mc:Choice><mc:Fallback><w:pict><v:shape xmlns:v="urn:schemas-microsoft-com:vml"><v:textbox>' + box
           + '</v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r>')
    r = read(tmp_path, para(run("Before"), alt))
    p = r["blocks"][0]
    assert len(p["textboxes"]) == 1 and views.text_of(p["textboxes"][0][0], "final") == "Boxed"
    assert p["images"] == []                                  # a drawn box with text in it is not a picture
    assert r["audit"]["chars_in_fallback_copies"] == 5 and r["audit"]["ok"]


def test_symbols_tabs_hyphens_and_hidden_text(tmp_path):
    body = para('<w:r><w:sym w:font="Symbol" w:char="F0B7"/></w:r>', run(" item"), "<w:r><w:tab/></w:r>", "<w:r><w:noBreakHyphen/></w:r>",
                '<w:r><w:rPr><w:vanish/></w:rPr><w:t>secret</w:t></w:r>')
    p = read(tmp_path, body)["blocks"][0]
    assert views.text_of(p, "final") == "• item\t-secret" and p["segments"][-1]["h"] == 1


# ---- the audit ----------------------------------------------------------------------------------------------------------------------

def test_the_audit_reports_text_the_reader_could_not_place(tmp_path):
    r = read(tmp_path, para(run("Kept")) + '<w:p><w:mystery><w:r><w:t>lost!</w:t></w:r></w:mystery></w:p>')
    assert r["audit"]["ok"] is False and r["audit"]["chars_unaccounted"] == 5
    assert r["validation"][0]["rule"] == "text_not_accounted" and r["validation"][0]["severity"] == "error" and r["stats"]["errors"] == 1


def test_variant_tags_are_listed_apart_from_placeholders(tmp_path):
    r = read(tmp_path, para(run("[std &amp; n-hdhp→]Copay is [X] after [after deductible]")) + para(run("[std &amp; n-hdhp→]Other")))
    assert r["variant_tags"] == [{"tag": "std & n-hdhp", "count": 2, "block": "b1"}]
    assert sorted(p["text"] for p in r["placeholders"]) == ["[X]", "[after deductible]"]


def test_entities_are_found_in_the_final_text_only(tmp_path):
    r = read(tmp_path, para(run("Copay "), ins("$30", 1), dele("$20", 2), run(" and 15% at 800-555-0100")))
    got = {(e["type"], e["value"]) for e in r["entities"]}
    assert ("amount", "$30") in got and ("amount", "$20") not in got and ("percent", "15%") in got and ("phone", "800-555-0100") in got


# ---- files that are not what they say -----------------------------------------------------------------------------------------------------

def test_files_that_are_not_documents_are_refused_with_a_reason(tmp_path):
    bad = tmp_path / "x.docx"
    bad.write_bytes(b"not a zip")
    with pytest.raises(ooxml.DocxError, match="not a Word"):
        extract.process(str(bad))
    evil = build(para(run("x")))
    import io, zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(evil)) as zin, zipfile.ZipFile(out, "w") as zout:
        for n in zin.namelist():
            data = zin.read(n)
            if n == "word/document.xml":
                data = b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa">]>' + data.split(b"?>", 1)[1]
            zout.writestr(n, data)
    bomb = tmp_path / "bomb.docx"
    bomb.write_bytes(out.getvalue())
    with pytest.raises(ooxml.DocxError, match="not allowed"):
        extract.process(str(bomb))


# ---- comparison -----------------------------------------------------------------------------------------------------------------------

def doc(tmp_path, name, *paras):
    return extract.process(write(tmp_path / name, "".join(para(run(t)) for t in paras)))


LONG = "This paragraph is long enough to count as moved text and not a coincidence at all."


def test_comparison_reports_added_removed_edited_and_moved_text_with_the_values_that_changed(tmp_path):
    a = doc(tmp_path, "a.docx", "Intro", "Office visit copay is $20 per visit.", "Only in A paragraph about something else entirely here.", LONG, "End")
    b = doc(tmp_path, "b.docx", "Intro", "Office visit copay is $30 per visit.", LONG, "End", "Only in B, a brand new closing statement.")
    c = compare.compare(a, b)
    status = {x["status"] for x in c["changes"]}
    assert c["unchanged"] >= 2 and "modified" in status and "added" in status and "removed" in status
    edit = next(x for x in c["changes"] if x["status"] == "modified")
    assert edit["values"] == {"removed": [{"type": "amount", "value": "$20"}], "added": [{"type": "amount", "value": "$30"}]}
    assert [(w["k"], w["t"]) for w in edit["words"] if w["k"] != "same"] == [("del", "20"), ("ins", "30")]
    assert c["value_changes"] == 1


def test_a_document_compared_with_itself_has_no_differences(tmp_path):
    a = doc(tmp_path, "a.docx", "One", "Two", "Three")
    assert compare.compare(a, a)["total"] == 0


def test_text_moved_to_another_place_is_reported_as_a_move(tmp_path):
    a = doc(tmp_path, "a.docx", LONG, "Middle one stays.", "Middle two stays.", "Middle three stays.")
    b = doc(tmp_path, "b.docx", "Middle one stays.", "Middle two stays.", "Middle three stays.", LONG)
    c = compare.compare(a, b)
    assert sorted(x["status"] for x in c["changes"]) == ["moved_in", "moved_out"]


def test_either_version_of_each_side_can_be_compared(tmp_path):
    a = extract.process(write(tmp_path / "a.docx", para(run("Fee "), dele("$10", 1), ins("$20", 2))))
    same = compare.compare(a, a, "original", "final")
    assert same["counts"]["modified"] == 1 and same["changes"][0]["values"]["added"][0]["value"] == "$20"


def test_table_rows_are_compared_cell_by_cell(tmp_path):
    def table(cost):
        return f"<w:tbl><w:tblGrid/><w:tr><w:tc>{para(run('Visit'))}</w:tc><w:tc>{para(run(cost))}</w:tc></w:tr></w:tbl>"
    a = extract.process(write(tmp_path / "a.docx", table("$10 copay")))
    b = extract.process(write(tmp_path / "b.docx", table("$25 copay")))
    row = compare.compare(a, b)["changes"][0]
    assert row["status"] == "modified" and [c["changed"] for c in row["cells"]] == [False, True]
