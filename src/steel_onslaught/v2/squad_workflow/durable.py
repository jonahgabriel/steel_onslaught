"""One append authority for team submissions, canonical unit facts and their joined outcome."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from copy import deepcopy
from pathlib import Path
from threading import RLock
from typing import Any, Final, Literal, Self

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow.bindings import bind
from steel_onslaught.v2.squad_workflow.models import (
    Journal,
    OrderCommand,
    OrderLocked,
    RoundResolved,
    Wire,
    identity,
)
from steel_onslaught.v2.squad_workflow.workflow import SquadWorkflow

from ...nodes.node_steel_match_ledger_effect.handlers.handler_steel_match_ledger import (
    HandlerSteelMatchLedger,
)
from ...nodes.node_steel_match_ledger_effect.models.model_steel_ledger_entry import (
    ModelSteelLedgerEntry,
)
from ...nodes.node_steel_match_manifest_compute.models.model_steel_manifest_request import (
    ModelSteelManifestRequest,
)
from ...nodes.node_steel_match_manifest_compute.models.model_steel_match_manifest import (
    ModelSteelMatchManifest,
)
from ...nodes.node_steel_team_admission_orchestrator.handlers import handler_steel_team_admission
from ...nodes.node_steel_team_admission_orchestrator.models.model_steel_team_command import (
    ModelSteelTeamCommand,
)
from ...nodes.node_steel_team_admission_orchestrator.models.model_steel_team_lock import (
    ModelSteelTeamLock,
)
from ...nodes.node_steel_team_admission_orchestrator.models.model_steel_team_receipt import (
    ModelSteelTeamReceipt,
)
from ...nodes.node_steel_team_admission_orchestrator.models.model_steel_team_request import (
    ModelSteelTeamRequest,
)

type Frame = dict[str, Any]
type Prepared = tuple[list[str], dict[str, Frame], dict[str, dict[str, dict[str, rules.Order]]]]
type Prepare = Callable[[rules.State, ModelSteelMatchManifest, Frame | None], Prepared]
SIDES: Final[tuple[rules.Team, rules.Team]] = ("red", "blue")


class MissingMatchError(LookupError):
    """No start record exists for this match."""


class MatchStart(Wire):
    version: Literal["five-ledger.v1"]
    opening: Journal
    context: str


class RoundCommit(Wire):
    parents: tuple[str, str]
    units: tuple[OrderLocked, ...]
    result: RoundResolved


class DurableSquad:
    """Operator interface. The host authenticates each seat and exposes only its own projection."""

    def __init__(
        self, match_id: str, path: Path | str, prepare: Prepare, *, read_only: bool = False
    ) -> None:
        self.match_id = match_id
        self._prepare = prepare
        self._writer = RLock()
        self._admit = bind(
            handler_steel_team_admission.HandlerSteelTeamAdmission,
            ModelSteelTeamRequest,
            ModelSteelTeamLock,
            "ORCHESTRATOR_GENERIC",
        )
        self._ledger = bind(
            HandlerSteelMatchLedger,
            ModelSteelLedgerEntry,
            bool,
            "EFFECT_GENERIC",
            factory=lambda: HandlerSteelMatchLedger(path, read_only=read_only),
        )
        self._sequence = 0
        self._pending: dict[rules.Team, ModelSteelTeamLock] = {}
        self._prior: dict[str, ModelSteelTeamLock] = {}
        self._ids: dict[tuple[int, rules.Team], str] = {}
        self.rounds: list[Frame] = []
        self._read_only = read_only

    def close(self) -> None:
        self._ledger.close()

    def _open(self, start: MatchStart, workflow: SquadWorkflow) -> None:
        if (
            start.opening.match_id != self.match_id
            or start.opening.records
            or not workflow.manifest
        ):
            raise ValueError("Expected a sealed, empty match opening.")
        self._workflow = workflow
        self.manifest = workflow.manifest
        self.state = self.manifest.initial
        self.metadata = json.loads(start.context)
        self._current: Prepared | None = self._prepare(self.state, self.manifest, None)
        self._sequence = 1

    @classmethod
    def start(
        cls,
        match_id: str,
        path: Path | str,
        request: ModelSteelManifestRequest,
        prepare: Prepare,
        metadata: Frame,
    ) -> Self:
        workflow = SquadWorkflow.create_five(match_id, request)
        start = MatchStart(
            version="five-ledger.v1",
            opening=workflow.snapshot,
            context=json.dumps(metadata, allow_nan=False, separators=(",", ":")),
        )
        session = cls(match_id, path, prepare)
        try:
            session._open(start, workflow)
            if not session._ledger.handle(
                ModelSteelLedgerEntry(
                    match_id=match_id,
                    sequence=0,
                    round=0,
                    kind="start",
                    command_id="start",
                    payload=start.model_dump_json(),
                )
            ):
                raise ValueError("Match already exists. Resume its original journal.")
            return session
        except BaseException:
            session.close()
            raise

    @classmethod
    def load(
        cls,
        match_id: str,
        path: Path | str,
        prepare: Prepare,
        *,
        recover: bool = True,
        defer_resolution: bool = False,
    ) -> Self:
        session = cls(match_id, path, prepare, read_only=not recover)
        try:
            history = session._ledger.read(match_id)
            if not history:
                raise MissingMatchError("Unknown match")
            start = MatchStart.model_validate_json(history[0].payload)
            session._open(start, SquadWorkflow.restore(start.opening.model_dump_json()))
            session._catch_up(history)
            if recover and not defer_resolution:
                session._resolve_pending()
            return session
        except BaseException:
            session.close()
            raise

    @property
    def prepared(self) -> Prepared | None:
        # Never hand the trusted menu to an agent by reference.
        if self._current is None:
            return None
        hidden, views, menus = self._current
        return (
            list(hidden),
            deepcopy(views),
            {
                side: {k: dict(menu) for k, menu in choices.items()}
                for side, choices in menus.items()
            },
        )

    @property
    def observation_id(self) -> str:
        return self._workflow.observation

    @property
    def locked(self) -> dict[str, dict[str, str]]:
        return {side: dict(lock.command.labels) for side, lock in self._pending.items()}

    @property
    def calls(self) -> dict[str, str]:
        return {
            side: lock.command.call_id
            for side, lock in self._pending.items()
            if lock.command.call_id is not None
        }

    def command_id(self, turn: int, side: rules.Team) -> str | None:
        return self._ids.get((turn, side))

    def journal(self) -> str:
        """Private completed unit chains only. The match ledger also holds pending team locks."""
        return self._workflow.dump_journal()

    def verify(self) -> None:
        self._workflow.verify()

    def _validate(self, command: ModelSteelTeamCommand, side: rules.Team) -> ModelSteelTeamLock:
        if self._current is None:
            raise ValueError("The match has ended.")
        if side in self._pending:
            raise ValueError("The team already committed an order.")
        return self._admit.handle(
            ModelSteelTeamRequest(
                command=command,
                match_id=self.match_id,
                turn=self.state.number,
                side=side,
                state=self.state,
                observation_id=self.observation_id,
                menus=self._current[2][side],
            )
        )

    def _accept(self, lock: ModelSteelTeamLock) -> None:
        cmd = lock.command
        self._pending[cmd.side] = self._prior[cmd.command_id] = lock
        self._ids[cmd.turn, cmd.side] = cmd.command_id
        self._sequence += 1

    def _parents(self) -> tuple[str, str]:
        return self._pending["red"].receipt.receipt_id, self._pending["blue"].receipt.receipt_id

    @property
    def pending_resolution(self) -> str | None:
        if len(self._pending) != 2:
            return None
        return identity("resolve", self.match_id, {"turn": self.state.number}, self._parents())

    def _commands(self) -> tuple[OrderCommand, ...]:
        orders = []
        for unit in self.state.living:
            team = self._pending[rules.team_of(unit)]
            orders.append(
                OrderCommand(
                    match_id=self.match_id,
                    round=self.state.number,
                    tank_id=unit,
                    command_id=identity(
                        "unit", self.match_id, {"unit": unit}, (team.receipt.receipt_id,)
                    ),
                    observation_id=self.observation_id,
                    order=team.orders[unit],
                )
            )
        return tuple(orders)

    def _publish(self, stage: SquadWorkflow, commit: RoundCommit) -> None:
        if self._current is None:
            raise ValueError("Outcome after match end.")
        outcome = commit.result.payload
        hidden, views, _ = self._current
        raw = outcome.model_dump(mode="json")
        frame: Frame = dict(
            turn=outcome.number,
            before=self.state.model_dump(mode="json"),
            after=raw["state"],
            events=raw["events"],
            paths=raw["paths"],
            orders=raw["orders"],
            choices={
                k: self._pending[rules.team_of(k)].command.labels[k] for k in self.state.living
            },
            views=views,
            cloaked=hidden,
        )
        if self.calls:
            frame["calls"] = {s: self.calls[s] for s in SIDES if s in self.calls}
        upcoming = None if outcome.winner else self._prepare(outcome.state, self.manifest, frame)
        self._workflow, self.state, self._current = stage, outcome.state, upcoming
        self.rounds.append(frame)
        self._pending.clear()
        self._sequence += 1

    def _catch_up(self, history: tuple[ModelSteelLedgerEntry, ...]) -> None:
        """Only fold committed outcomes here. This path never invokes resolution or controllers."""
        if len(history) < self._sequence:
            raise ValueError("Match history was truncated.")
        for entry in history[self._sequence :]:
            if entry.round != self.state.number or entry.kind == "start":
                raise ValueError("Unexpected match position.")
            if entry.kind == "outcome":
                commit = RoundCommit.model_validate_json(entry.payload)
                if (
                    entry.command_id != self.pending_resolution
                    or commit.parents != self._parents()
                    or tuple(f.payload for f in commit.units) != self._commands()
                ):
                    raise ValueError("Outcome does not join the committed team commands.")
                stage = self._workflow.candidate((*commit.units, commit.result))
                self._publish(stage, commit)
            else:
                lock = ModelSteelTeamLock.model_validate_json(entry.payload)
                if entry.command_id != "lock." + lock.command.command_id or lock != self._validate(
                    lock.command, entry.kind
                ):
                    raise ValueError("Committed order does not match its frozen observation.")
                self._accept(lock)

    def refresh(self) -> None:
        """Bring the view up to the last committed position without resolving pending turns."""
        with self._writer:
            self._catch_up(self._ledger.read(self.match_id))

    def resolve_pending(self) -> None:
        """Join exactly the pending work whose controller proofs were checked by the caller."""
        with self._writer:
            expected = self.pending_resolution
            self._refresh()
            if self.pending_resolution != expected:
                raise ValueError("Pending submissions changed during verification.")
            self._resolve_pending()

    def _resolve_pending(self) -> None:
        work = self.pending_resolution
        if work is None:
            return
        # Candidate facts stay private until the single outcome append succeeds.
        stage = self._workflow.candidate()
        for command in self._commands():
            if stage.submit(command).status != "accepted":
                raise ValueError("An admitted team lock failed unit validation.")
        records = stage.snapshot.records[len(self._workflow.snapshot.records) :]
        commit = RoundCommit.model_validate(
            dict(parents=self._parents(), units=records[:-1], result=records[-1])
        )
        self._ledger.handle(
            ModelSteelLedgerEntry(
                match_id=self.match_id,
                sequence=self._sequence,
                round=self.state.number,
                kind="outcome",
                command_id=work,
                payload=commit.model_dump_json(),
            )
        )
        self._publish(stage, commit)

    def _command(
        self,
        side: rules.Team,
        labels: Mapping[str, str],
        turn: int,
        command_id: str,
        call_id: str | None,
        observation_id: str | None,
    ) -> ModelSteelTeamCommand:
        if not isinstance(labels, Mapping) or not isinstance(command_id, str):
            raise ValueError("Expected a command ID and one choice per ally.")
        prior = self._prior.get(command_id)
        if observation_id is None:
            observation_id = prior.command.observation_id if prior else self.observation_id
        return ModelSteelTeamCommand(
            match_id=self.match_id,
            turn=turn,
            side=side,
            labels=dict(labels),
            observation_id=observation_id,
            command_id=command_id,
            call_id=call_id,
        )

    def _check(self, command: ModelSteelTeamCommand) -> ModelSteelTeamLock:
        prior = self._prior.get(command.command_id)
        if prior:
            if prior.command != command:
                raise ValueError("Conflicting command retry.")
            return prior
        return self._validate(command, command.side)

    def _commit(self, lock: ModelSteelTeamLock) -> None:
        cmd = lock.command
        if cmd.command_id not in self._prior:
            self._ledger.handle(
                ModelSteelLedgerEntry(
                    match_id=self.match_id,
                    sequence=self._sequence,
                    round=cmd.turn,
                    kind=cmd.side,
                    command_id="lock." + cmd.command_id,
                    payload=lock.model_dump_json(),
                )
            )
            self._accept(lock)

    def _refresh(self) -> None:
        if self._read_only:
            raise ValueError("Read-only replay.")
        self._catch_up(self._ledger.read(self.match_id))

    def submit(
        self,
        side: rules.Team,
        labels: Mapping[str, str],
        *,
        turn: int,
        command_id: str,
        call_id: str | None = None,
        observation_id: str | None = None,
    ) -> ModelSteelTeamReceipt:
        with self._writer:
            self._refresh()
            command = self._command(side, labels, turn, command_id, call_id, observation_id)
            lock = self._check(command)
            self._commit(lock)
            self._resolve_pending()
            return lock.receipt

    def play(
        self,
        answers: Mapping[str, Mapping[str, str]],
        *,
        calls: Mapping[str, str] | None = None,
        command_ids: Mapping[str, str] | None = None,
    ) -> tuple[rules.State, Frame]:
        with self._writer:
            turn, obs = self.state.number, self.observation_id
            self._refresh()
            if (
                set(answers) != set(SIDES)
                or (calls is not None and set(calls) != set(SIDES))
                or (command_ids is not None and set(command_ids) != set(SIDES))
            ):
                raise ValueError("Expected a complete pair of team commands.")
            pair = [
                self._check(
                    self._command(
                        s,
                        answers[s],
                        turn,
                        command_ids[s] if command_ids is not None else f"team-{turn}-{s}",
                        calls[s] if calls is not None else None,
                        obs,
                    )
                )
                for s in SIDES
            ]
            if pair[0].command.command_id == pair[1].command.command_id:
                raise ValueError("Team commands must have distinct identities.")
            for lock in pair:
                self._commit(lock)
            self._resolve_pending()
            return self.state, self.rounds[turn - 1]
