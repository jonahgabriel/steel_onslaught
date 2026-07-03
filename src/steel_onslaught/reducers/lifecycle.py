"""Match lifecycle reducer — Task 18.

Folds MATCH_STARTED / MATCH_TICK / VICTORY_DECLARED / MATCH_ENDED into
``ModelSOMatchState`` and enforces the termination bound: the match always
ends by ``tick == max_ticks``.

Emission vs replay
------------------
When constructed with a bus, the reducer emits the terminal events the plan
assigns to it (VICTORY_DECLARED on a single survivor at the bound; otherwise
MATCH_ENDED for a draw). It does NOT emit MATCH_SCORED — the scoring reducer
(Task 29) is the sole authority for that event and folds the terminal event
into a schema-complete payload. The terminal state transition is applied
inline *before* emission, so a bus-less reducer (the replay path, Task 27)
reaches the identical final state from the same event sequence — the emitted
events are then idempotent re-statements when they come back around via the
bus or the ledger.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from steel_onslaught.bus.protocol import EventBus
from steel_onslaught.contracts.arena import ModelSOArenaBlock
from steel_onslaught.contracts.pilot_overlay import ModelSOResolvedPilotRecord
from steel_onslaught.events.envelope import (
    ModelSOEventEnvelope,
    ModelSOEventSubject,
    SOEventType,
    make_event,
)
from steel_onslaught.match.state import (
    ModelSOMatchState,
    ModelSOMechRuntimeState,
    SOMatchEndReason,
    SOMatchStatus,
)
from steel_onslaught.reducers.errors import ReducerError

_PRODUCER_NODE = "node.reducer.lifecycle"

# Match-scoped events have no single mech/player subject.
_MATCH_SUBJECT = ModelSOEventSubject(mech_id="*", player_id="*")

# Placeholder values for the pre-start (PENDING) state; MATCH_STARTED records
# the real seed and max_ticks from its payload.
_PENDING_SEED = 0
_DEFAULT_MAX_TICKS = 200


# ---------------------------------------------------------------------------
# Typed payloads
# ---------------------------------------------------------------------------


class ModelSOMatchStartedPayload(BaseModel):
    """MATCH_STARTED payload: seed + match config + initial mech states.

    The publisher (match runner) is responsible for building the initial
    ``ModelSOMechRuntimeState`` per mech from its loadout; the reducer only
    validates, so replay needs nothing beyond the ledger.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    seed: int = Field(ge=0)
    max_ticks: int = Field(default=_DEFAULT_MAX_TICKS, gt=0)
    mechs: tuple[ModelSOMechRuntimeState, ...] = Field(min_length=1)
    # Additive, optional: matches emitted from before the terrain feature (and
    # hand-built payloads in older tests) carry no arena and read as open field.
    arena: ModelSOArenaBlock | None = Field(
        default=None, description="Arena terrain (obstacle cells + spawns); None = open field"
    )
    # Additive, optional (W-C, frontier-provider-matrix §5): per-seat resolved
    # pilot-spec provenance — the resolved spec's content hash + each applied
    # overlay id/hash — so a replayed ledger can never silently re-fold with a
    # different model binding. Pre-W-C ledgers carry none and keep folding.
    pilots: tuple[ModelSOResolvedPilotRecord, ...] | None = Field(
        default=None,
        description="Resolved pilot-spec provenance per seat; None = pre-provenance ledger "
        "or fully caller-injected pilots with no spec identity",
    )
    # Additive, optional (rode the same W-C payload change so W-D does not have
    # to grow this payload again): experiment/arm identity for battery runs.
    # The emitter OMITS both when unset — non-experiment payloads are unchanged.
    experiment_id: str | None = Field(
        default=None, description="Experiment this match belongs to (battery runs); None = ad hoc"
    )
    arm_id: str | None = Field(
        default=None, description="Experiment arm within experiment_id; None = ad hoc"
    )

    @model_validator(mode="after")
    def _mech_ids_unique(self) -> ModelSOMatchStartedPayload:
        ids = [mech.mech_id for mech in self.mechs]
        duplicates = sorted({mid for mid in ids if ids.count(mid) > 1})
        if duplicates:
            raise ValueError(f"duplicate mech_ids in match_started payload: {duplicates}")
        return self


class ModelSOVictoryDeclaredPayload(BaseModel):
    """VICTORY_DECLARED payload (also emitted by the failure cascade, Task 26).

    ``extra="ignore"``: Tasks 24/26 emit this event in parallel work and may
    attach additional telemetry keys; this reducer cannot be edited by them,
    so it must tolerate additive payload evolution.
    """

    model_config = ConfigDict(extra="ignore", frozen=True)

    winner_player_id: str
    reason: SOMatchEndReason


class ModelSOMatchEndedPayload(BaseModel):
    """MATCH_ENDED payload — final re-statement (``extra="ignore"``, see above)."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    reason: SOMatchEndReason
    winner_id: str | None = None


# ---------------------------------------------------------------------------
# Reducer
# ---------------------------------------------------------------------------


class ReducerMatchLifecycle:
    """Per-match lifecycle reducer. Construct one per ``match_id``."""

    def __init__(
        self, match_id: str, correlation_id: UUID | None = None, bus: EventBus | None = None
    ) -> None:
        self._correlation_id = correlation_id if correlation_id is not None else uuid4()
        self._bus = bus
        self._state = ModelSOMatchState(
            match_id=match_id,
            seed=_PENDING_SEED,
            max_ticks=_DEFAULT_MAX_TICKS,
        )

    @property
    def state(self) -> ModelSOMatchState:
        return self._state

    def handle(self, event: ModelSOEventEnvelope) -> None:
        """``EventHandler``-shaped adapter for ``EventBus.subscribe``."""
        self.apply(event)

    def apply(self, event: ModelSOEventEnvelope) -> ModelSOMatchState:
        """Fold one event into match state; returns the (new) current state.

        Non-lifecycle events are ignored so the replay engine can feed the
        full ledger through every reducer.
        """
        if event.match_id != self._state.match_id:
            raise ReducerError(
                f"match_id_mismatch: reducer owns {self._state.match_id!r}, "
                f"event carries {event.match_id!r}"
            )
        match event.event_type:
            case SOEventType.MATCH_STARTED:
                self._apply_match_started(event)
            case SOEventType.MATCH_TICK:
                self._apply_match_tick(event)
            case SOEventType.VICTORY_DECLARED:
                self._apply_victory_declared(event)
            case SOEventType.MATCH_ENDED:
                self._apply_match_ended(event)
            case _:
                pass  # not a lifecycle event
        return self._state

    # -- event application ---------------------------------------------------

    def _apply_match_started(self, event: ModelSOEventEnvelope) -> None:
        if self._state.status is not SOMatchStatus.PENDING:
            raise ReducerError(
                f"match_already_started: match {self._state.match_id!r} is "
                f"{self._state.status.value}"
            )
        payload = ModelSOMatchStartedPayload.model_validate(event.payload)
        self._state = ModelSOMatchState(
            match_id=self._state.match_id,
            tick=0,
            status=SOMatchStatus.RUNNING,
            seed=payload.seed,
            max_ticks=payload.max_ticks,
            mech_states={mech.mech_id: mech for mech in payload.mechs},
        )

    def _apply_match_tick(self, event: ModelSOEventEnvelope) -> None:
        state = self._state
        if state.status is not SOMatchStatus.RUNNING:
            raise ReducerError(
                f"match_not_running: MATCH_TICK on a {state.status.value} match is rejected"
            )
        expected = state.tick + 1
        if event.tick != expected:
            raise ReducerError(
                f"tick_skip: expected tick {expected}, got {event.tick} — "
                "tick increments are exactly +1"
            )

        if expected < state.max_ticks:
            self._state = state.model_copy(update={"tick": expected})
            return

        # Bound reached: terminate. Single surviving player -> victory;
        # otherwise a draw with no winner.
        survivors = state.surviving_player_ids()
        if len(survivors) == 1:
            winner = next(iter(survivors))
            self._end(
                tick=expected,
                winner_id=winner,
                end_reason=SOMatchEndReason.LAST_MECH_STANDING,
            )
            self._emit(
                SOEventType.VICTORY_DECLARED,
                {
                    "winner_player_id": winner,
                    "reason": SOMatchEndReason.LAST_MECH_STANDING.value,
                },
            )
            return

        self._end(tick=expected, winner_id=None, end_reason=SOMatchEndReason.DRAW_MAX_TICKS)
        self._emit(
            SOEventType.MATCH_ENDED,
            {"reason": SOMatchEndReason.DRAW_MAX_TICKS.value, "winner_id": None},
        )
        # MATCH_SCORED is owned solely by the scoring reducer (Task 29): it folds
        # this MATCH_ENDED into a schema-complete payload (both players' full
        # score blocks, is_draw=True). This reducer must NOT emit a skinny
        # backstop — a partial MATCH_SCORED lacking damage_dealt/the flattened
        # leaderboard keys is a second, malformed event that the strict replay
        # parser rightly rejects.

    def _apply_victory_declared(self, event: ModelSOEventEnvelope) -> None:
        payload = ModelSOVictoryDeclaredPayload.model_validate(event.payload)
        state = self._state
        if state.status is SOMatchStatus.PENDING:
            raise ReducerError("match_not_started: VICTORY_DECLARED before MATCH_STARTED")
        if state.status is SOMatchStatus.ENDED:
            self._require_consistent_terminal(
                winner_id=payload.winner_player_id, end_reason=payload.reason
            )
            return  # idempotent re-statement
        self._end(
            tick=state.tick,
            winner_id=payload.winner_player_id,
            end_reason=payload.reason,
        )

    def _apply_match_ended(self, event: ModelSOEventEnvelope) -> None:
        payload = ModelSOMatchEndedPayload.model_validate(event.payload)
        state = self._state
        if state.status is SOMatchStatus.PENDING:
            raise ReducerError("match_not_started: MATCH_ENDED before MATCH_STARTED")
        if state.status is SOMatchStatus.ENDED:
            self._require_consistent_terminal(
                winner_id=payload.winner_id, end_reason=payload.reason
            )
            return  # idempotent re-statement for replay
        # No preceding VICTORY_DECLARED: this is a draw/abort declaration.
        self._end(tick=state.tick, winner_id=payload.winner_id, end_reason=payload.reason)

    # -- helpers ---------------------------------------------------------------

    def _end(self, tick: int, winner_id: str | None, end_reason: SOMatchEndReason) -> None:
        state = self._state
        self._state = ModelSOMatchState(
            match_id=state.match_id,
            tick=tick,
            status=SOMatchStatus.ENDED,
            seed=state.seed,
            max_ticks=state.max_ticks,
            mech_states=state.mech_states,
            winner_id=winner_id,
            end_reason=end_reason,
        )

    def _require_consistent_terminal(
        self, winner_id: str | None, end_reason: SOMatchEndReason
    ) -> None:
        state = self._state
        if state.winner_id != winner_id or state.end_reason != end_reason:
            raise ReducerError(
                "conflicting_terminal_state: match already ended with "
                f"winner={state.winner_id!r}, reason={state.end_reason!r}; "
                f"re-statement carries winner={winner_id!r}, reason={end_reason!r}"
            )

    def _emit(self, event_type: SOEventType, payload: dict[str, Any]) -> None:
        """Publish a reducer-produced event; no-op without a bus (replay path)."""
        if self._bus is None:
            return
        self._bus.publish(
            make_event(
                match_id=self._state.match_id,
                correlation_id=self._correlation_id,
                tick=self._state.tick,  # bus re-stamps tick + sequence_in_tick
                sequence_in_tick=0,
                event_type=event_type,
                producer_node=_PRODUCER_NODE,
                subject=_MATCH_SUBJECT,
                payload=payload,
            )
        )
