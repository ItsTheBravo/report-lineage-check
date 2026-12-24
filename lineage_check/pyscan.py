"""Read the report scripts with ast, without running any of them.

For every call to run_dax(name, dax) it works out the DAX text from constants, f-strings, "+", .strip(), .join() and
calls to small helper functions in the scripts. For every @slide(deck, number, title) function it finds the queries
that slide reaches, through calls between the scripts' own functions.

Anything it cannot work out becomes a hole: one HOLE character in the text, with a note that says why. A hole inside
a DAX string is fine, and so is a hole that is known to be a number (the result of int() or round(), a loop over range(),
a parameter written as int or float or with a number as its default). A hole where a table, column or measure name could
go makes the query unreadable, and the check says NOT CHECKED rather than guess. The same goes for anything that could
hide a query or a slide from the reader: a function that leads to a query but is used as a value, a lookup by name, a
list kept in a variable (a tuple is read), a name that is changed, set twice, set again in a loop or set only inside an
if, loop, try or with (a fallback such as `if field is None: field = "Category"`), a name that a comprehension or an inner
function sets for itself.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

from .dax import HOLE, NUMBER_HOLE, name_holes

QUERY_FUNCTION = "run_dax"
SLIDE_DECORATOR = "slide"
MAX_DEPTH = 12
BUILTINS = ("str", "int", "float", "round", "len")
NUMBER_BUILTINS = ("int", "float", "round", "len")    # a call to one of these gives a number
MUTATORS = frozenset("append extend insert remove pop clear sort reverse update setdefault add discard".split())
HARMLESS_DECORATORS = ("slide", "lru_cache", "cache", "wraps")
LOOKUPS = ("globals", "locals", "vars", "eval", "exec", "__import__", "import_module")   # find things by name while running
SKIPPED_FOLDERS = ("__pycache__", "venv", "env", "node_modules", "site-packages")


class ReportsError(Exception):
    """The scripts folder cannot be used at all."""


# ---------------------------------------------------------------- text that remembers where it was written

@dataclass(frozen=True)
class Piece:
    """A run of text, the file and line where its first character was written, and a note when it is a hole."""

    text: str
    file: str
    line: int
    multiline: bool = False   # newlines inside the text are line breaks in the source (not "\n" escapes)
    note: str = ""


@dataclass(frozen=True)
class Text:
    pieces: tuple[Piece, ...] = ()

    def __str__(self) -> str:
        return "".join(p.text for p in self.pieces)

    def __add__(self, other: Text) -> Text:
        return Text(self.pieces + other.pieces)

    def piece_at(self, offset: int) -> tuple[Piece, int] | None:
        """The piece that holds the character at offset, and the offset inside that piece."""
        start = 0
        for piece in self.pieces:
            if offset < start + len(piece.text):
                return piece, offset - start
            start += len(piece.text)
        return None

    def where(self, offset: int) -> tuple[str, int]:
        """The file and line where the character at offset was written."""
        found = self.piece_at(offset)
        if found is None:
            last = self.pieces[-1] if self.pieces else None
            return (last.file, last.line) if last else ("", 0)
        piece, inner = found
        return piece.file, piece.line + (piece.text.count("\n", 0, inner) if piece.multiline else 0)

    def cut(self, start: int, end: int) -> Text:
        """The part of the text between two offsets, with every piece keeping its own line."""
        out: list[Piece] = []
        at = 0
        for piece in self.pieces:
            lo, hi = max(start - at, 0), min(end - at, len(piece.text))
            if lo < hi:
                line = piece.line + (piece.text.count("\n", 0, lo) if piece.multiline else 0)
                out.append(Piece(piece.text[lo:hi], piece.file, line, piece.multiline, piece.note))
            at += len(piece.text)
        return Text(tuple(out))

    def strip(self, left: bool = True, right: bool = True) -> Text:
        s = str(self)
        lead = len(s) - len(s.lstrip()) if left else 0
        tail = len(s) - len(s.rstrip()) if right else 0
        return self.cut(lead, max(len(s) - tail, lead))


@dataclass(frozen=True)
class Hole:
    """A value the reader could not work out, and why. numeric is true when it is known to be a number."""

    note: str
    numeric: bool = False


@dataclass(frozen=True)
class FunctionRef:
    module: str
    name: str


@dataclass(frozen=True)
class ModuleRef:
    name: str


@dataclass(frozen=True)
class BuiltinRef:
    name: str


# ---------------------------------------------------------------- what is read

@dataclass(frozen=True)
class SlideInfo:
    deck: str
    number: int
    title: str
    file: str
    line: int            # the line of "def"
    function: str
    module: str

    @property
    def key(self) -> tuple[str, int]:
        return (self.deck, self.number)

    @property
    def id(self) -> str:
        return f"{re.sub(r'[^a-z0-9]+', '-', self.deck.lower()).strip('-')}-{self.number}"


@dataclass(frozen=True)
class Unreadable:
    file: str
    line: int
    what: str      # "query", "script" or "slide"
    reason: str


@dataclass
class Query:
    name: str
    file: str
    call_line: int
    module: str
    function: str | None
    text: Text | None
    dax: str                                   # the text, with HOLE where something is unknown
    unreadable: list[str] = field(default_factory=list)
    slides: list[SlideInfo] = field(default_factory=list)

    @property
    def start_line(self) -> int | None:
        """The line where the first character of the DAX itself (not blank space) was written."""
        if self.text is None:
            return None
        return self.text.where(len(self.dax) - len(self.dax.lstrip()))[1]

    @property
    def start_file(self) -> str:
        return self.text.where(len(self.dax) - len(self.dax.lstrip()))[0] if self.text else self.file


@dataclass
class Reading:
    label: str
    files: list[str]
    queries: list[Query]
    slides: list[SlideInfo]
    unreadable: list[Unreadable]


# ---------------------------------------------------------------- one script

class Module:
    """One script, ready to be looked things up in."""

    def __init__(self, name: str, file: str, tree: ast.Module):
        self.name, self.file, self.tree = name, file, tree
        self.functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {
            n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.assigned = _collect_assignments(tree)     # every name set outside the functions, and where
        self.imports: dict[str, tuple[str, str | None]] = {}   # local name -> (script, name in it or None for the script)
        self.stars: list[str] = []                     # scripts imported with "from x import *"
        self.conflicts: list[str] = []                 # names imported from two different places
        for node in ast.walk(tree):                    # imports inside a function count too
            if isinstance(node, ast.Import):
                for alias in node.names:
                    stem = alias.name.split(".")[-1] if alias.asname else alias.name.split(".")[0]
                    self.bind(alias.asname or stem, (stem, None))
            elif isinstance(node, ast.ImportFrom):
                stem = (node.module or "").split(".")[-1]
                for alias in node.names:
                    if alias.name == "*":
                        self.stars.append(stem)
                    else:
                        self.bind(alias.asname or alias.name, (alias.name, None) if not node.module else (stem, alias.name))

    def bind(self, local: str, target: tuple[str, str | None]) -> None:
        if self.imports.get(local, target) != target:
            self.conflicts.append(local)
        self.imports[local] = target


@dataclass(frozen=True)
class _Assign:
    start: int
    end: int
    top: bool                 # written straight in the function's body, not inside an if, for, with or try
    value: ast.AST | None
    note: str
    numeric: bool = False     # a loop over range(...): the variable is a number


def _targets(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, (ast.Tuple, ast.List)):
        return [name for item in node.elts for name in _targets(item)]
    return []


def _walk_function(func: ast.AST):
    """Every node in the function, in source order, without going into functions, classes and lambdas inside it."""
    stack = list(reversed(func.body))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            stack.extend(reversed(list(ast.iter_child_nodes(node))))


def _collect_assignments(func: ast.AST) -> dict[str, list[_Assign]]:
    """Every name set in a function body (or a module body), outside the functions and classes inside it."""
    found: dict[str, list[_Assign]] = {}
    top = {id(stmt) for stmt in func.body}

    def add(name: str, node: ast.AST, value: ast.AST | None, note: str = "", numeric: bool = False) -> None:
        # A loop, with or except statement sets its name at its first line; a plain assignment is set where it ends.
        header = isinstance(node, (ast.For, ast.AsyncFor, ast.With, ast.ExceptHandler, ast.NamedExpr))
        end = node.lineno if header else getattr(node, "end_lineno", None) or node.lineno
        found.setdefault(name, []).append(_Assign(node.lineno, end, id(node) in top, value, note, numeric))

    for node in _walk_function(func):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    add(target.id, node, node.value)
                else:
                    for name in _targets(target):
                        add(name, node, None, f"`{name}` is unpacked from a tuple or list")
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            add(node.target.id, node, node.value)
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
            add(node.target.id, node, None, f"`{node.target.id}` is changed with an operator such as +=")
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            over_range = isinstance(node.iter, ast.Call) and _callee(node.iter.func) == "range"
            for name in _targets(node.target):
                add(name, node, None, f"`{name}` is a loop variable", over_range)
        elif isinstance(node, ast.With):
            for item in node.items:
                for name in _targets(item.optional_vars) if item.optional_vars is not None else []:
                    add(name, node, None, f"`{name}` comes from a with statement")
        elif isinstance(node, ast.ExceptHandler) and node.name:
            add(node.name, node, None, f"`{node.name}` comes from an except clause")
        elif isinstance(node, ast.NamedExpr):
            add(node.target.id, node, None, f"`{node.target.id}` is set with :=")
    return found


@dataclass(frozen=True)
class _Scope:
    module: Module
    func: ast.AST | None = None
    line: int = 10 ** 9         # only assignments that end before this line count
    bound: dict | None = None   # the values of the parameters, when a call to this function is being followed
    shadowed: frozenset = frozenset()   # names a comprehension, lambda or inner function around the query sets for itself
    late: bool = False          # the query is inside an inner function, lambda or generator, which runs later


def _short(node: ast.AST) -> str:
    text = " ".join(ast.unparse(node).split())
    return text if len(text) <= 60 else text[:57] + "..."


def _nested_names(func: ast.AST, call: ast.AST) -> tuple[frozenset, bool]:
    """Names that a comprehension, lambda or inner function around the call sets for itself, so they are not the function's own,
    and whether the call runs later than the line it is written on."""
    def visit(node: ast.AST, names: frozenset, late: bool):
        if node is call:
            return names, late
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            names = names | {n.id for g in node.generators for n in ast.walk(g.target) if isinstance(n, ast.Name)}
            late = late or isinstance(node, ast.GeneratorExp)
        elif node is not func and isinstance(node, (ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef)):
            names = names | {n.arg for n in ast.walk(node.args) if isinstance(n, ast.arg)} | {
                n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            late = True
        for child in ast.iter_child_nodes(node):
            found = visit(child, names, late)
            if found is not None:
                return found
        return None

    return visit(func, frozenset(), False) or (frozenset(), False)


def _set_again_in_a_loop(func: ast.AST, line: int, assigns) -> bool:
    """True when a name is set again further down, inside a loop that also holds the line where it is read."""
    later = [a.start for a in assigns if a.end >= line]
    loops = [(n.lineno, n.end_lineno) for n in _walk_function(func) if isinstance(n, (ast.For, ast.AsyncFor, ast.While))]
    return any(lo <= line <= hi and lo <= start <= hi for start in later for lo, hi in loops)


# ---------------------------------------------------------------- working values out

class _Reader:
    def __init__(self, modules: dict[str, Module], unstable: frozenset | set = frozenset()):
        self.modules = modules
        self.unstable = unstable    # names that are changed somewhere (.append(), +=, global, item assignment)
        self.active: set[tuple[str, str]] = set()
        self.assignments: dict[int, dict[str, list[_Assign]]] = {}

    def settled(self, name: str, found):
        """A value that is not known to change. A name that is changed anywhere in the scripts is not read. Neither is a list
        kept in a variable: a helper, an inner function or another name for the same list can change it without this name showing it."""
        if name in self.unstable and not isinstance(found, (Hole, FunctionRef, ModuleRef, BuiltinRef)):
            return Hole(f"`{name}` is changed somewhere in the scripts (with .append(), +=, global, nonlocal, or an item or attribute assignment)")
        if isinstance(found, list):
            return Hole(f"`{name}` is a list kept in a variable, and a list can be changed from anywhere (a tuple is read)")
        return found

    # -- values
    def value(self, node: ast.AST, scope: _Scope, depth: int = 0):
        """Text, a number, a tuple or list of values, a reference to a function, or a Hole."""
        if depth > MAX_DEPTH:
            return Hole("the calls go too deep for the reader")
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                multi = (node.end_lineno or node.lineno) > node.lineno
                return Text((Piece(node.value, scope.module.file, node.lineno, multi),))
            if isinstance(node.value, (int, float, bool)) or node.value is None:
                return node.value
        elif isinstance(node, ast.JoinedStr):
            return self.joined(node, scope, depth)
        elif isinstance(node, ast.BinOp):
            return self.binop(node, scope, depth)
        elif isinstance(node, ast.Name):
            if node.id in scope.shadowed:
                return Hole(f"`{node.id}` is set again by a comprehension, a lambda or an inner function around the query")
            found = self.local(node.id, scope, depth)
            return self.settled(node.id, found if found is not None else self.global_name(scope.module, node.id, depth))
        elif isinstance(node, ast.Attribute):
            base = self.value(node.value, scope, depth + 1)
            if isinstance(base, ModuleRef) and base.name in self.modules:
                return self.settled(node.attr, self.global_name(self.modules[base.name], node.attr, depth + 1))
        elif isinstance(node, ast.Call):
            return self.call(node, scope, depth)
        elif isinstance(node, ast.Tuple):
            return tuple(self.value(item, scope, depth + 1) for item in node.elts)
        elif isinstance(node, ast.List):
            return [self.value(item, scope, depth + 1) for item in node.elts]
        return Hole(f"`{_short(node)}` is not a kind of expression the reader follows")

    def text_of(self, value, scope: _Scope, node: ast.AST, line: int | None = None) -> Text | None:
        """A value as text. A Hole becomes one HOLE character (NUMBER_HOLE if it is a number). None for other things."""
        file, line = scope.module.file, line or getattr(node, "lineno", 0)
        if isinstance(value, Text):
            return value
        if isinstance(value, Hole):
            return Text((Piece(NUMBER_HOLE if value.numeric else HOLE, file, line, False, value.note),))
        if isinstance(value, (bool, int, float)) or value is None:
            return Text((Piece(str(value), file, line),))
        return None

    def joined(self, node: ast.JoinedStr, scope: _Scope, depth: int):
        multi = (node.end_lineno or node.lineno) > node.lineno
        out, line = Text(), node.lineno
        for part in node.values:
            if isinstance(part, ast.Constant):
                out += Text((Piece(str(part.value), scope.module.file, line, multi),))
                line += str(part.value).count("\n") if multi else 0
            elif isinstance(part, ast.FormattedValue):
                if part.conversion != -1 or part.format_spec is not None:
                    got = Hole(f"`{_short(part.value)}` has a format the reader does not follow")
                else:
                    got = self.value(part.value, scope, depth + 1)
                piece = self.text_of(got, scope, part.value, line)
                out += piece if piece is not None else self.text_of(Hole(f"`{_short(part.value)}` is not text"), scope, part, line)
        return out

    def binop(self, node: ast.BinOp, scope: _Scope, depth: int):
        left, right = self.value(node.left, scope, depth + 1), self.value(node.right, scope, depth + 1)

        def number(v) -> bool:
            return (isinstance(v, (int, float)) and not isinstance(v, bool)) or (isinstance(v, Hole) and v.numeric)

        if isinstance(node.op, (ast.Add, ast.Sub, ast.Mult)) and number(left) and number(right):
            if isinstance(left, Hole) or isinstance(right, Hole):
                return Hole(f"`{_short(node)}` is a number", numeric=True)
            return left + right if isinstance(node.op, ast.Add) else left - right if isinstance(node.op, ast.Sub) else left * right
        if isinstance(node.op, ast.Add) and isinstance(left, (Text, Hole)) and isinstance(right, (Text, Hole)):
            return self.text_of(left, scope, node.left) + self.text_of(right, scope, node.right)
        return Hole(f"`{_short(node)}` is not an addition of text or numbers")

    # -- names
    def local(self, name: str, scope: _Scope, depth: int):
        """What a name means inside the function being read, or None when it is not a local name."""
        func = scope.func
        if func is None:
            return None
        table = self.assignments.get(id(func))
        if table is None:
            table = self.assignments[id(func)] = _collect_assignments(func)
        if _set_again_in_a_loop(func, scope.line, table.get(name, ())):
            return Hole(f"`{name}` is set again further down in a loop of {func.name}()")
        if scope.late and (len(table.get(name, ())) > 1 or any(a.end >= scope.line for a in table.get(name, ()))):
            return Hole(f"`{name}` is set more than once, or further down, in {func.name}(), and an inner function or lambda reads it when it runs")
        earlier = [a for a in table.get(name, ()) if a.end < scope.line]
        if earlier:
            if len(earlier) > 1 and not all(a.top for a in earlier):
                return Hole(f"`{name}` is set in more than one branch of {func.name}()")
            chosen = earlier[-1]
            if chosen.value is None:
                return Hole(chosen.note, chosen.numeric)
            if not chosen.top:   # set inside an if, loop, try or with: that line may not run, and then the name keeps its other value
                return Hole(f"`{name}` is set only inside an if, loop, try or with in {func.name}(), where it may not run")
            return self.value(chosen.value, _Scope(scope.module, func, chosen.start, scope.bound), depth + 1)
        args = func.args
        params = [a.arg for a in args.posonlyargs + args.args + args.kwonlyargs]
        params += [a.arg for a in (args.vararg, args.kwarg) if a is not None]
        if name in params:
            if scope.bound is not None and name in scope.bound:
                return scope.bound[name]
            return Hole(f"`{name}` is a parameter of {func.name}()", _is_number_param(func, name))
        return None

    def global_name(self, module: Module, name: str, depth: int):
        if depth > MAX_DEPTH:
            return Hole(f"`{name}` is imported through too many scripts, or the imports go in a circle")
        found = module.assigned.get(name)
        if found:
            if len(found) > 1 or not found[0].top:
                return Hole(f"`{name}` is set more than once, or inside an if, loop or try, in {module.file}")
            if found[0].value is None:
                return Hole(found[0].note)
            if (module.name, name) in self.active:
                return Hole(f"`{name}` refers to itself")
            self.active.add((module.name, name))
            try:
                return self.value(found[0].value, _Scope(module), depth + 1)
            finally:
                self.active.discard((module.name, name))
        if name in module.functions:
            return FunctionRef(module.name, name)
        if name in module.imports:
            stem, original = module.imports[name]
            if stem not in self.modules:
                return Hole(f"`{name}` comes from '{stem}', which is not one of the scripts")
            return ModuleRef(stem) if original is None else self.global_name(self.modules[stem], original, depth + 1)
        if name in BUILTINS:
            return BuiltinRef(name)
        return Hole(f"`{name}` is not defined in the scripts")

    # -- calls
    def call(self, node: ast.Call, scope: _Scope, depth: int):
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in ("strip", "lstrip", "rstrip", "join"):
            base = self.value(func.value, scope, depth + 1)
            if isinstance(base, Text):
                return self.text_method(base, func.attr, node, scope, depth)
        callee = self.value(func, scope, depth + 1)
        if isinstance(callee, FunctionRef):
            if callee.name == QUERY_FUNCTION:
                return Hole("the answer to a query")
            return self.follow(callee, node, scope, depth)
        if isinstance(callee, BuiltinRef):
            args = [self.value(a, scope, depth + 1) for a in node.args]
            if callee.name == "str" and len(args) == 1 and not node.keywords:
                got = self.text_of(args[0], scope, node)
                if got is not None:
                    return got
            if callee.name in NUMBER_BUILTINS:   # these always give a number: a known one, or one the reader cannot work out
                known = bool(args) and not node.keywords and all(isinstance(a, (int, float)) and not isinstance(a, bool) for a in args)
                if known and callee.name == "round":
                    return round(*args)
                if known and len(args) == 1 and callee.name in ("int", "float"):
                    return int(args[0]) if callee.name == "int" else float(args[0])
                return Hole(f"`{_short(node)}` is a number", numeric=True)
        return Hole(f"`{_short(node)}` is a call the reader does not follow")

    def text_method(self, base: Text, method: str, node: ast.Call, scope: _Scope, depth: int):
        if method == "join" and len(node.args) == 1 and not node.keywords:
            items = self.value(node.args[0], scope, depth + 1)
            if isinstance(items, Hole):
                return items       # the reason is the list's own: it is changed, or it is not known
            if isinstance(items, (tuple, list)):
                out = Text()
                for n, item in enumerate(items):
                    piece = self.text_of(item, scope, node)
                    if piece is None:
                        return Hole(f"`{_short(node)}` joins something that is not text")
                    out += (base if n else Text()) + piece
                return out
            return Hole(f"`{_short(node)}` joins a list the reader cannot see")
        if method != "join" and not node.args and not node.keywords:
            return base.strip(left=method != "rstrip", right=method != "lstrip")
        return Hole(f"`{_short(node)}` is a text method the reader does not follow")

    def follow(self, ref: FunctionRef, node: ast.Call, scope: _Scope, depth: int):
        """Work out what a helper function in the scripts returns for these arguments."""
        module = self.modules[ref.module]
        func = module.functions[ref.name]
        bound = self.bind(func, node, scope, module, depth)
        returns = [n for n in ast.walk(func) if isinstance(n, ast.Return)]
        top = [s for s in func.body if isinstance(s, ast.Return)]
        if bound is None or len(returns) != 1 or len(top) != 1 or top[0].value is None:
            return Hole(f"`{_short(node)}` is a helper that the reader cannot follow")
        return self.value(top[0].value, _Scope(module, func, top[0].lineno, bound), depth + 1)

    def bind(self, func, node: ast.Call, scope: _Scope, module: Module, depth: int) -> dict | None:
        """Match the call's arguments to the function's parameters. None when they do not fit."""
        spec = func.args
        names = [a.arg for a in spec.posonlyargs + spec.args]
        if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
            return None
        if len(node.args) > len(names) and spec.vararg is None:
            return None
        bound = {name: self.value(a, scope, depth + 1) for name, a in zip(names, node.args)}
        allowed = names + [a.arg for a in spec.kwonlyargs]
        for keyword in node.keywords:
            if keyword.arg in bound or (keyword.arg not in allowed and spec.kwarg is None):
                return None
            bound[keyword.arg] = self.value(keyword.value, scope, depth + 1)
        defaults = dict(zip(names[len(names) - len(spec.defaults):], spec.defaults))
        defaults.update({a.arg: d for a, d in zip(spec.kwonlyargs, spec.kw_defaults) if d is not None})
        for name in allowed:
            if name not in bound:
                if name not in defaults:
                    return None
                bound[name] = self.value(defaults[name], _Scope(module), depth + 1)
        for extra in (spec.vararg, spec.kwarg):
            if extra is not None:
                bound[extra.arg] = Hole(f"`{extra.arg}` holds arguments the reader does not follow")
        return bound

    # -- queries and slides
    def query(self, module: Module, owner: str | None, call: ast.Call) -> Query:
        func = module.functions.get(owner) if owner else None
        scope = _Scope(module, func, call.lineno, None, *(_nested_names(func, call) if func else ()))
        keywords = {k.arg: k.value for k in call.keywords if k.arg}
        name_node = call.args[0] if call.args else keywords.get("name")
        dax_node = call.args[1] if len(call.args) > 1 else keywords.get("dax")
        name = "?"
        if name_node is not None:
            given = self.value(name_node, scope)
            if isinstance(given, Text) and not any(h in str(given) for h in (HOLE, NUMBER_HOLE)):
                name = str(given)
        query = Query(name, module.file, call.lineno, module.name, owner, None, "")
        if dax_node is None:
            query.unreadable.append(f"the call to {QUERY_FUNCTION}() has no DAX text")
            return query
        text = self.text_of(self.value(dax_node, scope), scope, dax_node)
        if text is None:
            query.unreadable.append(f"`{_short(dax_node)}` is not text")
            return query
        query.text, query.dax = text, str(text)
        for pos in name_holes(query.dax):
            piece, _ = text.piece_at(pos)
            file, line = text.where(pos)
            reason = f"{piece.note}, so the reader cannot tell if it is a name (written at {file}:{line})"
            if reason not in query.unreadable:
                query.unreadable.append(reason)
        return query

    def slide_of(self, module: Module, func, decorator: ast.Call) -> SlideInfo | str:
        scope = _Scope(module)
        keywords = {k.arg: k.value for k in decorator.keywords if k.arg}
        parts = list(decorator.args) + [keywords.get(n) for n in ("deck", "number", "title")][len(decorator.args):]
        if len(parts) < 3 or any(p is None for p in parts[:3]):
            return "the slide decorator needs a deck, a number and a title"
        deck, number, title = (self.value(p, scope) for p in parts[:3])
        if not (isinstance(deck, Text) and HOLE not in str(deck)):
            return "the deck name in the slide decorator is not a fixed piece of text"
        if not (isinstance(number, int) and not isinstance(number, bool)):
            return "the slide number in the slide decorator is not a whole number written in the script"
        if not (isinstance(title, Text) and HOLE not in str(title)):
            return "the title in the slide decorator is not a fixed piece of text"
        return SlideInfo(str(deck), number, str(title), module.file, func.lineno, func.name, module.name)


def _callee(func: ast.AST) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    return func.attr if isinstance(func, ast.Attribute) else None


def _original(modules: dict[str, Module], module: Module, node: ast.AST, depth: int = 0) -> str | None:
    """The name a callee finally stands for: fetch is run_dax after `from shared import run_dax as fetch`."""
    if isinstance(node, ast.Attribute):
        stem, original = module.imports.get(node.value.id, (None, "-")) if isinstance(node.value, ast.Name) else (None, "-")
        if original is None and stem in modules and depth < 5:  # script.name, which that script may itself have imported
            return _original(modules, modules[stem], ast.Name(id=node.attr), depth + 1)
        return node.attr
    if not isinstance(node, ast.Name):
        return None
    stem, original = module.imports.get(node.id, (None, None))
    if original and depth < 5:
        return _original(modules, modules[stem], ast.Name(id=original), depth + 1) if stem in modules else original
    return node.id


def _find_function(modules: dict[str, Module], stem: str | None, name: str | None) -> tuple[str, str] | None:
    """The (script, function) that `name` is in script `stem`, following it from script to script when a script only imports it."""
    for _ in range(MAX_DEPTH):          # the limit also stops imports that go in a circle
        module = modules.get(stem)
        if module is None or name is None:
            return None
        if name in module.functions:
            return (stem, name)
        stem, name = module.imports.get(name, (None, None))
    return None


def _origin(modules: dict[str, Module], stem: str, name: str | None) -> tuple[str, str | None]:
    """The script that really sets `name`, and its name there, when script `stem` may only import it."""
    for _ in range(MAX_DEPTH):
        module = modules.get(stem)
        if module is None or name in module.assigned or name in module.functions or name not in module.imports:
            break
        stem, name = module.imports[name]
    return stem, name


def _function_key(modules: dict[str, Module], module: Module, node: ast.AST) -> tuple[str, str] | None:
    """The function of the scripts that a name, or script.name, refers to, as (script, function)."""
    if isinstance(node, ast.Name):
        if node.id in module.functions:
            return (module.name, node.id)
        return _find_function(modules, *module.imports.get(node.id, (None, None)))
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        stem, original = module.imports.get(node.value.id, (None, "-"))
        if original is None:
            return _find_function(modules, stem, node.attr)
    return None


def _edges(modules: dict[str, Module], module: Module, func: ast.AST) -> set[tuple[str, str]]:
    """The functions of the scripts that this function calls."""
    found = (_function_key(modules, module, n.func) for n in ast.walk(func) if isinstance(n, ast.Call))
    return {key for key in found if key}


def _reach(edges: dict[tuple[str, str], set[tuple[str, str]]], start: tuple[str, str]) -> set[tuple[str, str]]:
    seen, stack = {start}, [start]
    while stack:
        for nxt in edges.get(stack.pop(), ()):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def _tail(node: ast.AST) -> str | None:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None


def _unstable_names(modules: dict[str, Module]) -> set[str]:
    """Names that are changed after they are set: .append() and the like, +=, an item or attribute assignment, global."""
    found: set[str | None] = set()
    for module in modules.values():
        for node in ast.walk(module.tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in MUTATORS:
                found.add(_tail(node.func.value))
            elif isinstance(node, ast.AugAssign):
                found.add(_tail(node.target))
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                found.update(node.names)
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.Delete)):
                for target in [node.target] if isinstance(node, ast.AnnAssign) else node.targets:
                    if isinstance(target, ast.Subscript):
                        found.add(_tail(target.value))
                    elif isinstance(target, ast.Attribute):
                        found.add(target.attr)
    found.discard(None)
    return found


def _is_number_param(func, name: str) -> bool:
    """A parameter counts as a number when it is written as int or float, or its default is a number."""
    spec = func.args
    positional = spec.posonlyargs + spec.args
    defaults = dict(zip([p.arg for p in positional][len(positional) - len(spec.defaults):], spec.defaults))
    defaults.update({p.arg: d for p, d in zip(spec.kwonlyargs, spec.kw_defaults) if d is not None})
    for param in positional + spec.kwonlyargs:
        if param.arg == name:
            note, default = param.annotation, defaults.get(name)
            return (isinstance(note, ast.Name) and note.id in ("int", "float")) or (
                isinstance(default, ast.Constant) and isinstance(default.value, (int, float)) and not isinstance(default.value, bool))
    return False


def _is_script(modules: dict[str, Module], module: Module, node: ast.AST) -> bool:
    """True when the node is the name of one of the scripts, imported as a module."""
    stem, original = module.imports.get(node.id, (None, "-")) if isinstance(node, ast.Name) else (None, "-")
    return original is None and stem in modules


def _hidden_paths(modules: dict[str, Module], edges: dict[tuple[str, str], set[tuple[str, str]]],
                  queries: list[Query]) -> list[Unreadable]:
    """Ways a query or a slide could be reached that the reader does not follow. Each one is reported, never dropped."""
    owners = {(q.module, q.function) for q in queries if q.function}
    leads = {key for key in edges if _reach(edges, key) & owners}     # functions that send a query, or call one that does
    out: list[Unreadable] = []
    for module in modules.values():
        called = {id(n.func) for n in ast.walk(module.tree) if isinstance(n, ast.Call)}
        for node in ast.walk(module.tree):
            if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load) and id(node) not in called:
                key = _function_key(modules, module, node)
                if key in leads:
                    out.append(Unreadable(module.file, node.lineno, "script", f"`{key[1]}` leads to a query but is used as a value "
                                          "(in a dictionary, a list, a variable or a callback), so the reader cannot tell which slides run it"))
                elif _original(modules, module, node) == QUERY_FUNCTION:
                    out.append(Unreadable(module.file, node.lineno, "script", f"{QUERY_FUNCTION} is used as a value (passed on, stored or "
                                          "looked up), so the queries sent through it cannot be read"))
            elif isinstance(node, ast.Call):
                name = _original(modules, module, node.func)
                if name in LOOKUPS or (name == "getattr" and node.args and _is_script(modules, module, node.args[0])):
                    out.append(Unreadable(module.file, node.lineno, "script",
                                          f"`{name}` looks things up by name while the script runs, so the reader cannot tell what it reaches"))
    for key in sorted(leads):
        func = modules[key[0]].functions[key[1]]
        for decorator in func.decorator_list:
            wrapper = decorator.func if isinstance(decorator, ast.Call) else decorator
            if _original(modules, modules[key[0]], wrapper) not in HARMLESS_DECORATORS:
                out.append(Unreadable(modules[key[0]].file, decorator.lineno, "script", f"`{key[1]}` leads to a query but is decorated with "
                                      f"`{_short(decorator)}`, which may store it where the reader cannot follow"))
    return out


def _skipped(relative: Path) -> bool:
    return any(part.startswith(".") or part in SKIPPED_FOLDERS for part in relative.parts[:-1])


def read_reports(folder: str | Path, label: str | None = None) -> Reading:
    """Read every .py file in the folder and the folders under it. Raises ReportsError when there is nothing to read."""
    root = Path(folder)
    label = label or root.name or root.resolve().name
    if not root.is_dir():
        raise ReportsError(f"no scripts folder called '{label}'")
    paths = sorted(p for p in root.rglob("*.py") if p.is_file() and not _skipped(p.relative_to(root)))
    if not paths:
        raise ReportsError(f"no Python scripts found in '{label}'")
    modules: dict[str, Module] = {}
    unreadable: list[Unreadable] = []
    files: list[str] = []
    for path in paths:
        shown = f"{label}/{path.relative_to(root).as_posix()}"
        files.append(shown)
        try:
            tree = ast.parse(path.read_bytes().decode("utf-8-sig"), filename=shown)
        except SyntaxError as err:
            unreadable.append(Unreadable(shown, err.lineno or 1, "script", f"it is not valid Python ({err.msg})"))
            continue
        except (UnicodeDecodeError, ValueError):
            unreadable.append(Unreadable(shown, 1, "script", "it cannot be read as UTF-8 text"))
            continue
        key = path.stem
        if key in modules:
            unreadable.append(Unreadable(shown, 1, "script", f"another script is also called {path.name}, so imports of it cannot be told apart"))
            key = f"{path.stem}#{len(modules)}"
        modules[key] = Module(key, shown, tree)
    for _ in modules:      # from x import *: the names x defines or imports are known here too. A star import of a script that
        for module in modules.values():   # star-imports another needs one more round for each script in the chain.
            for stem in module.stars:
                if stem in modules:
                    for name in [*modules[stem].functions, *modules[stem].assigned, *modules[stem].imports]:
                        if not name.startswith("_"):
                            bound = module.imports.setdefault(name, (stem, name))
                            own = name in module.assigned or name in module.functions or name in module.conflicts
                            if not own and _origin(modules, *bound) != _origin(modules, stem, name):
                                module.conflicts.append(name)   # two scripts set it, and Python takes the last one imported
    for module in modules.values():
        unreadable += [Unreadable(module.file, 1, "script", f"`{name}` is imported from two different places") for name in module.conflicts]
    reader = _Reader(modules, _unstable_names(modules))
    queries: list[Query] = []
    slides: list[SlideInfo] = []
    edges: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for module in modules.values():
        for name, func in module.functions.items():
            edges[(module.name, name)] = _edges(modules, module, func)
            for decorator in func.decorator_list:
                if isinstance(decorator, ast.Call) and _original(modules, module, decorator.func) == SLIDE_DECORATOR:
                    got = reader.slide_of(module, func, decorator)
                    if isinstance(got, SlideInfo):
                        slides.append(got)
                    else:
                        unreadable.append(Unreadable(module.file, decorator.lineno, "slide", got))
        owners: list[tuple[str | None, ast.Call]] = []
        for node in module.tree.body:
            owner = node.name if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else None
            owners += [(owner, n) for n in ast.walk(node)
                       if isinstance(n, ast.Call) and _original(modules, module, n.func) == QUERY_FUNCTION]
        for owner, call in sorted(owners, key=lambda item: (item[1].lineno, item[1].col_offset)):
            query = reader.query(module, owner, call)
            if owner is None:
                query.unreadable.append("it is outside any function of the script, so the reader cannot tell which slides use it")
            queries.append(query)
    slides.sort(key=lambda s: (s.deck, s.number))
    reaches = {s.key: _reach(edges, (s.module, s.function)) for s in slides}
    for query in queries:
        query.slides = [s for s in slides if (query.module, query.function) in reaches[s.key]]
    unreadable += _hidden_paths(modules, edges, queries)
    if not queries and not unreadable:
        raise ReportsError(f"no queries found in '{label}' (it looks for calls to {QUERY_FUNCTION}(...))")
    return Reading(label, files, queries, slides, unreadable)
