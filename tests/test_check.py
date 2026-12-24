"""Tests for comparing the report scripts with the model. The fixtures are small files written by the tests."""
from __future__ import annotations

from pathlib import Path

from lineage_check.check import Result, run
from lineage_check.render import render

# The fixture scripts are only read, never run, so they can be tiny. Each one starts with a blank line.
SHARED = r'''
DECK = "Weekly Sales Review"


def run_dax(name, dax):
    return []


def slide(deck, number, title):
    def register(function):
        return function
    return register
'''

WEEKLY = r'''
from shared import DECK, run_dax, slide


@slide(DECK, 1, "Net sales by region")
def region_sales(prs):
    return run_dax("sales_by_region", """
EVALUATE
SUMMARIZECOLUMNS ( Shops[Region], "Net Sales", [Net Sales] )
""")


@slide(DECK, 2, "Gross margin")
def margin(prs):
    return run_dax("gross_margin", 'EVALUATE ROW ( "Gross Margin", [Gross Margin] )')


@slide(DECK, 3, "Lines sold")
def lines_sold(prs):
    return run_dax("lines_sold", 'EVALUATE ROW ( "Lines", COUNTROWS ( Sales ) )')
'''

# The model has three tables. Gross Margin uses Net Sales and Cost of Sales, and Cost of Sales has a longer formula.
SHOPS = """\
table Shops

\tcolumn 'Shop Key'
\t\tdataType: int64
\t\tsourceColumn: shop_key

\tcolumn Region
\t\tdataType: string
\t\tsourceColumn: region
"""

SALES = """\
table Sales

\tcolumn 'Net Amount'
\t\tdataType: double
\t\tsourceColumn: net_amount

\tcolumn 'Cost Amount'
\t\tdataType: double
\t\tsourceColumn: cost_amount
"""

MEASURES = """\
table Measures

\tmeasure 'Net Sales' = SUM ( Sales[Net Amount] )
\t\tdisplayFolder: Sales

\tmeasure 'Cost of Sales' =
\t\t\t// The cost of the lines sold
\t\t\tSUM ( Sales[Cost Amount] )
\t\tdisplayFolder: Sales

\tmeasure 'Gross Margin' = [Net Sales] - [Cost of Sales]
\t\tdisplayFolder: Sales
"""

MODEL = {"Shops": SHOPS, "Sales": SALES, "Measures": MEASURES}
SCRIPTS = {"shared.py": SHARED, "weekly.py": WEEKLY}

# A column and a measure that are both called Units, in different tables.
UNITS = r'''
from shared import DECK, run_dax, slide


@slide(DECK, 1, "Units sold")
def units_total(prs):
    return run_dax("units_total", 'EVALUATE ROW ( "Units", [Units] )')


@slide(DECK, 2, "Units in the sales table")
def units_raw(prs):
    return run_dax("units_raw", 'EVALUATE ROW ( "Units", SUM ( Sales[Units] ) )')


@slide(DECK, 3, "Net amount")
def net_amount(prs):
    return run_dax("net_amount", 'EVALUATE ROW ( "Net", SUM ( Sales[Net Amount] ) )')
'''

UNITS_SALES = """\
table Sales

\tcolumn Units
\t\tdataType: int64

\tcolumn 'Net Amount'
\t\tdataType: double
"""

UNITS_MEASURES = """\
table Measures

\tmeasure Units = SUM ( Sales[Units] )
\t\tdisplayFolder: Sales
"""

# Awkward names: an apostrophe, brackets inside a name, a percent sign and a different case.
AWKWARD = r'''
from shared import DECK, run_dax, slide


@slide(DECK, 1, "Owner shops")
def owner_shops(prs):
    return run_dax("owner_shops", """
EVALUATE
// Gone[Name] is only in a comment, and so is [Gone Too].
SUMMARIZECOLUMNS (
    'Owner''s Shops'[Shop Key],
    'shops'[REGION],
    'Owner''s Shops'[Share %],
    "Quantity", SUM ( 'Owner''s Shops'[Qty [units]]] ),
    "Margin %", [Margin %],
    "Note", "Ghost[Name] and [Ghost]"
)
""")
'''

AWKWARD_MODEL = {
    "Owners": """\
table 'Owner''s Shops'

\tcolumn 'Shop Key'
\t\tdataType: int64

\tcolumn 'Qty [units]'
\t\tdataType: int64

\tcolumn 'Share %'
\t\tdataType: double
""",
    "Shops": "table Shops\n\n\tcolumn Region\n\t\tdataType: string\n",
    "Measures": """\
table Measures

\tmeasure 'Margin %' = DIVIDE ( SUM ( 'Owner''s Shops'[Qty [units]]] ), 100 )
\t\tdisplayFolder: Sales
""",
}


def write(path: Path, text: str) -> None:
    """Write a fixture file as UTF-8 with LF line ends."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def make_model(tmp_path: Path, tables: dict[str, str]) -> Path:
    """Write tables/<Name>.tmdl for each table into a model folder and return it."""
    folder = tmp_path / "model"
    for name, text in tables.items():
        write(folder / "tables" / f"{name}.tmdl", text)
    return folder


def make_scripts(tmp_path: Path, files: dict[str, str]) -> Path:
    """Write the script files into a reports folder and return it."""
    folder = tmp_path / "reports"
    for name, text in files.items():
        write(folder / name, text)
    return folder


def check(tmp_path: Path, tables: dict[str, str], files: dict[str, str]) -> Result:
    """Write the fixtures and run the whole check the way the command does."""
    return run(make_model(tmp_path, tables), make_scripts(tmp_path, files), "model", "reports")


def line_of(text: str, needle: str) -> int:
    """The line number, counting from 1, of the one place in a fixture where needle is written."""
    assert text.count(needle) == 1, needle
    return text[: text.index(needle)].count("\n") + 1


def written(problem) -> list[tuple[str, int, str]]:
    """Where a missing name is written, as sorted (file, line, inside) tuples."""
    return sorted((place.file, place.line, place.inside) for place in problem.written)


def needs(problem) -> list[tuple[str, tuple[str, ...]]]:
    """The queries that need a missing name, as sorted (query, measures it went through) tuples."""
    return sorted((need.query, need.via) for need in problem.needed_by)


def test_a_clean_fixture_passes_and_counts_what_it_followed(tmp_path):
    """When every name exists the check passes with no problems and counts the names it followed."""
    result = check(tmp_path, MODEL, SCRIPTS)
    assert (result.exit_code, result.problems, result.unreadable, result.fatal) == (0, [], [], [])
    # Tables Shops and Sales, columns Region, Net Amount and Cost Amount, and all three measures.
    assert result.followed == {"table": 2, "column": 3, "measure": 3}


def test_a_renamed_column_a_script_writes_is_reported_with_its_line_a_new_name_and_slides(tmp_path):
    """A renamed column that a script writes is reported at its script line, with a likely new name and its slides."""
    renamed = {**MODEL, "Shops": SHOPS.replace("column Region", "column 'Sales Region'")}
    result = check(tmp_path, renamed, SCRIPTS)
    assert result.exit_code == 1
    (problem,) = result.problems
    assert (problem.kind, problem.table, problem.name, problem.label) == ("column", "Shops", "Region", "Shops[Region]")
    assert written(problem) == [("reports/weekly.py", line_of(WEEKLY, "SUMMARIZECOLUMNS ( Shops[Region]"), "")]
    assert [(n.file, n.line, n.query, n.via) for n in problem.needed_by] == [
        ("reports/weekly.py", line_of(WEEKLY, 'run_dax("sales_by_region"'), "sales_by_region", ())
    ]
    assert problem.suggestion == "Shops[Sales Region]"
    assert [(s.deck, s.number, s.title) for s in problem.slides] == [("Weekly Sales Review", 1, "Net sales by region")]


def test_a_column_only_a_measure_formula_uses_is_reported_in_the_model_with_the_measures(tmp_path):
    """A column used only inside measures is reported at the formula's model line, with the measures it came through."""
    assert "Cost Amount" not in WEEKLY  # no script writes it
    renamed = {**MODEL, "Sales": SALES.replace("column 'Cost Amount'", "column 'Cost Value'")}
    result = check(tmp_path, renamed, SCRIPTS)
    (problem,) = result.problems
    assert (problem.kind, problem.label) == ("column", "Sales[Cost Amount]")
    # The formula is on the third line of its measure, so this also checks the line sum for a longer formula.
    assert written(problem) == [
        ("model/tables/Measures.tmdl", line_of(MEASURES, "SUM ( Sales[Cost Amount] )"), "measure [Cost of Sales]")
    ]
    assert needs(problem) == [("gross_margin", ("[Gross Margin]", "[Cost of Sales]"))]  # one measure inside another
    assert [(s.number, s.title) for s in problem.slides] == [(2, "Gross margin")]
    text = render(result)
    assert "inside measure [Cost of Sales]" in text and "via [Gross Margin] > [Cost of Sales]" in text


def test_a_measure_and_a_column_with_the_same_name_are_never_mixed_up(tmp_path):
    """Renaming only the column Units or only the measure Units flags only what depends on that one."""
    scripts = {"shared.py": SHARED, "units.py": UNITS}
    column_renamed = {"Sales": UNITS_SALES.replace("column Units", "column 'Unit Count'"), "Measures": UNITS_MEASURES}
    result = check(tmp_path / "column", column_renamed, scripts)
    (problem,) = result.problems  # one problem, and it is the column, never the measure
    assert (problem.kind, problem.label) == ("column", "Sales[Units]")
    assert needs(problem) == [("units_raw", ()), ("units_total", ("[Units]",))]  # written directly, and through the measure
    assert [s.number for s in problem.slides] == [1, 2]

    measure_renamed = {"Sales": UNITS_SALES, "Measures": UNITS_MEASURES.replace("measure Units", "measure 'Unit Total'")}
    result = check(tmp_path / "measure", measure_renamed, scripts)
    (problem,) = result.problems  # one problem, and it is the measure, never the column
    assert (problem.kind, problem.label) == ("measure", "[Units]")
    assert needs(problem) == [("units_total", ())]  # only the query that writes [Units]
    assert [s.number for s in problem.slides] == [1]


def test_a_deleted_table_is_one_problem_with_every_place_and_slide(tmp_path):
    """Deleting a table gives one table problem, not one per column, listing scripts, formulas and slides."""
    result = check(tmp_path, {name: text for name, text in MODEL.items() if name != "Sales"}, SCRIPTS)
    (problem,) = result.problems
    assert (problem.kind, problem.label) == ("table", "Sales")
    assert written(problem) == [
        ("model/tables/Measures.tmdl", line_of(MEASURES, "SUM ( Sales[Net Amount] )"), "measure [Net Sales]"),
        ("model/tables/Measures.tmdl", line_of(MEASURES, "SUM ( Sales[Cost Amount] )"), "measure [Cost of Sales]"),
        ("reports/weekly.py", line_of(WEEKLY, "COUNTROWS ( Sales )"), ""),
    ]
    assert [query for query, _ in needs(problem)] == ["gross_margin", "lines_sold", "sales_by_region"]
    assert [s.number for s in problem.slides] == [1, 2, 3]


def test_awkward_names_resolve_and_names_in_comments_and_strings_are_not_asked_for(tmp_path):
    """Quotes, brackets, percent signs and case differences all resolve, and comments and strings ask for nothing."""
    result = check(tmp_path, AWKWARD_MODEL, {"shared.py": SHARED, "awkward.py": AWKWARD})
    assert (result.exit_code, result.problems) == (0, [])
    # Tables Owner's Shops and Shops, four columns, and the measure Margin %. Nothing was skipped.
    assert result.followed == {"table": 2, "column": 4, "measure": 1}


# Names written without their table, where a row is being read: a calculated column, SUMX and FILTER.
ROWS_SALES = """\
table Sales

\tcolumn 'Net Amount'
\t\tdataType: double

\tcolumn 'Cost Amount'
\t\tdataType: double

\tcolumn 'Line Margin' = [Net Amount] - [Cost Amount]
\t\tdataType: double
"""

ROWS_PRODUCTS = """\
table Products

\tcolumn 'List Price'
\t\tdataType: double
"""

ROWS_MEASURES = """\
table Measures

\tmeasure 'Net Total' = SUMX ( Sales, [Net Amount] )
\t\tdisplayFolder: Sales

\tmeasure 'Priced Products' = COUNTROWS ( FILTER ( Products, [List Price] > 0 ) )
\t\tdisplayFolder: Sales
"""

ROWS_MODEL = {"Sales": ROWS_SALES, "Products": ROWS_PRODUCTS, "Measures": ROWS_MEASURES}

ROWS = r'''
from shared import DECK, run_dax, slide


@slide(DECK, 1, "Net total")
def net_total(prs):
    return run_dax("net_total", 'EVALUATE ROW ( "Net", [Net Total] )')


@slide(DECK, 2, "Priced products")
def priced(prs):
    return run_dax("priced", 'EVALUATE ROW ( "Priced", [Priced Products] )')


@slide(DECK, 3, "Line margin")
def margin(prs):
    return run_dax("line_margin", 'EVALUATE ROW ( "Margin", SUM ( Sales[Line Margin] ) )')
'''

# The rows come from a variable, so the check cannot say which table [Net Amount] is read from.
UNCERTAIN = r'''
from shared import DECK, run_dax, slide


@slide(DECK, 1, "Which table")
def which(prs):
    return run_dax("which", """
EVALUATE
VAR picked = TOPN ( 3, Sales, Sales[Cost Amount] )
RETURN ROW ( "x", SUMX ( picked, [Net Amount] ) )
""")
'''

BUDGET = "table Budget\n\n\tcolumn 'Net Amount'\n\t\tdataType: double\n"


def test_a_column_written_without_its_table_is_followed_and_renaming_it_is_caught(tmp_path):
    """[Net Amount] in a calculated column, SUMX and FILTER is the column of the table being read, not a missing measure."""
    scripts = {"shared.py": SHARED, "rows.py": ROWS}
    clean = check(tmp_path / "clean", ROWS_MODEL, scripts)
    assert (clean.exit_code, clean.problems, clean.unreadable) == (0, [], [])
    assert clean.followed == {"table": 2, "column": 4, "measure": 2}  # Net Amount, Cost Amount, Line Margin and List Price

    renamed = {**ROWS_MODEL, "Sales": ROWS_SALES.replace("column 'Net Amount'", "column 'Net Value'")}
    (problem,) = check(tmp_path / "net", renamed, scripts).problems
    assert (problem.kind, problem.label, problem.suggestion) == ("column", "Sales[Net Amount]", "Sales[Net Value]")
    assert written(problem) == [
        ("model/tables/Measures.tmdl", line_of(ROWS_MEASURES, "SUMX ( Sales, [Net Amount] )"), "measure [Net Total]"),
        ("model/tables/Sales.tmdl", line_of(ROWS_SALES, "[Net Amount] - [Cost Amount]"), "calculated column Sales[Line Margin]"),
    ]
    assert needs(problem) == [("line_margin", ("Sales[Line Margin]",)), ("net_total", ("[Net Total]",))]
    assert [s.number for s in problem.slides] == [1, 3]

    renamed = {**ROWS_MODEL, "Products": ROWS_PRODUCTS.replace("column 'List Price'", "column Price")}
    (problem,) = check(tmp_path / "price", renamed, scripts).problems
    assert (problem.kind, problem.table, problem.label, problem.suggestion) == ("column", "Products", "Products[List Price]", "Products[Price]")
    assert [s.number for s in problem.slides] == [2]

    renamed = {**ROWS_MODEL, "Sales": ROWS_SALES.replace("column 'Cost Amount'", "column 'Cost Value'")}
    (problem,) = check(tmp_path / "cost", renamed, scripts).problems  # used only by the calculated column
    assert (problem.label, [s.number for s in problem.slides]) == ("Sales[Cost Amount]", [3])

    gone = {**ROWS_MODEL, "Measures": ROWS_MEASURES.replace("[List Price] > 0", "[Gone] > 0")}
    (problem,) = check(tmp_path / "gone", gone, scripts).problems  # no such measure, and no such column in Products either
    assert (problem.kind, problem.label) == ("column", "Products[Gone]")


def test_a_bare_name_that_could_be_a_column_of_two_tables_is_not_checked_rather_than_guessed(tmp_path):
    """When the table being read is not certain, one table with that column is enough; two tables give NOT CHECKED."""
    scripts = {"shared.py": SHARED, "uncertain.py": UNCERTAIN}
    assert check(tmp_path / "one", ROWS_MODEL, scripts).exit_code == 0
    result = check(tmp_path / "two", {**ROWS_MODEL, "Budget": BUDGET}, scripts)
    assert (result.exit_code, result.problems) == (2, [])
    assert "[Net Amount] could be a column of Budget, Sales" in render(result)
    # A measure of that name, if there is one, is what a bare name means; and with no column of that name anywhere it is missing.
    result = check(tmp_path / "none", ROWS_MODEL, {"shared.py": SHARED, "uncertain.py": UNCERTAIN.replace("[Net Amount]", "[Nowhere]")})
    assert [p.label for p in result.problems] == ["[Nowhere]"]


MIXED = r'''
from shared import DECK, run_dax, slide


def pick():
    return input()


@slide(DECK, 1, "Both problems")
def both(prs):
    return run_dax("both", f"EVALUATE SUMMARIZECOLUMNS ( Shops[Gone], {pick()} )")
'''


def test_a_missing_name_and_an_unreadable_part_in_one_query_give_exit_1_and_list_both(tmp_path):
    """A name that is surely missing is a FAIL even when another part of the same query could not be read."""
    result = check(tmp_path, MODEL, {"shared.py": SHARED, "mixed.py": MIXED})
    assert result.exit_code == 1
    assert [p.label for p in result.problems] == ["Shops[Gone]"]
    assert len(result.unreadable) == 1
    text = render(result)
    assert "Missing column Shops[Gone]" in text and "1 part could not be read" in text
    assert text.endswith("Result: FAIL (exit code 1)\n")


# A calculated column of Shops that reads the rows of another table.
RELATED_SHOPS = """\
table Shops

\tcolumn 'Shop Key'
\t\tdataType: int64

\tcolumn 'Shop Net' = SUMX ( RELATEDTABLE ( Sales ), [Net Amount] )
\t\tdataType: double
"""

RELATED = r'''
from shared import DECK, run_dax, slide


@slide(DECK, 1, "Net by shop")
def net_by_shop(prs):
    return run_dax("net_by_shop", 'EVALUATE SELECTCOLUMNS ( Shops, "Net", Shops[Shop Net] )')
'''


def test_a_bare_name_is_read_from_the_table_being_read_before_the_table_the_formula_belongs_to(tmp_path):
    """SUMX ( RELATEDTABLE ( Sales ), [Net Amount] ) in a column of Shops reads Sales[Net Amount], even if Shops has one too."""
    model = {"Shops": RELATED_SHOPS, "Sales": SALES}
    scripts = {"shared.py": SHARED, "related.py": RELATED}
    clean = check(tmp_path / "clean", model, scripts)
    assert (clean.exit_code, clean.problems, clean.unreadable) == (0, [], [])
    assert clean.followed == {"table": 2, "column": 2, "measure": 0}  # Shops[Shop Net] and Sales[Net Amount]
    renamed = {**model, "Sales": SALES.replace("column 'Net Amount'", "column 'Net Value'")}
    (problem,) = check(tmp_path / "renamed", renamed, scripts).problems
    assert (problem.kind, problem.label) == ("column", "Sales[Net Amount]")
    assert written(problem) == [
        ("model/tables/Shops.tmdl", line_of(RELATED_SHOPS, "SUMX ( RELATEDTABLE ( Sales )"), "calculated column Shops[Shop Net]")]
    assert [s.number for s in problem.slides] == [1]
    # Shops has a column of that name too. The formula still reads the one in Sales, so renaming Shops's own raises nothing.
    both = {"Shops": RELATED_SHOPS.replace("\tcolumn 'Shop Net'", "\tcolumn 'Net Amount'\n\t\tdataType: double\n\n\tcolumn 'Shop Net'"), "Sales": SALES}
    assert check(tmp_path / "both", both, scripts).exit_code == 0
    shops_renamed = {**both, "Shops": both["Shops"].replace("column 'Net Amount'", "column 'Shop Amount'")}
    assert check(tmp_path / "shops", shops_renamed, scripts).exit_code == 0
    # A column that only the formula's own table has is the next try: it belongs to the outer row.
    outer = {"Shops": RELATED_SHOPS.replace("[Net Amount] )", "[Shop Key] )"), "Sales": SALES}
    assert check(tmp_path / "outer", outer, scripts).exit_code == 0
