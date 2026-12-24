"""Build both example decks from the saved answers.

Usage: python reports/build_decks.py [--out out]
Importing the four scripts registers their slides. This file has no queries
and no slides of its own.
"""
from __future__ import annotations

import argparse

from pptx import Presentation

import weekly_sales, product_mix, visit_activity, display_checks  # noqa: F401
from shared import build_all


def main(argv=None) -> int:
    """Build the decks and print one line for each file."""
    parser = argparse.ArgumentParser(description="Build the two example decks.")
    parser.add_argument("--out", default="out", help="folder for the .pptx files (default: out)")
    args = parser.parse_args(argv)
    try:
        paths = build_all(args.out)
    except FileNotFoundError as error:
        print(f"Cannot build the decks: {error}")
        return 1
    for path in paths:
        count = len(Presentation(str(path)).slides)
        print(f"wrote {path.as_posix()} ({count} slides)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
