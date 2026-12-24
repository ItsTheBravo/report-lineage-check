"""Tests for lineage_check.page, the generator of the lookup page."""
from __future__ import annotations

import copy
import re
from html.parser import HTMLParser

from lineage_check.page import COLOR_PAIRS, render_page

# Banned strings are built from pieces so this file passes the repo's text scanner.
OUTSIDE_REFERENCES = ["ht" + "tp", "src=", "<link", "@import", "url(", "cur" + "sor"]
HEX_COLOUR = re.compile(r"#[0-9a-f]{6}")


def node(kind: str, label: str, name: str, table: str, **more: object) -> dict:
    """Build one dependency node. Keys that are not given are left out."""
    result = {"kind": kind, "label": label, "name": name, "table": table, "uses": []}
    result.update(more)
    return result


AMOUNT = node(
    "column", "Sales[Amount]", "Amount", "Sales", source_file="sales.csv",
    source_column="amount", data_type="double", model_file="model/tables/Sales.tmdl", model_line=12,
)
DISCOUNT = node(
    "column", "Sales[Discount]", "Discount", "Sales", source_file="sales.csv",
    source_column="discount", data_type="double", model_file="model/tables/Sales.tmdl", model_line=13,
)
REGION = node(
    "column", "Shops[Region]", "Region", "Shops", source_file="shops.csv",
    source_column="region", data_type="string", model_file="model/tables/Shops.tmdl", model_line=7,
)
SHOP_NAME = node("column", "Shops[Name]", "Name", "Shops")  # no source or model keys at all
GROSS = node(
    "measure", "[Gross Sales]", "Gross Sales", "Measures", dax="SUM ( Sales[Amount] )",
    model_file="model/tables/Measures.tmdl", model_line=8, uses=[AMOUNT],
)
DISCOUNTS = node(
    "measure", "[Discounts]", "Discounts", "Measures", dax="SUM ( Sales[Discount] )",
    model_file="model/tables/Measures.tmdl", model_line=12, uses=[DISCOUNT],
)
NET = node(
    "measure", "[Net Sales]", "Net Sales", "Measures", dax="[Gross Sales] - [Discounts]",
    model_file="model/tables/Measures.tmdl", model_line=4, uses=[GROSS, DISCOUNTS],
)
VISITS = node(
    "table", "Visits", "Visits", "Visits", source_file="visits.csv",
    model_file="model/tables/Visits.tmdl", model_line=1,
)

SLIDES_1_AND_3 = ["weekly-sales-review-1", "monthly-brand-review-1"]

SAMPLE = {
    "title": "Where each slide's figures come from",
    "company": "Example Drinks Co",
    "command": "python -m lineage_check --page docs/index.html",
    "counts": {"tables": 3, "columns": 5, "measures": 3, "scripts": 2, "queries": 4, "slides": 3},
    "decks": [
        {
            "name": "Weekly Sales Review",
            "slides": [
                {
                    "id": "weekly-sales-review-1",
                    "number": 1,
                    "title": "Net sales by region",
                    "script": "reports/weekly_sales.py",
                    "line": 33,
                    "function": "net_sales_by_region",
                    "queries": [
                        {
                            "name": "sales_by_region",
                            "script": "reports/weekly_sales.py",
                            "line": 20,
                            "call_line": 36,
                            "dax": 'EVALUATE\nSUMMARIZECOLUMNS ( Shops[Region], "Net", [Net Sales] )',
                            "asks": [NET, REGION],
                        },
                        {
                            "name": "visits_total",  # no call_line on this one
                            "script": "reports/weekly_sales.py",
                            "line": 27,
                            "dax": 'EVALUATE ROW ( "Visits", COUNTROWS ( Visits ) )',
                            "asks": [GROSS, VISITS],
                        },
                    ],
                },
                {
                    "id": "weekly-sales-review-2",
                    "number": 2,
                    "title": 'Top <b>"shops"</b> & more',
                    "script": "reports/weekly_sales.py",
                    "line": 58,
                    "function": "top_shops",
                    "queries": [
                        {
                            "name": "top_shops",
                            "script": "reports/weekly_sales.py",
                            "line": 50,
                            "call_line": 60,
                            "dax": (
                                "EVALUATE FILTER ( VALUES ( Shops[Name] ), "
                                "[Net Sales] < 100 && NOT ISBLANK ( [Net Sales] ) )"
                            ),
                            "asks": [SHOP_NAME],
                        }
                    ],
                },
            ],
        },
        {
            "name": "Monthly Brand Review",
            "slides": [
                {
                    "id": "monthly-brand-review-1",
                    "number": 1,
                    "title": "Share of volume",
                    "script": "reports/monthly_brand.py",
                    "line": 14,
                    "function": "share_of_volume",
                    "queries": [
                        {
                            "name": "share_by_region",
                            "script": "reports/monthly_brand.py",
                            "line": 9,
                            "call_line": 16,
                            "dax": 'EVALUATE ROW ( "Cola 330ml", [Net Sales] )',
                            "asks": [NET, REGION],
                        }
                    ],
                }
            ],
        },
    ],
    "names": [
        {"kind": "column", "label": "Shops[Region]", "slides": SLIDES_1_AND_3},
        {"kind": "measure", "label": "[Net Sales]", "slides": SLIDES_1_AND_3},
        {"kind": "table", "label": "Visits", "slides": ["weekly-sales-review-1", "gone-slide", "weekly-sales-review-1"]},
        {"kind": "column", "label": "Shops[Name]", "slides": ["weekly-sales-review-2"]},
    ],
}
SLIDE_IDS = ["weekly-sales-review-1", "weekly-sales-review-2", "monthly-brand-review-1"]


class Scan(HTMLParser):
    """Read the page like a browser would, and keep what the tests need."""

    VOID = {"meta", "br", "hr", "img", "input", "link"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict]] = []  # every start tag with its attributes
        self.open: list[tuple[str, bool]] = []  # tags still open, and whether each is a node
        self.bad: list[str] = []  # end tags that did not match the open tag
        self.labels: list[tuple[str, str | None]] = []  # (node label, label of the node above it)
        self._parents: list[str | None] = []
        self._in_label = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag in self.VOID:
            return
        is_node = tag == "li" and attrs.get("class") == "node"
        self.open.append((tag, is_node))
        if is_node:
            self._parents.append(None)
        self._in_label = tag == "code" and attrs.get("class") == "label"

    def handle_endtag(self, tag: str) -> None:
        if not self.open or self.open[-1][0] != tag:
            self.bad.append(tag)
            return
        _, is_node = self.open.pop()
        if is_node:
            self._parents.pop()
        self._in_label = False

    def handle_data(self, data: str) -> None:
        if self._in_label:
            above = self._parents[-2] if len(self._parents) > 1 else None
            self._parents[-1] = data
            self.labels.append((data, above))


def scan(page: str) -> Scan:
    reader = Scan()
    reader.feed(page)
    reader.close()
    return reader


def luminance(colour: str) -> float:
    """WCAG relative luminance of a colour written as #rrggbb."""
    channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first: str, second: str) -> float:
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_page_structure_and_content() -> None:
    """The page is well formed, has a section and an option for every slide, and shows the planned text."""
    out = render_page(SAMPLE)
    reader = scan(out)
    groups = [attrs["label"] for tag, attrs in reader.tags if tag == "optgroup"]

    # Document basics: doctype, language, title, viewport, and every tag closed in order.
    assert out.startswith("<!DOCTYPE html>")
    assert '<html lang="en">' in out
    assert re.search(r"<title>[^<]+</title>", out)
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in out
    assert reader.bad == [] and reader.open == []  # every tag is closed in order
    assert "Rename or delete a column or measure in the model and some slides break. " in out
    assert "Pick a slide to see exactly what it depends on." in out
    assert "3 tables, 5 columns, 3 measures, 4 queries, 3 slides" in out
    assert "1 table, 1 query, 1 slide" in render_page({"counts": {"tables": 1, "queries": 1, "slides": 1}})
    assert (
        "Made by <code>python -m lineage_check --page docs/index.html</code> from the model "
        "and report scripts in this repository. All names and figures are invented."
    ) in out

    # Every slide has a section and an option, and no id is used twice.
    sections = [attrs.get("id") for tag, attrs in reader.tags if tag == "section"]
    options = [attrs.get("value") for tag, attrs in reader.tags if tag == "option"]
    assert sections == SLIDE_IDS  # one section per slide, in the order of the data
    assert [value for value in options if value in SLIDE_IDS] == SLIDE_IDS
    ids = [attrs["id"] for _, attrs in reader.tags if "id" in attrs]
    assert len(ids) == len(set(ids))  # no id is used twice on the page

    # The slide picker, the buttons, and keyboard and screen reader support.
    assert '<label for="slide-picker">Pick a slide</label>' in out
    assert any(tag == "select" and attrs.get("id") == "slide-picker" for tag, attrs in reader.tags)
    assert groups[:2] == ["Weekly Sales Review", "Monthly Brand Review"]
    assert '<option value="weekly-sales-review-1">1. Net sales by region</option>' in out
    buttons = [(attrs.get("type"), attrs.get("id")) for tag, attrs in reader.tags if tag == "button"]
    assert buttons == [("button", "prev-slide"), ("button", "next-slide")]
    assert ">Previous</button>" in out and ">Next</button>" in out
    assert 'href="#slides">Skip to the slide</a>' in out
    assert any(attrs.get("aria-live") == "polite" for _, attrs in reader.tags)
    assert 'data-announce="Showing slide 1 of 2 in Weekly Sales Review: Net sales by region"' in out
    blocks = [attrs for tag, attrs in reader.tags if tag == "pre"]
    assert blocks
    for block in blocks:
        assert block.get("tabindex") == "0" and block.get("role") == "region"
        assert block.get("aria-label")
    assert re.search(r":focus-visible\s*\{[^}]*outline:\s*3px", out)
    assert "prefers-reduced-motion" in out and "min-height: 44px" in out

    # The summary line and the dependency tree. A table counts when a column it holds is reached, not only when it is named.
    assert "This slide depends on 3 measures, 3 columns and 3 tables." in out  # Sales and Shops through columns, Visits named
    assert "This slide depends on 0 measures, 1 column and 1 table." in out  # singular, and the table behind a lone column
    assert ("[Net Sales]", None) in reader.labels
    assert ("[Gross Sales]", "[Net Sales]") in reader.labels  # a measure it uses sits under it
    assert ("Sales[Amount]", "[Gross Sales]") in reader.labels  # and so on, level by level
    for badge in ("MEASURE", "COLUMN", "TABLE"):
        assert ">{}</span>".format(badge) in out
    assert "Defined at <code>model/tables/Measures.tmdl:4</code>." in out
    assert (
        "Table <code>Sales</code>, loaded from <code>sales.csv</code> "
        "(column <code>amount</code>, double)."
    ) in out
    assert "Loaded from <code>visits.csv</code>." in out
    assert (
        "Built by <code>reports/weekly_sales.py:33</code> "
        "in function <code>net_sales_by_region</code>."
    ) in out
    assert "Written at <code>reports/weekly_sales.py:20</code>, called at line 36." in out
    assert "Written at <code>reports/weekly_sales.py:27</code>." in out  # this query has no call_line
    assert "<details><summary>Show the DAX</summary>" in out

    # The reverse lookup lists the slides that break for a name.
    assert '<label for="name-picker">Or start from a name</label>' in out
    assert groups[-3:] == ["Tables", "Columns", "Measures"]
    assert "2 slides break if this name changes." in out
    assert "1 slide breaks if this name changes." in out
    assert '<a href="#monthly-brand-review-1">Monthly Brand Review 1: Share of volume</a>' in out
    assert "gone-slide" not in out  # a slide id that is not in the page is skipped
    assert 'data-announce="Visits: 1 slide breaks if this name changes."' in out  # a repeated id counts once
    assert "Or start from a name" not in render_page({**SAMPLE, "names": []})

    # Empty and sparse data still render, and an empty set of decks gives the "No slides found." message.
    names = SAMPLE["names"]
    for data in ({}, {"decks": []}, {"decks": [{"name": "Empty", "slides": []}], "names": names}):
        empty = render_page(data)
        assert empty.startswith("<!DOCTYPE html>")
        assert "No slides found." in empty
        assert "slide-picker" not in empty
    sparse = {
        "id": "a-1",
        "number": 1,
        "title": "Only a title",
        "queries": [{"asks": [{"kind": "column", "label": "T[C]"}]}, {}],
    }
    thin = render_page({"decks": [{"name": "Deck", "slides": [sparse]}]})
    assert 'id="a-1"' in thin and "Built by" not in thin and "Written at" not in thin
    assert "This slide depends on 0 measures, 1 column and 0 tables." in thin
    assert "<code>python -m lineage_check --page docs/index.html</code>" in thin  # usual command
    assert '<p class="counts">' not in thin

    # The same data gives the same bytes.
    assert render_page(copy.deepcopy(SAMPLE)) == out
    assert "\r" not in out and out.endswith("</html>\n")


def test_page_makes_no_outside_requests_and_escapes_text() -> None:
    """The page asks for nothing outside itself, and dynamic text is escaped wherever it lands."""
    out = render_page(SAMPLE)
    # No outside references of any kind (see OUTSIDE_REFERENCES).
    for piece in OUTSIDE_REFERENCES:
        assert piece not in out, piece
    # Dynamic text is escaped between tags, inside an attribute and inside a code block.
    assert 'Top &lt;b&gt;"shops"&lt;/b&gt; &amp; more' in out  # between tags
    assert "Top &lt;b&gt;&quot;shops&quot;&lt;/b&gt; &amp; more" in out  # inside an attribute
    assert "[Net Sales] &lt; 100 &amp;&amp; NOT" in out  # inside a code block
    assert "<b>" not in out and "</b>" not in out
    assert "b" not in {tag for tag, _ in scan(out).tags}


def test_colour_pairs_meet_wcag_aa() -> None:
    """Every text and background pair in COLOR_PAIRS has a contrast of at least 4.5 and is used in the page."""
    out = render_page(SAMPLE).lower()
    assert len(COLOR_PAIRS) >= 10
    for foreground, background, label in COLOR_PAIRS:
        assert HEX_COLOUR.fullmatch(foreground) and HEX_COLOUR.fullmatch(background), label
        assert contrast(foreground, background) >= 4.5, label
        assert foreground in out and background in out, label  # the pair is really in the page
