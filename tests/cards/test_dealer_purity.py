"""Purity contract for DealerCompute — extends the fold purity scan to cards/.

The design mandates that the purity source-scan / AST tests extend to
``cards/``: the dealer must be a pure function of ``(seed, tick, seat,
deck_state)`` with no wall-clock, no global randomness, and no I/O. The only
randomness source is the injected ``random.Random`` (seeded from ``MatchRng``);
the module never touches the global ``random`` module functions.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from steel_onslaught.cards.dealer import DealerCompute

_SOURCE_PATH = Path(inspect.getsourcefile(DealerCompute))  # type: ignore[arg-type]


def _source() -> str:
    return _SOURCE_PATH.read_text(encoding="utf-8")


@pytest.mark.unit
def test_dealer_module_does_not_import_io() -> None:
    """The dealer module must not import I/O libraries."""
    source = _source()
    forbidden = ["requests", "httpx", "aiohttp", "sqlite3", "psycopg", "asyncpg", "yaml"]
    found = [mod for mod in forbidden if f"import {mod}" in source or f"from {mod}" in source]
    assert not found, f"dealer module imports I/O libraries: {found}"


@pytest.mark.unit
def test_dealer_does_no_file_io() -> None:
    """No ``open(...)`` file access anywhere in the dealer."""
    for node in ast.walk(ast.parse(_source())):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "open", "dealer must not open files"


@pytest.mark.unit
def test_dealer_does_not_use_global_random_or_clock() -> None:
    """No global ``random.*`` calls, no clock, no fresh-id generation.

    Seeded randomness must come from the injected ``random.Random`` instance
    (an ``ast.Name`` like ``rng``/``reshuffle_rng``), never the global
    ``random`` module (``random.random`` / ``random.shuffle`` / …).
    """
    tree = ast.parse(_source())
    forbidden: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            func = node.func
            # random.<x>() — global module use (rng.<x>() is fine: value is a param Name "rng").
            if isinstance(func.value, ast.Name) and func.value.id == "random":
                forbidden.append(f"random.{func.attr}")
            # datetime.now(), time.time()/monotonic()
            if func.attr == "now":
                forbidden.append("datetime.now")
            if isinstance(func.value, ast.Name) and func.value.id == "time":
                forbidden.append(f"time.{func.attr}")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in {"uuid4", "uuid1", "ulid"}:
                forbidden.append(node.func.id)
    assert not forbidden, f"dealer uses non-deterministic surfaces: {forbidden}"


@pytest.mark.unit
def test_dealer_module_does_not_import_whole_random_module() -> None:
    """Only ``from random import Random`` (the seeded class) is allowed."""
    tree = ast.parse(_source())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name != "random", "dealer must not `import random` (global state)"
