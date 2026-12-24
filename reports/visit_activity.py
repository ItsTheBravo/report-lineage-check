"""Visit slides: visit tiles, visits and orders by region, and shop coverage by week."""
from __future__ import annotations

import shared
from shared import (
    VISIT_DECK, WEEK_NUMBER, WEEK_START,
    average_visit_minutes, chart_slide, column, current_week, dates, kpi_slide, last_weeks, run_dax, slide, week_is,
)

VISIT_COUNT = '"Visit Count", [Visit Count]'
SHOPS_VISITED = '"Shops Visited", [Shops Visited]'
ORDERS = '"Orders Taken", [Orders Taken]'
COVERAGE = '"Visit Coverage %", [Visit Coverage %]'
ORDER_RATE = '"Order Rate %", [Order Rate %]'


@slide(VISIT_DECK, 1, "Visits at a glance")
def visit_tiles(prs):
    week = current_week()
    this_week = week_is(week)
    rows = run_dax("visit_headline", f"""
EVALUATE
CALCULATETABLE (
    ROW ( {VISIT_COUNT}, {SHOPS_VISITED}, {COVERAGE}, {ORDER_RATE} ),
    {this_week}
)
""")
    tiles = (("Visits", "Visit Count", "amount"), ("Shops visited", "Shops Visited", "amount"),
             ("Coverage", "Visit Coverage %", "pct"), ("Order rate", "Order Rate %", "pct"))
    note = f"Average visit: {average_visit_minutes(week):.0f} minutes."
    kpi_slide(prs, week, rows[0], tiles, note=note)


@slide(VISIT_DECK, 2, "Visits and orders by region")
def region_visits(prs):
    week = current_week()
    rows = run_dax("visits_by_region", f"""
EVALUATE
CALCULATETABLE (
    SUMMARIZECOLUMNS ( {shared.REGION}, {VISIT_COUNT}, {ORDERS} ),
    {week_is(week)}
)
ORDER BY [Visit Count] DESC
""")
    series = {"Visits": column(rows, "Visit Count"), "Orders": column(rows, "Orders Taken")}
    chart_slide(prs, week, "column", column(rows, "Region"), series)


@slide(VISIT_DECK, 3, "Shop coverage, last 8 weeks")
def coverage_trend(prs):
    week = current_week()
    rows = run_dax("coverage_by_week", "\n".join((
        "EVALUATE",
        "CALCULATETABLE (",
        f"    SUMMARIZECOLUMNS ( {WEEK_NUMBER}, {WEEK_START}, {COVERAGE} ),",
        f"    {last_weeks(week, 8)}",
        ")",
        f"ORDER BY {WEEK_NUMBER}",
    )))
    note = "Share of shops visited in each week. Weeks start on the dates shown."
    series = {"Coverage": column(rows, "Visit Coverage %")}
    chart_slide(prs, week, "line", dates(rows, "Week Start"), series, fmt="0.0%", note=note)
