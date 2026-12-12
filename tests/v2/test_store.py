"""Admission, private projections, restart and failure boundaries on a real SQLite database."""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import pairwise
from pathlib import Path
from threading import Barrier
from typing import Any, cast
from unittest.mock import patch

import pytest

from steel_onslaught.ledger.codec import dump_persisted_event, load_persisted_event
from steel_onslaught.match.composition import build_event_factory
from steel_onslaught.v2 import rules
from steel_onslaught.v2.pilots import PilotIntent
from steel_onslaught.v2.store import MatchStore

pytestmark = pytest.mark.integration
_HOLD = rules.Order(action="Hold", path=())
_RED = rules.Order(action="Attack", path=((4, 8),))


def _open_store(path: Path) -> MatchStore:
    return MatchStore(path, event_factory=build_event_factory())


def test_private_pilot_intent_reveals_once_after_resolution_and_survives_restart(
    tmp_path: Path,
) -> None:
    path = tmp_path / "intent.sqlite3"
    store = _open_store(path)
    match = store.create("luna")
    opening = store.view(match)
    red = store.lock(match, "red", 1, "r1", _RED, pilot_intent=PilotIntent.COVER)
    waiting = {**opening, "ready": {"red": True, "blue": False}}
    reopened = _open_store(path)
    assert reopened.view(match) == waiting
    assert PilotIntent.COVER.value not in json.dumps([red, reopened.list_matches()])
    assert reopened.lock(match, "red", 1, "r1", _RED, pilot_intent=PilotIntent.COVER) == red
    for mismatch in (PilotIntent.CAPTURE, None):
        with pytest.raises(ValueError, match="already used"):
            reopened.lock(match, "red", 1, "r1", _RED, pilot_intent=mismatch)
    with pytest.raises(ValueError):
        reopened.lock(match, "blue", 1, "b1", _HOLD, pilot_intent=cast(PilotIntent, "free text"))
    assert store.view(match) == waiting

    reopened.lock(match, "blue", 1, "b1", _HOLD, pilot_intent=PilotIntent.CONSERVE)
    assert store.view(match)["rounds"][0]["pilotIntents"] == {
        "red": "Use cover",
        "blue": "Conserve pressure",
    }
    assert reopened.lock(match, "red", 1, "r1", _RED, pilot_intent=PilotIntent.COVER) == red
    # Ordinary/older pilot orders have no declared goal; mixed and legacy rounds preserve that.
    for n in (2, 3):
        store.lock(match, "red", n, f"r{n}", _HOLD)
        store.lock(
            match, "blue", n, f"b{n}", _HOLD, pilot_intent=PilotIntent.SURVIVE if n == 2 else None
        )
    recorded = store.view(match)["rounds"]
    assert recorded[1]["pilotIntents"] == {"blue": "Preserve hull"}
    assert "pilotIntents" not in recorded[2]
    assert _open_store(path).view(match)["rounds"] == recorded

    human = store.create("human")
    for seat in ("red", "blue"):
        with pytest.raises(ValueError, match="Only Luna"):
            store.lock(human, seat, 1, "fake", _HOLD, pilot_intent=PilotIntent.ATTACK)
    assert store.view(human)["ready"] == {"red": False, "blue": False}


def test_no_new_next_relay_intent_during_the_last_scoring_window(tmp_path: Path) -> None:
    path = tmp_path / "last-relay.sqlite3"
    store = _open_store(path)
    match = store.create("luna")
    for seat, destination in (("red", (6, 8)), ("blue", (9, 7))):
        store.lock(match, seat, 1, seat, rules.Order(path=(destination,), action="Hold"))
    for number in range(2, 11):
        for seat in ("red", "blue"):
            store.lock(
                match, seat, number, f"{seat}{number}", _HOLD, pilot_intent=PilotIntent.SET_UP
            )

    with pytest.raises(ValueError, match="unavailable"):
        store.lock(match, "red", 11, "r11", _HOLD, pilot_intent=PilotIntent.SET_UP)
    assert store.view(match)["ready"] == {"red": False, "blue": False}

    # A previously released pilot allowed this declaration. Retain its receipt and archive.
    with patch("steel_onslaught.v2.store.available_intents", return_value=tuple(PilotIntent)):
        prior = store.lock(match, "red", 11, "r11", _HOLD, pilot_intent=PilotIntent.SET_UP)
    replay = _open_store(path)
    assert replay.lock(match, "red", 11, "r11", _HOLD, pilot_intent=PilotIntent.SET_UP) == prior
    replay.lock(match, "blue", 11, "b11", _HOLD, pilot_intent=PilotIntent.CAPTURE)
    assert replay.view(match)["rounds"][-1]["pilotIntents"]["red"] == PilotIntent.SET_UP.value
    with pytest.raises(ValueError, match="unavailable"):
        replay.lock(match, "blue", 12, "b12", _HOLD, pilot_intent=PilotIntent.SET_UP)


def test_private_lock_restart_stable_receipt_and_reveal(tmp_path: Path) -> None:
    path = tmp_path / "games.sqlite3"
    store = _open_store(path)
    match = store.create("human")
    opening = store.view(match)
    receipt = store.lock(match, "red", 1, "a-private-command", _RED)
    resumed = _open_store(path)
    pending = resumed.view(match)
    assert pending == {**opening, "ready": {"red": True, "blue": False}}
    assert "a-private-command" not in json.dumps(pending)
    assert resumed.lock(match, "red", 1, "a-private-command", _RED) == receipt
    with pytest.raises(ValueError, match="already locked"):
        resumed.lock(match, "red", 1, "a-new-command", _RED)
    with pytest.raises(ValueError, match="already used"):
        resumed.lock(match, "red", 1, "a-private-command", _HOLD)
    with pytest.raises(ValueError, match="already used"):
        resumed.lock(match, "blue", 1, "a-private-command", _HOLD)
    resumed.lock(match, "blue", 1, "blue-first", _HOLD)
    after = resumed.view(match)
    assert after["current"] == rules.next_state(
        rules.State.model_validate(after["rounds"][0]["end"])
    ).model_dump(mode="json")
    assert after["rounds"][0]["orders"]["red"] == _RED.model_dump(mode="json")
    assert after["ready"] == {"red": False, "blue": False}
    assert after["round"] == 2
    assert resumed.lock(match, "red", 1, "a-private-command", _RED) == receipt
    with pytest.raises(ValueError, match="not accepting"):
        resumed.lock(match, "blue", 1, "late", _HOLD)
    assert _open_store(path).view(match) == after
    assert after["roster"]["red"]["type"] == "human"
    with closing(sqlite3.connect(path)) as db:
        encoded = [row[0] for row in db.execute("SELECT record FROM v2_events ORDER BY tick, seq")]
    events = [load_persisted_event(blob) for blob in encoded]
    assert [dump_persisted_event(event) for event in events] == encoded
    assert [(event.tick, event.sequence_in_tick) for event in events] == [
        (0, 0),
        (1, 0),
        (1, 1),
        (1, 2),
    ]
    assert all(event.match_id == match and event.schema_version == "2.0.0" for event in events)
    assert len({event.correlation_id for event in events}) == 1
    for previous, following in pairwise(events):
        assert following.causation_id == previous.envelope.message_id
    assert events[-1].payload["locks"] == {"red": events[1].event_id, "blue": events[2].event_id}
    assert events[1].payload["state_hash"] == events[2].payload["state_hash"]
    assert events[1].payload["observation_id"] == events[2].payload["observation_id"]


def test_dual_writers_racing_and_retries(tmp_path: Path) -> None:
    path = tmp_path / "races.sqlite3"
    match = _open_store(path).create("luna")
    start = Barrier(4)

    def lock(seat: str) -> dict[str, Any]:
        writer = _open_store(path)
        start.wait(10)
        return writer.lock(match, seat, 1, seat, _HOLD)

    with ThreadPoolExecutor(max_workers=4) as pool:
        red, blue, red_retry, blue_retry = pool.map(lock, ("red", "blue", "red", "blue"))
    assert red == red_retry and blue == blue_retry
    store = _open_store(path)
    view = store.view(match)
    assert view["roster"]["red"]["model"] == view["roster"]["blue"]["model"] == "gpt-6-luna"
    assert len(view["rounds"]) == 1
    assert store.list_matches() == [
        {
            "id": match,
            "mode": "luna",
            "status": "playing",
            "round": 2,
            "result": None,
            "arena": "Switchyard Relay",
            "opening": "red",
            "cards": "none",
            "loadouts": {"red": "Standard", "blue": "Standard"},
        }
    ]

    def competing(command: str) -> str:
        try:
            store.lock(match, "red", 2, command, _HOLD)
        except ValueError as exc:
            return str(exc)
        return "accepted"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(competing, ["one", "two"])) == [
            "Seat already locked an order",
            "accepted",
        ]


def test_archive_uses_recorded_arena_and_weapon_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _open_store(tmp_path / "archive-labels.sqlite3")
    standard = store.create("human")
    # A historical trial can use names and weapon assignments absent from today's catalog.
    make_board = rules.board

    def historical_board(
        matchup: rules.Matchup, arena: rules.Arena, opening: rules.Seat, cards: rules.Cards = "none"
    ) -> dict[str, object]:
        return {
            **make_board(matchup, arena, opening, cards),
            "name": "Old Foundry",
            "weapons": {"red": {"name": "Longbeam"}, "blue": {"name": "Hammer"}},
        }

    with monkeypatch.context() as history:
        history.setattr(rules, "board", historical_board)
        historical = store.create("luna", "sniper-v-brawler", "siding")
    siding = store.create("luna", "brawler-v-sniper", "siding")
    store.abort(historical)

    listings = {row["id"]: (row["arena"], row["loadouts"]) for row in store.list_matches()}
    assert listings == {
        standard: ("Switchyard Relay", {"red": "Standard", "blue": "Standard"}),
        historical: ("Old Foundry", {"red": "Longbeam", "blue": "Hammer"}),
        siding: ("Switchyard Relay · Siding", {"red": "Brawler", "blue": "Sniper"}),
    }


def test_failed_outcome_rolls_back_only_the_second_submission(tmp_path: Path) -> None:
    path = tmp_path / "interrupted.sqlite3"
    store = _open_store(path)
    match = store.create("human")
    for seat in ("red", "blue"):
        with pytest.raises(ValueError):
            store.lock(match, seat, 1, "bad", rules.Order(action="Hold", path=((0, 0),)))
    assert store.view(match)["ready"] == {"red": False, "blue": False}
    receipt = store.lock(match, "red", 1, "human", _RED)
    pending = store.view(match)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TRIGGER fail_before_outcome BEFORE INSERT ON v2_events
            WHEN NEW.kind='register_resolved' BEGIN
                SELECT RAISE(ABORT, 'injected storage failure'); END;""")
    with pytest.raises(sqlite3.IntegrityError, match="injected storage"):
        store.lock(match, "blue", 1, "ai", _HOLD)
    resumed = _open_store(path)
    assert resumed.view(match) == pending
    assert resumed.lock(match, "red", 1, "human", _RED) == receipt
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("SELECT count(*) FROM v2_events").fetchone() == (2,)
        db.execute("DROP TRIGGER fail_before_outcome")
    blue = resumed.lock(match, "blue", 1, "ai", _HOLD)
    recovered = _open_store(path)
    assert recovered.lock(match, "blue", 1, "ai", _HOLD) == blue
    assert recovered.view(match)["round"] == 2
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM v2_events").fetchone() == (4,)


def _exit_during_resolution(path: Path, match_id: str) -> None:
    def crash(*args: object) -> None:
        # Stop the process with an uncommitted private lock, before Python can roll back.
        os._exit(53)

    with patch.object(rules.RelayRoundCompute, "handle", crash):
        _open_store(path).lock(match_id, "blue", 1, "interrupted", _HOLD)


def test_abrupt_process_loss_before_outcome(tmp_path: Path) -> None:
    path = tmp_path / "crash.sqlite3"
    store = _open_store(path)
    match_id = store.create("luna")
    store.lock(match_id, "red", 1, "durable", _RED)
    before = store.view(match_id)
    child = multiprocessing.get_context("spawn").Process(
        target=_exit_during_resolution, args=(path, match_id)
    )
    child.start()
    child.join(timeout=30)
    if child.is_alive():
        child.kill()
        child.join()
        pytest.fail("Crash-injection process did not terminate")
    assert child.exitcode == 53
    recovered = _open_store(path)
    assert recovered.view(match_id) == before
    receipt = recovered.lock(match_id, "blue", 1, "interrupted", _HOLD)
    assert recovered.lock(match_id, "blue", 1, "interrupted", _HOLD) == receipt
    assert len(recovered.view(match_id)["rounds"]) == 1


def test_terminal_replay_reads_archived_facts_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "archive.sqlite3"
    store = _open_store(path)
    match = store.create("human")
    view = store.view(match)
    while view["status"] == "playing":
        number = view["round"]
        store.lock(match, "red", number, f"r{number}", _HOLD)
        store.lock(match, "blue", number, f"b{number}", _HOLD)
        view = store.view(match)
    assert view["status"] == "finished" and view["result"]
    assert view["current"] == view["rounds"][-1]["end"]
    assert store.list_matches()[0]["round"] == view["round"]
    assert store.list_matches()[0]["result"] == view["result"]
    with pytest.raises(ValueError, match="not accepting"):
        store.lock(match, "red", view["round"], "late", _HOLD)

    # Upcoming match configurations may differ. Archived views never call the referee,
    # validate a historic seat on a new wall, regenerate pressure, or invoke a pilot.
    def fail(*args: object) -> None:
        pytest.fail("archive consulted a mutable rule")

    monkeypatch.setattr(rules.RelayRoundCompute, "handle", fail)
    monkeypatch.setattr(rules, "next_state", fail)
    monkeypatch.setattr(rules, "WALLS", {rules.RED_START, rules.BLUE_START})
    monkeypatch.setattr(rules, "board", lambda: {"name": "A future map"})
    replay = _open_store(path)
    assert replay.view(match) == view
    replay.abort(match)
    assert replay.view(match) == view


def test_durable_error_scoped_to_live_round_and_abort(tmp_path: Path) -> None:
    path = tmp_path / "pause.sqlite3"
    store = _open_store(path)
    first = store.create("luna")
    other = store.create("human")
    store.set_pilot_error(first, 1, "Sign in to retry.")
    resumed = _open_store(path)
    assert resumed.view(first)["pilotError"] == "Sign in to retry."
    assert resumed.view(other)["pilotError"] is None
    resumed.clear_pilot_error(first)
    assert store.view(first)["pilotError"] is None
    receipt = store.lock(first, "red", 1, "locked", _HOLD)
    store.lock(first, "blue", 1, "other", _HOLD)
    store.set_pilot_error(first, 1, "A previous round failed.")
    assert store.view(first)["pilotError"] is None
    store.set_pilot_error(first, 2, "Pause this round.")
    store.abort(first)
    store.abort(first)
    store.set_pilot_error(first, 2, "Worker completed after abort.")
    assert resumed.view(first)["status"] == "aborted" and resumed.view(first)["pilotError"] is None
    assert resumed.list_matches()[1]["round"] == 2
    assert store.lock(first, "red", 1, "locked", _HOLD) == receipt
    with pytest.raises(ValueError, match="not accepting"):
        store.lock(first, "red", 2, "new", _HOLD)


def test_versions_and_content_are_checked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "v2.sqlite3"
    store = _open_store(path)
    match = store.create("luna")
    original = store.view(match)
    monkeypatch.setattr(rules, "board", lambda: {"name": "Later revision"})
    changed = _open_store(path)
    assert changed.view(match) == original
    with pytest.raises(ValueError, match="original rules"):
        changed.lock(match, "red", 1, "new", _HOLD)

    with closing(sqlite3.connect(path)) as db, db:
        blob = json.loads(db.execute("SELECT record FROM v2_events").fetchone()[0])
        blob["schema_version"] = "99"
        raw = json.dumps(blob)
        db.execute(
            "UPDATE v2_events SET record=?, checksum=?",
            (raw, hashlib.sha256(raw.encode()).hexdigest()),
        )
    with pytest.raises(ValueError, match="Unsupported V2 event version"):
        changed.view(match)

    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE v2_events SET checksum='corrupt'")
    with pytest.raises(ValueError, match="checksum"):
        changed.view(match)
    legacy = tmp_path / "v1.sqlite3"
    with closing(sqlite3.connect(legacy)) as db, db:
        db.execute("CREATE TABLE events(id INTEGER)")
    before = legacy.read_bytes()
    with pytest.raises(ValueError, match="supported"):
        _open_store(legacy)
    assert legacy.read_bytes() == before


def test_admission_rejects_unknown_match_and_malformed_identity(tmp_path: Path) -> None:
    store = _open_store(tmp_path / "malformed.sqlite3")
    with pytest.raises(ValueError, match="mode"):
        store.create("spectator")
    match = store.create("luna")
    bad: list[Callable[[], object]] = [
        lambda: store.lock(match, "referee", 1, "x", _HOLD),
        lambda: store.lock(match, "red", True, "x", _HOLD),
        lambda: store.lock(match, "red", 0, "x", _HOLD),
        lambda: store.lock(match, "red", 1, " ", _HOLD),
        lambda: store.lock(match, "red", 1, "x" * 201, _HOLD),
    ]
    for call in bad:
        with pytest.raises(ValueError):
            call()
    with pytest.raises(KeyError):
        store.view("unknown")
    assert store.view(match)["ready"] == {"red": False, "blue": False}
