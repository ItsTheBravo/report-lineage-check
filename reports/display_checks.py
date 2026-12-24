"""Display check slides: compliance by region, and the five shops with the lowest compliance."""
from __future__ import annotations

from shared import CHANNEL, REGION, VISIT_DECK, chart_slide, column, current_week, run_dax, slide, table_slide, week_is

SHOP = "Shops[Shop Name]"
SHOP_AND_CHANNEL = f"{SHOP}, {CHANNEL}"
COMPLIANCE = '"Display Compliance %", [Display Compliance %]'
VISIT_COUNT = '"Visit Count", [Visit Count]'
LOWEST_FIRST = "ORDER BY [Display Compliance %] ASC, " + SHOP + " ASC"


@slide(VISIT_DECK, 4, "Display compliance by region")
def region_compliance(prs):
    week = current_week()
    rows = run_dax("compliance_by_region", f"""
EVALUATE
CALCULATETABLE (
    SUMMARIZECOLUMNS ( {REGION}, {COMPLIANCE} ),
    {week_is(week)}
)
ORDER BY [Display Compliance %] DESC
""")
    series = {"Compliance": column(rows, "Display Compliance %")}
    chart_slide(prs, week, "bar", column(rows, "Region"), series, fmt="0.0%")


@slide(VISIT_DECK, 5, "Lowest display compliance")
def lowest_compliance(prs):
    week = current_week()
    rows = run_dax("lowest_compliance", f"""
EVALUATE
TOPN (
    5,
    CALCULATETABLE ( SUMMARIZECOLUMNS ( {SHOP_AND_CHANNEL}, {COMPLIANCE}, {VISIT_COUNT} ), {week_is(week)} ),
    [Display Compliance %], ASC, {SHOP}, ASC
)
{LOWEST_FIRST}
""")
    columns = (("Shop", "Shop Name", "text"), ("Channel", "Channel", "text"),
               ("Compliance", "Display Compliance %", "pct"), ("Visits", "Visit Count", "amount"))
    table_slide(prs, week, rows, columns)
