"""SQLiteLedger transactional cell mode + event-type-filtered match ids (W-D)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest

from steel_onslaught.events.envelope import (
    ModelSOEventEnvelope,
    ModelSOEventSubject,
    SOEventType,
    make_event,
)
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger

pytestmark = pytest.mark.unit


def _event(match_id: str, tick: int, event_type: SOEventType) -> ModelSOEventEnvelope:
    return make_event(
        match_id=match_id,
        tick=tick,
        sequence_in_tick=0,
        event_type=event_type,
        producer_node="node.test.ledger",
        subject=ModelSOEventSubject(mech_id="*", player_id="*"),
        payload={},
        correlation_id=uuid4(),
    )


def _committed_row_count(path: Path) -> int:
    # A SEPARATE connection sees only committed rows.
    conn = sqlite3.connect(path)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0])
    finally:
        conn.close()


class TestAutocommitFalse:
    def test_appends_invisible_until_commit(self, tmp_path: Path) -> None:
        path = tmp_path / "ledger.sqlite3"
        ledger = SQLiteLedger(path, autocommit=False)
        ledger.append(_event("match.t.cell", 0, SOEventType.MATCH_STARTED))
        assert _committed_row_count(path) == 0  # still in the open transaction
        ledger.commit()
        assert _committed_row_count(path) == 1

    def test_rollback_discards_partial_cell(self, tmp_path: Path) -> None:
        path = tmp_path / "ledger.sqlite3"
        ledger = SQLiteLedger(path, autocommit=False)
        ledger.append(_event("match.t.cell", 0, SOEventType.MATCH_STARTED))
        ledger.append(_event("match.t.cell", 1, SOEventType.MATCH_TICK))
        ledger.rollback()
        assert _committed_row_count(path) == 0
        # The cell can then re-run under the SAME deterministic match_id
        # without tripping the (match_id, tick, sequence) uniqueness constraint.
        ledger.append(_event("match.t.cell", 0, SOEventType.MATCH_STARTED))
        ledger.commit()
        assert _committed_row_count(path) == 1

    def test_same_connection_reads_uncommitted(self, tmp_path: Path) -> None:
        # The scoring reducer's replay-validity gate reads the ledger mid-cell
        # through the SAME instance; it must see the in-flight events.
        path = tmp_path / "ledger.sqlite3"
        ledger = SQLiteLedger(path, autocommit=False)
        ledger.append(_event("match.t.cell", 0, SOEventType.MATCH_STARTED))
        assert len(list(ledger.read_all("match.t.cell"))) == 1
        ledger.rollback()

    def test_default_mode_commits_per_append(self, tmp_path: Path) -> None:
        path = tmp_path / "ledger.sqlite3"
        ledger = SQLiteLedger(path)
        ledger.append(_event("match.t.cell", 0, SOEventType.MATCH_STARTED))
        assert _committed_row_count(path) == 1


class TestReadMatchIdsFilter:
    def test_filters_by_event_type(self, tmp_path: Path) -> None:
        ledger = SQLiteLedger(tmp_path / "ledger.sqlite3")
        ledger.append(_event("match.scored", 0, SOEventType.MATCH_STARTED))
        ledger.append(_event("match.scored", 5, SOEventType.MATCH_SCORED))
        ledger.append(_event("match.interrupted", 0, SOEventType.MATCH_STARTED))

        assert ledger.read_match_ids() == ["match.interrupted", "match.scored"]
        assert ledger.read_match_ids(event_type=SOEventType.MATCH_SCORED) == ["match.scored"]
