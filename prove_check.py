"""Prove the check works: change things one at a time in temporary copies and see whether it notices.

1. It builds both decks once, with a recorder, to see which DAX each slide really sends. That, and a plain text search through the
   model's own formulas, says which slides depend on each table, column and measure. Nothing from the check is used for this: the
   model files are read here by a separate, deliberately simple reader, and the slides come from running the scripts, not from reading them.
2. For each table, column and measure in the model (all but the key columns that only a relationship uses, which the check does not
   read) it makes a copy, renames that one name in its declaration only (a hand edit of the
   TMDL, so formulas that use the name are left alone), runs the check on the copy, and compares. A name some slide depends on must be
   caught, with the right slides and a line that really holds the name. A name no slide depends on must raise nothing.
3. It makes harmless changes (a comment, a format string, a new column...) that must raise nothing.
4. It gives the check things it cannot read (no model, a query built while the script runs, a broken script). It must say NOT CHECKED.

The result is written to artifacts/proof.json. This ends with 0 when everything was as it should be, 1 when not.

Usage:  python prove_check.py [--out artifacts/proof.json] [--demo]
        --demo prints the check's exact output for one rename, the one the README shows.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent
for folder in (ROOT, ROOT / "reports"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from lineage_check.check import run  # noqa: E402
from lineage_check.render import render  # noqa: E402

PROOF = ROOT / "artifacts" / "proof.json"
DEMO = ("Visits", "Displays Compliant", "Displays Met")   # table, column, new name
SUFFIX = " v2"


# ---------------------------------------------------------------- the model, read separately from the check

class Obj(NamedTuple):
    kind: str            # "table", "column" or "measure"
    table: str
    name: str            # "" for a table
    formula: str | None  # the DAX of a measure or a calculated column
    file: str            # relative to the model folder
    line: int            # the line of its declaration


def _unquote(name: str) -> str:
    return name[1:-1].replace("''", "'") if name.startswith("'") else name


def read_tmdl(model_dir: Path) -> list[Obj]:
    """Read the table files with a plain scan of lines that start with a tab. This is not the check's reader, on purpose."""
    objs: list[Obj] = []
    for path in sorted((model_dir / "tables").glob("*.tmdl")):
        rel, lines, table = f"tables/{path.name}", _read(path).split("\n"), ""
        for i, line in enumerate(lines):
            head = re.match(r"table\s+(.+?)\s*$", line)
            member = re.match(r"\t(column|measure)\s+('(?:[^']|'')*'|[^\s=]+)\s*(=\s*(.*))?$", line)
            if head:
                table = _unquote(head[1])
                objs.append(Obj("table", table, "", None, rel, i + 1))
            elif member:
                formula = None
                if member[3] is not None:
                    rest, body, j = member[4], [], i + 1
                    if rest == "```":                      # a fenced formula runs to the closing fence
                        while lines[j].strip() != "```":
                            body.append(lines[j])
                            j += 1
                    else:                                  # otherwise its lines are three or more tabs deep
                        body = [rest] if rest else []
                        while j < len(lines) and lines[j].startswith("\t\t\t"):
                            body.append(lines[j])
                            j += 1
                    formula = "\n".join(body)
                objs.append(Obj(member[1], table, _unquote(member[2]), formula, rel, i + 1))
    return objs


def label_of(obj: Obj) -> str:
    return obj.table if obj.kind == "table" else f"{obj.table}[{obj.name}]" if obj.kind == "column" else f"[{obj.name}]"


# ---------------------------------------------------------------- what the slides really send

def record_queries() -> dict[tuple[str, int], list[str]]:
    """Build both decks with a recorder and return the DAX each slide sent, as it was sent."""
    import build_decks  # noqa: F401  (importing it registers every slide)
    import shared

    sent: dict[tuple[str, int], list[str]] = {}
    with tempfile.TemporaryDirectory() as tmp, shared.recording() as events:
        shared.build_all(tmp)
    for event in events:
        sent.setdefault((event["deck"], event["number"]), []).append(event["dax"])
    return sent


def _plain(text: str) -> str:
    """The DAX without its comments and string literals."""
    return re.sub(r'"(?:[^"]|"")*"|//[^\n]*|--[^\n]*|/\*.*?\*/', " ", text, flags=re.S)


def _in_brackets(name: str) -> str:
    return re.escape(name.replace("]", "]]"))


def _in_quotes(name: str) -> str:
    return re.escape(name.replace("'", "''"))


def uses_measure(text: str, name: str) -> bool:
    """A measure is written on its own: [Net Sales]."""
    return re.search(r"(?<![\w'\]])\[" + _in_brackets(name) + r"\]", text, re.I) is not None


def uses_column(text: str, table: str, name: str) -> bool:
    """A column is written with its table: Sales[Net Amount] or 'Shop Visits'[Date]."""
    pattern = r"(?<![\w'])(?:'" + _in_quotes(table) + "'|" + re.escape(table) + r")\[" + _in_brackets(name) + r"\]"
    return re.search(pattern, text, re.I) is not None


def uses_table(text: str, table: str) -> bool:
    """A table is written as a word or in quotes, and is not a function call."""
    blanked = re.sub(r"\[(?:[^\]]|\]\])*\]", "[]", text)
    pattern = r"(?<![\w'.])(?:'" + _in_quotes(table) + "'|" + re.escape(table) + r"(?![\w']))(?!\s*\()"
    return re.search(pattern, blanked, re.I) is not None


class Oracle:
    """Which slides depend on a name, worked out from what the slides send and the model's formulas."""

    def __init__(self, objs: list[Obj], sent: dict[tuple[str, int], list[str]]):
        self.measures = {o.name.casefold() for o in objs if o.kind == "measure"}
        self.homes: dict[str, set[str]] = {}
        for o in objs:
            if o.kind == "column":
                self.homes.setdefault(o.name.casefold(), set()).add(o.table.casefold())
        formulas = [o for o in objs if o.formula]
        self.direct = {key: [_plain(t) for t in texts] for key, texts in sent.items()}
        self.texts = {}
        for key, start in self.direct.items():
            pool, taken, grew = list(start), set(), True
            while grew:
                grew = False
                for o in formulas:
                    if (o.table, o.name) not in taken and any(self._uses(t, o.kind, o.table, o.name) for t in pool):
                        taken.add((o.table, o.name))
                        pool.append(_plain(o.formula))
                        grew = True
            self.texts[key] = pool

    def _uses(self, text: str, kind: str, table: str, name: str) -> bool:
        if kind == "table":
            return uses_table(text, table)
        if kind == "measure":
            return uses_measure(text, name)
        # A column is written with its table, or alone where a row is being read ([Net Amount] in a calculated column).
        # Alone, it counts only when no measure has that name and no other table has such a column.
        alone = name.casefold() not in self.measures and self.homes.get(name.casefold()) == {table.casefold()}
        return uses_column(text, table, name) or (alone and uses_measure(text, name))

    def slides(self, kind: str, table: str, name: str) -> set[tuple[str, int]]:
        return {key for key, pool in self.texts.items() if any(self._uses(t, kind, table, name) for t in pool)}

    def written_in_a_script(self, kind: str, table: str, name: str) -> bool:
        """True when some query writes the name itself (so it is not found only through a formula)."""
        return any(self._uses(t, kind, table, name) for pool in self.direct.values() for t in pool)


# ---------------------------------------------------------------- changing copies

def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def replace_text(path: Path, old: str, new: str) -> None:
    """Replace one piece of text in a copied file. Fails loudly if it is not there, so the proof cannot go stale quietly."""
    text = _read(path)
    if old not in text:
        raise SystemExit(f"prove_check: expected text is not in {path.name}: {old!r}")
    _write(path, text.replace(old, new, 1))


def rename_declaration(model_dir: Path, file: str, line: int, new_name: str) -> None:
    """Rename one table, column or measure on its header line only. Formulas that use the name are not touched."""
    path = model_dir / file
    lines = _read(path).split("\n")
    head = re.match(r"^(\s*)(table|column|measure)(\s+)('(?:[^']|'')*'|[^\s=:'\"]+)(.*)$", lines[line - 1])
    if head is None:
        raise SystemExit(f"prove_check: line {line} of {file} is not a declaration")
    lines[line - 1] = f"{head[1]}{head[2]}{head[3]}'{new_name.replace(chr(39), chr(39) * 2)}'{head[5]}"
    _write(path, "\n".join(lines))


def copy_inputs(tmp: Path) -> tuple[Path, Path]:
    """Copies of the model folder and of the scripts, in a temporary folder."""
    model, reports = tmp / "model", tmp / "reports"
    shutil.copytree(ROOT / "model", model)
    reports.mkdir()
    for script in (ROOT / "reports").glob("*.py"):
        shutil.copy2(script, reports / script.name)
    return model, reports


def check_copy(model: Path, reports: Path):
    return run(model, reports, "model", "reports")


def key_of(slides) -> set[tuple[str, int]]:
    return {s.key for s in slides}


def shown(keys) -> list[str]:
    return [f"{deck} {number}" for deck, number in sorted(keys)]


# ---------------------------------------------------------------- the three kinds of change

def relationship_columns(model_dir: Path) -> set[tuple[str, str]]:
    """Columns a relationship uses. The check does not read relationships, so these are not renamed."""
    text = _read(model_dir / "relationships.tmdl")
    name = r"(?:'((?:[^']|'')*)'|(\w+))"
    pairs = re.findall(r"(?:fromColumn|toColumn):\s*" + name + r"\." + name, text)
    return {((a or b).replace("''", "'").casefold(), (c or d).replace("''", "'").casefold()) for a, b, c, d in pairs}


def line_holds(label: str, line: int, text: str, copy_model: Path) -> bool:
    """Whether the line the check pointed at, in the model copy or in the scripts, really holds the name."""
    folder, _, rest = label.partition("/")
    path = (copy_model if folder == "model" else ROOT / folder) / rest
    rows = _read(path).split("\n")
    return 0 < line <= len(rows) and text.casefold() in rows[line - 1].casefold()


def try_rename(oracle: Oracle, obj: Obj) -> dict:
    """Rename one name in a copy and see what the check does."""
    kind, table, name = obj.kind, obj.table, obj.name
    new = (table if kind == "table" else name) + SUFFIX
    expected = oracle.slides(kind, table, name)
    with tempfile.TemporaryDirectory() as tmp:
        copy_model, reports = copy_inputs(Path(tmp))
        rename_declaration(copy_model, obj.file, obj.line, new)
        result = check_copy(copy_model, reports)
        out = {"kind": kind, "name": label_of(obj), "new_name": new}
        if not expected:
            out.update(depended_on=False, quiet=result.exit_code == 0 and not result.problems)
            return out
        found = [p for p in result.problems if p.kind == kind and p.table.casefold() == (table if kind != "measure" else "").casefold()
                 and p.name.casefold() == (name if kind != "table" else "").casefold()]
        problem = found[0] if found else None
        reported = key_of(problem.slides) if problem else set()
        text = table if kind == "table" else name
        out.update(
            depended_on=True,
            through_a_formula=not oracle.written_in_a_script(kind, table, name),
            caught=result.exit_code == 1 and problem is not None and len(result.problems) == 1,
            expected_slides=shown(expected), reported_slides=shown(reported),
            slides_right=reported == expected,
            lines_right=bool(problem and problem.written and all(line_holds(w.file, w.line, text, copy_model)
                                                                  for w in problem.written)),
            suggested_new_name=bool(problem and problem.suggestion and new.casefold() in problem.suggestion.casefold()),
        )
        return out


def harmless_changes() -> list[tuple[str, object]]:
    """Changes that must raise nothing. Each is a function that edits copies of the model and the scripts."""
    def model_edit(file: str, old: str, new: str):
        return lambda model, reports: replace_text(model / file, old, new)

    def script_edit(file: str, old: str, new: str):
        return lambda model, reports: replace_text(reports / file, old, new)

    return [
        ("change a comment inside a measure's DAX",
         model_edit("tables/Measures.tmdl", "// Same days, seven days earlier", "// The same days, one week earlier")),
        ("change a measure's format string",
         model_edit("tables/Measures.tmdl", "= SUM ( Sales[Net Amount] )\n\t\tformatString: #,0\n",
                    "= SUM ( Sales[Net Amount] )\n\t\tformatString: #,0.0\n")),
        ("change a measure's display folder",
         model_edit("tables/Measures.tmdl", "formatString: #,0\n\t\tdisplayFolder: Sales\n\n\tmeasure 'Gross Sales'",
                    "formatString: #,0\n\t\tdisplayFolder: Sales figures\n\n\tmeasure 'Gross Sales'")),
        ("change the spaces inside a measure's DAX",
         model_edit("tables/Measures.tmdl", "SUM ( Sales[Net Amount] )", "SUM(Sales[Net Amount])")),
        ("add a column nobody uses to a table",
         model_edit("tables/Shops.tmdl", "\tpartition Shops = m",
                    "\tcolumn 'Shop Notes'\n\t\tdataType: string\n\t\tsourceColumn: shop_notes\n\n\tpartition Shops = m")),
        ("add a comment line to a script",
         lambda model, reports: _write(reports / "weekly_sales.py", "# Reviewed.\n" + _read(reports / "weekly_sales.py"))),
        ("mention an old name in a script comment",
         lambda model, reports: _write(reports / "weekly_sales.py",
                                       _read(reports / "weekly_sales.py") + "\n# The region column was 'Shops'[Region Old] once.\n")),
        ("add a commented-out query to a script",
         lambda model, reports: _write(reports / "weekly_sales.py", _read(reports / "weekly_sales.py")
                                       + '\n# rows = run_dax("old_query", "EVALUATE VALUES ( Old[Name] )")\n')),
        ("change a comment inside a query's DAX",
         script_edit("product_mix.py", "-- Product mix, one week at a time", "-- Product mix by week")),
    ]


def try_harmless(label: str, edit) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        model, reports = copy_inputs(Path(tmp))
        edit(model, reports)
        result = check_copy(model, reports)
    return {"change": label, "exit_code": result.exit_code, "quiet": result.exit_code == 0 and not result.problems}


def cannot_read_cases() -> list[tuple[str, object]]:
    """Things the check cannot read. Each is a function that breaks copies and returns the folders to check."""
    def no_model(model: Path, reports: Path):
        shutil.rmtree(model)

    def unreadable_query(model: Path, reports: Path):
        path = reports / "product_mix.py"
        _write(path, _read(path) + '\n\ndef extra(table):\n    return run_dax("extra", f"EVALUATE {table}")\n')

    def broken_script(model: Path, reports: Path):
        path = reports / "product_mix.py"
        _write(path, _read(path) + "\ndef broken(:\n    pass\n")

    return [("there is no model folder", no_model),
            ("a query is built from a value only known while the script runs", unreadable_query),
            ("a script is not valid Python", broken_script)]


def try_cannot_read(label: str, break_it) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        model, reports = copy_inputs(Path(tmp))
        break_it(model, reports)
        result = check_copy(model, reports)
    return {"change": label, "exit_code": result.exit_code, "not_checked": result.exit_code == 2}


# ---------------------------------------------------------------- the whole proof

def run_proof(only: set[str] | None = None) -> dict:
    """Run every change and return the record that goes in proof.json. `only` limits the renames to those labels (for tests)."""
    objs = read_tmdl(ROOT / "model")
    base = run(ROOT / "model", ROOT / "reports", "model", "reports")
    if base.exit_code != 0:
        raise SystemExit("prove_check: the check does not pass on the repository as it is, so changing it proves nothing.\n"
                         + render(base))
    oracle = Oracle(objs, record_queries())
    in_relationships = relationship_columns(ROOT / "model")
    renames, skipped = [], []
    for obj in objs:
        if only is not None and label_of(obj) not in only:
            continue
        if obj.kind == "column" and not oracle.slides(obj.kind, obj.table, obj.name) \
                and (obj.table.casefold(), obj.name.casefold()) in in_relationships:
            skipped.append(label_of(obj))
            continue
        renames.append(try_rename(oracle, obj))
    harmless = [] if only is not None else [try_harmless(label, edit) for label, edit in harmless_changes()]
    unreadable = [] if only is not None else [try_cannot_read(label, edit) for label, edit in cannot_read_cases()]
    used = [r for r in renames if r["depended_on"]]
    idle = [r for r in renames if not r["depended_on"]]
    through = [r for r in used if r["through_a_formula"]]
    return {
        "model": {"tables": sum(o.kind == "table" for o in objs), "columns": sum(o.kind == "column" for o in objs),
                  "measures": sum(o.kind == "measure" for o in objs)},
        "scripts": {"files": len(base.reading.files), "queries": len(base.reading.queries), "slides": len(base.reading.slides)},
        "names_followed": dict(base.followed),
        "renamed_names_slides_depend_on": {
            "total": len(used),
            "caught": sum(r["caught"] for r in used),
            "slides_right": sum(r["slides_right"] for r in used),
            "lines_right": sum(r["lines_right"] for r in used),
            "suggested_new_name": sum(r["suggested_new_name"] for r in used),
            "only_inside_a_formula": len(through),
            "only_inside_a_formula_caught": sum(r["caught"] for r in through),
        },
        "renamed_names_no_slide_depends_on": {
            "total": len(idle), "quiet": sum(r["quiet"] for r in idle),
            "left_out_because_a_relationship_uses_them": sorted(skipped),
        },
        "harmless_changes": {"total": len(harmless), "quiet": sum(h["quiet"] for h in harmless)},
        "things_it_cannot_read": {"total": len(unreadable), "not_checked": sum(u["not_checked"] for u in unreadable)},
        "all_ok": (all(r["caught"] and r["slides_right"] and r["lines_right"] for r in used)
                   and all(r["quiet"] for r in idle) and all(h["quiet"] for h in harmless)
                   and all(u["not_checked"] for u in unreadable)),
        "cases": {"renamed_names_slides_depend_on": used, "renamed_names_no_slide_depends_on": idle,
                  "harmless_changes": harmless, "things_it_cannot_read": unreadable},
    }


def results_markdown(proof: dict) -> str:
    """The README's results table, written from proof.json so the two cannot drift apart."""
    used, idle = proof["renamed_names_slides_depend_on"], proof["renamed_names_no_slide_depends_on"]
    harmless, unread = proof["harmless_changes"], proof["things_it_cannot_read"]
    left_out = idle["left_out_because_a_relationship_uses_them"]
    model = proof["model"]
    total = model["tables"] + model["columns"] + model["measures"]
    rows = [
        ("Renamed a table, column or measure that some slide depends on", used["total"],
         f"Caught {used['caught']}. Named the right slides {used['slides_right']}. "
         f"Pointed at a line that holds the name {used['lines_right']}. "
         f"Guessed the new name {used['suggested_new_name']}."),
        ("Of those, names no script mentions (only the model's formulas do)", used["only_inside_a_formula"],
         f"Caught {used['only_inside_a_formula_caught']}."),
        ("Renamed a name no slide depends on", idle["total"], f"Raised nothing {idle['quiet']} times."),
        ("Made another harmless change (comments, a format string, a new column)", harmless["total"],
         f"Raised nothing {harmless['quiet']} times."),
        ("Gave it something it cannot read (no model, a query built at run time, a broken script)", unread["total"],
         f"Said NOT CHECKED {unread['not_checked']} times. Passed none."),
    ]
    lines = [f"`prove_check.py` renames {used['total'] + idle['total']} of the {total} names in the model, one at a time, in a copy, "
             "and runs the check on the copy. It also makes changes that should be ignored.",
             "", "| What I changed | Times | What the check did |", "|---|---:|---|"]
    lines += [f"| {what} | {times} | {result} |" for what, times, result in rows]
    lines += ["", f"The model has {model['tables']} tables, {model['columns']} columns and {model['measures']} measures. "
              f"The other {len(left_out)} names are key columns that only a relationship uses; "
              "the check does not read relationships, so they were left out. "
              f"The scripts have {proof['scripts']['queries']} queries and {proof['scripts']['slides']} slides."]
    return "\n".join(lines)


def demo_output() -> str:
    """The check's exact output after one rename in a copy of the model. The README shows this."""
    table, name, new = DEMO
    obj = next(o for o in read_tmdl(ROOT / "model") if (o.kind, o.table, o.name) == ("column", table, name))
    with tempfile.TemporaryDirectory() as tmp:
        copy_model, reports = copy_inputs(Path(tmp))
        rename_declaration(copy_model, obj.file, obj.line, new)
        return render(check_copy(copy_model, reports))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Change the model one name at a time and see whether the check notices.")
    parser.add_argument("--out", type=Path, default=PROOF, help="where to write the record (default: artifacts/proof.json)")
    parser.add_argument("--demo", action="store_true", help="print the check's output after one rename, and stop")
    args = parser.parse_args(argv)
    if args.demo:
        sys.stdout.write(demo_output())
        return 0
    proof = run_proof()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8", newline="\n")
    sys.stdout.write(results_markdown(proof) + "\n")
    sys.stdout.write("\nAll as it should be.\n" if proof["all_ok"] else "\nSomething was missed or falsely flagged. See the record.\n")
    return 0 if proof["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
