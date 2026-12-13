"""Headless four-tank composition, serialized writer and versioned replay journal."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field, replace
from importlib.resources import as_file, files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Self

from omnibase_core.enums.enum_workflow_result import EnumWorkflowResult
from omnibase_core.protocols.runtime.protocol_local_runtime_bus import ProtocolLocalRuntimeBus
from omnibase_core.runtime.runtime_local import RuntimeLocal

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow.handler import ResolveReadyRound, RoundCompute
from steel_onslaught.v2.squad_workflow.models import (
    REWIND_CARRIER,
    AdmissionResult,
    Batch,
    Fact,
    Journal,
    OrderCommand,
    OrderLocked,
    Prior,
    RewindPoint,
    RewindSpent,
    Submission,
    identity,
    observation_id,
)


class _InjectedComputeRuntime(RuntimeLocal):
    """Test seam for an injected compute port on Core versions without host handlers."""

    def __init__(self, contract: Path, scratch: Path, input_path: Path, compute: RoundCompute):
        super().__init__(
            contract,
            state_root=scratch,
            input_path=input_path,
            timeout=5,
            backend_overrides={"event_bus": "inmemory"},
        )
        self._compute = compute

    def _instantiate_handler(
        self, module_name: str, class_name: str, *, bus: ProtocolLocalRuntimeBus | None = None
    ) -> object:
        if (module_name, class_name) == (ResolveReadyRound.__module__, ResolveReadyRound.__name__):
            return ResolveReadyRound(self._compute)
        return super()._instantiate_handler(module_name, class_name, bus=bus)


@dataclass
class _Projection:
    match_id: str
    state: rules.State
    pending: dict[str, OrderLocked] = field(default_factory=dict)
    prior: dict[str, Prior] = field(default_factory=dict)
    rounds: tuple[rules.Round, ...] = ()

    heads: tuple[str, ...] = ()
    fork: RewindSpent | None = None
    discarded: tuple[rules.Round, ...] = ()

    def observation(self) -> str:
        base = observation_id(self.match_id, self.state)
        if self.fork is None:
            return base
        return identity("observation", self.match_id, {"base": base}, (self.fork.event_id,))

    def rewind_parents(self, number: int, journal: Journal) -> tuple[str, str]:
        if self.fork or self.pending or not 1 <= number <= len(self.rounds):
            raise ValueError("This round is unavailable for a rewind.")
        if len(self.rounds) - number >= journal.rewind_window_rounds:
            raise ValueError("This round is outside the rewind window.")
        if REWIND_CARRIER not in self.rounds[number - 1].orders:
            raise ValueError("The equipped tank was already destroyed at that checkpoint.")
        checkpoint = (
            self.heads[number - 2] if number > 1 else observation_id(self.match_id, journal.initial)
        )
        return self.heads[-1], checkpoint

    def apply(self, facts: tuple[Fact, ...], journal: Journal) -> _Projection:
        """Validate a candidate batch on a copy, including a recovered journal."""
        projected = replace(self, pending=self.pending.copy(), prior=self.prior.copy())
        for fact in facts:
            state = projected.state
            expected = identity(
                fact.kind, self.match_id, fact.payload.model_dump(mode="json"), fact.caused_by
            )
            if fact.event_id != expected:
                raise ValueError("Squad journal event identity or content differs")
            if isinstance(fact, RewindSpent):
                number = fact.payload.round
                if fact.caused_by != projected.rewind_parents(number, journal):
                    raise ValueError("Rewind references the wrong journal head or checkpoint.")
                projected.fork = fact
                projected.discarded = projected.rounds[number - 1 :]
                projected.rounds = projected.rounds[: number - 1]
                projected.heads = projected.heads[: number - 1]
                projected.state = (
                    projected.rounds[-1].state if projected.rounds else journal.initial
                )
                continue
            if state.winner is not None:
                raise ValueError("Squad journal has events after the battle finished")
            if isinstance(fact, OrderLocked):
                cmd = fact.payload
                if (
                    cmd.match_id != self.match_id
                    or cmd.round != state.number
                    or cmd.observation_id != projected.observation()
                    or cmd.command_id in projected.prior
                    or cmd.tank_id in projected.pending
                    or cmd.tank_id not in state.living
                    or fact.caused_by != (cmd.command_id,)
                ):
                    raise ValueError("Squad journal contains a misplaced or duplicate lock")
                if projected.fork and state.number == projected.fork.payload.round:
                    changed = cmd.order != projected.discarded[0].orders[cmd.tank_id]
                    if changed != (cmd.tank_id == REWIND_CARRIER):
                        raise ValueError("Only the equipped tank changes its locked order.")
                rules.validate_order(state, cmd.tank_id, cmd.order)
                projected.pending[cmd.tank_id] = fact
                projected.prior[cmd.command_id] = Prior(
                    lock=fact,
                    receipt=AdmissionResult(
                        status="accepted",
                        receipt_id=fact.event_id,
                        resolved=set(projected.pending) == set(state.living),
                    ),
                )
            else:
                if set(projected.pending) != set(state.living):
                    raise ValueError("Squad outcome is missing a living tank's lock")
                locked = [projected.pending[k] for k in state.living]
                outcome = fact.payload
                if (outcome.state.size, outcome.state.mirrored) != (state.size, state.mirrored):
                    raise ValueError("Squad outcome changed the arena size or orientation")
                if outcome.state.tuning != state.tuning:
                    raise ValueError("Squad outcome changed the match ruleset.")
                if outcome.state.round_limit != state.round_limit:
                    raise ValueError("Squad outcome changed the round limit")
                if outcome.state.guilds != state.guilds or any(
                    outcome.state.tanks[k].loadout != state.tanks[k].loadout for k in rules.TANK_IDS
                ):
                    raise ValueError("Squad outcome changed the guild overlay or tank loadout")
                if (
                    fact.caused_by != tuple(entry.event_id for entry in locked)
                    or outcome.number != state.number
                    or outcome.orders
                    != {entry.payload.tank_id: entry.payload.order for entry in locked}
                    or outcome.state.number != state.number + int(outcome.state.winner is None)
                ):
                    raise ValueError("Squad outcome disagrees with its accepted orders")
                projected.rounds += (outcome,)
                projected.heads += (fact.event_id,)
                projected.pending.clear()
                projected.state = outcome.state
        if projected.pending and set(projected.pending) == set(projected.state.living):
            raise ValueError("Squad journal ended before the authoritative outcome")
        return projected


class SquadWorkflow:
    """The private journal is serializable by the operator; public views redact unpaired orders."""

    def __init__(self, journal: Journal, compute: RoundCompute | None) -> None:
        self._writer = threading.Lock()
        self._compute = compute
        self._journal = journal
        if journal.rewind_window_rounds > journal.initial.round_limit:
            raise ValueError("Rewind window exceeds the match round limit.")
        self._projection = _Projection(journal.match_id, journal.initial).apply(
            journal.records, journal
        )

    @classmethod
    def create(
        cls,
        match_id: str,
        start_state: rules.State,
        *,
        compute: RoundCompute | None = None,
        rewind_window_rounds: int = 0,
    ) -> Self:
        return cls(
            Journal(
                version=1,
                match_id=match_id,
                initial=start_state,
                rewind_window_rounds=rewind_window_rounds,
            ),
            compute,
        )

    @classmethod
    def restore(cls, blob: str, *, compute: RoundCompute | None = None) -> Self:
        return cls(Journal.model_validate_json(blob), compute)

    def dump_journal(self) -> str:
        with self._writer:
            return self._journal.model_dump_json()

    def redo(self, number: int, order: rules.Order, expected_head: str) -> Self:
        """Build a revised timeline. Publish it only after every order is accepted."""
        with self._writer:
            p = self._projection
            parents = p.rewind_parents(number, self._journal)
            if parents[0] != expected_head:
                raise ValueError("The match advanced after this rewind was offered.")
            point = RewindPoint(round=number)
            marker = RewindSpent(
                event_id=identity(
                    "rewind_spent", p.match_id, point.model_dump(mode="json"), parents
                ),
                caused_by=parents,
                payload=point,
            )
            original = p.rounds[number - 1]
            if order == original.orders[REWIND_CARRIER]:
                raise ValueError("Choose a different order for the equipped tank.")
            branch = type(self)(
                self._journal.model_copy(update={"records": (*self._journal.records, marker)}),
                self._compute,
            )
        obs = branch.view()["observation_id"]
        for tank, locked in original.orders.items():
            receipt = branch.submit(
                OrderCommand(
                    match_id=self._journal.match_id,
                    round=number,
                    tank_id=tank,
                    command_id=f"{marker.event_id}-{tank}",
                    observation_id=obs,
                    order=order if tank == REWIND_CARRIER else locked,
                )
            )
            if receipt.status != "accepted":
                raise ValueError(f"Replacement order rejected: {receipt.reason}")
        return branch

    def view(self) -> dict[str, Any]:
        with self._writer:
            p = self._projection
            return {
                "match_id": p.match_id,
                "round": p.state.number,
                "status": "finished" if p.state.winner else "playing",
                "result": p.state.winner,
                "current": p.state.model_dump(mode="json"),
                "ready": {tank: tank in p.pending for tank in p.state.living},
                "rounds": [r.model_dump(mode="json") for r in p.rounds],
                "observation_id": p.observation(),
                **(
                    {"rewindHead": p.heads[-1] if p.heads else None}
                    if self._journal.rewind_window_rounds
                    else {}
                ),
                **(
                    {
                        "rewind": {
                            "event": p.fork.model_dump(mode="json"),
                            "windowRounds": self._journal.rewind_window_rounds,
                            "discarded": [r.model_dump(mode="json") for r in p.discarded],
                        }
                    }
                    if p.fork
                    else {}
                ),
            }

    def submit(self, command: OrderCommand) -> AdmissionResult:
        with self._writer:
            p = self._projection
            submission = Submission(
                match_id=p.match_id,
                state=p.state,
                observation_id=p.observation(),
                pending=p.pending,
                prior=p.prior.get(command.command_id),
                command=command,
            )
            # The pinned RuntimeLocal reads a typed input file and writes a terminal result.
            # These private transient files have no role in replay or command deduplication.
            contract = files(__package__).joinpath("contract.yaml")
            with (
                TemporaryDirectory(prefix="squad-") as directory,
                as_file(contract) as contract_path,
            ):
                scratch = Path(directory)
                input_path = scratch / "input.json"
                input_path.write_text(submission.model_dump_json(), encoding="utf-8")
                if self._compute is None:
                    runtime = RuntimeLocal(
                        contract_path,
                        state_root=scratch,
                        input_path=input_path,
                        backend_overrides={"event_bus": "inmemory"},
                        timeout=5,
                    )
                else:
                    runtime = _InjectedComputeRuntime(
                        contract_path, scratch, input_path, self._compute
                    )
                status = runtime.run()
                batch = runtime.handler_result
            if status != EnumWorkflowResult.COMPLETED or not isinstance(batch, Batch):
                raise RuntimeError(
                    f"Squad contract did not finish: {runtime.last_error or status.value}"
                )
            if batch.records:
                projection = p.apply(batch.records, self._journal)
                updated = self._journal.model_copy(
                    update={"records": self._journal.records + batch.records}
                )
                self._journal, self._projection = updated, projection
            return batch.receipt
