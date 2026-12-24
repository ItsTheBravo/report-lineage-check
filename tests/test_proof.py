"""The proof record, the README and the committed page must all match what the code does today."""
from __future__ import annotations

import dataclasses
import json
import re
import struct
from pathlib import Path

import build_decks  # noqa: F401  (importing it registers every slide the deck builder knows)
import prove_check
import shared
import lineage_check.check as check_module
import lineage_check.pyscan as pyscan_module
from lineage_check.check import run
from lineage_check.export import page_data
from lineage_check.page import render_page
from lineage_check.pyscan import read_reports

ROOT = Path(__file__).resolve().parents[1]
SKIPPED_FOLDERS = {".git", ".venv", "__pycache__", "out", ".pytest_cache"}
# One name a script writes, one that only a query in shared.py asks for, and one that only a measure's formula uses.
SAMPLE = {"Sales[Net Amount]", "[Avg Visit Minutes]", "Visits[Duration Minutes]"}


def _between(text: str, start: str, end: str) -> str:
    return text.split(start, 1)[1].split(end, 1)[0]


def test_proof_record_is_current_and_everything_was_caught():
    """artifacts/proof.json is what the proof gives today, and nothing was missed or flagged by mistake."""
    proof = prove_check.run_proof()
    saved = json.loads((ROOT / "artifacts" / "proof.json").read_text(encoding="utf-8"))
    assert proof == saved
    assert proof["all_ok"] is True
    used = proof["renamed_names_slides_depend_on"]
    assert used["caught"] == used["slides_right"] == used["lines_right"] == used["total"] > 0
    assert used["only_inside_a_formula_caught"] == used["only_inside_a_formula"] > 0
    assert proof["renamed_names_no_slide_depends_on"]["quiet"] == proof["renamed_names_no_slide_depends_on"]["total"]
    assert proof["harmless_changes"]["quiet"] == proof["harmless_changes"]["total"]
    assert proof["things_it_cannot_read"]["not_checked"] == proof["things_it_cannot_read"]["total"]
    # The slides the tool reads from the scripts are exactly the slides the deck builder registers.
    built = {(s["deck"], s["number"], s["title"]) for s in shared.registered_slides()}
    read = {(s.deck, s.number, s.title) for s in read_reports(ROOT / "reports", "reports").slides}
    assert read == built and len(built) == proof["scripts"]["slides"]


def test_the_proof_fails_when_the_check_cannot_see_inside_formulas(monkeypatch):
    """The proof does not use the check's own model reader, so if the check dropped every formula the proof says so."""
    sample = prove_check.run_proof(only=SAMPLE)
    assert sample["all_ok"] is True and sample["renamed_names_slides_depend_on"]["total"] == len(SAMPLE)

    real = check_module.load_model

    def without_formulas(*args, **kwargs):
        model = real(*args, **kwargs)
        for table in model.tables.values():
            table.measures = {k: dataclasses.replace(m, expression="") for k, m in table.measures.items()}
            table.columns = {k: dataclasses.replace(c, expression=None) for k, c in table.columns.items()}
        return model

    monkeypatch.setattr(check_module, "load_model", without_formulas)
    broken = prove_check.run_proof(only=SAMPLE)
    used = broken["renamed_names_slides_depend_on"]
    assert broken["all_ok"] is False and used["caught"] < used["total"] == len(SAMPLE)


def test_the_proof_fails_when_the_check_cannot_follow_calls_between_files(monkeypatch):
    """A name that one slide reaches only through a query in shared.py is the proof's test of the call graph."""
    monkeypatch.setattr(pyscan_module, "_edges", lambda *args, **kwargs: set())
    broken = prove_check.run_proof(only=SAMPLE)
    used = broken["renamed_names_slides_depend_on"]
    assert broken["all_ok"] is False and used["slides_right"] < used["total"] == len(SAMPLE)


def test_readme_matches_the_proof_the_demo_output_and_the_commands():
    """Every number in the README table comes from proof.json, the caught-rename block is the real output, and the commands exist."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    proof = json.loads((ROOT / "artifacts" / "proof.json").read_text(encoding="utf-8"))
    assert _between(readme, "<!-- results:start -->", "<!-- results:end -->").strip() == prove_check.results_markdown(proof)
    # The README says how many names the proof renamed, from proof.json, and starts its limits with one plain sentence.
    tried = proof["renamed_names_slides_depend_on"]["total"] + proof["renamed_names_no_slide_depends_on"]["total"]
    assert f"renames {tried} of the {sum(proof['model'].values())} names in the model" in readme
    assert "renames every" not in readme and "only a measure's formula" not in readme
    limits = readme.split("## What it can't do", 1)[1].lstrip()
    assert limits.startswith("It reads a small, plain subset of Python and DAX, and clever code can still get past it.")
    shown = re.search(r"<!-- demo:start -->\s*```text\n(.*?)\n```\s*<!-- demo:end -->", readme, re.S).group(1)
    assert shown == prove_check.demo_output().rstrip("\n")
    commands = [line.strip() for line in re.search(r"```bash\n(.*?)```", readme, re.S).group(1).splitlines() if line.strip()]
    assert commands and not any(line.startswith("#") for line in commands)
    for line in commands:
        words = line.split()
        if words[0] == "python" and words[1] == "-m":
            assert (ROOT / words[2] / "__main__.py").is_file(), line
        elif words[0] == "python":
            assert (ROOT / words[1]).is_file(), line
    assert "Python 3.11 or later" in readme
    # The README names the slide that reaches a name only through a query in the shared helper file, and the name. Both must be right.
    holders = [q for q in read_reports(ROOT / "reports", "reports").queries if "[Avg Visit Minutes]" in q.dax]
    assert [(q.file, [(s.deck, s.number) for s in q.slides]) for q in holders] == [("reports/shared.py", [("Field Visit Review", 1)])]
    assert "One slide (Field Visit Review, slide 1) reaches `[Avg Visit Minutes]` only through a query in the shared helper file" in readme
    assert "a likely new name when there is one" in readme
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "permissions:\n  contents: read" in ci and "ubuntu-latest" in ci and "secret" not in ci.lower()
    assert all(re.fullmatch(r"actions/[\w-]+@v\d+", use) for use in re.findall(r"uses: (\S+)", ci))
    # The tests run on the committed files first. Only then is anything rebuilt, and the rebuilt files must equal the committed ones.
    steps = re.findall(r"run: (.+)", ci)
    assert steps.index("python -m pytest") < min(steps.index(s) for s in steps if s.startswith(("python data/", "python reports/", "python prove_check")))
    assert steps.index("python prove_check.py") < steps.index("git diff --exit-code -- data artifacts docs")


def test_lookup_page_is_current_and_the_repo_holds_no_personal_details():
    """docs/index.html is what the tool writes today, makes no outside request, and no file or picture carries a path or an address."""
    result = run(ROOT / "model", ROOT / "reports", "model", "reports")
    assert result.exit_code == 0
    page = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert page == render_page(page_data(result))
    assert not re.search(r"https?:|@import|url\(|src=|<link", page)
    user_path = re.compile(r"[A-Za-z]:\\Users\\|" + "/" + "Users" + "/|" + "/" + "home" + "/")
    address = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
    for path in ROOT.rglob("*"):
        if path.is_file() and not SKIPPED_FOLDERS & set(path.relative_to(ROOT).parts) and path.suffix != ".png":
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert not user_path.search(text) and not address.search(text), path.name
    png = (ROOT / "docs" / "img" / "lookup-page.png").read_bytes()
    kinds, at = set(), 8
    while at < len(png):
        length, kind = struct.unpack(">I4s", png[at:at + 8])
        kinds.add(kind.decode())
        at += 12 + length
    assert kinds <= {"IHDR", "IDAT", "IEND", "PLTE", "sRGB", "gAMA", "pHYs"}
