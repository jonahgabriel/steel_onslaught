"""Check Steel's node layout and keep direct I/O imports out of pure nodes."""

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
_NODES = Path(__file__).parents[2] / "src" / "steel_onslaught" / "nodes"
_ROLES = {"models": "model", "handlers": "handler", "enums": "enum", "protocols": "protocol"}
_EXTERNAL = frozenset(
    "examples httpx omnibase_infra omnimarket os random requests secrets socket sqlite3 "
    "subprocess time".split()
)


def _check_module(path: Path, source: str, *, pure: bool) -> None:
    tree = ast.parse(source, filename=str(path))
    role = next((_ROLES[p.name] for p in path.parents if p.name in _ROLES), None)
    if role and not path.name.startswith("_"):
        assert path.name.startswith(f"{role}_steel_"), f"Wrong filename: {path}"
        public = [
            n.name for n in tree.body if isinstance(n, ast.ClassDef) and not n.name.startswith("_")
        ]
        prefix = role.title() + "Steel"
        assert public and all(name.startswith(prefix) for name in public), (path, prefix, public)
    if pure:
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.partition(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                roots.add(node.module.partition(".")[0])
        assert not roots & _EXTERNAL, (path, sorted(roots & _EXTERNAL))


def test_steel_node_conventions() -> None:
    nodes = [d for d in _NODES.iterdir() if d.is_dir() and not d.name.startswith(("_", "."))]
    assert nodes, _NODES
    for node in nodes:
        assert re.fullmatch(
            r"node_steel_[a-z0-9_]+_(compute|effect|orchestrator|reducer)", node.name
        )
        pure = node.name.endswith(("_compute", "_reducer"))
        assert any((node / "handlers").glob("handler_steel_*.py")), node
        for path in node.rglob("*.py"):
            _check_module(path.relative_to(node), path.read_text(encoding="utf-8"), pure=pure)


def test_guard_catches_misnamed_extensions_and_aliased_imports() -> None:
    model = Path("models/model_steel_order.py")
    good = "class ModelSteelOrder(ModelEnvelope): pass"
    _check_module(model, good, pure=True)
    with pytest.raises(AssertionError, match="filename"):
        _check_module(Path("models/order.py"), good, pure=True)
    with pytest.raises(AssertionError, match="ModelSteel"):
        _check_module(model, "class Order(ModelEnvelope): pass", pure=True)
    for source in ("import typing, sqlite3 as db", "from sqlite3 import connect as start"):
        with pytest.raises(AssertionError, match="sqlite3"):
            _check_module(Path("__init__.py"), source, pure=True)
        _check_module(Path("__init__.py"), source, pure=False)
