"""A table is shown once, and a value gets a box wherever the page prints it (locate.py, structure.py, pipeline._ground_from_layout)."""
import pymupdf as fitz

from app.services.pdf import pipeline
from app.services.pdf.extraction import structure as st
from app.services.pdf.reading import locate, pdf_pages


def row(y, *cells, h=0.012):
    return [(c[0], c[1], y, c[2] if len(c) > 2 else c[1] + 0.012 * len(c[0]) * 0.5, y + h) for c in cells]


def _table_pdf(tmp_path):
    """Three columns; the middle cell wraps onto three lines, so the words beside it sit between its own lines."""
    doc = fitz.open()
    page = doc.new_page()
    for (x, y, text) in [(50, 100, "CONT"), (200, 100, "Controls the comparator thresholds, and"), (200, 112, "allows a bypass capacitor to be"),
                         (200, 124, "connected to the pin"), (470, 100, "Input"),
                         (50, 150, "NC"), (200, 150, "Size 4.9mm × 6mm"), (470, 150, "n/a")]:
        page.insert_text((x, y), text, fontsize=9)
    path = str(tmp_path / "t.pdf")
    doc.save(path)
    return path


def test_a_cell_that_wraps_over_several_lines_is_boxed_as_one(tmp_path):
    path = _table_pdf(tmp_path)
    cells = ["CONT", "Controls the comparator thresholds, and allows a bypass capacitor to be connected to the pin", "Input"]
    boxes = locate.in_order(path, 1, [0, 80, 600, 170], cells)
    assert all(boxes)
    wrapped = boxes[1]
    assert wrapped[0] >= 195 and wrapped[2] < 460 and wrapped[3] - wrapped[1] > 25        # three lines tall, in its own column
    assert boxes[0][2] < wrapped[0] and boxes[2][0] > wrapped[2]                             # and not swallowing its neighbours


def test_a_symbol_the_page_prints_and_the_cell_drops_does_not_break_the_match(tmp_path):
    path = _table_pdf(tmp_path)
    box = locate.in_order(path, 1, [0, 140, 600, 170], ["Size 4.9mm 6mm"])[0]
    assert box is not None and box[0] >= 195


def test_a_value_that_is_not_on_the_page_still_gets_no_box(tmp_path):
    path = _table_pdf(tmp_path)
    assert locate.in_order(path, 1, [0, 80, 600, 170], ["Controls something else entirely, and has many words in it"]) == [None]


def test_words_of_a_layout_are_boxed_in_points_and_searched():
    cells = [[("Last Name: Morgan", 0.1, 0.20, 0.5, 0.22)], [("Phone 201-555-0148", 0.1, 0.30, 0.6, 0.32)]]
    words = locate.words_from_cells(cells, {"width": 600, "height": 800})
    hit = locate.search(words, "Morgan", "Last Name")
    assert hit and 210 <= hit[0][0] <= 220 and hit[0][2] == 300 and hit[0][1] == 160          # the last of three words, in points
    assert locate.search(words, "Nobody", None) is None


def test_a_ruled_grid_measured_in_a_scan_takes_in_rows_the_engine_read_differently():
    # the grid's own text (from the scan's OCR layer) is rougher than the page layout's; the rows are still the table's
    rows = [row(0.05, ("Medication Test", 0.1), ("Status", 0.5)), row(0.10, ("Complete Blood Count", 0.1), ("Done", 0.5)),
            row(0.13, ("Vitamin D Level", 0.1), ("Done", 0.5)), row(0.16, ("Lipid Panel", 0.1), ("Done", 0.5))]
    given = {"bbox": [0.05, 0.03, 0.9, 0.2], "columns": ["Medication Test", "Status"],
             "rows": [["Complete Blood! Count", "Deane"], ["Vitanun D Level", "Done"], ["Lipid Panel", "Dane"]], "method": "grid"}
    plain = st.build_page(rows, tables=[dict(given)])
    assert [b["type"] for b in plain["blocks"]] != ["table"]                    # without the grid's rules the unmatched row is left outside the table
    page = st.build_page(rows, tables=[{**given, "measured_in_scan": True}])
    assert [b["type"] for b in page["blocks"]] == ["table"] and len(page["blocks"][0]["rows"]) == 3


def test_a_heading_above_a_measured_grid_stays_a_heading():
    rows = [row(0.02, ("Medical Tests", 0.1), h=0.02), row(0.10, ("Lipid Panel", 0.1), ("Done", 0.5)), row(0.13, ("Urine Analysis", 0.1), ("Pending", 0.5))]
    given = {"bbox": [0.05, 0.08, 0.9, 0.2], "columns": ["Test", "Status"], "rows": [["Lipid Panel", "Dane"], ["Unine Analysis", "Pending"]],
             "method": "grid", "measured_in_scan": True}
    page = st.build_page(rows, tables=[given])
    assert [b["type"] for b in page["blocks"]] == ["heading", "table"]


def test_a_scan_value_the_text_layer_missed_is_boxed_from_the_layout_and_a_list_by_its_items(tmp_path):
    doc = fitz.open()
    doc.new_page().insert_text((100, 300), "Place of Service: Office", fontsize=10)
    work = str(tmp_path / "w.pdf")
    doc.save(work)
    layout = [[("Last Name: Morgan", 0.1, 0.20, 0.5, 0.22)]]
    forms = [{"fields": {"last": {"value": "Morgan", "status": "agreed", "label": "Last Name", "bbox": None, "page": 1},
                         "place": {"value": ["Office"], "status": "review", "label": "Place of Service", "bbox": None, "page": 1},
                         "gone": {"value": "Nowhere", "status": "agreed", "label": "x", "bbox": None, "page": 1},
                         "empty": {"value": None, "status": "empty", "bbox": None, "page": 1}},
              "tables": {"t": [{"c": {"value": "Morgan", "status": "agreed", "label": "c", "bbox": None, "page": 1}}]}}]
    by_num = {1: {"page": 1, "source": "ocr-local", "size": {"width": 600, "height": 800}, "_layout": layout}}
    assert pipeline._ground_from_layout(forms, by_num, work) == 3
    f = forms[0]["fields"]
    assert f["last"]["bbox"] and f["place"]["bbox"] and f["place"]["bbox"][0] > 100 and f["gone"]["bbox"] is None and f["empty"]["bbox"] is None
    assert forms[0]["tables"]["t"][0]["c"]["bbox"]


def test_a_measured_scan_table_is_read_from_the_better_engines_words(tmp_path):
    # no rules in a blank page: the tables are returned unchanged
    doc = fitz.open()
    doc.new_page()
    path = str(tmp_path / "b.pdf")
    doc.save(path)
    found = [{"bbox": [10, 10, 100, 100], "rows": [["a", "b"]], "method": "grid"}]
    assert pdf_pages.scan_tables(path, 1, [[("x", 0.1, 0.1, 0.2, 0.2)]], {"width": 612, "height": 792}, found) is found
