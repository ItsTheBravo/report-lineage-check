"""Turn a check result into the text the command prints."""
from __future__ import annotations

from .check import Problem, Result


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _header(result: Result) -> str:
    parts = []
    if result.model is not None:
        c = result.model.counts()
        parts.append(f"model '{result.model.label}': {_plural(c['tables'], 'table', 'tables')}, "
                     f"{_plural(c['columns'], 'column', 'columns')}, {_plural(c['measures'], 'measure', 'measures')}")
    if result.reading is not None:
        r = result.reading
        parts.append(f"scripts '{r.label}': {_plural(len(r.files), 'file', 'files')}, "
                     f"{_plural(len(r.queries), 'query', 'queries')}, {_plural(len(r.slides), 'slide', 'slides')}")
    return "lineage_check  " + ";  ".join(parts) if parts else "lineage_check"


def _problem(number: int, problem: Problem) -> list[str]:
    lines = [f"{number}. Missing {problem.kind} {problem.label}"]
    if problem.suggestion:
        lines.append(f"   Likely new name: {problem.suggestion}")
    lines.append("   Written at:")
    for place in sorted(problem.written, key=lambda w: (w.file.endswith(".tmdl"), w.file, w.line)):
        lines.append(f"     {place.file}:{place.line}" + (f"  inside {place.inside}" if place.inside else ""))
    lines.append("   Needed by:")
    for need in sorted(problem.needed_by, key=lambda n: (n.file, n.line)):
        via = f"  via {' > '.join(need.via)}" if need.via else ""
        lines.append(f'     {need.file}:{need.line}  query "{need.query}"{via}')
    if problem.slides:
        lines.append(f"   Slides affected ({len(problem.slides)}):")
        lines += [f"     {s.deck}, slide {s.number}: {s.title}" for s in problem.slides]
    else:
        lines.append("   Slides affected: none found (no slide function reaches the queries that need it)")
    return lines


def _unreadable(result: Result) -> list[str]:
    lines = [f"NOT CHECKED: {_plural(len(result.unreadable), 'part', 'parts')} could not be read, "
             "so nothing was assumed about them."]
    for item in result.unreadable:
        lines.append(f"  {item.file}:{item.line}  {item.what} {item.reason}" if item.what != "query"
                     else f"  {item.file}:{item.line}  query {item.reason}")
    return lines


def render(result: Result) -> str:
    """The full report. The last line says PASS, FAIL or NOT CHECKED and the exit code."""
    out = [_header(result), ""]
    if result.problems:
        n = len(result.problems)
        out.append(f"FAIL: {_plural(n, 'name is', 'names are')} missing from the model.")
        for number, problem in enumerate(result.problems, 1):
            out += ["", *_problem(number, problem)]
        if result.unreadable:
            out += ["", *_unreadable(result)]
    elif result.fatal:
        out.append("NOT CHECKED: " + "; ".join(result.fatal) + ".")
        out.append("Nothing was compared, so this is not a pass.")
    elif result.unreadable:
        out += _unreadable(result)
    else:
        f = result.followed
        out.append("PASS: every name the scripts ask for is in the model "
                   f"({_plural(f['table'], 'table', 'tables')}, {_plural(f['column'], 'column', 'columns')} "
                   f"and {_plural(f['measure'], 'measure', 'measures')} followed).")
    out += ["", f"Result: {result.status} (exit code {result.exit_code})"]
    return "\n".join(out) + "\n"
