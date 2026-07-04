"""Purity contract for the register-execution reducer — extends the cards/ scan.

The design mandates the purity source-scan / AST tests extend to ``cards/``: the
register reducer must be a pure, deterministic fold with no wall-clock, no global
randomness, and no I/O (mirrors ``test_dealer_purity`` for ``DealerCompute``).
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from steel_onslaught.cards import registers

_SOURCE_PATH = Path(inspect.getsourcefile(registers))  # type: ignore[arg-type]


def _source() -> str:
    return _SOURCE_PATH.read_text(encoding="utf-8")


@pytest.mark.unit
def test_register_reducer_does_not_import_io() -> None:
    source = _source()
    forbidden = ["requests", "httpx", "aiohttp", "sqlite3", "psycopg", "asyncpg", "yaml", "random"]
    found = [mod for mod in forbidden if f"import {mod}" in source or f"from {mod}" in source]
    assert not found, f"register reducer imports I/O / randomness libraries: {found}"


@pytest.mark.unit
def test_register_reducer_does_no_file_io() -> None:
    for node in ast.walk(ast.parse(_source())):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "open", "register reducer must not open files"


@pytest.mark.unit
def test_register_reducer_uses_no_clock_or_global_random_or_ids() -> None:
    tree = ast.parse(_source())
    forbidden: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            func = node.func
            if isinstance(func.value, ast.Name) and func.value.id == "random":
                forbidden.append(f"random.{func.attr}")
            if func.attr == "now":
                forbidden.append("datetime.now")
            if isinstance(func.value, ast.Name) and func.value.id == "time":
                forbidden.append(f"time.{func.attr}")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in {"uuid4", "uuid1", "ulid"}:
                forbidden.append(node.func.id)
    assert not forbidden, f"register reducer uses non-deterministic surfaces: {forbidden}"
