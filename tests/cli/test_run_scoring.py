"""`so run` scoring + leaderboard wiring regressions.

Two established findings, both proven from the recorded-match (ledger) path:

Finding 1 — ``so run`` never wired the scoring reducer / leaderboard projection
onto its bus, so ``leaderboard_entries`` was empty in every ledger a live run
produced. A recorded match must materialise exactly one leaderboard row.

Finding 2 — a recorded ledger held a MALFORMED second ``MATCH_SCORED`` event
(the lifecycle reducer's skinny draw-backstop) whose per-player score blocks
lacked ``damage_dealt`` and whose top level lacked ``match_id`` / the flattened
leaderboard keys — the strict frontend replay parser rightly rejected it. The
scoring reducer is now the sole ``MATCH_SCORED`` emitter, so every recorded
``MATCH_SCORED`` is schema-complete (validates ``ModelSOMatchScoredPayload``).

The two shipped example loadouts fight to a draw at the tick bound, which is
exactly the branch that used to fire the malformed backstop — so one recorded
draw exercises both findings.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest
from click.testing import CliRunner

from steel_onslaught.cli.main import main
from steel_onslaught.events.envelope import SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.reducers.scoring import ModelSOMatchScoredPayload

LOADOUT_A = "contracts_data/loadouts/example_aggressive_light.yaml"
LOADOUT_B = "contracts_data/loadouts/example_predictive_heavy.yaml"


def _run_with_ledger(ledger: Path, *, seed: int = 12345, max_ticks: int = 10) -> str:
    """Run one recorded match; return its match_id (parsed from stderr)."""
    result = CliRunner().invoke(
        main,
        [
            "run",
            "--loadout-a",
            LOADOUT_A,
            "--loadout-b",
            LOADOUT_B,
            "--seed",
            str(seed),
            "--max-ticks",
            str(max_ticks),
            "--ledger-path",
            str(ledger),
        ],
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    match = re.search(r"^match_id: (\S+)$", result.stderr, flags=re.MULTILINE)
    assert match is not None, f"match_id line missing from stderr: {result.stderr!r}"
    return match.group(1)


@pytest.mark.integration
def test_run_with_ledger_populates_leaderboard_entries(tmp_path: Path) -> None:
    """Finding 1: a recorded ``so run`` materialises a leaderboard_entries row."""
    ledger = tmp_path / "ledger.sqlite"
    match_id = _run_with_ledger(ledger)

    conn = sqlite3.connect(ledger)
    try:
        table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='leaderboard_entries'"
        ).fetchone()
        assert table is not None, "leaderboard_entries table was never created by `so run`"
        rows = conn.execute("SELECT match_id, is_draw FROM leaderboard_entries").fetchall()
    finally:
        conn.close()

    assert len(rows) == 1, f"expected exactly one leaderboard row, got {rows!r}"
    assert rows[0][0] == match_id
    # The two example loadouts draw at the tick bound: the row is recorded with
    # is_draw=1 (top_n rankings exclude it, but the projection still materialises).
    assert rows[0][1] == 1


@pytest.mark.integration
def test_recorded_match_scored_events_are_all_schema_complete(tmp_path: Path) -> None:
    """Finding 2: the recorded ledger holds exactly one, schema-complete MATCH_SCORED.

    Before the fix a second, malformed MATCH_SCORED (the lifecycle draw-backstop,
    missing ``damage_dealt``) was appended right after the scoring reducer's full
    payload. Now the scoring reducer is the sole emitter, so every MATCH_SCORED
    validates the full ``ModelSOMatchScoredPayload`` contract.
    """
    ledger_path = tmp_path / "ledger.sqlite"
    match_id = _run_with_ledger(ledger_path)

    ledger = SQLiteLedger(ledger_path)
    scored = [
        event for event in ledger.read_all(match_id) if event.event_type is SOEventType.MATCH_SCORED
    ]

    assert len(scored) == 1, (
        "expected exactly one MATCH_SCORED per recorded match "
        f"(the malformed lifecycle backstop must be gone), got {len(scored)}"
    )
    # Raises ValidationError if any required field (e.g. per-player damage_dealt,
    # match_id, the flattened winner_/loser_ keys) is missing.
    payload = ModelSOMatchScoredPayload.model_validate(scored[0].payload)
    assert payload.match_id == match_id
    for player_score in payload.scores.values():
        assert player_score.damage_dealt >= 0  # the field the backstop omitted
