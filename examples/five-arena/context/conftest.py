"""Make the sibling five-arena scripts importable when running only these tests."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
