"""Build the data for the lookup page: for each slide, the queries it reaches and the model names behind them."""
from __future__ import annotations

from . import dax
from .check import Result, label_of, owner_of, quote_table, resolve
from .pyscan import Query, SlideInfo
from .tmdl import Column, Measure, Model

COMMAND = "python -m lineage_check --page docs/index.html"


def _node(model: Model, key: tuple, obj, trail: frozenset, shown: set) -> dict:
    """One model name, with the names its formula uses nested under it.

    A name already drawn earlier in the same query is marked "repeat" and carries no detail, so the page stays short.
    """
    node = {"kind": key[0], "label": "", "name": obj.name, "table": "", "dax": None, "model_file": f"{model.label}/{obj.file}",
            "model_line": obj.line, "source_file": None, "source_column": None, "data_type": None, "uses": []}
    if isinstance(obj, Measure):
        node.update(label=f"[{obj.name}]", table=obj.table)
    elif isinstance(obj, Column):
        node.update(label=label_of(obj.table, obj.name), table=obj.table)
    else:
        node.update(label=quote_table(obj.name), table=obj.name)
    if key in shown:
        node.update(repeat=True, model_file=None, model_line=None)
        return node
    shown.add(key)
    if isinstance(obj, Measure):
        node.update(dax=obj.expression)
    elif isinstance(obj, Column):
        node.update(dax=obj.expression, source_file=model.table(obj.table).source_file,
                    source_column=obj.source_column, data_type=obj.data_type)
    else:
        node.update(source_file=obj.source_file)
    expression = getattr(obj, "expression", None)
    if expression and key not in trail:
        node["uses"] = _nodes(model, expression, trail | {key}, shown, owner_of(obj))
    return node


def _nodes(model: Model, text: str, trail: frozenset = frozenset(), shown: set | None = None, owner: str | None = None) -> list[dict]:
    """The names a piece of DAX asks for, each once, in the order they first appear."""
    shown = set() if shown is None else shown
    out, seen = [], set()
    for ref in dax.references(text):
        key, obj = resolve(model, ref, owner)
        if obj is not None and key not in seen:
            seen.add(key)
            out.append(_node(model, key, obj, trail, shown))
    return out


def _query(model: Model, query: Query) -> dict:
    same_file = query.start_file == query.file
    shown = "".join("?" if ch in dax.HOLES else ch for ch in query.dax.strip("\n"))
    return {"name": query.name, "script": query.file, "line": query.start_line if same_file else None,
            "call_line": query.call_line, "dax": shown, "asks": _nodes(model, query.dax)}


def _slide(model: Model, result: Result, slide: SlideInfo) -> dict:
    queries = [q for q in result.reading.queries if slide in q.slides and not q.unreadable]
    queries.sort(key=lambda q: (q.file != slide.file, q.file, q.call_line))
    return {"id": slide.id, "number": slide.number, "title": slide.title, "script": slide.file, "line": slide.line,
            "function": slide.function, "queries": [_query(model, q) for q in queries]}


def _names(model: Model, result: Result) -> list[dict]:
    """Every model name some slide depends on, with the slides, for the lookup in the other direction."""
    order = {"table": 0, "column": 1, "measure": 2}
    out = []
    for key, slides in result.reached.items():
        kind, table, name = key
        if kind == "table":
            label = quote_table(model.table(table).name)
        elif kind == "column":
            column = model.column(table, name)
            label = label_of(column.table, column.name)
        else:
            label = f"[{model.measure_in(table, name).name}]"
        out.append({"kind": kind, "label": label, "slides": [s.id for s in slides]})
    return sorted(out, key=lambda n: (order[n["kind"]], n["label"].casefold()))


def page_data(result: Result, command: str = COMMAND) -> dict:
    """Everything the page shows. Only call this when the check passed."""
    model, reading = result.model, result.reading
    decks: dict[str, list[dict]] = {}
    for slide in reading.slides:
        decks.setdefault(slide.deck, []).append(_slide(model, result, slide))
    counts = model.counts()
    counts.update(scripts=len(reading.files), queries=len(reading.queries), slides=len(reading.slides))
    return {"title": "Where each slide's figures come from", "company": "Example Drinks Co", "command": command,
            "counts": counts, "decks": [{"name": name, "slides": slides} for name, slides in decks.items()],
            "names": _names(model, result)}
