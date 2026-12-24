"""Compare the names the scripts ask for with the model, and say which slides break.

Every query's DAX is read for tables, columns and measures. Each measure (and each calculated column) is then followed down to
the names its own formula uses, and those are compared with the model too. A name that is missing is reported once, with every
place it is written, every query that needs it, a likely new name, and the slides that show those queries' figures.
"""
from __future__ import annotations

import difflib
import re
from collections import deque
from dataclasses import dataclass, field

from . import dax
from .pyscan import Query, ReportsError, Reading, SlideInfo, Unreadable, read_reports
from .tmdl import Column, Measure, Model, ModelError, load_model


@dataclass(frozen=True)
class Written:
    """A place where a name is written: a script line, or a line in the model's own formulas."""

    file: str
    line: int
    inside: str   # "" in a script; "measure [Net Sales]" or "calculated column Sales[Line Margin]" in the model


@dataclass(frozen=True)
class Need:
    """A query that needs a missing name, and the measures it goes through to reach it."""

    file: str
    line: int
    query: str
    via: tuple[str, ...]


@dataclass
class Problem:
    kind: str                 # "table", "column" or "measure"
    table: str
    name: str
    label: str                # as it is written in DAX: Sales[Net Amount], [Net Sales] or Sales
    suggestion: str | None = None
    written: list[Written] = field(default_factory=list)
    needed_by: list[Need] = field(default_factory=list)
    slides: list[SlideInfo] = field(default_factory=list)


@dataclass
class Result:
    model: Model | None = None
    reading: Reading | None = None
    problems: list[Problem] = field(default_factory=list)
    unreadable: list[Unreadable] = field(default_factory=list)   # things in the scripts it could not read
    fatal: list[str] = field(default_factory=list)               # no model, no scripts: nothing could be compared
    followed: dict[str, int] = field(default_factory=dict)       # how many tables, columns and measures it checked
    reached: dict = field(default_factory=dict)                  # each name reached -> the slides that depend on it

    @property
    def exit_code(self) -> int:
        """0 PASS, 1 FAIL, 2 NOT CHECKED."""
        if self.problems:
            return 1
        return 2 if self.fatal or self.unreadable else 0

    @property
    def status(self) -> str:
        return {0: "PASS", 1: "FAIL", 2: "NOT CHECKED"}[self.exit_code]


def quote_table(name: str) -> str:
    """Write a table name the way DAX does: quoted unless it is a plain word."""
    return name if re.fullmatch(r"[^\W\d]\w*", name) else "'" + name.replace("'", "''") + "'"


def label_of(table: str, name: str) -> str:
    """Sales[Net Amount], [Net Sales] or Sales."""
    if not name:
        return quote_table(table)
    return f"{quote_table(table)}[{name}]" if table else f"[{name}]"


def resolve(model: Model, ref: dax.Ref, owner: str | None = None):
    """Find what a reference means. Returns (key, object); the object is None when the name is not in the model.

    A bare [Name] is a measure. When no measure has that name it may be a column read from a row: of the table being read
    (ref.context), else of the table the formula belongs to (owner). When the table being read is not certain, the one
    table that has a column of that name will do; if two tables do, the key says "unclear" and nothing is guessed.
    """
    if ref.kind == "bare":
        found = model.measure(ref.name)
        if found is not None:
            return ("measure", found.table.casefold(), found.name.casefold()), found
        name = ref.name.casefold()
        read = ref.context if ref.context not in ("", dax.ANY_TABLE) else ""
        homes = [home for home in (read, owner) if home]
        for home in homes:
            table = model.table(home)
            if table is not None and name in table.columns:
                return ("column", table.name.casefold(), table.columns[name].name.casefold()), table.columns[name]
        if ref.context == dax.ANY_TABLE:
            owners = [t for t in model.tables.values() if name in t.columns]
            if len(owners) == 1:
                column = owners[0].columns[name]
                return ("column", owners[0].name.casefold(), column.name.casefold()), column
            if owners:
                return ("unclear", name, ", ".join(sorted(t.name for t in owners))), None
        if homes:
            table = model.table(homes[0])
            if table is None:
                return ("missing", "table", homes[0].casefold(), ""), None
            return ("missing", "column", table.name.casefold(), name), None
        return ("missing", "measure", "", name), None
    table = model.table(ref.table)
    if table is None:
        return ("missing", "table", ref.table.casefold(), ""), None
    if ref.kind == "table":
        return ("table", table.name.casefold(), ""), table
    column = table.columns.get(ref.name.casefold())
    if column is not None:
        return ("column", table.name.casefold(), column.name.casefold()), column
    measure = table.measures.get(ref.name.casefold())
    if measure is not None:
        return ("measure", table.name.casefold(), measure.name.casefold()), measure
    return ("missing", "column", table.name.casefold(), ref.name.casefold()), None


def describe(obj) -> tuple[str, str]:
    """(how the object is written in DAX, what it is called when it holds a formula)."""
    if isinstance(obj, Measure):
        return f"[{obj.name}]", f"measure [{obj.name}]"
    return label_of(obj.table, obj.name), f"calculated column {label_of(obj.table, obj.name)}"


def owner_of(obj) -> str | None:
    """The table whose rows a formula reads: that of a calculated column; a measure reads no row of its own."""
    return obj.table if isinstance(obj, Column) else None


def check(model: Model, reading: Reading) -> Result:
    """Compare every query with the model. A query with an unreadable part is still checked for the names it does give."""
    result = Result(model, reading)
    result.unreadable = list(reading.unreadable)
    for query in reading.queries:
        if query.unreadable:
            result.unreadable.append(Unreadable(query.file, query.call_line, "query",
                                                f'"{query.name}": ' + "; ".join(query.unreadable)))
    problems: dict[tuple, Problem] = {}
    slides_of: dict[tuple, dict[tuple, SlideInfo]] = {}
    reached: dict[tuple, dict[tuple, SlideInfo]] = {}
    for query in reading.queries:
        if query.text is not None:      # even a query with an unreadable part is checked for the names it does give
            _walk(model, query, problems, slides_of, reached, result.unreadable)
    for key, problem in problems.items():
        problem.slides = sorted(slides_of[key].values(), key=lambda s: s.key)
    result.problems = sorted(problems.values(), key=lambda p: (p.kind != "table", p.label.casefold()))
    names = set(reached) | _formula_names(model)
    for problem in result.problems:
        problem.suggestion = _suggest(model, problem, names)
    result.followed = {kind: sum(1 for key in reached if key[0] == kind) for kind in ("table", "column", "measure")}
    result.reached = {key: sorted(found.values(), key=lambda s: s.key) for key, found in reached.items()}
    return result


def _walk(model: Model, query: Query, problems: dict, slides_of: dict, reached: dict, unclear: list) -> None:
    """Follow one query: its own names first, then the names inside the formulas of the measures it uses."""
    seen: set[tuple] = set()
    queue: deque = deque()
    for ref in dax.references(query.dax):
        if not any(hole in ref.table + ref.name for hole in dax.HOLES):    # a name with an unknown part is reported as unreadable
            file, line = query.text.where(ref.pos)
            queue.append((ref, Written(file, line, ""), (), None))
    while queue:
        ref, written, via, owner = queue.popleft()
        key, obj = resolve(model, ref, owner)
        if key[0] == "unclear":
            note = Unreadable(written.file, written.line, "name", f"[{ref.name}] could be a column of {key[2]}, and the check cannot tell which")
            if note not in unclear:
                unclear.append(note)
            continue
        if obj is None:
            problem = problems.get(key)
            if problem is None:
                home = ref.table or (ref.context if ref.context != dax.ANY_TABLE else "") or owner or key[2]
                table = "" if key[1] == "measure" else home
                name = "" if key[1] == "table" else ref.name
                problem = problems[key] = Problem(key[1], table, name, label_of(table, name))
                slides_of[key] = {}
            if written not in problem.written:
                problem.written.append(written)
            need = Need(query.file, query.call_line, query.name, via)
            if all((n.file, n.line, n.query) != (need.file, need.line, need.query) for n in problem.needed_by):
                problem.needed_by.append(need)
            slides_of[key].update({s.key: s for s in query.slides})
            continue
        reached.setdefault(key, {}).update({s.key: s for s in query.slides})
        if ref.kind != "bare":      # a name written with its table, such as Sales[Net Amount], also names the table
            reached.setdefault(("table", key[1], ""), {}).update({s.key: s for s in query.slides})
        if key in seen or not isinstance(obj, (Measure, Column)) or not obj.expression:
            continue
        seen.add(key)
        shown, inside = describe(obj)
        for inner in dax.references(obj.expression):
            line = obj.expr_line + obj.expression.count("\n", 0, inner.pos)
            queue.append((inner, Written(f"{model.label}/{obj.file}", line, inside), via + (shown,), owner_of(obj)))


def _formula_names(model: Model) -> set[tuple]:
    """Every name that some formula in the model uses, whether or not a script reaches it."""
    found: set[tuple] = set()
    for table in model.tables.values():
        for obj in [*table.columns.values(), *table.measures.values()]:
            for ref in dax.references(getattr(obj, "expression", None) or ""):
                key, target = resolve(model, ref, owner_of(obj))
                if target is not None:
                    found.add(key)
                    if ref.kind != "bare":
                        found.add(("table", key[1], ""))
    return found


def _suggest(model: Model, problem: Problem, names: set[tuple]) -> str | None:
    """The closest name in the model that nothing asks for. A renamed name's new spelling is one nobody uses yet."""
    pool: dict[str, str] = {}
    if problem.kind == "table":
        pool = {t.name.casefold(): quote_table(t.name) for t in model.tables.values()
                if ("table", t.name.casefold(), "") not in names}
        wanted = problem.table.casefold()
    else:
        wanted = problem.name.casefold()
        tables = [model.table(problem.table)] if problem.table else list(model.tables.values())
        for table in tables:
            if table is None:
                continue
            for column in () if problem.kind == "measure" else table.columns.values():
                if ("column", table.name.casefold(), column.name.casefold()) not in names:
                    pool.setdefault(column.name.casefold(), label_of(table.name, column.name))
            for measure in table.measures.values():
                if ("measure", table.name.casefold(), measure.name.casefold()) not in names:
                    pool.setdefault(measure.name.casefold(), label_of(table.name, measure.name) if problem.table else f"[{measure.name}]")
    close = difflib.get_close_matches(wanted, list(pool), n=1)
    return pool[close[0]] if close else None


def run(model_dir, reports_dir, model_label: str | None = None, reports_label: str | None = None) -> Result:
    """Read the model and the scripts, and compare them. Never raises for a problem with the inputs: it says NOT CHECKED."""
    result = Result()
    try:
        model = load_model(model_dir, model_label)
    except ModelError as err:
        result.fatal.append(str(err))
        model = None
    try:
        reading = read_reports(reports_dir, reports_label)
    except ReportsError as err:
        result.fatal.append(str(err))
        reading = None
    if model is None or reading is None:
        result.model, result.reading = model, reading
        return result
    return check(model, reading)
