"""Tests for the invented data: same every run, files and headers, numbers agree."""
from __future__ import annotations

import csv
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import make_data

DATA = Path(__file__).resolve().parents[1] / "data"
BASE_DIR = DATA / "base"
ANSWER_DIR = DATA / "answers"

# Written out here on purpose: the tests check the files against the plan,
# not against the generator's own tables.
BASE_HEADERS = {
    "shops": [
        "shop_key", "shop_name", "region", "channel", "size_band", "weekly_target", "opened_year",
    ],
    "products": ["product_key", "product_name", "category", "pack_size", "list_price"],
    "calendar": ["date", "week_number", "week_start", "month", "month_number", "year"],
    "sales": [
        "sale_id", "date", "shop_key", "product_key", "units",
        "gross_amount", "discount_amount", "net_amount", "cost_amount",
    ],
    "visits": [
        "visit_id", "visit_date", "shop_key", "rep", "duration_minutes",
        "order_taken", "displays_checked", "displays_compliant",
    ],
}

ANSWER_HEADERS = {
    "latest_week": ["[Week]"],
    "headline": ["[Net Sales]", "[Net Sales vs LW %]", "[Gross Margin %]", "[Sales vs Target %]"],
    "sales_by_region": ["Shops[Region]", "[Net Sales]", "[Net Sales LW]", "[Sales vs Target %]"],
    "weekly_trend": [
        "Calendar[Week Number]", "Calendar[Week Start]", "[Net Sales]", "[Gross Margin %]",
    ],
    "sales_by_category": ["Products[Category]", "[Net Sales]"],
    "top_products": ["Products[Product Name]", "[Net Sales]", "[Units]"],
    "discount_by_channel": ["Shops[Channel]", "[Discount %]"],
    "visit_headline": ["[Visit Count]", "[Shops Visited]", "[Visit Coverage %]", "[Order Rate %]"],
    "visits_by_region": ["Shops[Region]", "[Visit Count]", "[Orders Taken]"],
    "coverage_by_week": ["Calendar[Week Number]", "Calendar[Week Start]", "[Visit Coverage %]"],
    "compliance_by_region": ["Shops[Region]", "[Display Compliance %]"],
    "lowest_compliance": [
        "Shops[Shop Name]", "Shops[Channel]", "[Display Compliance %]", "[Visit Count]",
    ],
    "average_visit_minutes": ["[Avg Visit Minutes]"],
}

ANSWER_ROW_COUNTS = {
    "latest_week": 1, "headline": 1, "sales_by_region": 4, "weekly_trend": 8,
    "sales_by_category": 5, "top_products": 5, "discount_by_channel": 3, "visit_headline": 1,
    "visits_by_region": 4, "coverage_by_week": 8, "compliance_by_region": 4,
    "lowest_compliance": 5, "average_visit_minutes": 1,
}

CENT = Decimal("0.01")
FRACTION_STEP = Decimal("0.0001")  # answers keep four decimals


def read_rows(path: Path) -> list[dict[str, str]]:
    """Read a CSV file into one dict per row."""
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def read_header(path: Path) -> list[str]:
    """Read only the header row of a CSV file."""
    with path.open(encoding="utf-8", newline="") as handle:
        return next(csv.reader(handle))


def answer(name: str) -> list[dict[str, str]]:
    """Read one saved answer file into one dict per row."""
    return read_rows(ANSWER_DIR / f"{name}.csv")


def answer_column(name: str, header: str) -> list[str]:
    """One column of a saved answer, as text."""
    return [row[header] for row in answer(name)]


def weekly_net_sales() -> dict[int, Decimal]:
    """Net sales per ISO week, worked out from the base tables."""
    week_of = {row["date"]: int(row["week_number"]) for row in read_rows(BASE_DIR / "calendar.csv")}
    totals: dict[int, Decimal] = {}
    for line in read_rows(BASE_DIR / "sales.csv"):
        week = week_of[line["date"]]
        totals[week] = totals.get(week, Decimal(0)) + Decimal(line["net_amount"])
    return totals


def test_regenerating_gives_identical_files(tmp_path):
    """Generating the data again gives files that are byte for byte the same as the saved ones."""
    assert make_data.SEED == 20260901
    make_data.generate(tmp_path)
    for folder in ("base", "answers"):
        made = sorted(path.name for path in (tmp_path / folder).glob("*.csv"))
        kept = sorted(path.name for path in (DATA / folder).glob("*.csv"))
        assert made == kept
        for name in made:
            fresh = (tmp_path / folder / name).read_bytes()
            committed = (DATA / folder / name).read_bytes()
            assert fresh == committed, name


def test_files_have_the_planned_shape():
    """There are five base and thirteen answer files with the planned headers, order, text format and ranges."""
    # The files, their headers and the number of rows in each answer.
    assert make_data.ANSWER_NAMES == tuple(ANSWER_HEADERS)
    for name, header in BASE_HEADERS.items():
        path = BASE_DIR / f"{name}.csv"
        assert path.is_file(), path.name
        assert read_header(path) == header, name
    for name, header in ANSWER_HEADERS.items():
        path = ANSWER_DIR / f"{name}.csv"
        assert path.is_file(), path.name
        assert read_header(path) == header, name
        assert len(read_rows(path)) == ANSWER_ROW_COUNTS[name], name
    assert len(list(BASE_DIR.glob("*.csv"))) == 5
    assert len(list(ANSWER_DIR.glob("*.csv"))) == 13

    # Plain text: no BOM, no CR, a final newline, and no run of nine digits or more.
    paths = sorted(BASE_DIR.glob("*.csv")) + sorted(ANSWER_DIR.glob("*.csv"))
    assert len(paths) == 18
    for path in paths:
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), path.name
        assert b"\r" not in raw, path.name
        assert raw.endswith(b"\n"), path.name
        assert re.search(rb"\d{9,}", raw) is None, path.name

    # The answers are in the planned order.
    nets = [Decimal(v) for v in answer_column("sales_by_region", "[Net Sales]")]
    assert nets == sorted(nets, reverse=True)
    nets = [Decimal(v) for v in answer_column("sales_by_category", "[Net Sales]")]
    assert nets == sorted(nets, reverse=True)
    nets = [Decimal(v) for v in answer_column("top_products", "[Net Sales]")]
    assert nets == sorted(nets, reverse=True)
    rates = [Decimal(v) for v in answer_column("discount_by_channel", "[Discount %]")]
    assert rates == sorted(rates, reverse=True)
    counts = [int(v) for v in answer_column("visits_by_region", "[Visit Count]")]
    assert counts == sorted(counts, reverse=True)
    shares = [Decimal(v) for v in answer_column("compliance_by_region", "[Display Compliance %]")]
    assert shares == sorted(shares, reverse=True)

    weeks = [int(v) for v in answer_column("weekly_trend", "Calendar[Week Number]")]
    assert weeks == list(range(41, 49))
    weeks = [int(v) for v in answer_column("coverage_by_week", "Calendar[Week Number]")]
    assert weeks == list(range(41, 49))

    lowest = answer("lowest_compliance")
    keys = [(Decimal(r["[Display Compliance %]"]), r["Shops[Shop Name]"]) for r in lowest]
    assert keys == sorted(keys)

    # Weekly net sales stay between 25000 and 70000.
    totals = weekly_net_sales()
    assert sorted(totals) == list(range(37, 49))
    for week, total in totals.items():
        assert Decimal(25000) <= total <= Decimal(70000), week

    # The base tables have the planned shape.
    calendar = read_rows(BASE_DIR / "calendar.csv")
    shops = read_rows(BASE_DIR / "shops.csv")
    products = read_rows(BASE_DIR / "products.csv")
    sales = read_rows(BASE_DIR / "sales.csv")
    visits = read_rows(BASE_DIR / "visits.csv")

    assert len(calendar) == 84
    assert calendar[0]["date"] == "2026-09-07" and calendar[-1]["date"] == "2026-11-29"
    for row in calendar:
        day = date.fromisoformat(row["date"])
        assert row["week_number"] == str(day.isocalendar()[1])
        assert date.fromisoformat(row["week_start"]).weekday() == 0

    assert [r["shop_name"] for r in shops] == [f"Shop {n:03d}" for n in range(1, 41)]
    regions = [r["region"] for r in shops]
    assert {name: regions.count(name) for name in set(regions)} == {
        "North": 11, "South": 10, "East": 9, "West": 10,
    }
    channels = [r["channel"] for r in shops]
    assert {name: channels.count(name) for name in set(channels)} == {
        "Corner Shop": 20, "Supermarket": 8, "Forecourt": 12,
    }
    assert all(Decimal(r["weekly_target"]) % 50 == 0 for r in shops)

    assert [r["product_key"] for r in products] == [str(n) for n in range(1, 11)]
    assert all(Decimal("0.80") <= Decimal(r["list_price"]) <= Decimal("2.40") for r in products)

    for line in sales:
        gross, discount = Decimal(line["gross_amount"]), Decimal(line["discount_amount"])
        assert Decimal(line["net_amount"]) == gross - discount
        assert 0 <= discount < gross
    assert [r["sale_id"] for r in sales] == [str(n) for n in range(1, len(sales) + 1)]

    week_of = {row["date"]: int(row["week_number"]) for row in calendar}
    region_of = {r["shop_key"]: r["region"] for r in shops}
    per_shop_week: dict[tuple[str, int], int] = {}
    latest_regions = set()
    for visit in visits:
        week = week_of[visit["visit_date"]]
        key = (visit["shop_key"], week)
        per_shop_week[key] = per_shop_week.get(key, 0) + 1
        assert date.fromisoformat(visit["visit_date"]).weekday() < 5
        assert int(visit["displays_compliant"]) <= int(visit["displays_checked"])
        if week == 48:
            latest_regions.add(region_of[visit["shop_key"]])
    assert max(per_shop_week.values()) <= 2
    assert latest_regions == {"North", "South", "East", "West"}

    # The saved average visit length is the mean of the latest week's visit rows.
    minutes = [int(v["duration_minutes"]) for v in visits if week_of[v["visit_date"]] == 48]
    average = Decimal(answer("average_visit_minutes")[0]["[Avg Visit Minutes]"])
    assert abs(average - Decimal(sum(minutes)) / len(minutes)) <= Decimal("0.01")


def test_answers_agree_with_each_other():
    """The answers add up: regions, categories and weeks match the headline, and the visit figures match."""
    headline = answer("headline")[0]
    regions = answer("sales_by_region")
    trend = answer("weekly_trend")
    categories = answer("sales_by_category")
    net = Decimal(headline["[Net Sales]"])

    assert answer("latest_week")[0]["[Week]"] == trend[-1]["Calendar[Week Number]"] == "48"
    assert abs(sum(Decimal(r["[Net Sales]"]) for r in regions) - net) <= CENT
    assert abs(Decimal(trend[-1]["[Net Sales]"]) - net) <= CENT
    assert abs(sum(Decimal(r["[Net Sales]"]) for r in categories) - net) <= CENT

    last_week = sum(Decimal(r["[Net Sales LW]"]) for r in regions)
    assert abs(Decimal(trend[-2]["[Net Sales]"]) - last_week) <= CENT
    change = (net - last_week) / last_week
    assert abs(Decimal(headline["[Net Sales vs LW %]"]) - change) <= FRACTION_STEP

    visits = answer("visit_headline")[0]
    by_region = answer("visits_by_region")
    visit_count = int(visits["[Visit Count]"])
    assert sum(int(r["[Visit Count]"]) for r in by_region) == visit_count
    orders = sum(int(r["[Orders Taken]"]) for r in by_region)
    assert abs(Decimal(orders) / visit_count - Decimal(visits["[Order Rate %]"])) <= FRACTION_STEP
    assert answer("coverage_by_week")[-1]["[Visit Coverage %]"] == visits["[Visit Coverage %]"]
    coverage = Decimal(visits["[Shops Visited]"]) / 40
    assert abs(coverage - Decimal(visits["[Visit Coverage %]"])) <= FRACTION_STEP
