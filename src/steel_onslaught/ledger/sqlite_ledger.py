"""Append-only SQLite event ledger for Steel Onslaught.

Provides ``SQLiteLedger``, the sole write path for match events.
The public API is intentionally restricted to ``append``, ``read_all``,
and ``read_after`` — there is no ``update``, ``delete``, ``truncate``,
``clear``, or ``reset`` method. Append-only enforcement is duplicated at
the database layer via BEFORE UPDATE / BEFORE DELETE triggers (migration
0001_events.sql) so that even raw SQL connections cannot mutate history.

Canonical replay ordering is ``(tick ASC, sequence_in_tick ASC, event_id ASC)``.
``emitted_at`` is stored as metadata but MUST NOT be used for ordering.

The full ONEX ``ModelEnvelope`` (message_id / correlation_id / causation_id /
emitted_at) is persisted as a JSON column and round-tripped verbatim, so
causation chains survive persistence. The denormalized correlation_id /
causation_id / emitted_at columns are retained as legacy/secondary for
back-compat with existing rows and external SQL consumers.

Transactional cell mode (W-D battery runner): constructing with
``autocommit=False`` defers the commit so a whole match's events land as ONE
transaction, committed at the cell boundary (``commit()``). An interruption
mid-cell (SIGKILL, crash) rolls the open transaction back, leaving ZERO
partial rows — the resumable battery's zero-double-run guarantee rides this
plus the ``(match_id, tick, sequence_in_tick)`` uniqueness constraint. This
does not weaken append-only: ``rollback()`` only discards rows that were never
committed; committed history remains immutable (triggers still enforce it).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.ledger.migrate import run_migrations

_INSERT_SQL = """
INSERT INTO events
    (event_id, match_id, tick, sequence_in_tick, event_type,
     correlation_id, causation_id, producer_node,
     subject_json, payload_json, emitted_at, schema_version,
     envelope_json)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_SELECT_ALL_SQL = """
SELECT event_id, match_id, tick, sequence_in_tick, event_type,
       correlation_id, causation_id, producer_node,
       subject_json, payload_json, emitted_at, schema_version,
       envelope_json
  FROM events
 WHERE match_id = ?
 ORDER BY tick ASC, sequence_in_tick ASC, event_id ASC
"""

_SELECT_AFTER_SQL = """
SELECT event_id, match_id, tick, sequence_in_tick, event_type,
       correlation_id, causation_id, producer_node,
       subject_json, payload_json, emitted_at, schema_version,
       envelope_json
  FROM events
 WHERE match_id = ?
   AND tick > ?
 ORDER BY tick ASC, sequence_in_tick ASC, event_id ASC
"""

_SELECT_MATCH_IDS_SQL = """
SELECT DISTINCT match_id
  FROM events
 ORDER BY match_id ASC
"""

_SELECT_MATCH_IDS_BY_EVENT_TYPE_SQL = """
SELECT DISTINCT match_id
  FROM events
 WHERE event_type = ?
 ORDER BY match_id ASC
"""

_SELECT_ALL_MATCHES_SQL = """
SELECT event_id, match_id, tick, sequence_in_tick, event_type,
       correlation_id, causation_id, producer_node,
       subject_json, payload_json, emitted_at, schema_version,
       envelope_json
  FROM events
 ORDER BY match_id ASC, tick ASC, sequence_in_tick ASC, event_id ASC
"""


def _row_to_envelope(row: tuple[object, ...]) -> ModelSOEventEnvelope:
    (
        event_id,
        match_id,
        tick,
        sequence_in_tick,
        event_type,
        _correlation_id,  # legacy column; superseded by envelope_json
        _causation_id,  # legacy column; superseded by envelope_json
        producer_node,
        subject_json,
        payload_json,
        _emitted_at,  # legacy column; superseded by envelope_json
        schema_version,
        envelope_json,
    ) = row
    subject_data = json.loads(str(subject_json))
    # The canonical ONEX envelope is persisted verbatim in envelope_json;
    # prefer it when present (new rows) and fall back to reconstructing from
    # the legacy columns for rows written before the ONEX migration.
    if envelope_json is not None:
        return ModelSOEventEnvelope.model_validate(
            {
                "event_id": str(event_id),
                "match_id": str(match_id),
                "tick": int(str(tick)),
                "sequence_in_tick": int(str(sequence_in_tick)),
                "producer_node": str(producer_node),
                "subject": subject_data,
                "event_type": str(event_type),
                "payload": json.loads(str(payload_json)),
                "schema_version": str(schema_version),
                "envelope": json.loads(str(envelope_json)),
            }
        )
    # Legacy row (pre-ONEX): reconstruct an envelope from the denormalized columns.
    from datetime import UTC, datetime

    corr = str(_correlation_id) if _correlation_id is not None else None
    caus = str(_causation_id) if _causation_id is not None else None
    emitted = str(_emitted_at) if _emitted_at is not None else datetime.now(UTC).isoformat()
    return ModelSOEventEnvelope.model_validate(
        {
            "event_id": str(event_id),
            "match_id": str(match_id),
            "tick": int(str(tick)),
            "sequence_in_tick": int(str(sequence_in_tick)),
            "producer_node": str(producer_node),
            "subject": subject_data,
            "event_type": str(event_type),
            "payload": json.loads(str(payload_json)),
            "schema_version": str(schema_version),
            "envelope": {
                "message_id": str(event_id),  # best-effort stable id for legacy rows
                "correlation_id": corr if corr is not None else str(match_id),
                "causation_id": caus,
                "entity_id": str(match_id),
                "emitted_at": emitted,
            },
        }
    )


class SQLiteLedger:
    """Append-only SQLite-backed event ledger.

    All writes go through ``append``; there is intentionally no ``update``,
    ``delete``, ``truncate``, ``clear``, or ``reset`` method.  The database
    triggers enforce the same invariant at the SQL layer.
    """

    def __init__(
        self, path: Path, *, autocommit: bool = True, allow_cross_thread: bool = False
    ) -> None:
        self._path = path
        self._autocommit = autocommit
        # ``allow_cross_thread`` opts out of sqlite3's same-thread guard for the
        # live-match lane (`so play-web`): the ledger connection is created on the
        # asyncio thread but every append runs on the match worker thread, with no
        # concurrent access (writes are single-threaded; post-match reads use a
        # fresh connection). Default stays fail-fast (same-thread only).
        self._conn = sqlite3.connect(path, check_same_thread=not allow_cross_thread)
        self._conn.execute("PRAGMA journal_mode=WAL")
        run_migrations(self._conn)

    def append(self, env: ModelSOEventEnvelope) -> None:
        """Insert *env* as a new row.  Raises ``sqlite3.IntegrityError`` on
        duplicate ``event_id`` or duplicate ``(match_id, tick, sequence_in_tick)``.

        With ``autocommit=False`` the insert stays in the open transaction
        until ``commit()`` — the battery runner's per-cell boundary."""
        self._conn.execute(
            _INSERT_SQL,
            (
                env.event_id,
                env.match_id,
                env.tick,
                env.sequence_in_tick,
                env.event_type.value,
                str(env.correlation_id),
                str(env.causation_id) if env.causation_id is not None else None,
                env.producer_node,
                env.subject.model_dump_json(),
                json.dumps(env.payload),
                env.emitted_at,
                env.schema_version,
                env.envelope.model_dump_json(),
            ),
        )
        if self._autocommit:
            self._conn.commit()

    def commit(self) -> None:
        """Commit the open transaction (cell boundary in ``autocommit=False``
        mode; a no-op when nothing is pending)."""
        self._conn.commit()

    def rollback(self) -> None:
        """Discard uncommitted appends (an interrupted battery cell must leave
        no partial rows). Never touches committed history."""
        self._conn.rollback()

    def read_all(self, match_id: str) -> Iterator[ModelSOEventEnvelope]:
        """Yield all events for *match_id* in canonical order
        ``(tick ASC, sequence_in_tick ASC, event_id ASC)``."""
        cursor = self._conn.execute(_SELECT_ALL_SQL, (match_id,))
        for row in cursor:
            yield _row_to_envelope(row)

    def read_after(self, match_id: str, after_tick: int) -> Iterator[ModelSOEventEnvelope]:
        """Yield events for *match_id* with ``tick > after_tick`` in canonical order."""
        cursor = self._conn.execute(_SELECT_AFTER_SQL, (match_id, after_tick))
        for row in cursor:
            yield _row_to_envelope(row)

    def read_match_ids(self, event_type: SOEventType | None = None) -> list[str]:
        """Return every distinct ``match_id`` in the ledger, ascending.

        With *event_type* set, only matches that recorded at least one event of
        that type are returned — e.g. ``SOEventType.MATCH_SCORED`` yields the
        terminally-scored set the battery's outstanding-cell computation gates
        on (a ``MATCH_STARTED`` with no ``MATCH_SCORED`` is an interrupted
        cell, NOT a completed one).
        """
        if event_type is None:
            cursor = self._conn.execute(_SELECT_MATCH_IDS_SQL)
        else:
            cursor = self._conn.execute(_SELECT_MATCH_IDS_BY_EVENT_TYPE_SQL, (event_type.value,))
        return [str(row[0]) for row in cursor]

    def read_all_matches(self) -> Iterator[ModelSOEventEnvelope]:
        """Yield every event across every match in the ledger.

        Ordering is grouped by match, then canonical within each match:
        ``(match_id ASC, tick ASC, sequence_in_tick ASC, event_id ASC)`` — so a
        multi-match stream keeps each match's frames contiguous and in replay
        order, and every envelope carries its own ``match_id`` for the client to
        route into per-match buffers."""
        cursor = self._conn.execute(_SELECT_ALL_MATCHES_SQL)
        for row in cursor:
            yield _row_to_envelope(row)
