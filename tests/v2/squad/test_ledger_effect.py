"""SQLite persistence at each captain lock, outcome and failure boundary."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest
from omnibase_core.utils.util_canonical_hash import compute_canonical_hash

from steel_onslaught.nodes.node_steel_match_ledger_effect.handlers import (
    handler_steel_match_ledger as ledger,
)
from steel_onslaught.nodes.node_steel_match_ledger_effect.models import (
    model_steel_ledger_entry as wire,
)

pytestmark = pytest.mark.integration


def _entries(match: str) -> tuple[wire.ModelSteelLedgerEntry, ...]:
    return tuple(
        wire.ModelSteelLedgerEntry.model_validate(
            {
                "match_id": match,
                "sequence": index,
                "round": number,
                "kind": kind,
                "command_id": f"{kind}-{number}",
                "payload": f"{match} / {kind} / {number}",
            }
        )
        for index, (number, kind) in enumerate(
            (
                (0, "start"),
                (1, "red"),
                (1, "blue"),
                (1, "outcome"),
                (2, "blue"),
                (2, "red"),
                (2, "outcome"),
            )
        )
    )


def test_restart_after_every_prefix_and_retry_earlier_commands(tmp_path: Path) -> None:
    path = tmp_path / "ledger.db"
    first, other = _entries("first"), _entries("second")
    for i, (a, b) in enumerate(zip(first, other, strict=True)):
        with closing(ledger.HandlerSteelMatchLedger(path)) as db:
            assert db.read("first") == first[:i]
            assert db.read("second") == other[:i]
            assert db.handle(a)
            assert db.handle(b)
    with closing(ledger.HandlerSteelMatchLedger(path)) as db:
        for record in reversed(first):
            assert not db.handle(record)
        assert db.read("first") == first
        assert db.read("second") == other
    assert path.stat().st_mode & 0o077 == 0


def test_invalid_writes_never_replace_a_durable_lock() -> None:
    start, red, blue, outcome, *later = _entries("game")
    with closing(ledger.HandlerSteelMatchLedger(":memory:")) as db:
        with pytest.raises(ValueError):
            db.handle(red.evolve(update={"sequence": 0}))
        assert db.read("game") == ()
        assert db.handle(start)
        assert db.handle(red)
        for invalid in (
            red.evolve(update={"payload": "changed"}),
            blue.evolve(update={"command_id": red.command_id}),
            blue.evolve(update={"kind": "red"}),
            blue.evolve(update={"round": 2}),
            blue.evolve(update={"sequence": 3}),
            outcome.evolve(update={"sequence": 2}),
            later[0].evolve(update={"sequence": 2}),
        ):
            with pytest.raises(ValueError):
                db.handle(invalid)
            assert db.read("game") == (start, red)
        assert db.handle(blue)
        with pytest.raises(ValueError):
            db.handle(later[0].evolve(update={"sequence": 3}))
        assert db.handle(outcome)
        with pytest.raises(ValueError):
            db.handle(outcome.evolve(update={"sequence": 4, "command_id": "new"}))


def test_independent_connections_serialize_ownership_of_next_position(tmp_path: Path) -> None:
    path = tmp_path / "race.db"
    start, red, blue, *_ = _entries("race")
    ready = Barrier(2)

    def race(db: ledger.HandlerSteelMatchLedger, record: wire.ModelSteelLedgerEntry) -> bool:
        ready.wait(timeout=5)
        try:
            return db.handle(record)
        except ValueError:
            return False

    with (
        closing(ledger.HandlerSteelMatchLedger(path)) as left,
        closing(ledger.HandlerSteelMatchLedger(path)) as right,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        assert left.handle(start)
        blue_first = blue.evolve(update={"sequence": 1})
        a = pool.submit(race, left, red)
        b = pool.submit(race, right, blue_first)
        assert a.result() != b.result()
        winner, other = (red, blue) if a.result() else (blue_first, red)
        assert left.read("race") == right.read("race") == (start, winner)
        assert right.handle(other.evolve(update={"sequence": 2}))


def test_storage_failure_rolls_back_before_a_retry(tmp_path: Path) -> None:
    path = tmp_path / "failure.db"
    start, red, *_ = _entries("failure")
    with closing(ledger.HandlerSteelMatchLedger(path)) as db:
        assert db.handle(start)
        with closing(sqlite3.connect(path)) as external:
            external.execute(
                """CREATE TRIGGER fail_insert AFTER INSERT ON steel_match_ledger
                   WHEN NEW.payload = 'fault' BEGIN SELECT RAISE(FAIL, 'write failed'); END"""
            )
        with pytest.raises(sqlite3.IntegrityError, match="write failed"):
            db.handle(red.evolve(update={"payload": "fault"}))
        assert db.read("failure") == (start,)
        assert db.handle(red)
    with closing(ledger.HandlerSteelMatchLedger(path)) as db:
        assert db.read("failure") == (start, red)


def test_corrupt_chain_blocks_reads_and_appends(tmp_path: Path) -> None:
    path = tmp_path / "damaged.db"
    start, red, blue, *_ = _entries("broken")
    with closing(ledger.HandlerSteelMatchLedger(path)) as db:
        assert db.handle(start)
        with closing(sqlite3.connect(path, isolation_level=None)) as external:
            for command in (
                "UPDATE steel_match_ledger SET payload = 'other'",
                "DELETE FROM steel_match_ledger",
            ):
                with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                    external.execute(command)
            # An otherwise plausible row whose digest skipped the preceding record.
            unlinked = compute_canonical_hash(
                {"previous": "", "entry": red.model_dump(mode="json")}
            )
            external.execute(
                """INSERT INTO steel_match_ledger
                   (match_id,sequence,round,kind,command_id,payload,digest)
                   VALUES (:match_id,:sequence,:round,:kind,:command_id,:payload,:digest)""",
                {**red.model_dump(), "digest": unlinked},
            )
        with pytest.raises(ValueError, match="digest"):
            db.read("broken")
        with pytest.raises(ValueError, match="digest"):
            db.handle(blue)


@pytest.mark.parametrize(
    "changes", [{"round": True}, {"sequence": "0"}, {"round": 1}, {"extra": 0}]
)
def test_entry_rejects_coercions_and_invalid_openings(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        _entries("game")[0].evolve(update=changes)


def test_offline_resume_cannot_modify_or_reacknowledge_history(tmp_path: Path) -> None:
    path = tmp_path / "saved #1?mode=rw.db"
    start, red, blue, *_ = _entries("saved")
    with closing(ledger.HandlerSteelMatchLedger(path)) as db:
        assert db.handle(start)
        assert db.handle(red)
    before = path.read_bytes()
    with closing(ledger.HandlerSteelMatchLedger(path, read_only=True)) as replay:
        assert replay.read("saved") == (start, red)
        for entry in (red, blue):
            with pytest.raises(ValueError, match="read-only"):
                replay.handle(entry)
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]


def test_offline_resume_never_bootstraps_a_database(tmp_path: Path) -> None:
    path = tmp_path / "empty.db"
    with pytest.raises(ValueError, match="existing"):
        ledger.HandlerSteelMatchLedger(path, read_only=True)
    assert not path.exists()
    with pytest.raises(ValueError, match="existing"):
        ledger.HandlerSteelMatchLedger(":memory:", read_only=True)
    path.touch()
    with closing(ledger.HandlerSteelMatchLedger(path, read_only=True)) as replay:
        with pytest.raises(sqlite3.OperationalError, match="no such table"):
            replay.read("missing")
    assert path.read_bytes() == b""
