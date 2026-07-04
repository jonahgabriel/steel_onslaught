"""W-D signature bar: SIGKILL a running battery, resume, prove exactly-once.

A REAL subprocess (no mocks) runs `so battery` against a shared ledger; the
test polls the ledger from a separate read-only connection, SIGKILLs the
process after at least one cell commits, then re-invokes and proves:

- ZERO double-run: every cell's deterministic match_id carries exactly one
  MATCH_STARTED / one terminal MATCH_SCORED, and the pre-kill cells' committed
  event rows are byte-identical (same event_id set) after the resume — the
  resumed run never touched them.
- ZERO silently-dropped cells: the outstanding-set computation re-included
  whatever the kill interrupted; after resume the full pre-registered
  universe is scored.
- CLEAN interruption: the committed ledger never holds a partial cell (the
  in-flight cell's transaction rolled back), so at every observation point
  each present battery match_id already has its MATCH_SCORED.
"""

from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from steel_onslaught.battery.cells import battery_universe
from steel_onslaught.contracts.experiment import ModelSOBatteryExperiment

pytestmark = [pytest.mark.integration, pytest.mark.slow]

_POLL_INTERVAL_S = 0.05
_KILL_DEADLINE_S = 120.0
_RESUME_TIMEOUT_S = 300.0

# Passive draw loadouts (Proof-of-Life precedent): every cell runs the full
# max_ticks bound, so per-cell duration is deterministic and long enough that
# the SIGKILL lands mid-battery.
_EXPERIMENT: dict[str, object] = {
    "experiment_id": "resume_proof",
    "arms": [
        {
            "arm_id": "passive",
            "loadout_a_ref": "proof_red_defensive_passive",
            "loadout_b_ref": "proof_blue_defensive_passive",
        }
    ],
    "seed_battery": {"seed_range_start": 100, "seed_range_count": 12},
    "metrics": ["win_rate_ci"],
    "max_ticks": 150,
}


def _spawn_battery(exp_path: Path, ledger: Path, out: Path) -> subprocess.Popen[bytes]:
    # Real process-level invocation of the installed CLI entry point.
    code = "import sys; from steel_onslaught.cli.main import main; main()"
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            code,
            "battery",
            str(exp_path),
            "--ledger-path",
            str(ledger),
            "--output-dir",
            str(out),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _read_committed(
    ledger: Path, query: str, params: tuple[object, ...] = ()
) -> list[tuple[object, ...]]:
    """Read via a SEPARATE read-only connection: only committed rows are visible."""
    try:
        conn = sqlite3.connect(f"file:{ledger}?mode=ro", uri=True)
    except sqlite3.OperationalError:
        return []  # ledger file not created yet
    try:
        return list(conn.execute(query, params))
    except sqlite3.OperationalError:
        return []  # schema not created yet
    finally:
        conn.close()


def _scored_ids(ledger: Path) -> set[str]:
    rows = _read_committed(
        ledger, "SELECT DISTINCT match_id FROM events WHERE event_type = 'match_scored'"
    )
    return {str(row[0]) for row in rows}


def _present_ids(ledger: Path) -> set[str]:
    rows = _read_committed(
        ledger,
        "SELECT DISTINCT match_id FROM events WHERE match_id LIKE 'match.resume_proof.%'",
    )
    return {str(row[0]) for row in rows}


def _event_ids_of(ledger: Path, match_id: str) -> set[str]:
    rows = _read_committed(ledger, "SELECT event_id FROM events WHERE match_id = ?", (match_id,))
    return {str(row[0]) for row in rows}


def _count_of(ledger: Path, match_id: str, event_type: str) -> int:
    rows = _read_committed(
        ledger,
        "SELECT COUNT(*) FROM events WHERE match_id = ? AND event_type = ?",
        (match_id, event_type),
    )
    return int(str(rows[0][0])) if rows else 0


def test_sigkill_midrun_then_resume_is_exactly_once(tmp_path: Path) -> None:
    exp = ModelSOBatteryExperiment.model_validate(_EXPERIMENT)
    universe_ids = [cell.match_id for cell in battery_universe(exp)]
    exp_path = tmp_path / "resume_proof.yaml"
    exp_path.write_text(
        yaml.safe_dump(exp.model_dump(mode="json"), sort_keys=False), encoding="utf-8"
    )
    ledger = tmp_path / "ledger.sqlite3"
    out = tmp_path / "out"

    # --- Phase 1: start, wait for >=1 committed cell, SIGKILL. -------------
    proc = _spawn_battery(exp_path, ledger, out)
    deadline = time.monotonic() + _KILL_DEADLINE_S
    try:
        while True:
            if proc.poll() is not None:
                pytest.fail(
                    "battery subprocess finished before the kill landed — enlarge "
                    "the battery (this proof needs a mid-run interruption)"
                )
            if len(_scored_ids(ledger)) >= 1:
                break
            if time.monotonic() > deadline:
                pytest.fail("no cell committed within the kill deadline")
            time.sleep(_POLL_INTERVAL_S)
        os.kill(proc.pid, signal.SIGKILL)
    finally:
        if proc.poll() is None and proc.returncode is None:
            proc.wait(timeout=30)
    assert proc.returncode == -signal.SIGKILL

    scored_before = _scored_ids(ledger)
    assert 1 <= len(scored_before) < len(universe_ids), (
        f"kill landed too late: {len(scored_before)}/{len(universe_ids)} scored"
    )
    # CLEAN interruption: no partial cell survived the kill — every battery
    # match_id present in the committed ledger is already terminally scored
    # (the in-flight cell's transaction rolled back to zero rows).
    assert _present_ids(ledger) == scored_before

    pre_kill_event_ids = {mid: _event_ids_of(ledger, mid) for mid in scored_before}

    # --- Phase 2: re-invoke; the outstanding computation resumes. ----------
    resume = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from steel_onslaught.cli.main import main; main()",
            "battery",
            str(exp_path),
            "--ledger-path",
            str(ledger),
            "--output-dir",
            str(out),
        ],
        capture_output=True,
        timeout=_RESUME_TIMEOUT_S,
        check=False,
    )
    assert resume.returncode == 0, resume.stderr.decode()

    # ZERO silently-dropped cells: the whole pre-registered universe scored.
    scored_after = _scored_ids(ledger)
    assert scored_after == set(universe_ids)

    # ZERO double-run: exactly one MATCH_STARTED and one terminal MATCH_SCORED
    # per deterministic match_id...
    for match_id in universe_ids:
        assert _count_of(ledger, match_id, "match_started") == 1, match_id
        assert _count_of(ledger, match_id, "match_scored") == 1, match_id
    # ...and the pre-kill cells' committed rows were never re-touched.
    for match_id, event_ids in pre_kill_event_ids.items():
        assert _event_ids_of(ledger, match_id) == event_ids, match_id

    # The report reflects the completed battery honestly.
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "target_n_reached" in report
    assert f"cells completed: {len(universe_ids)} / {len(universe_ids)}" in report
