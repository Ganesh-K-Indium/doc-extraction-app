"""Charts inside a report page, chart values read from geometry, printed answers, and the text around a lab report's table."""
import asyncio
import os

import pytest

from app.services.pdf.extraction import digital, discover, figures
from app.services.common import vision
from app.services.pdf.reading import pdf_pages

SAMPLES = os.path.join(os.path.dirname(__file__), "..", "..", "sample_data", "healthcare")
WHO = os.path.join(SAMPLES, "public_health", "who_ncd_profile_usa_2011.pdf")
CBC = os.path.join(SAMPLES, "clinical", "lab_cbc_sample_report_testing_com.pdf")
need = lambda p: pytest.mark.skipif(not os.path.exists(p), reason="sample not present")          # noqa: E731


@need(WHO)
def test_charts_inside_a_report_page_are_found_with_their_own_labels():
    """Table shading joins the whole page into one drawing; the pie and the four line charts in it are still found, each with its own
    axis, title and legend, and nothing from the tables beside them."""
    figs = figures.find_digital(WHO, 1, pdf_pages.analyze_page(WHO, 1)["tables"])
    titles = [" ".join(f["labels"]) for f in figs]
    assert len(figs) == 5
    assert "CVD 35%" in titles[0] and "Cancers 23%" in titles[0]
    for name in ("Mean systolic blood pressure", "Mean body mass index", "Mean fasting blood glucose", "Mean total cholesterol"):
        assert sum(name in t for t in titles) == 1
    assert not any("Raised cholesterol" in t or "Obesity" in t for t in titles)          # the risk-factor table beside the charts


def test_a_value_on_an_axis_scale_is_still_an_estimate():
    reading = {"chart": {"series": [{"points": [{"y": "131", "printed": True}, {"y": "35%", "printed": True}, {"y": "5.6", "printed": False}]}]}}
    pts = figures.check_printed(reading, ["119 121 123 125 127 129 131 133", "CVD 35%", "5.0 5.2 5.4 5.6 5.8 6.0"])["chart"]["series"][0]["points"]
    assert [p["estimated"] for p in pts] == [True, False, True]
    assert vision._scales(["1980", "1984", "1988", "35", "23"]) == {"1980", "1984", "1988"}


@need(WHO)
def test_a_printed_answer_is_the_value_when_no_box_is_drawn():
    assert discover.printed_answer(WHO, 1, "NCD treatment and control") == "NR"
    assert discover.printed_answer(WHO, 1, "Cardiovascular diseases") == "Yes"          # "Yes**": the footnote mark is not the answer
    assert discover.printed_answer(WHO, 1, "Raised cholesterol") is None                 # a table row, not a label and its answer


@need(WHO)
def test_text_printed_in_a_chart_is_not_a_table():
    """A reader that pairs a chart's years with its axis ticks makes a table that looks right; the cells sit in the chart, so it goes."""
    figs = figures.find_digital(WHO, 1)
    sys_bp = next(f for f in figs if "Mean systolic blood pressure" in " ".join(f["labels"]))
    x0, y0, x1, y1 = sys_bp["bbox"]
    mid = lambda: [x0 + 2, (y0 + y1) / 2, x0 + 20, (y0 + y1) / 2 + 6]                 # noqa: E731
    cell = lambda v, b: {"value": v, "status": "agreed", "bbox": b}                     # noqa: E731
    tables = {"trend": [{"year": cell("1980", mid()), "bp": cell("133", mid())}, {"year": cell("1984", mid()), "bp": cell("131", mid())}],
              "risk": [{"item": cell("Obesity", [60, 100, 120, 110]), "total": cell("33.0", [200, 100, 230, 110])}]}
    fields = {"tick": cell("127", mid()), "income": cell("High", [60, 60, 90, 70])}
    discover.drop_figure_text(WHO, 1, fields, tables)
    assert list(tables) == ["risk"] and list(fields) == ["income"]


def test_a_wrapped_label_returned_twice_is_one_row():
    c = lambda v: {"value": v}                                                           # noqa: E731
    tables = {"t": [{"a": c("NCD deaths under age 60"), "m": c("19.2"), "f": c("12.1")},
                    {"a": c("NCD deaths under age 60 (percent of all NCD deaths)"), "m": c("19.2"), "f": c(None)},
                    {"a": c("All NCDs"), "m": c("458.2"), "f": c("325.7")},
                    {"a": c("Age-standardized death rate per 100 000"), "m": c("458.2"), "f": c("325.7")},
                    {"a": c("Fees"), "m": c("0.00"), "f": c("0.00")}, {"a": c("Taxes"), "m": c("0.00"), "f": c("0.00")}]}
    discover.merge_split_rows(tables)
    rows = [[x["value"] for x in r.values()] for r in tables["t"]]
    assert rows == [["NCD deaths under age 60 (percent of all NCD deaths)", "19.2", "12.1"], ["All NCDs", "458.2", "325.7"],
                    ["Fees", "0.00", "0.00"], ["Taxes", "0.00", "0.00"]]          # rows of zeros are not duplicates of each other


@need(CBC)
def test_the_lines_under_a_lab_table_are_fields_not_rows():
    info = pdf_pages.analyze_page(CBC, 1)
    tables = [t for t in info["tables"] if digital.is_amount_table(t)]
    got = asyncio.run(digital.read_page(CBC, 1, info["text"].splitlines(), tables))
    rows = [r for rs in got["tables"].values() for r in rs]
    firsts = [str(next(iter(r.values()))["value"]) for r in rows]
    assert not any("END OF REPORT" in f or f.startswith("Flag Key") for f in firsts)
    assert len(rows) == 21
    assert got["fields"]["comment"]["value"].startswith("**Hgb of 6.5 and Hct of 19.5 reported to Dr. J Smith")


@need(WHO)
def test_a_cell_placed_on_another_copy_of_its_text_moves_to_its_row():
    """"34.8" is printed in two rows and "Chronic respiratory diseases" also in a list further down: each cell goes back to its row's line."""
    def at(text, nth=0):
        import pymupdf
        ws = [w for w in pymupdf.open(WHO)[0].get_text("words") if w[4] == text]
        return list(ws[nth][:4])
    row = {"item": {"value": "Obesity", "bbox": at("Obesity")}, "m": {"value": "31.1", "bbox": at("31.1")},
           "f": {"value": "34.8", "bbox": at("34.8", 0)}, "t": {"value": "33.0", "bbox": at("33.0")}}
    assert discover.place_row_cells(WHO, 1, {"t": [row]}) == 1
    mids = [(c["bbox"][1] + c["bbox"][3]) / 2 for c in row.values()]
    assert max(mids) - min(mids) <= discover.ROW_TOL


def test_a_list_of_answers_returned_again_as_a_table_is_dropped():
    fields = {"cancer": {"label": "Cancer", "value": "Yes"}, "ncd_treatment": {"label": "NCD treatment and control", "value": "NR"}}
    c = lambda v: {"value": v}                                                           # noqa: E731
    tables = {"policy": [{"a": c("Cancer"), "b": c("Yes**")}, {"a": c("There is funding available for: NCD treatment and control"), "b": c("NR")}],
              "empty": [{"a": c(None), "b": c(None)}],
              "risk": [{"a": c("Obesity"), "b": c("33.0")}]}
    discover.drop_repeated_answers(fields, tables)
    assert list(tables) == ["risk"]
