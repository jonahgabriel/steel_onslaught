"""Serialized SQLite append effect for the private squad journal."""

import sqlite3
from pathlib import Path
from threading import Lock

from omnibase_core.utils.util_canonical_hash import compute_canonical_hash

from ..models.model_steel_ledger_entry import ModelSteelLedgerEntry

_SCHEMA = """
CREATE TABLE IF NOT EXISTS steel_match_ledger (
    match_id   TEXT NOT NULL,
    sequence   INTEGER NOT NULL,
    round      INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    command_id TEXT NOT NULL,
    payload    TEXT NOT NULL,
    digest     TEXT NOT NULL,
    PRIMARY KEY (match_id, sequence),
    UNIQUE (match_id, command_id),
    UNIQUE (match_id, round, kind)
);
CREATE TRIGGER IF NOT EXISTS steel_match_no_update BEFORE UPDATE ON steel_match_ledger
BEGIN SELECT RAISE(ABORT, 'Match history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS steel_match_no_delete BEFORE DELETE ON steel_match_ledger
BEGIN SELECT RAISE(ABORT, 'Match history is append-only'); END;
"""


def _check_next(history: list[ModelSteelLedgerEntry], entry: ModelSteelLedgerEntry) -> None:
    if entry.sequence != len(history):
        raise ValueError("Stale or missing match ledger position.")
    if not history:
        if entry.kind != "start":
            raise ValueError("A match must start with its opening record.")
        return
    last = history[-1]
    if last.kind in ("start", "outcome"):
        valid = entry.round == last.round + 1 and entry.kind in ("red", "blue")
    elif history[-2].round == last.round:
        valid = entry.round == last.round and entry.kind == "outcome"
    else:
        valid = entry.round == last.round and {entry.kind, last.kind} == {"red", "blue"}
    if not valid:
        raise ValueError("Expected two distinct team locks and one outcome per round.")


def _digest(previous: str, entry: ModelSteelLedgerEntry) -> str:
    return compute_canonical_hash({"previous": previous, "entry": entry.model_dump(mode="json")})


class HandlerSteelMatchLedger:
    """One connection per instance. SQLite also serializes independent writers."""

    def __init__(self, path: Path | str, *, read_only: bool = False) -> None:
        if not str(path):
            raise ValueError("Choose a database file or explicitly request :memory:.")
        self._lock = Lock()
        self._read_only = read_only
        if read_only:
            if str(path) == ":memory:" or not Path(path).is_file():
                raise ValueError("A read-only match ledger requires an existing database file.")
            uri = Path(path).absolute().as_uri() + "?mode=ro"
            self._db = sqlite3.connect(uri, uri=True, check_same_thread=False, isolation_level=None)
            return
        if str(path) != ":memory:":
            try:
                Path(path).touch(mode=0o600, exist_ok=False)
            except FileExistsError:
                pass
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        try:
            self._db.execute("PRAGMA synchronous = FULL")
            self._db.executescript(_SCHEMA)
        except BaseException:
            self._db.close()
            raise

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _history(self, match_id: str) -> tuple[list[ModelSteelLedgerEntry], str]:
        history: list[ModelSteelLedgerEntry] = []
        digest = ""
        rows = self._db.execute(
            """SELECT sequence, round, kind, command_id, payload, digest
               FROM steel_match_ledger WHERE match_id = ? ORDER BY sequence""",
            (match_id,),
        )
        for sequence, number, kind, command, payload, stored in rows:
            entry = ModelSteelLedgerEntry(
                match_id=match_id,
                sequence=sequence,
                round=number,
                kind=kind,
                command_id=command,
                payload=payload,
            )
            _check_next(history, entry)
            digest = _digest(digest, entry)
            if stored != digest:
                raise ValueError("Match ledger digest mismatch.")
            history.append(entry)
        return history, digest

    def read(self, match_id: str) -> tuple[ModelSteelLedgerEntry, ...]:
        with self._lock:
            history, _ = self._history(match_id)
            return tuple(history)

    def handle(self, entry: ModelSteelLedgerEntry) -> bool:
        """Return true after commit, false for a byte-identical retry at its original position."""
        if self._read_only:
            raise ValueError("Cannot append to a read-only match ledger.")
        entry = ModelSteelLedgerEntry.model_validate(entry)
        with self._lock, self._db:
            # Acquire the database write reservation before checking the candidate prefix.
            self._db.execute("BEGIN IMMEDIATE")
            history, previous = self._history(entry.match_id)
            if entry.sequence < len(history) and history[entry.sequence] == entry:
                return False
            _check_next(history, entry)
            if any(record.command_id == entry.command_id for record in history):
                raise ValueError("Match command ID already used.")
            self._db.execute(
                """INSERT INTO steel_match_ledger
                   (match_id, sequence, round, kind, command_id, payload, digest)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    entry.match_id,
                    entry.sequence,
                    entry.round,
                    entry.kind,
                    entry.command_id,
                    entry.payload,
                    _digest(previous, entry),
                ),
            )
        return True
