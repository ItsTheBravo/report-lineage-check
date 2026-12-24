"""Tests for the command: python -m lineage_check, its exit codes and its --page option.

Each test runs the real command in a new process from the repo root, the way a user would.
"""
from __future__ import annotations

import html
import os
import shutil
import subprocess
import sys
from pathlib import Path

from lineage_check.pyscan import read_reports

ROOT = Path(__file__).resolve().parents[1]
# Built from pieces so the repo's text scanner does not mistake this word for a path on a computer.
HOME_WORD = "Us" + "ers"


def run_cli(*args: str) -> tuple[int, str]:
    """Run python -m lineage_check from the repo root. Returns the exit code and all the text it printed."""
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run(
        [sys.executable, "-B", "-m", "lineage_check", *args],
        cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    return done.returncode, done.stdout + done.stderr


def model_with_renamed_column(tmp_path: Path) -> Path:
    """Copy the real model and rename one column the scripts use: 'Shop Name' becomes 'Store Name'."""
    folder = tmp_path / "model"
    shutil.copytree(ROOT / "model", folder)
    shops = folder / "tables" / "Shops.tmdl"
    text = shops.read_text(encoding="utf-8")
    assert "column 'Shop Name'" in text
    shops.write_text(text.replace("column 'Shop Name'", "column 'Store Name'"), encoding="utf-8", newline="\n")
    return folder


def reports_with_unreadable_query(tmp_path: Path) -> tuple[Path, str]:
    """Copy the real scripts and add a query whose table is a parameter. Returns the copy and the file:line of the query."""
    folder = tmp_path / "reports"
    shutil.copytree(ROOT / "reports", folder, ignore=shutil.ignore_patterns("__pycache__"))
    script = folder / "weekly_sales.py"
    text = script.read_text(encoding="utf-8") + '\n\ndef extra(table):\n    return run_dax("extra", f"EVALUATE {table}")\n'
    script.write_text(text, encoding="utf-8", newline="\n")
    line = text[: text.index('return run_dax("extra"')].count("\n") + 1
    return folder, f"reports/weekly_sales.py:{line}"


def assert_no_paths(output: str, *folders: Path) -> None:
    """The command prints names such as model/tables/Shops.tmdl, never a path on this computer."""
    for folder in (ROOT, *folders):
        assert str(folder) not in output and folder.as_posix() not in output
    assert HOME_WORD not in output


def test_exit_codes_for_pass_fail_not_checked_and_both_at_once(tmp_path):
    """The command exits 0 for the real repo, 1 for a missing name, 2 when it cannot check, and 1 when both happen."""
    code, out = run_cli("--model", "model", "--reports", "reports")
    assert code == 0 and "PASS" in out
    assert_no_paths(out, tmp_path)

    model = model_with_renamed_column(tmp_path)
    code, out = run_cli("--model", str(model), "--reports", "reports")
    assert code == 1
    assert "FAIL" in out and "Missing column" in out and "Shop Name" in out and "Slides affected (" in out
    assert_no_paths(out, tmp_path)

    code, out = run_cli("--model", str(tmp_path / "no_such_model"), "--reports", "reports")
    assert code == 2 and "NOT CHECKED" in out and "not a pass" in out
    assert_no_paths(out, tmp_path)

    reports, where = reports_with_unreadable_query(tmp_path)
    code, out = run_cli("--model", "model", "--reports", str(reports))
    assert code == 2 and "NOT CHECKED" in out and where in out  # it names the file and the line
    assert_no_paths(out, tmp_path)

    code, out = run_cli("--model", str(model), "--reports", str(reports))
    assert code == 1 and "Missing column" in out and where in out  # FAIL wins, and the unreadable part is still listed
    assert out.rstrip().endswith("Result: FAIL (exit code 1)")
    assert_no_paths(out, tmp_path)


def test_page_is_written_only_when_the_check_passes(tmp_path):
    """--page writes the lookup page when the check passes, and writes nothing and says so when it fails."""
    page = tmp_path / "index.html"
    code, out = run_cli("--model", "model", "--reports", "reports", "--page", str(page))
    assert code == 0 and page.is_file() and page.stat().st_size > 0
    text = page.read_text(encoding="utf-8")
    assert text.startswith("<!DOCTYPE html>")
    titles = [slide.title for slide in read_reports(ROOT / "reports", "reports").slides]
    assert titles and all(html.escape(title, quote=False) in text for title in titles)

    failed = tmp_path / "failed.html"
    code, out = run_cli("--model", str(model_with_renamed_column(tmp_path)), "--reports", "reports", "--page", str(failed))
    assert code == 1 and not failed.exists()
    assert "not written" in out
