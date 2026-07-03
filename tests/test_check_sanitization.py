"""Unit tests for the public-repo sanitization gate (``scripts/check_sanitization.py``).

This test file is path-allowlisted inside the gate itself (it deliberately
contains ``/Users/`` and Tailscale/LAN literals as detection fixtures), so the
gate never scans it. That is why the fixtures below can be written as plain
literals rather than obfuscated concatenations.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

# scripts/ is not an importable package; load the gate module by file path.
_REPO_ROOT = Path(__file__).resolve().parents[1]
_GATE_PATH = _REPO_ROOT / "scripts" / "check_sanitization.py"
_spec = importlib.util.spec_from_file_location("check_sanitization", _GATE_PATH)
assert _spec is not None and _spec.loader is not None
check_sanitization = importlib.util.module_from_spec(_spec)
sys.modules["check_sanitization"] = check_sanitization
_spec.loader.exec_module(check_sanitization)


@pytest.mark.unit
@pytest.mark.parametrize(
    "leaky_line",
    [
        "path = /Users/jonah/Code/omni_home",
        "vol = /Volumes/ExternalDrive/data",
        "endpoint: http://100.109.203.94:8000/v1/chat/completions",
        "other_tail: 100.99.174.19",
        "broker: 192.168.86.201:9092",
        "run: ssh jonah@192.168.86.201",
    ],
)
def test_detects_each_leak_class(leaky_line: str) -> None:
    """Every forbidden pattern class is flagged."""
    errors = check_sanitization.scan_text(leaky_line, label="fixture")
    assert errors, f"expected a finding for: {leaky_line!r}"


@pytest.mark.unit
@pytest.mark.parametrize(
    "clean_line",
    [
        "progress = 100.0",  # not a 4-octet address
        "version = 0.46.201",  # not an IP octet
        "url: http://localhost:11434/v1/chat/completions",
        "public: https://api.z.ai/api/coding/paas/v4/chat/completions",
        "tailnet_placeholder: http://<tailscale-host>:8000",  # placeholder, no literal IP
    ],
)
def test_benign_lines_do_not_false_positive(clean_line: str) -> None:
    """Values that superficially resemble a leak must not false-positive."""
    assert not check_sanitization.scan_text(clean_line, label="fixture")


@pytest.mark.unit
def test_line_marker_suppresses_finding() -> None:
    """A line carrying ``# sanitize-ok`` is skipped."""
    line = "example_host = 100.109.203.94  # sanitize-ok"
    assert not check_sanitization.scan_text(line, label="fixture")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("rel_path", "expected"),
    [
        ("scripts/check_sanitization.py", True),
        ("tests/test_check_sanitization.py", True),
        ("src/steel_onslaught/llm/providers.local.yaml", True),
        ("src/steel_onslaught/llm/providers.local.yaml.example", True),
        ("src/steel_onslaught/llm/providers.yaml", False),
        ("pyproject.toml", False),
        ("uv.lock", False),
    ],
)
def test_path_allowlist(rel_path: str, expected: bool) -> None:
    """Only the self-referential gate files and the local-overlay files are exempt."""
    assert check_sanitization.is_path_allowlisted(rel_path) is expected


@pytest.mark.unit
def test_repo_tree_is_clean(monkeypatch: pytest.MonkeyPatch) -> None:
    """The full tracked tree passes the gate (regression lock on the leak fix)."""
    monkeypatch.chdir(_REPO_ROOT)
    assert check_sanitization.main(["--all"]) == 0
