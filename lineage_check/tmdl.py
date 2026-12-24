"""Read a folder of TMDL text files into a small model: tables, columns and measures.

Only `table` blocks matter. Every other kind of block (model, database, expression,
relationship, culture, role, ...) is skipped, and so is everything inside a table
except its columns, measures and partitions. Names are looked up without regard to
case. No message and no field holds a full path.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent

FENCE = "```"
FENCE_HEADER = re.compile(r"=[ \t]*```[ \t]*$")  # a header whose expression starts a fence
OBJECTS = ("column", "measure", "partition")
# A header line: a lower-case keyword, a quoted or plain name, then an optional "= text".
HEADER = re.compile(
    r"(?P<kind>[a-z]+)[ \t]+(?:'(?P<quoted>(?:[^']|'')*)'|(?P<plain>[^\s=:'\"]+))[ \t]*(?:=(?P<rest>.*))?$"
)
PROPERTY = re.compile(r"(?P<key>\w+)[ \t]*:[ \t]*(?P<value>.*)$")
BARE_WORD = re.compile(r"\w+$")
STRING = re.compile(r'"((?:[^"]|"")*)"')


class ModelError(Exception):
    """The model cannot be read. The message is plain English and holds no full path."""


@dataclass(frozen=True)
class Column:
    """A column. A calculated column has an expression; a data column has none."""

    table: str
    name: str
    expression: str | None
    file: str
    line: int       # the line of the header
    expr_line: int  # the line where the expression starts (the header line when there is none)
    data_type: str | None
    source_column: str | None
    hidden: bool


@dataclass(frozen=True)
class Measure:
    """A measure and its DAX."""

    table: str
    name: str
    expression: str
    file: str
    line: int
    expr_line: int
    display_folder: str | None


@dataclass
class Table:
    """A table. Columns and measures are keyed by lower-case name, in file order."""

    name: str
    file: str
    line: int
    columns: dict[str, Column]
    measures: dict[str, Measure]
    source_file: str | None  # the .csv file named in the partition, if any


@dataclass
class Model:
    """Every table read from a folder."""

    label: str
    root: Path
    tables: dict[str, Table]

    def table(self, name: str) -> Table | None:
        return self.tables.get(name.casefold())

    def column(self, table: str, name: str) -> Column | None:
        found = self.table(table)
        return None if found is None else found.columns.get(name.casefold())

    def measure(self, name: str) -> Measure | None:
        """Find a measure in any table. The first match wins."""
        for found in self.tables.values():
            if name.casefold() in found.measures:
                return found.measures[name.casefold()]
        return None

    def measure_in(self, table: str, name: str) -> Measure | None:
        found = self.table(table)
        return None if found is None else found.measures.get(name.casefold())

    def counts(self) -> dict[str, int]:
        return {
            "tables": len(self.tables),
            "columns": sum(len(t.columns) for t in self.tables.values()),
            "measures": sum(len(t.measures) for t in self.tables.values()),
        }


def _indent(line: str) -> int:
    """The width of the leading white space, counting a tab as four spaces."""
    return len(line[:len(line) - len(line.lstrip(" \t"))].expandtabs(4))


def _block_end(lines: list[str], start: int) -> int:
    """The index of the line after the block whose header is lines[start].

    A block ends at the next non-blank line indented no more than its header.
    Lines between fences belong to the block, whatever their indent.
    """
    base = _indent(lines[start])
    in_fence = bool(FENCE_HEADER.search(lines[start]))
    for i in range(start + 1, len(lines)):
        row = lines[i]
        if in_fence:
            in_fence = row.strip() != FENCE
        elif row.strip() and _indent(row) <= base:
            return i
        else:
            in_fence = bool(FENCE_HEADER.search(row))
    return len(lines)


def _name(found: re.Match[str]) -> str:
    """The name in a header match, without quotes and with '' turned into '."""
    quoted = found.group("quoted")
    return found.group("plain") if quoted is None else quoted.replace("''", "'")


def _is_property(row: str, header_indent: int, unit: int) -> bool:
    """True for `key: value`, or for a bare word such as isHidden one level below the header."""
    text = row.strip()
    if PROPERTY.match(text):
        return True
    return BARE_WORD.match(text) is not None and _indent(row) == header_indent + unit


def _join(head: str, body: list[str], line: int) -> tuple[str, int]:
    """Build an expression from the text on the header line and the lines below it.

    line is the header's line number. Returns the text, with the common indent and
    the blank lines at both ends removed, and the line number where the text starts.
    """
    rows = dedent("\n".join(row.rstrip() for row in body)).split("\n") if body else []
    first = line + 1
    if head:
        rows.insert(0, head)
        first = line
    while rows and not rows[0].strip():
        rows.pop(0)
        first += 1
    while rows and not rows[-1].strip():
        rows.pop()
    return "\n".join(rows), (first if rows else line)


def _split_object(lines: list[str], start: int, end: int, rest: str | None, unit: int) -> tuple[str | None, int, list[str]]:
    """Split a column or measure block into its expression and its property lines.

    rest is the text after "=" on the header line, or None when there is no "=".
    unit is the width of one level of indentation in this file.
    Returns the expression (None when there is none), the line where it starts
    and the property lines.
    """
    header_line = start + 1
    if rest is None:
        return None, header_line, lines[start + 1:end]
    if rest == FENCE:  # the expression runs to the closing fence
        close = next((i for i in range(start + 1, end) if lines[i].strip() == FENCE), end)
        text, first = _join("", lines[start + 1:close], header_line)
        return text, first, lines[close + 1:end]
    child = next((i for i in range(start + 1, end) if lines[i].strip()), None)
    if child is None or _is_property(lines[child], _indent(lines[start]), unit):
        return rest, header_line, lines[start + 1:end]
    # The first line below the header is not a property, so the expression goes on. Microsoft's rule: an expression
    # is two levels below its object (one below the properties) and every line of it is at least that deep, so a
    # VAR may be indented deeper than the RETURN under it. A first line shallower than that is not allowed, but is
    # still taken as the start; then a property-looking line at its depth ends the expression.
    spec = _indent(lines[start]) + 2 * unit
    base = min(_indent(lines[child]), spec)

    def ends(row: str) -> bool:
        return bool(row.strip()) and (_indent(row) < base or (base < spec and _indent(row) == base and PROPERTY.match(row.strip())))

    stop = next((i for i in range(child + 1, end) if ends(lines[i])), end)
    text, first = _join(rest, lines[start + 1:stop], header_line)
    return text, first, lines[stop:end]


def _properties(rows: list[str]) -> dict[str, str]:
    """Read `key: value` lines and bare words at the indent of the first line.

    A bare word such as isHidden is stored with the value "true".
    """
    props: dict[str, str] = {}
    level = None
    for row in rows:
        text = row.strip()
        if not text:
            continue
        if level is None:
            level = _indent(row)
        if _indent(row) != level:
            continue
        found = PROPERTY.match(text)
        if found:
            props.setdefault(found.group("key"), found.group("value").strip())
        elif BARE_WORD.match(text):
            props[text] = "true"
    return props


def _source_file(rows: list[str]) -> str | None:
    """The first quoted "....csv" name in the partition's source text, or None."""
    text = "\n".join(rows)
    source = re.search(r"^[ \t]*source[ \t]*[=:]", text, re.M)
    if source is None:
        return None
    for piece in STRING.finditer(text[source.start():]):
        name = piece.group(1).replace('""', '"')
        if name.lower().endswith(".csv"):
            return name
    return None


def _add_object(table: Table, rel: str, lines: list[str], start: int, end: int, found: re.Match[str], unit: int) -> None:
    """Read the column, measure or partition in lines[start:end] into the table."""
    kind, name = found.group("kind"), _name(found)
    if kind == "partition":
        if table.source_file is None:
            table.source_file = _source_file(lines[start + 1:end])
        return
    rest = found.group("rest")
    expression, expr_line, rows = _split_object(lines, start, end, None if rest is None else rest.strip(), unit)
    props = _properties(rows)
    if kind == "measure":
        table.measures[name.casefold()] = Measure(
            table.name, name, expression or "", rel, start + 1, expr_line, props.get("displayFolder")
        )
    else:
        hidden = props.get("isHidden", "").lower() == "true"
        table.columns[name.casefold()] = Column(
            table.name, name, expression, rel, start + 1, expr_line,
            props.get("dataType"), props.get("sourceColumn"), hidden,
        )


def _read_table(rel: str, lines: list[str], start: int, end: int, name: str) -> Table:
    """Read the table whose header is lines[start]. Its block ends at lines[end]."""
    table = Table(name, rel, start + 1, {}, {}, None)
    level = next((_indent(row) for row in lines[start + 1:end] if row.strip()), None)
    i = start + 1
    while i < end:
        row = lines[i]
        found = HEADER.match(row.strip()) if row.strip() and _indent(row) == level else None
        if found and found.group("kind") in OBJECTS:
            stop = _block_end(lines, i)
            _add_object(table, rel, lines, i, stop, found, level)
            i = stop
        else:
            i += 1
    return table


def _read_file(rel: str, text: str, tables: dict[str, Table]) -> None:
    """Add the tables in one file to the dict. Blocks of any other kind are skipped."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        row = lines[i]
        if row.strip() and _indent(row) == 0:
            end = _block_end(lines, i)
            found = HEADER.match(row.strip())
            if found and found.group("kind") == "table":
                table = _read_table(rel, lines, i, end, _name(found))
                tables[table.name.casefold()] = table
            i = end
        else:
            i += 1


def load_model(folder: str | Path, label: str | None = None) -> Model:
    """Read every .tmdl file under the folder into a Model.

    The label (the folder's own name unless given) is what messages call the folder.
    """
    root = Path(folder)
    label = label or root.name or root.resolve().name
    if not root.is_dir():
        raise ModelError(f"no model folder called '{label}'")
    tables: dict[str, Table] = {}
    files = sorted((p for p in root.rglob("*.tmdl") if p.is_file()), key=lambda p: p.relative_to(root).as_posix())
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_bytes().decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ModelError(f"cannot read '{rel}': it is not valid UTF-8 text") from None
        except OSError:
            raise ModelError(f"cannot read '{rel}'") from None
        _read_file(rel, text, tables)
    if not tables:
        raise ModelError(f"no tables found in '{label}'")
    return Model(label, root, tables)
