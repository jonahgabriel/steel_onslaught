"""Tamper-guard + schema tests for in-repo evidence tickets (``evidence/SO-*.md``).

Design: ``docs/plans/2026-07-03-evidence-tickets-design.md`` §3b/§3c/§4.

Two guarantees, both riding patterns already live in this repo:

1. **Schema validity** — every evidence file parses into the pinned schema
   (delegates to ``scripts/check_evidence_schema.py``, the same logic the
   ``evidence-schema`` CI job runs). Duplicated into ``python-test`` on purpose:
   a schema regression fails the main suite too, not only the dedicated job.

2. **Tamper lock** — a CLOSED ticket (``PASS``/``FAILED``) that already existed
   at the merge-base must show ZERO diff vs the merge-base blob. This is the
   generalization of ``test_learn_e2e.test_proof_of_life_file_untouched_vs_merge_base``
   from one pinned file to every closed evidence file.

   Generalization detail (beyond the literal PoL pattern): a closed ticket that
   is NEWLY INTRODUCED in this branch (absent at the merge-base) is exempt — it
   is being authored this round, which is legitimate. Once merged to ``main`` it
   exists at every future merge-base, so it is frozen from then on. The only
   window in which a closed ticket may change is the PR that introduces it;
   after that, any edit fails this test exactly as a PoL-file edit does. A closed
   ticket that needs revision gets a NEW SO-NNNN that supersedes it (§3b) — never
   a silent amend.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

_REPO_ROOT = Path(__file__).resolve().parents[1]
_EVIDENCE_DIR = _REPO_ROOT / "evidence"


def _load_validator() -> object:
    path = _REPO_ROOT / "scripts" / "check_evidence_schema.py"
    spec = importlib.util.spec_from_file_location("check_evidence_schema", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_evidence_schema"] = module
    spec.loader.exec_module(module)
    return module


def _evidence_files() -> list[Path]:
    return sorted(_EVIDENCE_DIR.glob("SO-*.md"))


def _status_at_head(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return "OPEN"
    _, _, rest = text.partition("---\n")
    front, _, _ = rest.partition("\n---")
    data = yaml.safe_load(front)
    if isinstance(data, dict):
        return str(data.get("status", "OPEN"))
    return "OPEN"


def _merge_base() -> str:
    for ref in ("origin/main", "main"):
        probe = subprocess.run(
            ["git", "merge-base", "HEAD", ref],
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0 and probe.stdout.strip():
            return probe.stdout.strip()
    return ""


@pytest.mark.integration
def test_all_evidence_tickets_schema_valid() -> None:
    """Every evidence ticket conforms to the pinned schema."""
    validator = _load_validator()
    files = _evidence_files()
    assert files, "no evidence tickets found — bootstrap must file SO-0001+"
    errors: list[str] = []
    for path in files:
        errors.extend(validator.validate_ticket(path))  # type: ignore[attr-defined]
    assert not errors, "evidence schema violations:\n" + "\n".join(errors)


@pytest.mark.integration
@pytest.mark.parametrize(
    "ticket_path",
    _evidence_files(),
    ids=lambda p: p.name,
)
def test_closed_ticket_untouched_vs_merge_base(ticket_path: Path) -> None:
    """A closed ticket that existed at the merge-base has zero diff (tamper lock)."""
    status = _status_at_head(ticket_path)
    if status not in ("PASS", "FAILED"):
        pytest.skip(f"{ticket_path.name} is {status} (OPEN tickets are mutable)")

    merge_base = _merge_base()
    assert merge_base, "no main/origin/main ref available for the merge-base diff"

    rel = ticket_path.relative_to(_REPO_ROOT).as_posix()

    existed = subprocess.run(
        ["git", "cat-file", "-e", f"{merge_base}:{rel}"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if existed.returncode != 0:
        pytest.skip(f"{ticket_path.name} is newly introduced this round (absent at merge-base)")

    diff = subprocess.run(
        ["git", "diff", "--stat", merge_base, "--", rel],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert diff.stdout.strip() == "", (
        f"closed evidence ticket {rel} diverged from merge-base — closed tickets are "
        f"immutable; supersede with a new SO-NNNN instead:\n{diff.stdout}"
    )
