"""Tests for the report scripts and the two decks. The decks are built from the saved answers."""
from __future__ import annotations

import re
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

import pytest
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Pt

import shared
import weekly_sales, product_mix, visit_activity, display_checks  # noqa: F401  (importing registers the slides)

REPORTS = Path(shared.__file__).resolve().parent
WEEKLY, VISIT = shared.WEEKLY_DECK, shared.VISIT_DECK
COMPANY = "Example Drinks Co"
QUERY_OF_SLIDE = {
    (WEEKLY, 1): "headline", (WEEKLY, 2): "sales_by_region", (WEEKLY, 3): "weekly_trend",
    (WEEKLY, 4): "sales_by_category", (WEEKLY, 5): "top_products", (WEEKLY, 6): "discount_by_channel",
    (VISIT, 1): "visit_headline", (VISIT, 2): "visits_by_region", (VISIT, 3): "coverage_by_week",
    (VISIT, 4): "compliance_by_region", (VISIT, 5): "lowest_compliance",
}
# A slide may send a second query of its own, from a helper in shared.py.
EXTRA_QUERY = {(VISIT, 1): "average_visit_minutes"}
CHART_OF_SLIDE = {
    WEEKLY: [None, "COLUMN_CLUSTERED", "LINE_MARKERS", "DOUGHNUT", "BAR_CLUSTERED", "COLUMN_CLUSTERED"],
    VISIT: [None, "COLUMN_CLUSTERED", "LINE_MARKERS", "BAR_CLUSTERED", None],
}


def build(tmp_path) -> dict:
    """Build both decks into tmp_path. Returns {deck name: path}."""
    weekly, visit = shared.build_all(tmp_path)
    return {WEEKLY: weekly, VISIT: visit}


def slides_of(path) -> list:
    """The slides of a saved deck, in order."""
    return list(Presentation(str(path)).slides)


def chart_kind(page):
    """The chart type name on a slide, or None when the slide has no chart."""
    for shape in page.shapes:
        if shape.has_chart:
            return shape.chart.chart_type.name
    return None


def name_fields(xml: bytes) -> list:
    """(field, text) pairs for the parts of a properties file that can hold a person or company name."""
    fields = ("creator", "lastModifiedBy", "Company", "Manager")
    found = []
    for element in ElementTree.fromstring(xml).iter():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag in fields:
            found.append((tag, (element.text or "").strip()))
    return found


def check_text_sizes(shape) -> None:
    """Text is 14 pt or more. Chart text is 12 pt, and every chart has data labels."""
    runs = []
    if shape.has_text_frame:
        runs = [run for paragraph in shape.text_frame.paragraphs for run in paragraph.runs]
    if shape.has_table:
        cells = [cell for row in shape.table.rows for cell in row.cells]
        runs = [run for cell in cells for paragraph in cell.text_frame.paragraphs for run in paragraph.runs]
    assert all(run.font.size is not None and run.font.size >= Pt(14) for run in runs)
    if shape.has_chart:
        plot = shape.chart.plots[0]
        assert plot.has_data_labels
        assert shape.chart.font.size == Pt(12) and plot.data_labels.font.size == Pt(12)


def adds_one(prs) -> None:
    """A scratch slide function that adds one slide."""
    shared.kpi_slide(prs, 1, {"A": 1}, (("A", "A", "amount"),))


def adds_none(prs) -> None:
    """A scratch slide function that adds no slide."""


def test_both_decks_build_with_the_planned_slides(tmp_path, monkeypatch):
    """Both decks build with the planned titles, charts, table and layout, and a wrong slide count fails."""
    paths = build(tmp_path)

    # File names and slide counts.
    assert paths[WEEKLY].name == "weekly_sales_review.pptx"
    assert paths[VISIT].name == "field_visit_review.pptx"
    assert len(slides_of(paths[WEEKLY])) == 6
    assert len(slides_of(paths[VISIT])) == 5

    # Titles follow the registry, and each slide has the footer.
    footer = f"Week {shared.current_week()}. Invented data."
    for deck, path in paths.items():
        planned = [item for item in shared.registered_slides() if item["deck"] == deck]
        assert [item["number"] for item in planned] == list(range(1, len(planned) + 1))
        pages = slides_of(path)
        assert [page.shapes.title.text_frame.text for page in pages] == [item["title"] for item in planned]
        for page in pages:
            texts = [shape.text_frame.text for shape in page.shapes if shape.has_text_frame]
            assert footer in texts

    # Charts, tiles and the table are native shapes.
    kinds = {deck: [chart_kind(page) for page in slides_of(path)] for deck, path in paths.items()}
    assert kinds == CHART_OF_SLIDE
    assert sum(kind is not None for deck in kinds for kind in kinds[deck]) >= 8
    last = slides_of(paths[VISIT])[-1]
    assert any(shape.has_table for shape in last.shapes)
    assert sum(1 for shape in last.shapes if shape.has_table and len(shape.table.rows) == 6) == 1
    for path in paths.values():
        first = slides_of(path)[0]
        tiles = [shape for shape in first.shapes if shape.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE]
        assert len(tiles) == 4

    # Shapes fit the slide, never overlap, and text is large enough.
    for path in paths.values():
        prs = Presentation(str(path))
        assert (prs.slide_width, prs.slide_height) == (12192000, 6858000)
        for page in prs.slides:
            boxes = [(s.left, s.top, s.left + s.width, s.top + s.height) for s in page.shapes]
            for left, top, right, bottom in boxes:
                assert 0 < left < right <= prs.slide_width and 0 < top < bottom <= prs.slide_height
            for number, one in enumerate(boxes):
                for other in boxes[number + 1:]:
                    assert one[2] <= other[0] or other[2] <= one[0] or one[3] <= other[1] or other[3] <= one[1]
            for shape in page.shapes:
                check_text_sizes(shape)

    # A slide that adds the wrong number of slides makes build_deck raise. The registry is swapped only here.
    with monkeypatch.context() as patch:
        patch.setattr(shared, "_SLIDES", [])
        shared.slide("Scratch", 1, "First")(adds_one)
        shared.slide("Scratch", 3, "Third")(adds_none)
        with pytest.raises(shared.DeckError, match="1 to 2"):
            shared.build_deck("Scratch", tmp_path / "gap.pptx")
        patch.setattr(shared, "_SLIDES", [])
        shared.slide("Scratch", 1, "First")(adds_one)
        shared.slide("Scratch", 2, "Second")(adds_none)
        with pytest.raises(shared.DeckError, match="Second"):
            shared.build_deck("Scratch", tmp_path / "wrong.pptx")
        assert not (tmp_path / "wrong.pptx").exists()
        with shared.recording() as events:
            shared.run_dax("latest_week", "EVALUATE ROW ( 1, 2 )")
        assert events[0]["deck"] is None


def test_document_properties_are_fixed_and_hold_no_personal_names(tmp_path):
    """Core properties are fixed, and neither properties file holds a name other than the fixed ones."""
    for deck, path in build(tmp_path).items():
        props = Presentation(str(path)).core_properties
        assert (props.author, props.last_modified_by) == (COMPANY, COMPANY)
        assert (props.title, props.subject, props.comments) == (deck, "Invented data", "Built from invented data")
        assert (props.keywords, props.category, props.revision) == ("", "", 1)
        assert props.created == props.modified == datetime(2026, 12, 1, 9, 0, 0)
        with zipfile.ZipFile(path) as package:
            core = name_fields(package.read("docProps/core.xml"))
            app = name_fields(package.read("docProps/app.xml"))
        assert ("creator", COMPANY) in core and ("lastModifiedBy", COMPANY) in core
        assert all(text in ("", COMPANY) for _, text in core + app)


def test_run_dax_answer_files_and_recording(tmp_path, monkeypatch):
    """run_dax reads saved answers, every query has one answer file, and recording sees what each slide asks."""
    # run_dax gives plain keys and numbers, and a missing answer fails.
    rows = shared.run_dax("sales_by_region", "this text is ignored")
    assert set(rows[0]) == {"Region", "Net Sales", "Net Sales LW", "Sales vs Target %"}
    assert isinstance(rows[0]["Region"], str) and isinstance(rows[0]["Net Sales"], float)
    assert isinstance(shared.current_week(), int)
    with pytest.raises(FileNotFoundError, match="no_such_query"):
        shared.run_dax("no_such_query", "EVALUATE ROW ( 1, 2 )")

    # Header and number rules, shown on a small file made here.
    (tmp_path / "made_up.csv").write_text(
        "Shops[Shop Name],[Visit Count],Calendar[Week Start],[Ratio %]\nShop 001,12,2026-10-05,0.25\n",
        encoding="utf-8", newline="\n")
    expected = [{"Shop Name": "Shop 001", "Visit Count": 12, "Week Start": "2026-10-05", "Ratio %": 0.25}]
    with monkeypatch.context() as patch:
        patch.setattr(shared, "ANSWERS_DIR", tmp_path)
        assert shared.run_dax("made_up", "ignored") == expected

    # The week filters have values only after operators.
    assert shared.week_is(48) == "'Calendar'[Week Number] = 48"
    assert shared.last_weeks(48, 8) == "'Calendar'[Week Number] > 48 - 8 && 'Calendar'[Week Number] <= 48"

    # Every run_dax call in the report scripts has an answer file, and each answer file is used once.
    names = []
    for path in sorted(REPORTS.glob("*.py")):
        lines = path.read_text(encoding="utf-8").splitlines()
        code = "\n".join(line for line in lines if not line.lstrip().startswith("#"))  # skip comment lines
        names += re.findall(r'\brun_dax\(\s*"([A-Za-z0-9_]+)"', code)
    files = sorted(path.stem for path in shared.ANSWERS_DIR.glob("*.csv"))
    assert len(files) == 13
    assert sorted(names) == files

    # recording() sees each slide's own queries and the latest week.
    registered = shared.registered_slides()
    assert {(item["deck"], item["number"]) for item in registered} == set(QUERY_OF_SLIDE)
    assert [(item["deck"], item["number"]) for item in registered] == sorted(QUERY_OF_SLIDE)
    assert set(registered[0]) == {"deck", "number", "title", "function", "module"}
    with shared.recording() as events:
        shared.build_all(tmp_path / "decks")
    total = 2 * len(QUERY_OF_SLIDE) + len(EXTRA_QUERY)
    assert len(events) == total
    for (deck, number), query in QUERY_OF_SLIDE.items():
        seen = [event for event in events if (event["deck"], event["number"]) == (deck, number)]
        wanted = [query, "latest_week", *([EXTRA_QUERY[(deck, number)]] if (deck, number) in EXTRA_QUERY else [])]
        assert sorted(event["query"] for event in seen) == sorted(wanted)
        assert all("EVALUATE" in event["dax"] and event["title"] for event in seen)
    shared.run_dax("latest_week", "not recorded: the block has ended")
    assert len(events) == total
    with shared.recording() as outside:
        shared.run_dax("latest_week", "EVALUATE ROW ( 1, 2 )")
    assert (outside[0]["deck"], outside[0]["number"], outside[0]["title"]) == (None, None, None)
