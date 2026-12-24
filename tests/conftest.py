"""Test setup: make the repo's folders importable the way the scripts see them."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "reports", ROOT / "data"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
