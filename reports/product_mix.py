"""Product mix slides: sales by category, the top five products, and discount by channel."""
from __future__ import annotations

from shared import CHANNEL, WEEKLY_DECK, chart_slide, column, current_week, run_dax, slide, tagged, week_is

CATEGORY = "Products[Category]"
PRODUCT = "Products[Product Name]"
NET_SALES = '"Net Sales", [Net Sales]'
UNITS = '"Units", [Units]'
DISCOUNT = '"Discount %", [Discount %]'


def banner():
    """A comment line for the top of a query. strip() removes the line breaks around the text."""
    return """
-- Product mix, one week at a time
""".strip()


def week_table(group_column, measures, week):
    """DAX table: one row for each value of group_column, with the measures, for one week."""
    return f"""CALCULATETABLE (
    SUMMARIZECOLUMNS ( {group_column}, {measures} ),
    {week_is(week)}
)"""


@slide(WEEKLY_DECK, 4, "Sales by category")
def category_mix(prs):
    week = current_week()
    rows = run_dax("sales_by_category", f"""
{banner()}
EVALUATE
{week_table(CATEGORY, NET_SALES, week)}
ORDER BY [Net Sales] DESC
""")
    labels = tagged(rows, "Category", "Net Sales")
    chart_slide(prs, week, "doughnut", labels, {"Net sales": column(rows, "Net Sales")})


@slide(WEEKLY_DECK, 5, "Top 5 products")
def top_products(prs):
    week = current_week()
    rows = run_dax("top_products", f"""
{banner()}
EVALUATE
TOPN (
    5,
    CALCULATETABLE ( SUMMARIZECOLUMNS ( {PRODUCT}, {NET_SALES}, {UNITS} ), {week_is(week)} ),
    [Net Sales], DESC
)
ORDER BY [Net Sales] DESC
""")
    chart_slide(prs, week, "bar", tagged(rows, "Product Name", "Units", "units"), {"Net sales": column(rows, "Net Sales")})


@slide(WEEKLY_DECK, 6, "Discount rate by channel")
def channel_discount(prs):
    week = current_week()
    rows = run_dax("discount_by_channel", "EVALUATE\n-- Discount as a share of gross sales\n"
                   + week_table(CHANNEL, DISCOUNT, week) + "\nORDER BY [Discount %] DESC")
    chart_slide(prs, week, "column", column(rows, "Channel"), {"Discount": column(rows, "Discount %")}, fmt="0.0%")
