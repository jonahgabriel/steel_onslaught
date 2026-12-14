"""Local V2 authority. Each write commits the canonical facts before returning a receipt."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

from steel_onslaught.events.envelope import ModelSOEventEnvelope, ModelSOEventSubject, SOEventType
from steel_onslaught.events.factory import EventFactory
from steel_onslaught.immutable import thaw_json_mapping
from steel_onslaught.ledger.codec import dump_persisted_event, load_persisted_event
from steel_onslaught.v2 import rules
from steel_onslaught.v2.pilots import LUNA_MODEL, PilotIntent, available_intents
from steel_onslaught.v2.round_runtime import bind_round_compute

_VERSION = "2.0.0"
_APPLICATION_ID = 0x534F5632  # SOV2
_CREATE_TABLE = """
CREATE TABLE v2_events (
    record TEXT NOT NULL,
    checksum TEXT NOT NULL,
    match_id TEXT AS (json_extract(record, '$.match_id')),
    tick INTEGER AS (json_extract(record, '$.tick')),
    seq INTEGER AS (json_extract(record, '$.sequence_in_tick')),
    kind TEXT AS (json_extract(record, '$.event_type')),
    seat TEXT AS (json_extract(record, '$.subject.player_id')),
    command_id TEXT AS (json_extract(record, '$.payload.command_id')),
    UNIQUE(match_id, tick, seq),
    UNIQUE(match_id, command_id)
)
"""
_CREATE_PAUSES = """
CREATE TABLE IF NOT EXISTS v2_pilot_pauses (
    match_id TEXT PRIMARY KEY, round INTEGER NOT NULL, message TEXT NOT NULL
)
"""
_START = SOEventType.MATCH_STARTED
_LOCK = SOEventType.PLAN_COMMITTED
_OUTCOME = SOEventType.REGISTER_RESOLVED
_ABORT = SOEventType.MATCH_ENDED


def _hash(value: object) -> str:
    canonical = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _receipt(event: ModelSOEventEnvelope) -> dict[str, Any]:
    return {
        "match_id": event.match_id,
        "seat": event.subject.player_id,
        "round": event.tick,
        "command_id": event.payload["command_id"],
        "receipt_id": event.event_id,
    }


@dataclass
class _Match:
    root: ModelSOEventEnvelope
    latest: ModelSOEventEnvelope
    observation: ModelSOEventEnvelope
    board: dict[str, Any]
    content_hash: str
    initial: dict[str, Any]
    current: dict[str, Any]
    mode: str
    number: int = 1
    status: str = "playing"
    result: str | None = None
    rounds: list[dict[str, Any]] = field(default_factory=list)
    ready: dict[str, ModelSOEventEnvelope] = field(default_factory=dict)
    commands: dict[str, ModelSOEventEnvelope] = field(default_factory=dict)

    @classmethod
    def start(cls, root: ModelSOEventEnvelope) -> _Match:
        if (root.event_type, root.tick, root.sequence_in_tick, root.causation_id) != (
            _START,
            0,
            0,
            None,
        ):
            raise ValueError("Missing V2 match start")
        data = thaw_json_mapping(root.payload)
        content = data["content"]
        if _hash(content) != data["content_hash"] or data["mode"] not in ("human", "luna"):
            raise ValueError("Invalid V2 match snapshot")
        initial = data["start"]
        return cls(
            root, root, root, content["board"], data["content_hash"], initial, initial, data["mode"]
        )

    def apply(self, event: ModelSOEventEnvelope) -> None:
        expected_seq = self.latest.sequence_in_tick + 1 if event.tick == self.latest.tick else 0
        if (
            self.status != "playing"
            or event.tick != self.number
            or event.sequence_in_tick != expected_seq
            or event.correlation_id != self.root.correlation_id
            or event.causation_id != self.latest.envelope.message_id
        ):
            raise ValueError("Invalid V2 event sequence")
        payload = thaw_json_mapping(event.payload)
        if event.event_type == _LOCK:
            seat = event.subject.player_id
            if (
                seat not in ("red", "blue")
                or seat in self.ready
                or payload["observation_id"] != self.observation.event_id
                or payload["content_hash"] != self.content_hash
                or payload["state_hash"] != _hash(self.current)
            ):
                raise ValueError("Invalid V2 order lock")
            self.ready[seat] = event
            self.commands[payload["command_id"]] = event
        elif event.event_type == _OUTCOME:
            locks = {seat: lock.event_id for seat, lock in self.ready.items()}
            if set(locks) != {"red", "blue"} or payload["locks"] != locks:
                raise ValueError("V2 round outcome references invalid orders")
            outcome = payload["round"]
            if outcome["number"] != self.number or outcome["start"] != self.current:
                raise ValueError("V2 outcome does not match its planning state")
            if any(
                outcome["orders"][seat] != thaw_json_mapping(lock.payload)["order"]
                for seat, lock in self.ready.items()
            ):
                raise ValueError("V2 outcome differs from the locked orders")
            # A pilot declares one public goal when locking. Reveal it only while folding
            # a committed outcome. Historical and ordinary orders carry no declaration.
            intents = {
                seat: lock.payload["pilot_intent"]
                for seat, lock in self.ready.items()
                if "pilot_intent" in lock.payload
            }
            if intents:
                outcome["pilotIntents"] = intents
            self.rounds.append(outcome)
            self.ready.clear()
            self.result = outcome["result"]
            self.observation = event
            self.current = payload["next_state"]
            if self.result is None:
                self.number += 1
            else:
                if self.current != outcome["end"]:
                    raise ValueError("V2 terminal outcome and state disagree")
                self.status = "finished"
        elif event.event_type == _ABORT:
            self.ready.clear()
            self.status = "aborted"
            self.result = payload["result"]
        else:
            raise ValueError("Unsupported V2 event")
        self.latest = event

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.root.match_id,
            "mode": self.mode,
            "status": self.status,
            "result": self.result,
            "round": self.number,
        }

    def public(self) -> dict[str, Any]:
        return {
            **self.summary(),
            "version": _VERSION,
            "board": self.board,
            "roster": thaw_json_mapping(self.root.payload.get("roster", {})),
            "content_hash": self.content_hash,
            "observation_id": self.observation.event_id,
            "start": self.initial,
            "current": self.current,
            "rounds": self.rounds,
            "ready": {"red": "red" in self.ready, "blue": "blue" in self.ready},
        }


class MatchStore:
    """One local operator, one SQLite file. No in-process match or receipt state."""

    def __init__(self, path: Path, *, event_factory: EventFactory) -> None:
        self.path = path
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        self._factory = event_factory
        self._round_compute = bind_round_compute()
        self._content = {
            "version": _VERSION,
            "board": rules.board(),
            "rules_source": files(rules.__package__).joinpath("rules.py").read_text("utf-8"),
        }
        self._content_hash = _hash(self._content)
        with self._transaction(write=True) as db:
            app_id = db.execute("PRAGMA application_id").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if app_id == _APPLICATION_ID and version == 1:
                db.execute(_CREATE_PAUSES)
                return
            if app_id or version or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                raise ValueError("Expected a supported Steel Onslaught V2 database")
            db.execute(_CREATE_TABLE)
            db.execute(_CREATE_PAUSES)
            db.execute("CREATE UNIQUE INDEX v2_ids ON v2_events(json_extract(record,'$.event_id'))")
            db.execute(
                "CREATE UNIQUE INDEX v2_seats ON v2_events(match_id,tick,seat) "
                "WHERE kind='plan_committed'"
            )
            db.execute(
                "CREATE UNIQUE INDEX v2_outcomes ON v2_events(match_id,tick) "
                "WHERE kind='register_resolved'"
            )
            db.execute(f"PRAGMA application_id={_APPLICATION_ID}")
            db.execute("PRAGMA user_version=1")

    @contextmanager
    def _transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, isolation_level=None, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def _append(
        self,
        db: sqlite3.Connection,
        match_id: str,
        number: int,
        event_type: SOEventType,
        payload: dict[str, Any],
        *,
        previous: ModelSOEventEnvelope | None = None,
        seat: str = "arena",
    ) -> ModelSOEventEnvelope:
        seq = previous.sequence_in_tick + 1 if previous and previous.tick == number else 0
        event = self._factory.make(
            match_id=match_id,
            tick=number,
            sequence_in_tick=seq,
            producer_node="v2.local",
            event_type=event_type,
            subject=ModelSOEventSubject(mech_id=seat, player_id=seat),
            payload=payload,
            correlation_id=(
                previous.correlation_id
                if previous
                else self._factory.identities.new_correlation_id()
            ),
            causation_id=previous.envelope.message_id if previous else None,
        ).model_copy(update={"schema_version": _VERSION})
        encoded = dump_persisted_event(event)
        db.execute(
            "INSERT INTO v2_events(record,checksum) VALUES (?,?)",
            (encoded, hashlib.sha256(encoded.encode()).hexdigest()),
        )
        return event

    def create(
        self,
        mode: str,
        matchup: rules.Matchup = "standard",
        arena: rules.Arena = "switchyard",
        opening: rules.Seat = "red",
        cards: rules.Cards = "none",
    ) -> str:
        if mode not in ("human", "luna"):
            raise ValueError("Match mode must be human or luna")
        if mode == "human":
            roster = {"red": {"type": "human"}, "blue": {"type": "scripted", "policy": "relay.v1"}}
        else:
            roster = {seat: {"type": "codex", "model": LUNA_MODEL} for seat in ("red", "blue")}
        initial = rules.start_state(matchup, arena, opening, cards)
        content = {**self._content, "board": rules.board(matchup, arena, opening, cards)}
        match_id = self._factory.identities.new_match_id()
        with self._transaction(write=True) as db:
            self._append(
                db,
                match_id,
                0,
                _START,
                {
                    "mode": mode,
                    "roster": roster,
                    "content": content,
                    "content_hash": _hash(content),
                    "start": initial.model_dump(mode="json"),
                },
            )
        return match_id

    @staticmethod
    def _read(db: sqlite3.Connection, match_id: str) -> _Match:
        rows = db.execute(
            "SELECT record,checksum FROM v2_events WHERE match_id=? ORDER BY tick, seq", (match_id,)
        )
        match: _Match | None = None
        for raw, checksum in rows:
            if hashlib.sha256(raw.encode()).hexdigest() != checksum:
                raise ValueError("V2 ledger record checksum mismatch")
            event = load_persisted_event(raw)
            if event.schema_version != _VERSION:
                raise ValueError(f"Unsupported V2 event version {event.schema_version}")
            if match is None:
                match = _Match.start(event)
            else:
                match.apply(event)
        if match is None:
            raise KeyError("Unknown match")
        return match

    def view(self, match_id: str) -> dict[str, Any]:
        with self._transaction() as db:
            match = self._read(db, match_id)
            pause = db.execute(
                "SELECT message FROM v2_pilot_pauses WHERE match_id=? AND round=?",
                (match_id, match.number),
            ).fetchone()
            return {**match.public(), "pilotError": pause[0] if pause else None}

    def list_matches(self) -> list[dict[str, Any]]:
        # Only start, outcome and abort records affect summaries. Indexed scalar reads avoid
        # rehydrating every archived game's full movement history during lobby refresh.
        with self._transaction() as db:
            rows = db.execute("""
                SELECT start.match_id, json_extract(start.record,'$.payload.mode'),
                       json_extract(start.record,'$.payload.content.board.name'),
                       json_extract(start.record,'$.payload.content.board.opening'),
                       json_extract(start.record,'$.payload.content.board.cards'),
                       json_extract(start.record,'$.payload.content.board.weapons.red.name'),
                       json_extract(start.record,'$.payload.content.board.weapons.blue.name'),
                       json_extract(start.record,'$.payload.content.board.attackRange'),
                       recent.kind, recent.tick,
                       CASE WHEN recent.kind='match_ended'
                            THEN json_extract(recent.record,'$.payload.result')
                            ELSE json_extract(recent.record,'$.payload.round.result') END
                FROM v2_events start JOIN v2_events recent ON recent.rowid = (
                    SELECT last.rowid FROM v2_events last
                    WHERE last.match_id=start.match_id AND last.kind!='plan_committed'
                    ORDER BY last.tick DESC, last.seq DESC LIMIT 1
                )
                WHERE start.kind='match_started' ORDER BY start.rowid DESC
            """)
            return [
                {
                    "id": match_id,
                    "mode": mode,
                    "arena": arena or "Unnamed arena",
                    "opening": opening or "red",
                    "cards": cards or "none",
                    # The original board stored one shared Standard weapon by range and damage.
                    "loadouts": {
                        "red": red or ("Standard" if shared_range is not None else "Unrecorded"),
                        "blue": blue or ("Standard" if shared_range is not None else "Unrecorded"),
                    },
                    "status": "aborted"
                    if kind == _ABORT
                    else ("finished" if result else "playing"),
                    "result": result,
                    "round": tick if result else tick + 1,
                }
                for (
                    match_id,
                    mode,
                    arena,
                    opening,
                    cards,
                    red,
                    blue,
                    shared_range,
                    kind,
                    tick,
                    result,
                ) in rows
            ]

    def _supports_rules(self, match: _Match, state: rules.State) -> bool:
        default_board = (
            state.matchup == "standard"
            and state.arena == "switchyard"
            and state.opening == "red"
            and state.cards == "none"
        )
        board = (
            self._content["board"]
            if default_board
            else rules.board(state.matchup, state.arena, state.opening, state.cards)
        )
        current_hash = (
            self._content_hash if default_board else _hash({**self._content, "board": board})
        )
        if match.content_hash == current_hash:
            return True
        if state.cards != "none" or match.board != board:
            return False
        # 4f8233b only supported the original Switchyard board and Red opening.
        if default_board and match.content_hash == (
            "5ba13adcdda0d6495b772bb117a637e555ce1645b9c49ebfcebcb27e6431fd83"
        ):
            return True
        # 3cfb8d9 added either opening. 36dd884 only supported Red's opening.
        allowed_sources = {"57d672f32766da3ce4bab3ba76e1b3d8df0d287ab45f7cff363c83c9aca773ae"}
        if state.opening == "red":
            allowed_sources.add("e4b7475fbb018ad83448b49446dd186ad374e0a925f490ff99fa5870a14fdfc0")
        archived = thaw_json_mapping(match.root.payload)["content"]
        source = archived.get("rules_source")
        return (
            isinstance(source, str)
            and hashlib.sha256(source.encode()).hexdigest() in allowed_sources
            and match.content_hash
            == _hash({**self._content, "board": board, "rules_source": source})
        )

    def lock(
        self,
        match_id: str,
        seat: str,
        number: int,
        command_id: str,
        order: rules.Order,
        *,
        pilot_intent: PilotIntent | None = None,
    ) -> dict[str, Any]:
        if seat not in ("red", "blue") or type(number) is not int or number < 1:
            raise ValueError("Invalid seat or round")
        if not isinstance(command_id, str) or not command_id.strip() or len(command_id) > 200:
            raise ValueError("Invalid command id")
        order = rules.Order.model_validate(order.model_dump(mode="json"))
        with self._transaction(write=True) as db:
            match = self._read(db, match_id)
            if pilot_intent is not None and match.mode != "luna":
                raise ValueError("Only Luna seats may declare a pilot intent")
            label = PilotIntent(pilot_intent).value if pilot_intent is not None else None
            existing = match.commands.get(command_id)
            if existing:
                if (
                    existing.subject.player_id != seat
                    or existing.tick != number
                    or existing.payload.get("pilot_intent") != label
                    or rules.Order.model_validate(existing.payload["order"]) != order
                ):
                    raise ValueError("Command id was already used for a different order")
                return _receipt(existing)
            if match.status != "playing" or match.number != number:
                raise ValueError("Match is not accepting orders for this round")
            if seat in match.ready:
                raise ValueError("Seat already locked an order")
            if pilot_intent is not None and pilot_intent not in available_intents(number):
                raise ValueError("Pilot intent is unavailable in this round")
            current = rules.State.model_validate(match.current)
            if not self._supports_rules(match, current):
                raise ValueError("This active match requires its original rules to resume")
            rules.validate_order(current, seat, order)
            event = self._append(
                db,
                match_id,
                number,
                _LOCK,
                {
                    "command_id": command_id,
                    **({"pilot_intent": label} if label is not None else {}),
                    "order": order.model_dump(mode="json"),
                    "observation_id": match.observation.event_id,
                    "state_hash": _hash(match.current),
                    "content_hash": match.content_hash,
                },
                previous=match.latest,
                seat=seat,
            )
            match.apply(event)
            if len(match.ready) == 2:
                red = rules.Order.model_validate(match.ready["red"].payload["order"])
                blue = rules.Order.model_validate(match.ready["blue"].payload["order"])
                outcome = self._round_compute.handle(
                    rules.RoundRequest(
                        number=number, start=current, orders=rules.Orders(red=red, blue=blue)
                    )
                )
                following = outcome.end if outcome.result else rules.next_state(outcome.end)
                record = self._append(
                    db,
                    match_id,
                    number,
                    _OUTCOME,
                    {
                        "locks": {name: lock.event_id for name, lock in match.ready.items()},
                        "round": outcome.model_dump(mode="json"),
                        "next_state": following.model_dump(mode="json"),
                    },
                    previous=event,
                )
                match.apply(record)
                db.execute("DELETE FROM v2_pilot_pauses WHERE match_id=?", (match_id,))
            return _receipt(event)

    def set_pilot_error(self, match_id: str, number: int, message: str) -> None:
        """Persist a failed external effect only while its planning round is still open."""
        if not message.strip():
            raise ValueError("A pilot pause requires an explanation")
        with self._transaction(write=True) as db:
            match = self._read(db, match_id)
            if match.status == "playing" and match.number == number:
                db.execute(
                    "INSERT OR IGNORE INTO v2_pilot_pauses(match_id,round,message) VALUES(?,?,?)",
                    (match_id, number, message),
                )

    def clear_pilot_error(self, match_id: str) -> None:
        with self._transaction(write=True) as db:
            if not db.execute(
                "SELECT 1 FROM v2_events WHERE match_id=? LIMIT 1", (match_id,)
            ).fetchone():
                raise KeyError("Unknown match")
            db.execute("DELETE FROM v2_pilot_pauses WHERE match_id=?", (match_id,))

    def abort(self, match_id: str) -> None:
        with self._transaction(write=True) as db:
            match = self._read(db, match_id)
            if match.status == "playing":
                self._append(
                    db,
                    match_id,
                    match.number,
                    _ABORT,
                    {"result": "Match aborted."},
                    previous=match.latest,
                )
                db.execute("DELETE FROM v2_pilot_pauses WHERE match_id=?", (match_id,))
