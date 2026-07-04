"""Round structure + initiative + event builders — card system Phase 2.

Phase 2 groups execution into ROUNDS of ``round_length`` ticks. This module owns
the small, pure, deterministic pieces the runner needs to drive that structure:

- **Plan-phase schedule.** Every ``round_length`` ticks is a *plan phase* (deal +
  program + ``PLAN_COMMITTED``); the ticks between are *execution ticks* that
  resolve one register each (:mod:`steel_onslaught.cards.registers`).
- **Initiative.** The priority-tie tiebreak, derived from *chassis agility +
  boiler* (design). Agility is the chassis turn rate; the boiler's pressure
  regeneration is the secondary nudge. Deterministic and ledger-derivable.
- **Event builders.** ``PLAN_COMMITTED`` / ``REGISTER_RESOLVED`` envelope factories
  wrapping ``make_event`` (the honest first-class event types added at 0f2d575 /
  card Phase 1) so every emission carries a linked ONEX envelope.

Everything here is a pure function — no wall-clock, no randomness, no I/O.
"""

from __future__ import annotations

from uuid import UUID

from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.contracts.chassis import ModelSOChassisSpec
from steel_onslaught.events.card_payloads import (
    ModelSOPlanCommittedPayload,
    ModelSORegisterResolvedPayload,
)
from steel_onslaught.events.envelope import (
    ModelSOEventEnvelope,
    ModelSOEventSubject,
    SOEventType,
    make_event,
)

_PRODUCER_NODE = "node.cards.register_reducer"

# Initiative weighting: chassis agility (turn rate) dominates, the boiler's
# pressure regeneration is the secondary nudge. Only a deterministic TIEBREAK on
# equal card priority, so the exact weights don't affect correctness — they're
# documented and tunable. Turn rate is scaled well above realistic regen values
# so agility always outranks the boiler term.
_AGILITY_WEIGHT = 1000


# ---------------------------------------------------------------------------
# Plan-phase schedule
# ---------------------------------------------------------------------------


def is_plan_phase(tick: int, round_length: int) -> bool:
    """True iff ``tick`` opens a new round (a plan phase: deal + program + commit)."""
    if round_length < 1:
        raise ValueError(f"round_length must be >= 1, got {round_length}")
    if tick < 0:
        raise ValueError(f"tick must be >= 0, got {tick}")
    return tick % round_length == 0


def round_number(tick: int, round_length: int) -> int:
    """Zero-based index of the round ``tick`` belongs to."""
    if round_length < 1:
        raise ValueError(f"round_length must be >= 1, got {round_length}")
    if tick < 0:
        raise ValueError(f"tick must be >= 0, got {tick}")
    return tick // round_length


def register_index_for_tick(tick: int, round_length: int) -> int:
    """Which register index an execution tick resolves within its round (``0..R-1``).

    Tick 0 of a round is register 0, tick 1 is register 1, and so on — the plan
    phase at the round boundary is register 0's tick (the round both commits and
    begins resolving at its opening tick).
    """
    if round_length < 1:
        raise ValueError(f"round_length must be >= 1, got {round_length}")
    if tick < 0:
        raise ValueError(f"tick must be >= 0, got {tick}")
    return tick % round_length


# ---------------------------------------------------------------------------
# Initiative (priority-tie tiebreak) — chassis agility + boiler
# ---------------------------------------------------------------------------


def seat_initiative(chassis: ModelSOChassisSpec, boiler: ModelSOBoilerState) -> int:
    """Priority-tie initiative for a seat — chassis agility + boiler (design).

    Agility is the chassis ``base_turn_rate`` (how fast it re-orients); the
    boiler's ``regeneration_per_tick`` is the secondary responsiveness nudge. A
    more agile, higher-regen mech acts earlier on equal card priority. Pure and
    ledger-derivable (both inputs are recorded on ``MATCH_STARTED`` / folded
    boiler state), so replay reconstructs the same initiative.
    """
    return chassis.constraints.base_turn_rate * _AGILITY_WEIGHT + boiler.regeneration_per_tick


# ---------------------------------------------------------------------------
# Event builders (first-class card events, honest 0f2d575 pattern)
# ---------------------------------------------------------------------------


def build_plan_committed_event(
    *,
    match_id: str,
    correlation_id: UUID,
    tick: int,
    mech_id: str,
    player_id: str,
    payload: ModelSOPlanCommittedPayload,
    sequence_in_tick: int = 0,
) -> ModelSOEventEnvelope:
    """Build a ``PLAN_COMMITTED`` envelope for a seat's committed register program."""
    return make_event(
        match_id=match_id,
        correlation_id=correlation_id,
        tick=tick,
        sequence_in_tick=sequence_in_tick,
        event_type=SOEventType.PLAN_COMMITTED,
        producer_node=_PRODUCER_NODE,
        subject=ModelSOEventSubject(mech_id=mech_id, player_id=player_id),
        payload=payload.model_dump(mode="json"),
    )


def build_register_resolved_event(
    *,
    match_id: str,
    correlation_id: UUID,
    tick: int,
    mech_id: str,
    player_id: str,
    payload: ModelSORegisterResolvedPayload,
    sequence_in_tick: int,
) -> ModelSOEventEnvelope:
    """Build a ``REGISTER_RESOLVED`` envelope for one register's resolution.

    ``sequence_in_tick`` carries the simultaneous-resolution order within the
    tick (the ``priority_rank`` the reducer assigned), so the ledger preserves the
    priority order even under the ``(tick, sequence_in_tick)`` ordering authority.
    """
    return make_event(
        match_id=match_id,
        correlation_id=correlation_id,
        tick=tick,
        sequence_in_tick=sequence_in_tick,
        event_type=SOEventType.REGISTER_RESOLVED,
        producer_node=_PRODUCER_NODE,
        subject=ModelSOEventSubject(mech_id=mech_id, player_id=player_id),
        payload=payload.model_dump(mode="json"),
    )
