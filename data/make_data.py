"""Write the invented base tables and the saved query answers.

    python data/make_data.py              writes data/base and data/answers
    python data/make_data.py --out DIR    writes DIR/base and DIR/answers

Everything here is invented (Example Drinks Co, "Shop 001", "Cola 330ml").
The only source of random numbers is random.Random(SEED).random(), so every
run gives the same files on every machine.

Money is held as whole cents (integers), so sums agree to the cent.
"""
from __future__ import annotations

import argparse
import csv
import random
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path

SEED = 20260901

# ---------------------------------------------------------------------------
# Settings. Change these to change the data. They are the only knobs.
# ---------------------------------------------------------------------------

# Calendar: 12 whole weeks, Monday 2026-09-07 to Sunday 2026-11-29.
FIRST_DAY = date(2026, 9, 7)
WEEK_COUNT = 12
FIRST_WEEK = FIRST_DAY.isocalendar()[1]  # ISO week 37
LATEST_WEEK = FIRST_WEEK + WEEK_COUNT - 1  # ISO week 48
TREND_WEEKS = 8  # the trend queries show weeks 41 to 48
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

# Shops: 40 in total.
REGION_COUNTS = (("North", 11), ("South", 10), ("East", 9), ("West", 10))
CHANNEL_COUNTS = (("Corner Shop", 20), ("Supermarket", 8), ("Forecourt", 12))
REPS = {
    "North": ("Rep 1", "Rep 2"),
    "South": ("Rep 3", "Rep 4"),
    "East": ("Rep 5", "Rep 6"),
    "West": ("Rep 7", "Rep 8"),
}
# Size band by channel: (band, share of shops).
SIZE_MIX = {
    "Corner Shop": (("Small", 0.75), ("Medium", 0.25)),
    "Supermarket": (("Large", 0.85), ("Medium", 0.15)),
    "Forecourt": (("Small", 0.2), ("Medium", 0.6), ("Large", 0.2)),
}
OPENED_FIRST, OPENED_LAST = 2009, 2024

# Products: name, category, pack size, list price in cents, cost ratio, demand.
# The cost ratio and the demand only shape the sales; they are not saved.
PRODUCT_ROWS = (
    ("Cola 330ml", "Cola", "330ml", 110, 0.52, 1.30),
    ("Cola 500ml", "Cola", "500ml", 160, 0.55, 1.10),
    ("Diet Cola 330ml", "Cola", "330ml", 115, 0.53, 0.80),
    ("Orange 330ml", "Fruit Soft Drinks", "330ml", 100, 0.58, 0.90),
    ("Orange 500ml", "Fruit Soft Drinks", "500ml", 150, 0.60, 0.80),
    ("Lemonade 500ml", "Fruit Soft Drinks", "500ml", 130, 0.57, 0.70),
    ("Still Water 500ml", "Water", "500ml", 80, 0.50, 1.20),
    ("Sparkling Water 500ml", "Water", "500ml", 95, 0.54, 0.80),
    ("Apple Juice 1L", "Juice", "1L", 240, 0.65, 0.60),
    ("Energy Drink 250ml", "Energy", "250ml", 180, 0.62, 1.00),
)

# Sales: one line per shop, product and week, if the shop buys it that week.
LINE_CHANCE = {"Small": 0.58, "Medium": 0.68, "Large": 0.78}
SIZE_FACTOR = {"Small": 0.6, "Medium": 1.0, "Large": 1.8}  # bigger shops sell more
UNITS_LOW, UNITS_HIGH = 6, 60  # base units per line, before scaling
# Calibration. A base of 6 to 60 units on about 260 lines a week gives only about
# 11,000 of net sales a week. VOLUME and WEEK_SHAPE scale the units up so that
# every week lands between MIN_WEEK_NET and MAX_WEEK_NET.
VOLUME = 3.4
WEEK_SHAPE = (0.94, 0.97, 0.96, 1.00, 0.99, 1.02, 1.01, 1.03, 1.00, 1.04, 1.05, 1.08)
MIN_WEEK_NET, MAX_WEEK_NET = 25_000, 70_000
# Promotions: a whole shop-week sometimes sells at a discount of 8 to 25 percent.
PROMO_CHANCE = {"Corner Shop": 0.12, "Forecourt": 0.18, "Supermarket": 0.30}
PROMO_LOW, PROMO_HIGH = 0.08, 0.25

# Weekly target: average weekly net sales before the latest week, times a factor.
TARGET_FACTOR_LOW, TARGET_FACTOR_HIGH = 0.95, 1.08
TARGET_STEP = 50

# Visits: 0, 1 or 2 per shop per week (chances 0.20, 0.55, 0.25), Monday to Friday.
NO_VISIT_CHANCE = 0.20
ONE_VISIT_CHANCE = 0.55
ORDER_CHANCE = 0.6
MINUTES_LOW, MINUTES_HIGH = 15, 75
DISPLAYS_LOW, DISPLAYS_HIGH = 3, 8
COMPLIANCE_FLOOR = 0.40  # a visit never scores below this share

BASE_NAMES = ("shops", "products", "calendar", "sales", "visits")

# Answer files: the DAX result column names, in the order of the answer table.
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
ANSWER_NAMES = tuple(ANSWER_HEADERS)

assert len(WEEK_SHAPE) == WEEK_COUNT
assert len(ANSWER_NAMES) == 13

Rand = Callable[[], float]


# ---------------------------------------------------------------------------
# Row types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CalendarDay:
    day: date
    week: int
    week_start: date
    month: str
    month_number: int
    year: int


@dataclass(frozen=True)
class Shop:
    key: int
    name: str
    region: str
    channel: str
    size_band: str
    opened_year: int
    weekly_target: int  # whole currency units, a multiple of TARGET_STEP


@dataclass(frozen=True)
class Product:
    key: int
    name: str
    category: str
    pack_size: str
    price: int  # cents
    cost_ratio: float
    demand: float


@dataclass(frozen=True)
class Sale:
    sale_id: int
    day: date
    shop_key: int
    product_key: int
    units: int
    gross: int  # cents
    discount: int  # cents
    net: int  # cents
    cost: int  # cents


@dataclass(frozen=True)
class Visit:
    visit_id: int
    day: date
    shop_key: int
    rep: str
    minutes: int
    order_taken: int
    checked: int
    compliant: int


@dataclass(frozen=True)
class Tables:
    calendar: list[CalendarDay]
    shops: list[Shop]
    products: list[Product]
    sales: list[Sale]
    visits: list[Visit]


# ---------------------------------------------------------------------------
# Small helpers that turn random() into choices
# ---------------------------------------------------------------------------


def shuffled(items: list[str], rand: Rand) -> list[str]:
    """Return a shuffled copy (Fisher-Yates, using only rand())."""
    out = list(items)
    for i in range(len(out) - 1, 0, -1):
        j = int(rand() * (i + 1))
        out[i], out[j] = out[j], out[i]
    return out


def pick(options: tuple[tuple[str, float], ...], value: float) -> str:
    """Pick a name from (name, share) pairs using one random number."""
    total = 0.0
    for name, share in options:
        total += share
        if value < total:
            return name
    return options[-1][0]


def between(low: int, high: int, value: float) -> int:
    """A whole number from low to high, both included, from one random number."""
    return low + int(value * (high - low + 1))


# ---------------------------------------------------------------------------
# Building the base tables
# ---------------------------------------------------------------------------


def make_calendar() -> list[CalendarDay]:
    """84 days, Monday to Sunday, 12 whole weeks."""
    days = []
    for offset in range(WEEK_COUNT * 7):
        day = FIRST_DAY + timedelta(days=offset)
        days.append(
            CalendarDay(
                day=day,
                week=day.isocalendar()[1],
                week_start=day - timedelta(days=day.weekday()),
                month=MONTHS[day.month - 1],
                month_number=day.month,
                year=day.year,
            )
        )
    return days


def make_shops(rand: Rand) -> list[Shop]:
    """40 shops. The weekly target is filled in later, once the sales exist."""
    regions = shuffled([name for name, count in REGION_COUNTS for _ in range(count)], rand)
    channels = shuffled([name for name, count in CHANNEL_COUNTS for _ in range(count)], rand)
    shops = []
    for index, (region, channel) in enumerate(zip(regions, channels), start=1):
        shops.append(
            Shop(
                key=index,
                name=f"Shop {index:03d}",
                region=region,
                channel=channel,
                size_band=pick(SIZE_MIX[channel], rand()),
                opened_year=between(OPENED_FIRST, OPENED_LAST, rand()),
                weekly_target=0,
            )
        )
    return shops


def make_products() -> list[Product]:
    """10 products, keys 1 to 10."""
    products = []
    for key, row in enumerate(PRODUCT_ROWS, start=1):
        name, category, pack_size, price, cost_ratio, demand = row
        products.append(Product(key, name, category, pack_size, price, cost_ratio, demand))
    return products


def promo_rate(shop: Shop, rand: Rand) -> float:
    """Discount rate for one shop-week: mostly 0, sometimes 8 to 25 percent."""
    chance_draw, size_draw = rand(), rand()
    if chance_draw < PROMO_CHANCE[shop.channel]:
        return PROMO_LOW + (PROMO_HIGH - PROMO_LOW) * size_draw
    return 0.0


def make_sales(shops: list[Shop], products: list[Product], rand: Rand) -> list[Sale]:
    """One line per shop, product and week, when the shop buys that product."""
    rows = []
    for week_index in range(WEEK_COUNT):
        monday = FIRST_DAY + timedelta(days=7 * week_index)
        for shop in shops:
            promo = promo_rate(shop, rand)
            for product in products:
                chance_draw, units_draw, day_draw = rand(), rand(), rand()
                if chance_draw >= LINE_CHANCE[shop.size_band]:
                    continue
                base = between(UNITS_LOW, UNITS_HIGH, units_draw)
                scaled = base * SIZE_FACTOR[shop.size_band] * product.demand
                units = max(1, int(scaled * WEEK_SHAPE[week_index] * VOLUME + 0.5))
                gross = units * product.price
                discount = int(gross * promo + 0.5)
                cost = int(gross * product.cost_ratio + 0.5)
                day = monday + timedelta(days=between(0, 6, day_draw))
                rows.append(
                    (day, shop.key, product.key, units, gross, discount, gross - discount, cost)
                )
    rows.sort()
    return [Sale(number, *row) for number, row in enumerate(rows, start=1)]


def set_targets(
    shops: list[Shop], sales: list[Sale], week_of: dict[date, int], rand: Rand
) -> list[Shop]:
    """Weekly target: average weekly net sales before the latest week, times a factor.

    The result is rounded to the nearest 50.
    """
    totals = {shop.key: 0 for shop in shops}
    for sale in sales:
        if week_of[sale.day] < LATEST_WEEK:
            totals[sale.shop_key] += sale.net
    weeks = LATEST_WEEK - FIRST_WEEK
    result = []
    for shop in shops:
        average = totals[shop.key] / 100 / weeks
        factor = TARGET_FACTOR_LOW + (TARGET_FACTOR_HIGH - TARGET_FACTOR_LOW) * rand()
        target = int(average * factor / TARGET_STEP + 0.5) * TARGET_STEP
        result.append(replace(shop, weekly_target=target))
    return result


def visits_this_week(value: float) -> int:
    """0, 1 or 2 visits from one random number."""
    if value < NO_VISIT_CHANCE:
        return 0
    if value < NO_VISIT_CHANCE + ONE_VISIT_CHANCE:
        return 1
    return 2


def make_visits(shops: list[Shop], rand: Rand) -> list[Visit]:
    """Rep visits: each shop has its own display compliance tendency."""
    tendency = {shop.key: 0.5 + 0.45 * rand() for shop in shops}
    first_in_region: dict[str, int] = {}
    for shop in shops:
        first_in_region.setdefault(shop.region, shop.key)
    rows = []
    for week_index in range(WEEK_COUNT):
        monday = FIRST_DAY + timedelta(days=7 * week_index)
        for shop in shops:
            count = visits_this_week(rand())
            # Every region must have at least one visit in the latest week.
            if week_index == WEEK_COUNT - 1 and shop.key == first_in_region[shop.region]:
                count = max(count, 1)
            offsets = sorted(between(0, 4, rand()) for _ in range(count))
            for offset in offsets:
                rep = REPS[shop.region][between(0, 1, rand())]
                minutes = between(MINUTES_LOW, MINUTES_HIGH, rand())
                order_taken = 1 if rand() < ORDER_CHANCE else 0
                checked = between(DISPLAYS_LOW, DISPLAYS_HIGH, rand())
                share = tendency[shop.key] + 0.3 * (rand() - 0.5)
                share = min(1.0, max(COMPLIANCE_FLOOR, share))
                compliant = int(checked * share + 0.5)
                day = monday + timedelta(days=offset)
                rows.append((day, shop.key, rep, minutes, order_taken, checked, compliant))
    rows.sort()
    return [Visit(number, *row) for number, row in enumerate(rows, start=1)]


def check_weekly_sales(sales: list[Sale], week_of: dict[date, int]) -> None:
    """Stop if any week's net sales fall outside the planned band."""
    totals = {week: 0 for week in range(FIRST_WEEK, LATEST_WEEK + 1)}
    for sale in sales:
        totals[week_of[sale.day]] += sale.net
    for week, cents in totals.items():
        if not MIN_WEEK_NET * 100 <= cents <= MAX_WEEK_NET * 100:
            raise ValueError(f"week {week}: net sales {cents / 100:.2f} is outside the band")


def build_tables() -> Tables:
    """Build all five base tables. The order of the random draws is fixed."""
    rand = random.Random(SEED).random
    calendar = make_calendar()
    shops = make_shops(rand)
    products = make_products()
    sales = make_sales(shops, products, rand)
    week_of = {entry.day: entry.week for entry in calendar}
    shops = set_targets(shops, sales, week_of, rand)
    visits = make_visits(shops, rand)
    check_weekly_sales(sales, week_of)
    return Tables(calendar, shops, products, sales, visits)


# ---------------------------------------------------------------------------
# Writing CSV files
# ---------------------------------------------------------------------------


def money(cents: int) -> str:
    """Cents as text with two decimals, like 12.30."""
    return f"{cents / 100:.2f}"


def frac(value: float | None) -> str:
    """A fraction with four decimals (0.1234 means 12.34 percent). Empty for blank."""
    return "" if value is None else f"{value:.4f}"


def write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    """Write one CSV file: UTF-8, LF line ends, a header row, no index column."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def write_base(tables: Tables, folder: Path) -> None:
    """Write the five base tables. The headers match the sourceColumn names in the model."""
    write_csv(
        folder / "shops.csv",
        ["shop_key", "shop_name", "region", "channel", "size_band", "weekly_target", "opened_year"],
        [
            [
                s.key, s.name, s.region, s.channel, s.size_band,
                f"{s.weekly_target:.2f}", s.opened_year,
            ]
            for s in tables.shops
        ],
    )
    write_csv(
        folder / "products.csv",
        ["product_key", "product_name", "category", "pack_size", "list_price"],
        [[p.key, p.name, p.category, p.pack_size, money(p.price)] for p in tables.products],
    )
    write_csv(
        folder / "calendar.csv",
        ["date", "week_number", "week_start", "month", "month_number", "year"],
        [
            [c.day.isoformat(), c.week, c.week_start.isoformat(), c.month, c.month_number, c.year]
            for c in tables.calendar
        ],
    )
    write_csv(
        folder / "sales.csv",
        [
            "sale_id", "date", "shop_key", "product_key", "units",
            "gross_amount", "discount_amount", "net_amount", "cost_amount",
        ],
        [
            [
                s.sale_id, s.day.isoformat(), s.shop_key, s.product_key, s.units,
                money(s.gross), money(s.discount), money(s.net), money(s.cost),
            ]
            for s in tables.sales
        ],
    )
    write_csv(
        folder / "visits.csv",
        [
            "visit_id", "visit_date", "shop_key", "rep", "duration_minutes",
            "order_taken", "displays_checked", "displays_compliant",
        ],
        [
            [
                v.visit_id, v.day.isoformat(), v.shop_key, v.rep, v.minutes,
                v.order_taken, v.checked, v.compliant,
            ]
            for v in tables.visits
        ],
    )


# ---------------------------------------------------------------------------
# The base tables joined the way the model joins them, and the measures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Context:
    """What is left in view after a filter: its sales, visits, shops and weeks."""

    sales: list[Sale]
    visits: list[Visit]
    shops: list[Shop]
    weeks: int


def matches(value: str, wanted: str | None) -> bool:
    """True when no filter is set, or the value equals the filter."""
    return wanted is None or value == wanted


class Cube:
    """The base tables, joined the way the model's relationships join them."""

    def __init__(self, tables: Tables) -> None:
        self.tables = tables
        self.week_of = {entry.day: entry.week for entry in tables.calendar}
        self.week_start = {entry.week: entry.week_start for entry in tables.calendar}
        self.product_by_key = {product.key: product for product in tables.products}
        self.latest = max(self.week_start)
        self.trend = list(range(self.latest - TREND_WEEKS + 1, self.latest + 1))
        self.regions = sorted({shop.region for shop in tables.shops})
        self.channels = sorted({shop.channel for shop in tables.shops})
        self.categories = sorted({product.category for product in tables.products})
        self.product_names = sorted(product.name for product in tables.products)

    def view(
        self,
        weeks: list[int],
        *,
        region: str | None = None,
        channel: str | None = None,
        shop: str | None = None,
        category: str | None = None,
        product: str | None = None,
    ) -> Context:
        """Apply filters the way a report page does. Shop filters reach sales and visits."""
        in_view = set(weeks)
        shops = [
            s
            for s in self.tables.shops
            if matches(s.region, region) and matches(s.channel, channel) and matches(s.name, shop)
        ]
        shop_keys = {s.key for s in shops}
        sales = []
        for sale in self.tables.sales:
            item = self.product_by_key[sale.product_key]
            if (
                self.week_of[sale.day] in in_view
                and sale.shop_key in shop_keys
                and matches(item.category, category)
                and matches(item.name, product)
            ):
                sales.append(sale)
        visits = [
            v
            for v in self.tables.visits
            if self.week_of[v.day] in in_view and v.shop_key in shop_keys
        ]
        return Context(sales, visits, shops, len(in_view))

    def last_week(self, weeks: list[int], **filters: str) -> Context:
        """The same filter seven days earlier, like DATEADD ( ..., -7, DAY )."""
        return self.view([week - 1 for week in weeks], **filters)


def divide(top: float, bottom: float) -> float | None:
    """Like DAX DIVIDE: blank (None) when the bottom is zero."""
    return None if bottom == 0 else top / bottom


# Sales measures. Amounts are in cents.
def net_sales(ctx: Context) -> int:
    """SUM ( Sales[Net Amount] )"""
    return sum(s.net for s in ctx.sales)


def gross_sales(ctx: Context) -> int:
    """SUM ( Sales[Gross Amount] )"""
    return sum(s.gross for s in ctx.sales)


def units(ctx: Context) -> int:
    """SUM ( Sales[Units] )"""
    return sum(s.units for s in ctx.sales)


def gross_margin(ctx: Context) -> int:
    """SUM ( Sales[Line Margin] ), where Line Margin is Net Amount less Cost Amount."""
    return sum(s.net - s.cost for s in ctx.sales)


def gross_margin_pct(ctx: Context) -> float | None:
    """DIVIDE ( [Gross Margin], [Net Sales] )"""
    return divide(gross_margin(ctx), net_sales(ctx))


def discount_pct(ctx: Context) -> float | None:
    """DIVIDE ( SUM ( Sales[Discount Amount] ), [Gross Sales] )"""
    return divide(sum(s.discount for s in ctx.sales), gross_sales(ctx))


def net_sales_vs_lw(now: Context, before: Context) -> float | None:
    """DIVIDE ( [Net Sales] - [Net Sales LW], [Net Sales LW] )"""
    return divide(net_sales(now) - net_sales(before), net_sales(before))


def sales_target(ctx: Context) -> int:
    """Weekly target of the shops in view, times the weeks in view (in cents)."""
    return sum(s.weekly_target for s in ctx.shops) * 100 * ctx.weeks


def sales_vs_target(ctx: Context) -> float | None:
    """DIVIDE ( [Net Sales], [Sales Target] )"""
    return divide(net_sales(ctx), sales_target(ctx))


# Visit measures.
def visit_count(ctx: Context) -> int:
    """COUNTROWS ( Visits )"""
    return len(ctx.visits)


def shops_visited(ctx: Context) -> int:
    """DISTINCTCOUNT ( Visits[Shop Key] )"""
    return len({v.shop_key for v in ctx.visits})


def visit_coverage_pct(ctx: Context) -> float | None:
    """DIVIDE ( [Shops Visited], DISTINCTCOUNT ( Shops[Shop Key] ) )"""
    return divide(shops_visited(ctx), len(ctx.shops))


def orders_taken(ctx: Context) -> int:
    """CALCULATE ( [Visit Count], Visits[Order Taken] = 1 )"""
    return sum(1 for v in ctx.visits if v.order_taken == 1)


def order_rate_pct(ctx: Context) -> float | None:
    """DIVIDE ( [Orders Taken], [Visit Count] )"""
    return divide(orders_taken(ctx), visit_count(ctx))


def display_compliance_pct(ctx: Context) -> float | None:
    """DIVIDE ( SUM ( Visits[Displays Compliant] ), SUM ( Visits[Displays Checked] ) )"""
    return divide(sum(v.compliant for v in ctx.visits), sum(v.checked for v in ctx.visits))


def avg_visit_minutes(ctx: Context) -> float | None:
    """AVERAGE ( Visits[Duration Minutes] )"""
    return divide(sum(v.minutes for v in ctx.visits), len(ctx.visits))


# ---------------------------------------------------------------------------
# The thirteen saved answers. Each returns rows of text, already in order.
# ---------------------------------------------------------------------------


def ordered(items: list[tuple[tuple, list[str]]]) -> list[list[str]]:
    """Sort (sort key, row) pairs by the key and return the rows."""
    return [row for _, row in sorted(items, key=lambda item: item[0])]


def answer_latest_week(cube: Cube) -> list[list[str]]:
    return [[str(cube.latest)]]


def answer_headline(cube: Cube) -> list[list[str]]:
    now = cube.view([cube.latest])
    before = cube.last_week([cube.latest])
    return [
        [
            money(net_sales(now)),
            frac(net_sales_vs_lw(now, before)),
            frac(gross_margin_pct(now)),
            frac(sales_vs_target(now)),
        ]
    ]


def answer_sales_by_region(cube: Cube) -> list[list[str]]:
    items = []
    for region in cube.regions:
        now = cube.view([cube.latest], region=region)
        before = cube.last_week([cube.latest], region=region)
        row = [region, money(net_sales(now)), money(net_sales(before)), frac(sales_vs_target(now))]
        items.append(((-net_sales(now), region), row))
    return ordered(items)


def answer_weekly_trend(cube: Cube) -> list[list[str]]:
    rows = []
    for week in cube.trend:
        now = cube.view([week])
        rows.append(
            [
                str(week),
                cube.week_start[week].isoformat(),
                money(net_sales(now)),
                frac(gross_margin_pct(now)),
            ]
        )
    return rows


def answer_sales_by_category(cube: Cube) -> list[list[str]]:
    items = []
    for category in cube.categories:
        now = cube.view([cube.latest], category=category)
        items.append(((-net_sales(now), category), [category, money(net_sales(now))]))
    return ordered(items)


def answer_top_products(cube: Cube) -> list[list[str]]:
    items = []
    for name in cube.product_names:
        now = cube.view([cube.latest], product=name)
        items.append(((-net_sales(now), name), [name, money(net_sales(now)), str(units(now))]))
    return ordered(items)[:5]


def answer_discount_by_channel(cube: Cube) -> list[list[str]]:
    items = []
    for channel in cube.channels:
        value = discount_pct(cube.view([cube.latest], channel=channel))
        items.append(((-(value or 0.0), channel), [channel, frac(value)]))
    return ordered(items)


def answer_visit_headline(cube: Cube) -> list[list[str]]:
    now = cube.view([cube.latest])
    return [
        [
            str(visit_count(now)),
            str(shops_visited(now)),
            frac(visit_coverage_pct(now)),
            frac(order_rate_pct(now)),
        ]
    ]


def answer_visits_by_region(cube: Cube) -> list[list[str]]:
    items = []
    for region in cube.regions:
        now = cube.view([cube.latest], region=region)
        row = [region, str(visit_count(now)), str(orders_taken(now))]
        items.append(((-visit_count(now), region), row))
    return ordered(items)


def answer_coverage_by_week(cube: Cube) -> list[list[str]]:
    rows = []
    for week in cube.trend:
        now = cube.view([week])
        rows.append([str(week), cube.week_start[week].isoformat(), frac(visit_coverage_pct(now))])
    return rows


def answer_compliance_by_region(cube: Cube) -> list[list[str]]:
    items = []
    for region in cube.regions:
        value = display_compliance_pct(cube.view([cube.latest], region=region))
        items.append(((-(value or 0.0), region), [region, frac(value)]))
    return ordered(items)


def answer_lowest_compliance(cube: Cube) -> list[list[str]]:
    items = []
    for shop in cube.tables.shops:
        now = cube.view([cube.latest], shop=shop.name)
        if visit_count(now) == 0:
            continue
        value = display_compliance_pct(now)
        row = [shop.name, shop.channel, frac(value), str(visit_count(now))]
        items.append(((value or 0.0, shop.name), row))
    return ordered(items)[:5]


def answer_average_visit_minutes(cube: Cube) -> list[list[str]]:
    value = avg_visit_minutes(cube.view([cube.latest]))
    return [[f"{value:.2f}"]]


ANSWER_BUILDERS = {
    "latest_week": answer_latest_week,
    "headline": answer_headline,
    "sales_by_region": answer_sales_by_region,
    "weekly_trend": answer_weekly_trend,
    "sales_by_category": answer_sales_by_category,
    "top_products": answer_top_products,
    "discount_by_channel": answer_discount_by_channel,
    "visit_headline": answer_visit_headline,
    "visits_by_region": answer_visits_by_region,
    "coverage_by_week": answer_coverage_by_week,
    "compliance_by_region": answer_compliance_by_region,
    "lowest_compliance": answer_lowest_compliance,
    "average_visit_minutes": answer_average_visit_minutes,
}


def write_answers(tables: Tables, folder: Path) -> None:
    """Write one answer file per query name."""
    cube = Cube(tables)
    for name in ANSWER_NAMES:
        write_csv(folder / f"{name}.csv", ANSWER_HEADERS[name], ANSWER_BUILDERS[name](cube))


def generate(out_dir: Path) -> None:
    """Write out_dir/base/*.csv (5 files) and out_dir/answers/*.csv (13 files)."""
    out_dir = Path(out_dir)
    tables = build_tables()
    write_base(tables, out_dir / "base")
    write_answers(tables, out_dir / "answers")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Write the invented base tables and answers.")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="folder that gets base/ and answers/ (the folder of this script if left out)",
    )
    args = parser.parse_args(argv)
    generate(args.out)
    print(f"Wrote {len(BASE_NAMES)} base files and {len(ANSWER_NAMES)} answer files.")


if __name__ == "__main__":
    main()
