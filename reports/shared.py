"""Shared helpers for the report scripts.

run_dax() is a stand-in for a call to the model. It ignores the DAX text and
returns the saved answer that has the same query name, from data/answers.
This file also holds the slide registry, the deck builder and the small
slide helpers that the report scripts use.
"""
from __future__ import annotations

import csv
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Inches, Pt

ANSWERS_DIR = Path(__file__).resolve().parents[1] / "data" / "answers"
WEEKLY_DECK = "Weekly Sales Review"
VISIT_DECK = "Field Visit Review"
COMPANY = "Example Drinks Co"

# Column names that more than one script uses.
REGION = "Shops[Region]"
CHANNEL = "Shops[Channel]"
WEEK_NUMBER = "'Calendar'[Week Number]"
WEEK_START = "'Calendar'[Week Start]"

# The first query every slide sends, through current_week().
LATEST_WEEK_DAX = """EVALUATE ROW ( "Week", MAX ( 'Calendar'[Week Number] ) )"""

# Slide layout in EMU (914400 per inch). 16:9, which is 13.333 by 7.5 inches.
SLIDE_W = 12192000
SLIDE_H = 6858000
MARGIN = Inches(0.6)
CONTENT_W = SLIDE_W - 2 * MARGIN
TITLE_BOX = (MARGIN, Inches(0.4), CONTENT_W, Inches(1.0))   # 0.4 to 1.4 in
BODY_TOP = Inches(1.6)
BODY_FULL = Inches(5.0)                                       # 1.6 to 6.6 in
BODY_SHORT = Inches(4.3)                                      # 1.6 to 5.9 in, leaves room for a note
NOTE_BOX = (MARGIN, Inches(6.0), CONTENT_W, Inches(0.65))     # 6.0 to 6.65 in
FOOT_BOX = (MARGIN, Inches(6.75), CONTENT_W, Inches(0.4))     # 6.75 to 7.15 in
TILE_TOP = Inches(2.2)
TILE_H = Inches(3.0)
ROW_H = Inches(0.7)

# Text sizes in points. Chart text is 12, all other text is 14 or more.
TITLE_PT, BODY_PT, CHART_PT, TABLE_PT = 32, 14, 12, 16

NAVY = RGBColor(0x1F, 0x38, 0x64)
INK = RGBColor(0x26, 0x26, 0x26)
LABEL = RGBColor(0x40, 0x40, 0x40)
GREY = RGBColor(0x59, 0x59, 0x59)
GRID = RGBColor(0xD9, 0xD9, 0xD9)
TILE_FILL = RGBColor(0xE8, 0xEE, 0xF6)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
ORANGE = RGBColor(0xC5, 0x5A, 0x11)
BAR_COLOURS = (NAVY, ORANGE)
RING_COLOURS = (NAVY, ORANGE, RGBColor(0x54, 0x82, 0x35), RGBColor(0x70, 0x30, 0xA0),
                RGBColor(0x7F, 0x60, 0x00), RGBColor(0x2E, 0x75, 0xB6))

CHART_KINDS = {
    "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
    "bar": XL_CHART_TYPE.BAR_CLUSTERED,
    "line": XL_CHART_TYPE.LINE_MARKERS,
    "doughnut": XL_CHART_TYPE.DOUGHNUT,
}
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_SLIDES: list[dict] = []        # every slide registered by @slide
_OBSERVERS: list = []           # functions called for every run_dax call
_CURRENT: dict | None = None    # the slide that build_deck is running now


class DeckError(AssertionError):
    """A deck cannot be built the way its slides declare it."""


# ---------------------------------------------------------------- queries

def run_dax(name: str, dax: str) -> list[dict]:
    """Stand-in for a model query: ignore the DAX and return the saved answer."""
    event = {"deck": None, "number": None, "title": None, "query": name, "dax": dax}
    if _CURRENT is not None:
        event.update(deck=_CURRENT["deck"], number=_CURRENT["number"], title=_CURRENT["title"])
    for observer in list(_OBSERVERS):
        observer(event)
    path = ANSWERS_DIR / (name + ".csv")
    if not path.is_file():
        raise FileNotFoundError(f"No saved answer for query '{name}'. Expected {name}.csv in the answers folder.")
    return _read_answer(path)


def _read_answer(path: Path) -> list[dict]:
    """Read one answer file. Headers become plain names and numbers become numbers."""
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return [{_plain_name(key): _plain_value(value) for key, value in row.items()}
                for row in csv.DictReader(handle)]


def _plain_name(header: str) -> str:
    """Shops[Region] becomes Region, and [Net Sales] becomes Net Sales."""
    found = re.search(r"\[([^\[\]]*)\]\s*$", header)
    return found.group(1) if found else header.strip()


def _plain_value(text: str):
    """Turn '12' into 12 and '0.25' into 0.25. Other text stays as it is."""
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d+\.\d+", text):
        return float(text)
    return text


def current_week() -> int:
    """Ask the model for the latest week number."""
    rows = run_dax("latest_week", LATEST_WEEK_DAX)
    return int(rows[0]["Week"])


def week_is(week) -> str:
    """DAX filter text for one week."""
    return f"'Calendar'[Week Number] = {week}"


def last_weeks(week, count) -> str:
    """DAX filter text for the last `count` weeks, up to and including `week`."""
    return f"'Calendar'[Week Number] > {week} - {count} && 'Calendar'[Week Number] <= {week}"


def average_visit_minutes(week: int) -> float:
    """Ask the model for the average length of a visit in one week. The visits slide shows it under its tiles."""
    rows = run_dax("average_visit_minutes", f"""
EVALUATE
CALCULATETABLE ( ROW ( "Avg Visit Minutes", [Avg Visit Minutes] ), {week_is(week)} )
""")
    return rows[0]["Avg Visit Minutes"]


@contextmanager
def recording():
    """Collect one event for every run_dax call made inside the with block."""
    events: list[dict] = []
    observer = events.append
    _OBSERVERS.append(observer)
    try:
        yield events
    finally:
        _OBSERVERS.remove(observer)


# ---------------------------------------------------------------- registry

def slide(deck: str, number: int, title: str):
    """Decorator that registers a slide function. The function is returned unchanged."""
    def register(function):
        _SLIDES.append({"deck": deck, "number": number, "title": title,
                        "function": function, "module": function.__module__})
        return function
    return register


def registered_slides() -> list[dict]:
    """Every registered slide, sorted by deck and then by number."""
    ordered = sorted(_SLIDES, key=lambda item: (item["deck"], item["number"]))
    return [dict(item) for item in ordered]


# ---------------------------------------------------------------- values for slides

def amount(value) -> str:
    """12345.6 becomes 12,346."""
    return f"{value:,.0f}"


def pct(value) -> str:
    """0.1234 becomes 12.3%."""
    return f"{value:.1%}"


def change(value) -> str:
    """0.034 becomes +3.4%."""
    return f"{value:+.1%}"


FORMATS = {"text": str, "amount": amount, "pct": pct, "change": change}


def column(rows: list[dict], key: str) -> list:
    """One value per row."""
    return [row[key] for row in rows]


def short_date(text: str) -> str:
    """2026-10-12 becomes 12 Oct."""
    _, month, day = text[:10].split("-")
    return f"{int(day)} {MONTHS[int(month) - 1]}"


def dates(rows: list[dict], key: str) -> list[str]:
    """Short date labels for a column of ISO dates."""
    return [short_date(row[key]) for row in rows]


def tagged(rows: list[dict], key: str, extra_key: str, word: str = "") -> list[str]:
    """Labels such as 'Cola 330ml (1,234 units)'. With no word: 'Cola (14,092)'."""
    unit = " " + word if word else ""
    return [f"{row[key]} ({amount(row[extra_key])}{unit})" for row in rows]


def summary(rows: list[dict], label_key: str, value_key: str) -> str:
    """One line such as 'North 103.4%, South 98.1%' from fractions."""
    return ", ".join(f"{row[label_key]} {pct(row[value_key])}" for row in rows)


def footer_text(week: int) -> str:
    """The small line at the bottom of every slide."""
    return f"Week {week}. Invented data."


# ---------------------------------------------------------------- slide helpers

def _style(font, size: int, colour: RGBColor, bold: bool = False) -> None:
    """Set the size, weight and colour of a font."""
    font.size = Pt(size)
    font.bold = bold
    font.color.rgb = colour


def _text_box(page, box, text: str, size: int, colour: RGBColor) -> None:
    """Add a fixed-size text box. box is (left, top, width, height)."""
    frame = page.shapes.add_textbox(*box).text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    run = frame.paragraphs[0].add_run()
    run.text = text
    _style(run.font, size, colour)


def _new_slide(prs, week: int):
    """Add one Title Only slide with the registered title and the footer."""
    if _CURRENT is None:
        raise RuntimeError("Slide helpers only work while build_deck is running a slide.")
    page = prs.slides.add_slide(prs.slide_layouts[5])
    title = page.shapes.title
    title.left, title.top, title.width, title.height = TITLE_BOX
    frame = title.text_frame
    frame.text = _CURRENT["title"]
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    frame.paragraphs[0].alignment = PP_ALIGN.LEFT
    _style(frame.paragraphs[0].runs[0].font, TITLE_PT, NAVY, bold=True)
    _text_box(page, FOOT_BOX, footer_text(week), BODY_PT, GREY)
    return page


def _centred(paragraph, text: str, size: int, colour: RGBColor, bold: bool = False) -> None:
    """Fill one centred paragraph."""
    paragraph.alignment = PP_ALIGN.CENTER
    run = paragraph.add_run()
    run.text = text
    _style(run.font, size, colour, bold)


def kpi_slide(prs, week: int, row: dict, tiles, note: str = "") -> None:
    """Add a slide of big-number tiles, with an optional line of text under them. Each tile is (label, key in row, kind of format)."""
    page = _new_slide(prs, week)
    gap = Inches(0.3)
    width = (CONTENT_W - gap * (len(tiles) - 1)) // len(tiles)
    for index, (label, key, kind) in enumerate(tiles):
        tile = page.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, MARGIN + index * (width + gap),
                                     TILE_TOP, width, TILE_H)
        tile.adjustments[0] = 0.06
        tile.fill.solid()
        tile.fill.fore_color.rgb = TILE_FILL
        tile.line.fill.background()
        tile.shadow.inherit = False
        frame = tile.text_frame
        frame.word_wrap = True
        frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        _centred(frame.paragraphs[0], label, 18, LABEL)
        _centred(frame.add_paragraph(), FORMATS[kind](row[key]), 40, NAVY, bold=True)
    if note:
        _text_box(page, NOTE_BOX, note, BODY_PT, INK)


def chart_slide(prs, week: int, kind: str, categories, series: dict,
                fmt: str = "#,##0", note: str = "") -> None:
    """Add a slide with one native chart. series maps a legend name to its list of values."""
    page = _new_slide(prs, week)
    data = CategoryChartData(number_format=fmt)
    data.categories = list(categories)
    for name, values in series.items():
        data.add_series(name, list(values))
    height = BODY_SHORT if note else BODY_FULL
    chart = page.shapes.add_chart(CHART_KINDS[kind], MARGIN, BODY_TOP, CONTENT_W, height, data).chart
    _style_chart(chart, kind, fmt)
    if note:
        _text_box(page, NOTE_BOX, note, BODY_PT, INK)


def _style_chart(chart, kind: str, fmt: str) -> None:
    """Text size, colours, data labels, legend and axes."""
    plot = chart.plots[0]
    chart.has_title = False
    chart.font.size = Pt(CHART_PT)
    chart.font.color.rgb = INK
    chart.has_legend = len(plot.series) > 1 or kind == "doughnut"
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.RIGHT if kind == "doughnut" else XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        chart.legend.font.size = Pt(CHART_PT)
    plot.has_data_labels = True
    labels = plot.data_labels
    labels.show_value = True
    labels.font.size = Pt(CHART_PT)
    labels.number_format = fmt
    labels.number_format_is_linked = False
    if kind == "doughnut":
        _style_ring(plot, labels)
        return
    if kind == "line":
        _style_lines(plot, labels)
    else:
        _style_bars(plot, labels)
    _style_axes(chart, kind, fmt)


def _style_bars(plot, labels) -> None:
    """Solid bars with the value outside the end of each bar."""
    plot.gap_width = 70
    for index, series in enumerate(plot.series):
        series.format.fill.solid()
        series.format.fill.fore_color.rgb = BAR_COLOURS[index % len(BAR_COLOURS)]
    labels.position = XL_LABEL_POSITION.OUTSIDE_END


def _style_lines(plot, labels) -> None:
    """A thick line with round markers and the value above each marker."""
    for series in plot.series:
        series.smooth = False
        series.format.line.color.rgb = NAVY
        series.format.line.width = Pt(3)
        series.marker.style = XL_MARKER_STYLE.CIRCLE
        series.marker.size = 9
        series.marker.format.fill.solid()
        series.marker.format.fill.fore_color.rgb = NAVY
        series.marker.format.line.color.rgb = NAVY
    labels.position = XL_LABEL_POSITION.ABOVE


def _style_ring(plot, labels) -> None:
    """A doughnut shows each share as a percentage. These charts have no label position."""
    labels.show_value = False
    labels.show_percentage = True
    labels.number_format = "0.0%"
    labels.font.bold = True
    labels.font.color.rgb = WHITE
    series = plot.series[0]
    for index in range(len(series.points)):
        point = series.points[index]
        point.format.fill.solid()
        point.format.fill.fore_color.rgb = RING_COLOURS[index % len(RING_COLOURS)]
        point.format.line.color.rgb = WHITE


def _style_axes(chart, kind: str, fmt: str) -> None:
    """Quiet axes. Bar charts hide the value axis because every bar has a label."""
    category, value = chart.category_axis, chart.value_axis
    category.tick_labels.font.size = Pt(CHART_PT)
    category.format.line.color.rgb = GRID
    category.has_major_gridlines = False
    value.tick_labels.font.size = Pt(CHART_PT)
    value.tick_labels.number_format = fmt
    value.tick_labels.number_format_is_linked = False
    value.format.line.fill.background()
    value.has_major_gridlines = kind != "bar"
    if kind != "bar":
        value.major_gridlines.format.line.color.rgb = GRID
    if kind != "line":
        value.minimum_scale = 0
    if kind == "bar":
        category.reverse_order = True
        value.visible = False


def table_slide(prs, week: int, rows: list[dict], columns) -> None:
    """Add a slide with a native table. Each column is (header, key in row, kind of format)."""
    page = _new_slide(prs, week)
    count = len(rows) + 1
    table = page.shapes.add_table(count, len(columns), MARGIN, BODY_TOP, CONTENT_W, ROW_H * count).table
    weights = [3 if kind == "text" else 2 for _, _, kind in columns]
    used = 0
    for index, weight in enumerate(weights):
        width = CONTENT_W - used if index == len(weights) - 1 else CONTENT_W * weight // sum(weights)
        table.columns[index].width = width
        used += width
    for position in range(count):
        table.rows[position].height = ROW_H
    for number, (header, key, kind) in enumerate(columns):
        right = kind != "text"
        _cell(table.cell(0, number), header, NAVY, WHITE, right, bold=True)
        for position, row in enumerate(rows, start=1):
            fill = TILE_FILL if position % 2 == 0 else WHITE
            _cell(table.cell(position, number), FORMATS[kind](row[key]), fill, INK, right)


def _cell(cell, text: str, fill: RGBColor, colour: RGBColor, right: bool, bold: bool = False) -> None:
    """Fill one table cell."""
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    cell.fill.solid()
    cell.fill.fore_color.rgb = fill
    paragraph = cell.text_frame.paragraphs[0]
    paragraph.alignment = PP_ALIGN.RIGHT if right else PP_ALIGN.LEFT
    run = paragraph.add_run()
    run.text = text
    _style(run.font, TABLE_PT, colour, bold)


# ---------------------------------------------------------------- decks

def build_deck(deck: str, out_path) -> Path:
    """Build one deck. Slides run in number order and each one must add exactly one slide."""
    global _CURRENT
    slides = [item for item in registered_slides() if item["deck"] == deck]
    numbers = [item["number"] for item in slides]
    if numbers != list(range(1, len(slides) + 1)) or not slides:
        raise DeckError(f"Deck '{deck}' needs slide numbers 1 to {len(slides)} with no gaps or repeats. Found {numbers}.")
    prs = Presentation()
    prs.slide_width = SLIDE_W
    prs.slide_height = SLIDE_H
    for item in slides:
        _CURRENT = {"deck": deck, "number": item["number"], "title": item["title"]}
        try:
            item["function"](prs)
        finally:
            _CURRENT = None
        _check_place(prs, deck, item)
    _set_properties(prs, deck)
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(path))
    return path


def _check_place(prs, deck: str, item: dict) -> None:
    """After a slide function ran, the deck must hold exactly as many slides as its number."""
    count = len(prs.slides)
    if count != item["number"]:
        title, number = item["title"], item["number"]
        where = item["module"] + "." + item["function"].__name__
        message = f"Slide '{title}' ({where}) is declared as number {number} in '{deck}'."
        raise DeckError(message + f" After it ran, the slide count was {count}. Check its @slide line.")


def _set_properties(prs, deck: str) -> None:
    """Fixed document properties, so a deck carries no personal names and no real dates."""
    when = datetime(2026, 12, 1, 9, 0, 0)
    props = prs.core_properties
    props.author = COMPANY
    props.last_modified_by = COMPANY
    props.title = deck
    props.subject = "Invented data"
    props.comments = "Built from invented data"
    props.keywords = ""
    props.category = ""
    props.created = when
    props.modified = when
    props.revision = 1


def build_all(out_dir) -> list[Path]:
    """Build both decks into out_dir and return the file paths."""
    folder = Path(out_dir)
    names = {WEEKLY_DECK: "weekly_sales_review.pptx", VISIT_DECK: "field_visit_review.pptx"}
    return [build_deck(deck, folder / file_name) for deck, file_name in names.items()]
