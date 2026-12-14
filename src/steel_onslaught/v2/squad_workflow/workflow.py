"""Headless squad composition, serialized writer and versioned replay journal."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from copy import copy
from importlib.resources import as_file, files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, Self

from omnibase_core.enums.enum_workflow_result import EnumWorkflowResult
from omnibase_core.models.dispatch.model_handler_output import ModelHandlerOutput
from omnibase_core.protocols.runtime.protocol_local_runtime_bus import ProtocolLocalRuntimeBus
from omnibase_core.runtime.runtime_local import RuntimeLocal

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow.bindings import bind
from steel_onslaught.v2.squad_workflow.handler import ResolveReadyRound, RoundCompute
from steel_onslaught.v2.squad_workflow.models import (
    REWIND_CARRIER,
    AdmissionResult,
    Batch,
    Fact,
    Journal,
    OrderCommand,
    RewindPoint,
    RewindSpent,
    Submission,
    identity,
)

from ...nodes.node_steel_match_manifest_compute.handlers.handler_steel_match_manifest import (
    HandlerSteelMatchManifest,
)
from ...nodes.node_steel_match_manifest_compute.models.model_steel_manifest_request import (
    ModelSteelManifestRequest,
)
from ...nodes.node_steel_match_manifest_compute.models.model_steel_match_manifest import (
    ModelSteelMatchManifest,
)
from ...nodes.node_steel_round_resolve_compute.handlers.handler_steel_round_resolve import (
    HandlerSteelRoundResolve,
)
from ...nodes.node_steel_round_resolve_compute.models.model_steel_round_request import (
    ModelSteelRoundRequest,
)

if TYPE_CHECKING:
    from ...nodes.node_steel_match_projection_reducer.models.model_steel_projection import (
        ModelSteelProjection,
    )


class _InjectedComputeRuntime(RuntimeLocal):
    """Local compute port on Core versions without host handlers."""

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


def _manifest(request: ModelSteelManifestRequest) -> ModelSteelMatchManifest:
    compiler = bind(
        HandlerSteelMatchManifest,
        ModelSteelManifestRequest,
        ModelSteelMatchManifest,
        "COMPUTE_GENERIC",
    )
    return compiler.handle(request)


def _resolver(manifest: ModelSteelMatchManifest) -> RoundCompute:
    handler = bind(HandlerSteelRoundResolve, ModelSteelRoundRequest, rules.Round, "COMPUTE_GENERIC")

    def compute(state: rules.State, orders: Mapping[str, rules.Order]) -> rules.Round:
        return handler.handle(
            ModelSteelRoundRequest(manifest=manifest, state=state, orders=dict(orders))
        )

    return compute


class SquadWorkflow:
    """The private journal is serializable by the operator; public views redact unpaired orders."""

    def __init__(self, journal: Journal, compute: RoundCompute | None) -> None:
        # The reducer imports the journal wire types from this package.
        from ...nodes.node_steel_match_projection_reducer.handlers import (
            handler_steel_match_projection as reducer,
        )
        from ...nodes.node_steel_match_projection_reducer.models import (
            model_steel_projection_request as request,
        )
        from ...nodes.node_steel_match_projection_reducer.models.model_steel_projection import (
            ModelSteelProjection,
        )

        self._writer = threading.Lock()
        manifest = journal.manifest
        if manifest and compute is not None:
            raise ValueError("A sealed match cannot override its compute binding.")
        self._compute = _resolver(manifest) if manifest else compute
        self._reducer = bind(
            reducer.HandlerSteelMatchProjection,
            request.ModelSteelProjectionRequest,
            ModelHandlerOutput,
            "REDUCER_GENERIC",
        )
        self._journal = journal
        if journal.rewind_window_rounds > journal.initial.round_limit:
            raise ValueError("Rewind window exceeds the match round limit.")
        initial = ModelSteelProjection(
            journal.match_id, journal.initial, manifest.behavior_hash if manifest else None
        )
        self._projection = self._fold(initial, journal.records)

    def _fold(
        self, previous: ModelSteelProjection, facts: tuple[Fact, ...]
    ) -> ModelSteelProjection:
        from ...nodes.node_steel_match_projection_reducer.models import (
            model_steel_projection_request as request,
        )
        from ...nodes.node_steel_match_projection_reducer.models.model_steel_projection import (
            ModelSteelProjection,
        )

        result = self._reducer.handle(
            request.ModelSteelProjectionRequest(previous, facts, self._journal)
        )
        (projection,) = result.projections
        if not isinstance(projection, ModelSteelProjection):
            raise ValueError("The reducer returned an invalid squad projection.")
        return projection

    @classmethod
    def create_five(cls, match_id: str, request: ModelSteelManifestRequest) -> Self:
        manifest = _manifest(request)
        return cls(
            Journal(version=2, match_id=match_id, initial=manifest.initial, manifest=manifest), None
        )

    @property
    def manifest(self) -> ModelSteelMatchManifest | None:
        """Frozen operator inputs. Keep these out of the public view."""
        return self._journal.manifest

    def verify(self) -> None:
        """Independently recompute every sealed round. Ordinary restore only folds facts."""
        with self._writer:
            if self._journal.manifest is None or self._compute is None:
                raise ValueError("Verification requires a sealed match.")
            state = self._journal.initial
            for recorded in self._projection.rounds:
                actual = self._compute(state, recorded.orders)
                if actual != recorded:
                    raise ValueError(f"Round {recorded.number} differs from the sealed rules.")
                state = actual.state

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
        journal = Journal.model_validate_json(blob)
        if journal.manifest and _manifest(journal.manifest.request) != journal.manifest:
            raise ValueError("The saved manifest differs from its ordered inputs.")
        return cls(journal, compute)

    @property
    def snapshot(self) -> Journal:
        """Immutable private facts for an operator-owned persistence boundary."""
        with self._writer:
            return self._journal

    @property
    def observation(self) -> str:
        with self._writer:
            return self._projection.observation()

    def candidate(self, committed: tuple[Fact, ...] = ()) -> Self:
        """Stage work on a private copy. A submitted batch replaces, never mutates, its base."""
        with self._writer:
            stage = copy(self)
            stage._writer = threading.Lock()
            if committed:
                stage._projection = self._fold(self._projection, committed)
                stage._journal = self._journal.model_copy(
                    update={"records": self._journal.records + committed}
                )
            return stage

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
        """Present recorded results without disclosing the private draw key."""
        private: dict[str, Any] = {"tuning": {"combat": {"seed"}}}

        def present(outcome: rules.Round) -> dict[str, Any]:
            return outcome.model_dump(mode="json", exclude={"state": private})

        with self._writer:
            p = self._projection
            return {
                "match_id": p.match_id,
                "round": p.state.number,
                "status": "finished" if p.state.winner else "playing",
                "result": p.state.winner,
                "current": p.state.model_dump(mode="json", exclude=private),
                "ready": {tank: tank in p.pending for tank in p.state.living},
                "rounds": [present(r) for r in p.rounds],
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
                            "discarded": [present(r) for r in p.discarded],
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
                projection = self._fold(p, batch.records)
                updated = self._journal.model_copy(
                    update={"records": self._journal.records + batch.records}
                )
                self._journal, self._projection = updated, projection
            return batch.receipt
