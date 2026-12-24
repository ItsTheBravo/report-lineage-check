"""Tests for the script reader. It reads report scripts with ast and never runs them."""
from __future__ import annotations

from pathlib import Path

from lineage_check.check import run
from lineage_check.dax import HOLE, NUMBER_HOLE, name_holes, references
from lineage_check.pyscan import read_reports
from lineage_check.render import render

# The fixture scripts are only read, never run, so they can be tiny. Each one starts with a blank line.
SHARED = r'''
DECK = "Weekly Sales Review"
REGION = "Shops[Region]"


def run_dax(name, dax):
    return []


def slide(deck, number, title):
    def register(function):
        return function
    return register


def current_week():
    return int(input())


def week_is(week):
    return f"'Calendar'[Week Number] = {week}"
'''

WEEKLY = r'''
from shared import DECK, REGION, current_week, run_dax, slide, week_is

NET_SALES = '"Net Sales", [Net Sales]'
WEEK = "'Calendar'[Week Number]"


@slide(DECK, 1, "Net sales by region")
def region_sales(prs):
    week = current_week()
    return run_dax("sales_by_region", f"""
EVALUATE
CALCULATETABLE (
    SUMMARIZECOLUMNS ( {REGION}, {NET_SALES} ),
    {week_is(week)}
)
ORDER BY Shops[Region]
""".strip())


@slide(DECK, 2, "Net sales by week")
def week_sales(prs):
    return run_dax("sales_by_week", "\n".join((
        "EVALUATE",
        f"SUMMARIZECOLUMNS ( {WEEK}, {NET_SALES} )",
        f"ORDER BY {WEEK}",
    )))
'''

# The DAX the reader should work out for the two queries above. The week is only known at run time, but current_week() gives int(...),
# so it is known to be a number.
REGION_DAX = f"""EVALUATE
CALCULATETABLE (
    SUMMARIZECOLUMNS ( Shops[Region], "Net Sales", [Net Sales] ),
    'Calendar'[Week Number] = {NUMBER_HOLE}
)
ORDER BY Shops[Region]"""

WEEK_DAX = """EVALUATE
SUMMARIZECOLUMNS ( 'Calendar'[Week Number], "Net Sales", [Net Sales] )
ORDER BY 'Calendar'[Week Number]"""

COMMENTS = r'''
from shared import DECK, run_dax, slide


@slide(DECK, 1, "Net sales by region")
def region_sales(prs):
    # rows = run_dax("old", "EVALUATE VALUES ( Old[Name] )")
    run_dax("with_comments", """
EVALUATE
// Old[Name] is in a DAX comment.
-- Old[Name] is in a DAX comment too.
VALUES ( Shops[Region] )
""")
    return run_dax("with_code", "EVALUATE VALUES ( Old[Name] )")
'''

UNREADABLE = r'''
import os

from shared import run_dax


def by_table(table):
    return run_dax("by_table", f"EVALUATE {table}")


def by_column(column):
    return run_dax("by_column", f"EVALUATE VALUES ( 'Shops'[{column}] )")


def from_environment():
    table = os.environ["REPORT_TABLE"]
    return run_dax("from_environment", f"EVALUATE {table}")


def from_input():
    column = input()
    return run_dax("from_input", f"EVALUATE VALUES ( Shops[{column}] )")


def after_operator(week):
    return run_dax("after_operator", f"EVALUATE FILTER ( Shops, 'Calendar'[Week Number] = {week} )")


def minus_unknown(x):
    return run_dax("minus_unknown", f'EVALUATE ROW ( "v", [Net Sales] - {x} )')


def number_by_annotation(week: int):
    return run_dax("number_by_annotation", f"EVALUATE FILTER ( Shops, 'Calendar'[Week Number] = {week} )")


def number_by_default(week=48):
    return run_dax("number_by_default", f"EVALUATE FILTER ( Shops, 'Calendar'[Week Number] > {week} - 1 )")


def number_by_int():
    week = int(input())
    return run_dax("number_by_int", f"EVALUATE FILTER ( Shops, 'Calendar'[Week Number] = {week} )")


def number_by_round():
    return run_dax("number_by_round", f"EVALUATE ROW ( \"v\", [Net Sales] * {round(float(input()) * 2)} )")


def number_by_range():
    for week in range(40, 49):
        run_dax("number_by_range", f"EVALUATE FILTER ( Shops, 'Calendar'[Week Number] = {week} )")


def inside_string(week):
    return run_dax("inside_string", f'EVALUATE ROW ( "Week {week}", 1 )')
'''

BROKEN = """
def broken(:
    pass
"""

HELPERS = r'''
from shared import run_dax


def shop_count():
    return run_dax("shop_count", 'EVALUATE ROW ( "Shops", COUNTROWS ( Shops ) )')


def regions():
    return run_dax("regions", "EVALUATE VALUES ( Shops[Region] )")


def orphan():
    return run_dax("orphan", "EVALUATE VALUES ( Shops[Channel] )")
'''

SLIDES = r'''
import helpers
from helpers import shop_count
from shared import DECK, run_dax, slide


@slide(DECK, 1, "Shop count")
def first(prs):
    shop_count()
    return run_dax("own_query", 'EVALUATE ROW ( "Rows", COUNTROWS ( Sales ) )')


@slide(DECK, 2, "Shops by region")
def second(prs):
    shop_count()
    return helpers.regions()
'''

MODEL = {
    "Shops": "table Shops\n\n\tcolumn Region\n\t\tdataType: string\n",
    "Sales": "table Sales\n\n\tcolumn Units\n\t\tdataType: int64\n",
}


def write(path: Path, text: str) -> None:
    """Write a fixture file as UTF-8 with LF line ends."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def make_scripts(tmp_path: Path, files: dict[str, str]) -> Path:
    """Write the script files into a reports folder and return it."""
    folder = tmp_path / "reports"
    for name, text in files.items():
        write(folder / name, text)
    return folder


def make_model(tmp_path: Path, tables: dict[str, str]) -> Path:
    """Write tables/<Name>.tmdl for each table into a model folder and return it."""
    folder = tmp_path / "model"
    for name, text in tables.items():
        write(folder / "tables" / f"{name}.tmdl", text)
    return folder


def line_of(text: str, needle: str) -> int:
    """The line number, counting from 1, of the one place in a fixture where needle is written."""
    assert text.count(needle) == 1, needle
    return text[: text.index(needle)].count("\n") + 1


def test_constants_f_strings_helpers_and_join_give_exact_dax_and_true_lines(tmp_path):
    """Constants, f-strings, helpers, join() and strip() give exact DAX, and each name keeps its file and line."""
    reading = read_reports(make_scripts(tmp_path, {"shared.py": SHARED, "weekly.py": WEEKLY}), "reports")
    region, week = reading.queries
    assert (region.name, week.name) == ("sales_by_region", "sales_by_week")
    assert (region.dax, week.dax) == (REGION_DAX, WEEK_DAX)
    # The week is only known at run time, but it comes from int(...): a number, so the query is still readable.
    assert region.dax.count(NUMBER_HOLE) == 1 and HOLE not in region.dax and name_holes(region.dax) == []
    assert region.unreadable == [] and week.unreadable == []
    places = [region.text.where(ref.pos) for ref in references(region.dax)]
    assert places == [
        ("reports/shared.py", line_of(SHARED, 'REGION = "Shops[Region]"')),  # a constant imported from shared
        ("reports/weekly.py", line_of(WEEKLY, "NET_SALES = ")),  # a constant in the script
        ("reports/shared.py", line_of(SHARED, "[Week Number] = {week}")),  # written in a helper
        ("reports/weekly.py", line_of(WEEKLY, "ORDER BY Shops[Region]")),  # written in the query itself
    ]


def test_comments_are_not_queries_and_dax_comments_make_no_names(tmp_path):
    """A commented-out run_dax() call is not a query, and a name inside a DAX comment is not a name."""
    reading = read_reports(make_scripts(tmp_path, {"shared.py": SHARED, "comments.py": COMMENTS}), "reports")
    assert [query.name for query in reading.queries] == ["with_comments", "with_code"]
    names = {query.name: [(ref.table, ref.name) for ref in references(query.dax)] for query in reading.queries}
    # Old[Name] is written in comments of the first query and in real code of the second.
    assert names == {"with_comments": [("Shops", "Region")], "with_code": [("Old", "Name")]}


def test_a_name_that_cannot_be_read_is_unreadable_but_a_value_is_not(tmp_path):
    """Run-time text in a name position makes a query unreadable with its cause; a value does not, and a bad script is listed."""
    reading = read_reports(make_scripts(tmp_path, {"queries.py": UNREADABLE, "broken.py": BROKEN}), "reports")
    reasons = {query.name: " ".join(query.unreadable) for query in reading.queries}
    assert len(reasons) == 12  # the script with the error did not stop the others from being read
    assert "`table` is a parameter" in reasons["by_table"]
    assert "`column` is a parameter" in reasons["by_column"]
    assert "os.environ" in reasons["from_environment"]
    assert "input()" in reasons["from_input"]
    # An unknown part straight after an operator is NOT taken as a value: it could hold "[Gone]" as easily as a week number.
    assert "`week` is a parameter" in reasons["after_operator"]
    assert "`x` is a parameter" in reasons["minus_unknown"]
    # A part is a value when something shows it is a number: int(), round(), range(), a parameter written as int or with a number
    # as its default. And anything inside a DAX string is a value.
    numbers = ("number_by_annotation", "number_by_default", "number_by_int", "number_by_round", "number_by_range", "inside_string")
    assert all(reasons[name] == "" for name in numbers), {name: reasons[name] for name in numbers}
    (broken,) = reading.unreadable
    assert (broken.file, broken.line, broken.what) == ("reports/broken.py", line_of(BROKEN, "def broken("), "script")
    assert "not valid Python" in broken.reason


def test_slides_reach_their_queries_through_helpers_and_an_unreached_query_has_none(tmp_path):
    """A slide gets the queries it reaches through helpers in other scripts, and an unreached query is still checked."""
    folder = make_scripts(tmp_path, {"shared.py": SHARED, "helpers.py": HELPERS, "slides.py": SLIDES})
    reading = read_reports(folder, "reports")
    assert [(s.deck, s.number, s.title) for s in reading.slides] == [
        ("Weekly Sales Review", 1, "Shop count"),
        ("Weekly Sales Review", 2, "Shops by region"),
    ]
    second = reading.slides[1]
    assert (second.file, second.line, second.function) == ("reports/slides.py", line_of(SLIDES, "def second(prs):"), "second")
    assert {query.name: [s.number for s in query.slides] for query in reading.queries} == {
        "own_query": [1],  # written inside the slide function
        "shop_count": [1, 2],  # a helper in another script that two slides call
        "regions": [2],  # a helper in another script, called as helpers.regions()
        "orphan": [],  # no slide function calls it
    }
    result = run(make_model(tmp_path, MODEL), folder, "model", "reports")
    (problem,) = result.problems  # the orphan asks for a column the model does not have
    assert (problem.label, problem.slides, [need.query for need in problem.needed_by]) == ("Shops[Channel]", [], ["orphan"])
    assert "Slides affected: none found" in render(result)


# Each of these hides a query or a name from a reader that only follows plain calls and plain names. The reader has to follow it
# or say NOT CHECKED. Every fixture asks for Shops[Gone], which the model does not have.
ALIASED = r'''
import shared as s
from shared import run_dax as fetch, slide as page


@page(s.DECK, 1, "Aliased")
def first(prs):
    fetch("by_import_alias", "EVALUATE VALUES ( Shops[Gone] )")
    return s.run_dax("by_module_alias", "EVALUATE VALUES ( Shops[Region] )")
'''

THROUGH_A_SCRIPT = r'''
import facade
from shared import DECK, slide


@slide(DECK, 1, "Through a script")
def first(prs):
    facade.fetch("plain", "EVALUATE VALUES ( Shops[Region] )")
    return facade.fetch("by_script", "EVALUATE VALUES ( Shops[Gone] )")
'''

PASSED_ON = r'''
from shared import run_dax


def build(send):
    return send("hidden", "EVALUATE VALUES ( Shops[Gone] )")


def second():
    return build(run_dax)
'''

CHANGED = r'''
from shared import run_dax

PARTS = ["EVALUATE", "VALUES ( Shops[Region] )"]
PARTS.append("Shops[Gone]")
DAX = "EVALUATE VALUES ( Shops[Region] )"
if PARTS:
    DAX = "EVALUATE VALUES ( Shops[Gone] )"


def appended():
    parts = ["EVALUATE", "VALUES ( Shops[Region] )"]
    parts.append("Shops[Gone]")
    return run_dax("appended", "\n".join(parts))


def added_to():
    more = ["EVALUATE VALUES ( Shops[Region] )"]
    more += ["Shops[Gone]"]
    return run_dax("added_to", " ".join(more))


def module_list():
    return run_dax("module_list", " ".join(PARTS))


def reassigned():
    return run_dax("reassigned", DAX)


def untouched():
    fixed = ("EVALUATE", "VALUES ( Shops[Region] )")
    return run_dax("untouched", "\n".join(fixed))
'''

SUB = r'''
from shared import DECK, run_dax, slide


@slide(DECK, 1, "Deep")
def deep(prs):
    return run_dax("deep_query", "EVALUATE VALUES ( Shops[Gone] )")
'''

HELPER_STAR = r'''
from shared import run_dax


def fetch_star():
    return run_dax("star_query", "EVALUATE VALUES ( Shops[Gone] )")
'''

HELPER_NESTED = r'''
from shared import run_dax


def fetch_nested():
    return run_dax("nested_query", "EVALUATE VALUES ( Shops[Gone] )")
'''

FOLLOWED = r'''
from helper_star import *
from shared import DECK, slide


@slide(DECK, 1, "Through a star import")
def starred(prs):
    return fetch_star()


@slide(DECK, 2, "Through an import inside the function")
def nested(prs):
    from helper_nested import fetch_nested
    return fetch_nested()
'''

DISPATCH = r'''
from shared import DECK, run_dax, slide


def fetch_a():
    return run_dax("dict_query", "EVALUATE VALUES ( Shops[Gone] )")


HANDLERS = {"a": fetch_a}


@slide(DECK, 1, "Through a dictionary")
def by_dict(prs):
    return HANDLERS["a"]()
'''

LOOKUP = r'''
import helper_star as h
from shared import DECK, run_dax, slide

REGISTRY = []


def register(function):
    REGISTRY.append(function)
    return function


@register
def fetch_b():
    return run_dax("registered_query", "EVALUATE VALUES ( Shops[Gone] )")


ROWS = run_dax("module_level_query", "EVALUATE VALUES ( Shops[Gone] )")


@slide(DECK, 1, "By lookup")
def looked_up(prs):
    return getattr(h, "fetch_star")()
'''


def test_aliases_of_run_dax_and_slide_are_followed_and_run_dax_passed_on_is_reported(tmp_path):
    """`from shared import run_dax as fetch` and `import shared as s` find the same queries and slides; run_dax handed on is reported."""
    folder = make_scripts(tmp_path, {"shared.py": SHARED, "aliased.py": ALIASED})
    reading = read_reports(folder, "reports")
    assert {q.name: [s.number for s in q.slides] for q in reading.queries} == {"by_import_alias": [1], "by_module_alias": [1]}
    result = run(make_model(tmp_path, MODEL), folder, "model", "reports")
    assert (result.exit_code, [p.label for p in result.problems]) == (1, ["Shops[Gone]"])
    assert [s.number for s in result.problems[0].slides] == [1]
    other = make_scripts(tmp_path / "second", {"shared.py": SHARED, "passed.py": PASSED_ON})
    result = run(make_model(tmp_path / "second", MODEL), other, "model", "reports")
    assert result.exit_code == 2 and "run_dax is used as a value" in render(result)
    # facade.py only imports run_dax under another name, and the report calls it as facade.fetch.
    third = make_scripts(tmp_path / "third", {"shared.py": SHARED, "facade.py": "from shared import run_dax as fetch\n", "through.py": THROUGH_A_SCRIPT})
    result = run(make_model(tmp_path / "third", MODEL), third, "model", "reports")
    assert (result.exit_code, [p.label for p in result.problems]) == (1, ["Shops[Gone]"])
    assert [s.number for s in result.problems[0].slides] == [1]


def test_a_list_that_is_changed_and_a_name_set_twice_are_not_read_as_they_started(tmp_path):
    """.append(), += and a name set again inside an if make the text unknown; a tuple nobody changes is still read."""
    reading = read_reports(make_scripts(tmp_path, {"shared.py": SHARED, "changed.py": CHANGED}), "reports")
    reasons = {q.name: " ".join(q.unreadable) for q in reading.queries}
    assert all(reasons[name] for name in ("appended", "added_to", "module_list", "reassigned")), reasons
    assert "is changed" in reasons["appended"] and "is changed" in reasons["module_list"]
    assert "more than once" in reasons["reassigned"]
    assert reasons["untouched"] == ""


# A list can be changed from places that never write its name: a helper, another name for it, an inner function with nonlocal.
# So a list kept in a variable is not read. A tuple, and a list written in place, are.
LISTS = r'''
from shared import run_dax


def add_gone(items):
    items.append("Shops[Gone]")


def passed_to_a_helper():
    parts = ["EVALUATE VALUES (", "Shops[Region]", ")"]
    add_gone(parts)
    return run_dax("passed_to_a_helper", " ".join(parts))


def through_another_name():
    columns = ["EVALUATE VALUES (", "Shops[Region]", ")"]
    more = columns
    more.append("Shops[Gone]")
    return run_dax("through_another_name", " ".join(columns))


def with_nonlocal():
    pieces = ("EVALUATE VALUES (", "Shops[Region]", ")")

    def change():
        nonlocal pieces
        pieces = ("EVALUATE VALUES (", "Shops[Gone]", ")")

    change()
    return run_dax("with_nonlocal", " ".join(pieces))


def untouched_list():
    kept = ["EVALUATE VALUES (", "Shops[Region]", ")"]
    return run_dax("untouched_list", " ".join(kept))


def list_in_place():
    return run_dax("list_in_place", " ".join(["EVALUATE VALUES (", "Shops[Region]", ")"]))


def tuple_in_a_variable():
    fixed = ("EVALUATE VALUES (", "Shops[Region]", ")")
    return run_dax("tuple_in_a_variable", " ".join(fixed))
'''

# A name that a comprehension, a lambda or an inner function sets for itself is not the outer function's name, and a name that is
# set again further down in a loop has another value the next time round. In each of the four the text really sends Shops[Gone].
SHADOWED = r'''
from shared import run_dax


def in_comprehension(names):
    col = "Shops[Region]"
    return [run_dax("in_comprehension", f"EVALUATE VALUES ( {col} )") for col in names]


def in_inner_function():
    col = "Shops[Region]"

    def inner(col):
        return run_dax("in_inner_function", f"EVALUATE VALUES ( {col} )")

    return inner("Shops[Gone]")


def in_lambda():
    col = "Shops[Region]"
    return (lambda col: run_dax("in_lambda", f"EVALUATE VALUES ( {col} )"))("Shops[Gone]")


def set_later_in_a_loop(weeks):
    col = "Shops[Region]"
    for week in weeks:
        run_dax("set_later_in_a_loop", f"EVALUATE VALUES ( {col} )")
        col = "Shops[Gone]"


def plain_loop():
    col = "Shops[Region]"
    for week in range(3):
        run_dax("plain_loop", f"EVALUATE VALUES ( {col} )")
'''


def test_a_list_kept_in_a_variable_is_not_read_but_a_tuple_and_a_list_written_in_place_are(tmp_path):
    """A list changed by a helper, through another name or with nonlocal cannot be read as first written; tuples can."""
    reading = read_reports(make_scripts(tmp_path, {"shared.py": SHARED, "lists.py": LISTS}), "reports")
    reasons = {q.name: " ".join(q.unreadable) for q in reading.queries}
    for name in ("passed_to_a_helper", "through_another_name", "untouched_list", "with_nonlocal"):
        assert reasons[name], name
    assert "list kept in a variable" in reasons["passed_to_a_helper"] and "list kept in a variable" in reasons["through_another_name"]
    assert "nonlocal" in reasons["with_nonlocal"]
    assert reasons["list_in_place"] == "" and reasons["tuple_in_a_variable"] == ""


def test_a_name_set_by_an_inner_scope_or_again_in_a_loop_is_not_read_as_the_first_value(tmp_path):
    """A comprehension, lambda or inner function that reuses a name, and a name set again later in a loop, make the text unknown."""
    reading = read_reports(make_scripts(tmp_path, {"shared.py": SHARED, "shadowed.py": SHADOWED}), "reports")
    reasons = {q.name: " ".join(q.unreadable) for q in reading.queries}
    for name in ("in_comprehension", "in_inner_function", "in_lambda"):
        assert "comprehension, a lambda or an inner function" in reasons[name], name
    assert "set again further down in a loop" in reasons["set_later_in_a_loop"]
    assert reasons["plain_loop"] == ""   # a loop that does not set the name again does not matter


# A name that is set only inside an if, a try or a with keeps the argument's value whenever that line does not run, so the
# fallback is not what every call sends. Each helper is called with Sales[Units], which the model below then renames. The `or`
# and conditional forms are not read at all. The last helper sets the name straight in its body, which always runs.
FALLBACKS = r'''
from shared import DECK, run_dax, slide


def by_if(field=None):
    if field is None:
        field = "Shops[Region]"
    return f"EVALUATE VALUES ( {field} )"


def by_not(field=None):
    if not field:
        field = "Shops[Region]"
    return f"EVALUATE VALUES ( {field} )"


def by_or(field=None):
    field = field or "Shops[Region]"
    return f"EVALUATE VALUES ( {field} )"


def by_conditional(field=None):
    field = "Shops[Region]" if field is None else field
    return f"EVALUATE VALUES ( {field} )"


def by_try(field=None):
    try:
        int(field)
    except ValueError:
        field = "Shops[Region]"
    return f"EVALUATE VALUES ( {field} )"


def in_branches(field, flag):
    if flag:
        field = "Shops[Region]"
        run_dax("in_branch", f"EVALUATE VALUES ( {field} )")
    else:
        run_dax("other_branch", f"EVALUATE VALUES ( {field} )")


def always(field=None):
    field = "Shops[Region]"
    return f"EVALUATE VALUES ( {field} )"


@slide(DECK, 1, "Fallbacks")
def fallbacks(prs):
    run_dax("by_if", by_if("Sales[Units]"))
    run_dax("by_not", by_not("Sales[Units]"))
    run_dax("by_or", by_or("Sales[Units]"))
    run_dax("by_conditional", by_conditional("Sales[Units]"))
    run_dax("by_try", by_try("Sales[Units]"))
    run_dax("always", always("Sales[Units]"))
'''


def test_a_fallback_set_only_inside_an_if_or_try_is_not_taken_for_every_call(tmp_path):
    """`if field is None: field = "..."` is not read as always sending the fallback, so renaming the argument is not a PASS."""
    folder = make_scripts(tmp_path, {"shared.py": SHARED, "fallbacks.py": FALLBACKS})
    reading = read_reports(folder, "reports")
    reasons = {q.name: " ".join(q.unreadable) for q in reading.queries}
    assert all(reasons[name] for name in ("by_if", "by_not", "by_or", "by_conditional", "by_try", "in_branch", "other_branch")), reasons
    assert "only inside an if, loop, try or with" in reasons["by_if"] and "only inside an if, loop, try or with" in reasons["by_try"]
    assert reasons["always"] == "" and [q.dax for q in reading.queries if q.name == "always"] == ["EVALUATE VALUES ( Shops[Region] )"]
    renamed = {"Shops": MODEL["Shops"], "Sales": MODEL["Sales"].replace("column Units", "column 'Unit Count'")}
    result = run(make_model(tmp_path, renamed), folder, "model", "reports")
    assert (result.exit_code, result.problems, len(result.unreadable)) == (2, [], 7)   # NOT CHECKED, never a PASS


def test_scripts_in_sub_folders_are_read_and_a_repeated_file_name_is_reported(tmp_path):
    """A script in a folder under the reports folder is read; hidden folders are not; two scripts with one name are listed."""
    files = {"shared.py": SHARED, "deep/more/deeper.py": SUB, "other/util.py": "X = 1\n", "util.py": "Y = 2\n", ".venv/skipped.py": "X = 1\n"}
    folder = make_scripts(tmp_path, files)
    reading = read_reports(folder, "reports")
    assert "reports/deep/more/deeper.py" in reading.files and "reports/.venv/skipped.py" not in reading.files
    assert [q.name for q in reading.queries] == ["deep_query"]
    result = run(make_model(tmp_path, MODEL), folder, "model", "reports")
    assert (result.exit_code, [p.label for p in result.problems]) == (1, ["Shops[Gone]"])  # a missing name wins, and the rest is listed
    assert "also called util.py" in render(result)


def test_slides_are_followed_through_star_and_inner_imports_and_other_hidden_paths_are_reported(tmp_path):
    """`import *` and an import inside a function are followed; a dictionary, a decorator, getattr and module-level code are reported."""
    folder = make_scripts(tmp_path, {"shared.py": SHARED, "helper_star.py": HELPER_STAR, "helper_nested.py": HELPER_NESTED, "followed.py": FOLLOWED})
    reading = read_reports(folder, "reports")
    assert reading.unreadable == []
    assert {q.name: [s.number for s in q.slides] for q in reading.queries} == {"star_query": [1], "nested_query": [2]}
    result = run(make_model(tmp_path, MODEL), folder, "model", "reports")
    assert [s.number for s in result.problems[0].slides] == [1, 2]
    for name, script, words in (("dispatch", DISPATCH, ("`fetch_a` leads to a query", "used as a value")),
                                ("lookup", LOOKUP, ("decorated with `register`", "outside any function", "looks things up by name"))):
        other = make_scripts(tmp_path / name, {"shared.py": SHARED, "helper_star.py": HELPER_STAR, f"{name}.py": script})
        text = render(run(make_model(tmp_path / name, MODEL), other, "model", "reports"))
        assert "NOT CHECKED" in text or "FAIL" in text
        assert all(word in text for word in words), (name, text)


# helpers_b defines the function, facade_a and star_a only import it, and the slides import it from there.
REEXPORTED = r'''
from shared import run_dax


def fetch():
    return run_dax("re_exported", "EVALUATE VALUES ( Shops[Gone] )")
'''

RE_EXPORT_SLIDES = r'''
import facade_a as facade
from facade_a import fetch
from shared import DECK, slide


@slide(DECK, 1, "Through a name imported from the script that imported it")
def one(prs):
    return fetch()


@slide(DECK, 2, "Through the script's own name")
def two(prs):
    return facade.fetch()
'''

STAR_SLIDE = r'''
from shared import DECK, slide
from star_a import *


@slide(DECK, 3, "Through two star imports")
def three(prs):
    return fetch()
'''

CIRCLE_USER = r'''
from circle_a import x
from shared import run_dax


def uses():
    return run_dax("circle", x)
'''


def test_a_helper_that_a_script_only_re_exports_still_leads_to_its_slides_and_import_circles_do_not_crash(tmp_path):
    """The slide imports the helper from a script that imported it from another; that chain is followed, and a circle is reported."""
    files = {"shared.py": SHARED, "helpers_b.py": REEXPORTED, "facade_a.py": "from helpers_b import fetch\n",
             "star_a.py": "from helpers_b import *\n", "report.py": RE_EXPORT_SLIDES, "report_star.py": STAR_SLIDE}
    folder = make_scripts(tmp_path, files)
    reading = read_reports(folder, "reports")
    assert reading.unreadable == []
    assert {q.name: [s.number for s in q.slides] for q in reading.queries} == {"re_exported": [1, 2, 3]}
    result = run(make_model(tmp_path, MODEL), folder, "model", "reports")
    assert (result.exit_code, [p.label for p in result.problems]) == (1, ["Shops[Gone]"])
    assert [s.number for s in result.problems[0].slides] == [1, 2, 3]
    # a imports x from b and b imports x from a: no name is ever defined, and the reader says so instead of failing.
    circle = make_scripts(tmp_path / "circle", {"shared.py": SHARED, "circle_a.py": "from circle_b import x\n",
                                                "circle_b.py": "from circle_a import x\n", "user.py": CIRCLE_USER})
    (query,) = read_reports(circle, "reports").queries
    assert "in a circle" in " ".join(query.unreadable)


# An inner function, a lambda and a generator read an outer name when they run, not where they are written.
LATE = r'''
from shared import REGION, run_dax

group = "Shops[Region]"


def set_again():
    group = REGION

    def fetch():
        return run_dax("set_again", f"EVALUATE VALUES ( {group} )")

    fetch()
    group = "Shops[Gone]"
    return fetch()


def by_loop():
    group = REGION
    send = lambda: run_dax("by_loop", f"EVALUATE VALUES ( {group} )")
    for group in ("Shops[Gone]",):
        send()


def set_later():
    send = lambda: run_dax("set_later", f"EVALUATE VALUES ( {group} )")
    group = "Shops[Gone]"
    return send()


def set_once():
    group = REGION

    def fetch():
        return run_dax("set_once", f"EVALUATE VALUES ( {group} )")

    return fetch()
'''


def test_an_outer_name_that_changes_before_an_inner_function_runs_is_not_read(tmp_path):
    """fetch() reads `group` when it is called, so a value set after fetch is written counts too."""
    reading = read_reports(make_scripts(tmp_path, {"shared.py": SHARED, "late.py": LATE}), "reports")
    reasons = {q.name: " ".join(q.unreadable) for q in reading.queries}
    for name in ("set_again", "by_loop", "set_later"):
        assert "inner function or lambda reads it when it runs" in reasons[name], name
    assert reasons["set_once"] == ""


TWO_STARS = '''
from shared import *
from {second} import *


@slide(DECK, 1, "Two star imports")
def one(prs):
    return run_dax("two_stars", f"EVALUATE VALUES ( {{REGION}} )")
'''


def test_the_same_name_from_two_star_imports_is_not_checked_unless_it_is_the_same_thing(tmp_path):
    """Python takes the last one. When both lead to the same script there is only one value, so nothing is wrong."""
    files = {"shared.py": SHARED, "cols.py": 'REGION = "Shops[Gone]"\n', "report.py": TWO_STARS.format(second="cols")}
    result = run(make_model(tmp_path, MODEL), make_scripts(tmp_path, files), "model", "reports")
    assert result.exit_code == 2 and "`REGION` is imported from two different places" in render(result)
    files = {"shared.py": SHARED, "passes_on.py": "from shared import *\n", "report.py": TWO_STARS.format(second="passes_on")}
    result = run(make_model(tmp_path / "same", MODEL), make_scripts(tmp_path / "same", files), "model", "reports")
    assert result.exit_code == 0
