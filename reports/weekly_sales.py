"""Weekly sales slides: headline tiles, net sales by region, and the eight-week trend.

Each slide asks the model for its figures with run_dax(), then draws them.
"""
from __future__ import annotations

from shared import (
    REGION, WEEK_NUMBER, WEEK_START, WEEKLY_DECK,
    chart_slide, column, current_week, dates, kpi_slide, last_weeks, pct, run_dax, slide, summary, week_is,
)

NET_SALES = '"Net Sales", [Net Sales]'
NET_SALES_LW = '"Net Sales LW", [Net Sales LW]'
SALES_VS_LW = '"Net Sales vs LW %", [Net Sales vs LW %]'
MARGIN_PCT = '"Gross Margin %", [Gross Margin %]'
VS_TARGET = '"Sales vs Target %", [Sales vs Target %]'


@slide(WEEKLY_DECK, 1, "This week at a glance")
def headline(prs):
    week = current_week()
    rows = run_dax("headline", f"""
EVALUATE
// One row for the latest week. The old name of [Net Sales] was [Net Revenue].
CALCULATETABLE (
    ROW ( {NET_SALES}, {SALES_VS_LW}, {MARGIN_PCT}, {VS_TARGET} ),
    {week_is(week)}
)
""")
    tiles = (("Net sales", "Net Sales", "amount"), ("vs last week", "Net Sales vs LW %", "change"),
             ("Gross margin", "Gross Margin %", "pct"), ("vs target", "Sales vs Target %", "pct"))
    kpi_slide(prs, week, rows[0], tiles)


@slide(WEEKLY_DECK, 2, "Net sales by region")
def region_sales(prs):
    week = current_week()
    rows = run_dax("sales_by_region", f"""
EVALUATE
CALCULATETABLE (
    SUMMARIZECOLUMNS ( {REGION}, {NET_SALES}, {NET_SALES_LW}, {VS_TARGET} ),
    {week_is(week)}
)
ORDER BY [Net Sales] DESC
""")
    series = {"This week": column(rows, "Net Sales"), "Last week": column(rows, "Net Sales LW")}
    note = "Against target: " + summary(rows, "Region", "Sales vs Target %")
    chart_slide(prs, week, "column", column(rows, "Region"), series, note=note)


@slide(WEEKLY_DECK, 3, "Net sales, last 8 weeks")
def weekly_trend(prs):
    week = current_week()
    # rows = run_dax("weekly_trend", f"EVALUATE SUMMARIZECOLUMNS ( {WEEK_NUMBER}, \"Net Revenue\", [Net Revenue] )")
    rows = run_dax("weekly_trend", f"""
EVALUATE
CALCULATETABLE (
    SUMMARIZECOLUMNS ( {WEEK_NUMBER}, {WEEK_START}, {NET_SALES}, {MARGIN_PCT} ),
    {last_weeks(week, 8)}
)
ORDER BY {WEEK_NUMBER}
""")
    note = "Weeks start on the dates shown. Gross margin in the latest week: " + pct(rows[-1]["Gross Margin %"])
    chart_slide(prs, week, "line", dates(rows, "Week Start"), {"Net sales": column(rows, "Net Sales")}, note=note)
