"""Read the table, column and measure names that a piece of DAX text uses.

The text is cut into tokens in one pass from left to right. Comments and string
literals are set aside. A second pass over the tokens builds the references.
There is no DAX engine here: this only reads names.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

HOLE = "\x00"         # the script reader puts this where it could not work a part of the text out
NUMBER_HOLE = "\x01"  # ... and this where it could not work it out but knows it is a number
HOLES = (HOLE, NUMBER_HOLE)
ANY_TABLE = "*"       # Ref.context: a row is being read, but which table it comes from is not certain

KEYWORDS = frozenset(
    "evaluate define measure column table var return order by asc desc start at in not and or "
    "true false blank day month quarter year hour minute second week skip keep none both single dense".split()
)
NAME_EDGES = ("[", "]", "'")  # a number touching one of these may be part of a name
OPENERS = {'"': ("string", '"'), "'": ("quoted", "'"), "[": ("bracket", "]")}
# Functions that read their table one row at a time, and which argument holds the table (counting from 0).
# A bare [Name] in any later argument is read from a row of that table, so it may be a column.
ROW_FUNCTIONS = {
    "sumx": 0, "averagex": 0, "countx": 0, "maxx": 0, "minx": 0, "productx": 0, "concatenatex": 0, "filter": 0,
    "addcolumns": 0, "selectcolumns": 0, "rankx": 0, "generate": 0, "generateall": 0, "topn": 1,
}
# Functions whose "name" arguments make columns of their own. The value is the remainder, after dividing by two, of the
# number of an argument that holds a name: ROW ( "a", x, "b", y ) has names at 0 and 2, ADDCOLUMNS ( table, "a", x ) at 1
# and 3. None means the names come after some group-by columns: the first argument that is just a piece of text is a name,
# and from there names and values take turns.
NAME_ARGUMENTS = {"row": 0, "addcolumns": 1, "selectcolumns": 1, "summarize": None, "summarizecolumns": None, "groupby": None}


@dataclass(frozen=True)
class Ref:
    """One name found in DAX text."""

    kind: str   # "table" (a table on its own), "qualified" (Table[Name]) or "bare" ([Name])
    table: str  # the table, for "table" and "qualified"; "" for "bare"
    name: str   # the text inside the brackets, for "qualified" and "bare"; "" for "table"
    pos: int    # offset where the reference starts: the table part, or the "[" for bare
    context: str = ""  # "bare" only: "" if no row is being read, else the table of the row, or ANY_TABLE if not certain


class _Tok(NamedTuple):
    """A piece of the text: string, quoted, bracket, ident, number, partial or punct."""

    kind: str
    text: str  # unescaped for string, quoted and bracket; as written for the others
    pos: int
    end: int


def _is_word(ch: str) -> bool:
    """True for a letter, a digit or an underscore."""
    return ch.isalnum() or ch == "_"


def _word_kind(word: str) -> str:
    """A word that touches a HOLE is "partial". A number, or a NUMBER_HOLE on its own, is a "number"."""
    if HOLE in word:
        return "partial"
    if NUMBER_HOLE in word:
        return "number" if all(c.isdigit() or c == NUMBER_HOLE for c in word) else "partial"
    return "number" if word[0].isdigit() else "ident"


def _read_marked(text: str, start: int, close: str) -> tuple[str, int]:
    """Read the "string", 'name' or [name] that opens at text[start].

    A doubled closing mark inside stands for one mark. An unfinished item runs to
    the end of the text. Returns the unescaped content and the offset after it.
    """
    out: list[str] = []
    i = start + 1
    while i < len(text):
        if text[i] == close:
            if text[i + 1:i + 2] != close:
                return "".join(out), i + 1
            i += 1  # a doubled mark: keep one of the two
        out.append(text[i])
        i += 1
    return "".join(out), len(text)


def _scan(text: str) -> list[_Tok]:
    """Cut the text into small pieces (tokens). White space and comments make no piece."""
    toks: list[_Tok] = []
    i, n = 0, len(text)
    while i < n:
        ch, pair = text[i], text[i:i + 2]
        if ch.isspace():
            i += 1
        elif pair in ("//", "--"):
            while i < n and text[i] not in "\r\n":
                i += 1
        elif pair == "/*":
            stop = text.find("*/", i + 2)
            i = n if stop < 0 else stop + 2
        elif ch in OPENERS:
            kind, close = OPENERS[ch]
            value, end = _read_marked(text, i, close)
            toks.append(_Tok(kind, value, i, end))
            i = end
        elif _is_word(ch) or ch in HOLES:
            end = i + 1
            while end < n and (_is_word(text[end]) or text[end] in HOLES):
                end += 1
            toks.append(_Tok(_word_kind(text[i:end]), text[i:end], i, end))
            i = end
        else:
            toks.append(_Tok("punct", ch, i, i + 1))
            i += 1
    return toks


def _is_ident(tok: _Tok | None, *words: str) -> bool:
    """True for a plain identifier; with words given, it must be one of them (any case)."""
    return tok is not None and tok.kind == "ident" and (not words or tok.text.casefold() in words)


def _is_punct(toks: list[_Tok], i: int, *marks: str) -> bool:
    """True when toks[i] is one of these punctuation marks."""
    return 0 <= i < len(toks) and toks[i].kind == "punct" and toks[i].text in marks


def _bracket_after(toks: list[_Tok], i: int) -> _Tok | None:
    """The [Name] piece that touches toks[i] on its right, if there is one."""
    if i + 1 < len(toks) and toks[i + 1].kind == "bracket" and toks[i + 1].pos == toks[i].end:
        return toks[i + 1]
    return None


def _declares(toks: list[_Tok], i: int) -> bool:
    """True when toks[i] is a table name with a [Name] touching it, as after MEASURE or COLUMN."""
    return i < len(toks) and toks[i].kind in ("ident", "quoted") and _bracket_after(toks, i) is not None


def _names_a_table(toks: list[_Tok], i: int, variables: set[str]) -> bool:
    """True when toks[i] is a quoted table name, or a plain word that is not a keyword, a VAR name or a function.

    A word before a dot is the start of a function name such as PERCENTILE.INC, not a table."""
    tok = toks[i]
    if tok.kind == "quoted":
        return True
    low = tok.text.casefold()
    return tok.kind == "ident" and low not in KEYWORDS and low not in variables and not _is_punct(toks, i + 1, "(", ".")


def _calls(toks: list[_Tok], variables: set[str]) -> tuple[dict[int, str], dict[str, int]]:
    """Facts that depend on which function call a token is inside. Returns two things.

    rows: for each bare [Name] where a row is being read, the table of that row, or ANY_TABLE when it is not certain.
    made: each column name the query makes for itself, with the token where the call that makes it closes. Only a name
    argument of ADDCOLUMNS, SELECTCOLUMNS, SUMMARIZE, SUMMARIZECOLUMNS, GROUPBY or ROW makes one, and the name is the
    query's own column only once that call has closed.
    """
    rows: dict[int, str] = {}
    made: dict[str, int] = {}
    # One per open bracket: [function name in lower case, argument number, first table seen, names made, where names start]
    frames: list[list] = []
    for i, tok in enumerate(toks):
        if _is_punct(toks, i, "(", "{"):
            named = tok.text == "(" and i > 0 and toks[i - 1].kind == "ident"
            frames.append([toks[i - 1].text.casefold() if named else "", 0, "", [], None])
        elif _is_punct(toks, i, ")", "}"):
            if frames:
                for name in frames.pop()[3]:
                    made.setdefault(name, i)
        elif _is_punct(toks, i, ",") and frames:
            frames[-1][1] += 1
        elif tok.kind == "string" and frames and frames[-1][0] in NAME_ARGUMENTS and _is_punct(toks, i - 1, "(", ",") and _is_punct(toks, i + 1, ","):
            frame = frames[-1]  # a string that is a whole argument: a name if it stands where a name goes
            if frame[4] is None:
                parity = NAME_ARGUMENTS[frame[0]]
                frame[4] = frame[1] if parity is None else parity
            if (frame[1] - frame[4]) % 2 == 0:
                frame[3].append(tok.text.casefold())
        elif _names_a_table(toks, i, variables):
            for frame in frames:  # the first table named in a function's table argument is the table of its rows
                if ROW_FUNCTIONS.get(frame[0]) == frame[1] and not frame[2]:
                    frame[2] = tok.text
        elif tok.kind == "bracket" and not (i > 0 and toks[i - 1].kind in ("ident", "quoted", "partial") and toks[i - 1].end == tok.pos):
            for frame in reversed(frames):
                if frame[0] in ROW_FUNCTIONS and frame[1] > ROW_FUNCTIONS[frame[0]]:
                    rows[i] = frame[2] or ANY_TABLE
                    break
    return rows, made


def references(text: str) -> list[Ref]:
    """List the names the text uses, in order of appearance. Duplicates are kept."""
    toks = _scan(text)
    variables = {toks[i + 1].text.casefold() for i in range(len(toks) - 1) if _is_ident(toks[i], "var") and _is_ident(toks[i + 1])}
    rows, made = _calls(toks, variables)
    refs: list[Ref] = []
    local_pairs: set[tuple[str, str]] = set()  # (table, name) made by DEFINE MEASURE or COLUMN
    local_names: set[str] = set()              # the same names without the table
    i = 0
    while i < len(toks):
        tok, step = toks[i], 1
        low = tok.text.casefold()
        bracket = _bracket_after(toks, i)  # a [Name] touching this piece on its right
        if tok.kind == "bracket":
            # A measure on its own. Not one that follows a dot ('Calendar'[Date].[Month]), and not a column the query made
            # for itself ("@Sales" in ADDCOLUMNS) once the call that made it has closed.
            after_dot = _is_punct(toks, i - 1, ".") and toks[i - 1].end == tok.pos
            if not after_dot and low not in local_names and not (low in made and made[low] < i):
                refs.append(Ref("bare", "", tok.text, tok.pos, rows.get(i, "")))
        elif bracket is not None and tok.kind in ("ident", "quoted", "partial"):
            step = 2  # the bracket belongs to this name
            # A word with a HOLE in it, or a VAR name, is not a model table: report nothing.
            known = tok.kind == "quoted" or (tok.kind == "ident" and low not in variables)
            if known and (low, bracket.text.casefold()) not in local_pairs:
                refs.append(Ref("qualified", tok.text, bracket.text, tok.pos))
        elif _is_ident(tok, "var"):  # VAR name = ...
            step = 2 if _is_ident(toks[i + 1] if i + 1 < len(toks) else None) else 1
        elif _is_ident(tok, "measure", "column") and _declares(toks, i + 1):
            table, name = toks[i + 1], toks[i + 2]  # DEFINE MEASURE Table[Name] = ...
            refs.append(Ref("table", table.text, "", table.pos))
            local_pairs.add((table.text.casefold(), name.text.casefold()))
            local_names.add(name.text.casefold())
            step = 3
        elif _names_a_table(toks, i, variables):
            refs.append(Ref("table", tok.text, "", tok.pos))
        i += step
    return refs


def name_holes(text: str) -> list[int]:
    """Offsets of the HOLE characters in code that could be (part of) a name.

    A HOLE inside "..." is a value. A HOLE inside [...] or '...' is part of a name,
    and so is one that touches a name character. A HOLE on its own may be a name
    wherever it stands. Only a NUMBER_HOLE on its own is safe: it is a number.
    """
    found: list[int] = []
    for tok in _scan(text):
        touches = text[tok.pos - 1:tok.pos] in NAME_EDGES or text[tok.end:tok.end + 1] in NAME_EDGES
        if tok.kind in ("bracket", "quoted", "partial") or (tok.kind == "number" and NUMBER_HOLE in tok.text and touches):
            found.extend(i for i in range(tok.pos, tok.end) if text[i] in HOLES)
    return found


def line_of(text: str, pos: int) -> int:
    """The 1-based line number of the character at offset pos."""
    return text.count("\n", 0, max(pos, 0)) + 1
