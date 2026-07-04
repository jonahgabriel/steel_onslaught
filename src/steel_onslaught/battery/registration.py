"""Experiment pre-registration guard (battery-statsig design §2).

"Amending an experiment is a new contract id or revision, never an edit to a
contract with completed cells against it." This module makes that mechanical:
the first battery invocation records the contract's content hash in the shared
ledger file (``experiment_registrations``, migration 0004 — same
table-in-the-ledger-file pattern as ``leaderboard_entries``); every later
invocation must present a contract with the SAME hash once any match has been
recorded for the experiment. A hash drift with zero recorded matches merely
re-registers (the contract was still a draft); a drift with recorded matches
is refused loudly.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from steel_onslaught.contracts.experiment import (
    ModelSOBatteryExperiment,
    experiment_content_hash,
)

_CREATE_SQL = """
CREATE TABLE IF NOT EXISTS experiment_registrations (
    experiment_id TEXT PRIMARY KEY,
    content_hash  TEXT NOT NULL,
    registered_at TEXT NOT NULL
)
"""

_SELECT_SQL = "SELECT content_hash FROM experiment_registrations WHERE experiment_id = ?"

_UPSERT_SQL = """
INSERT INTO experiment_registrations (experiment_id, content_hash, registered_at)
VALUES (?, ?, ?)
ON CONFLICT(experiment_id) DO UPDATE SET
    content_hash = excluded.content_hash,
    registered_at = excluded.registered_at
"""

# substr-equality prefix probe: exact, no LIKE wildcards (experiment ids may
# contain '_', which LIKE would treat as a single-char wildcard).
_ANY_RECORDED_MATCH_SQL = """
SELECT EXISTS(SELECT 1 FROM events WHERE substr(match_id, 1, ?) = ?)
"""


class ExperimentAmendedError(ValueError):
    """The presented contract's content hash differs from the registered one
    while recorded matches exist — pre-registration forbids the edit."""


def register_or_verify_experiment(ledger_path: Path, experiment: ModelSOBatteryExperiment) -> str:
    """Register *experiment* against the shared ledger, or verify it unamended.

    Returns the contract's content hash. Raises
    :class:`ExperimentAmendedError` when the hash drifted after any match was
    recorded for this experiment id.
    """
    content_hash = experiment_content_hash(experiment)
    conn = sqlite3.connect(ledger_path)
    try:
        conn.execute(_CREATE_SQL)
        row = conn.execute(_SELECT_SQL, (experiment.experiment_id,)).fetchone()
        if row is not None and str(row[0]) == content_hash:
            return content_hash
        if row is not None and _has_recorded_matches(conn, experiment.experiment_id):
            raise ExperimentAmendedError(
                f"experiment {experiment.experiment_id!r} was registered with content hash "
                f"{row[0]} but the presented contract hashes to {content_hash}, and matches "
                "are already recorded against it. An experiment with completed cells is a "
                "fact of the past — register the amended design under a NEW experiment id "
                "or revision instead of editing this one."
            )
        conn.execute(
            _UPSERT_SQL,
            (experiment.experiment_id, content_hash, datetime.now(UTC).isoformat()),
        )
        conn.commit()
        return content_hash
    finally:
        conn.close()


def _has_recorded_matches(conn: sqlite3.Connection, experiment_id: str) -> bool:
    """True when ANY event row exists for this experiment's cell match ids."""
    prefix = f"match.{experiment_id}."
    table = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='events'"
    ).fetchone()
    if table is None:
        return False
    row = conn.execute(_ANY_RECORDED_MATCH_SQL, (len(prefix), prefix)).fetchone()
    return bool(row[0])


__all__ = ["ExperimentAmendedError", "register_or_verify_experiment"]
