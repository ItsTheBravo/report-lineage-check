"""The command line: python -m lineage_check [--model model] [--reports reports] [--page docs/index.html]

Exit codes: 0 PASS, 1 FAIL (a name is missing), 2 NOT CHECKED (something could not be read, or there is no model).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .check import run
from .export import page_data
from .page import render_page
from .render import render


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m lineage_check",
        description="Check that every table, column and measure the report scripts ask for is in the model, "
                    "and say which slides break when one is not.",
        epilog="Exit codes: 0 PASS, 1 FAIL (a name is missing), 2 NOT CHECKED (something could not be read, or no model).")
    parser.add_argument("--model", default="model", help="folder of TMDL files (default: model)")
    parser.add_argument("--reports", default="reports", help="folder of report scripts (default: reports)")
    parser.add_argument("--page", metavar="FILE", help="also write the lookup page to FILE (only when the check passes)")
    args = parser.parse_args(argv)
    result = run(args.model, args.reports)
    sys.stdout.write(render(result))
    if args.page:
        if result.exit_code == 0:
            target = Path(args.page)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(render_page(page_data(result)))
            sys.stdout.write(f"Wrote the lookup page to {args.page}\n")
        else:
            sys.stdout.write("The lookup page was not written, because the check did not pass.\n")
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
