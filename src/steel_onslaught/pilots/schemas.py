"""Pilot observation + decision schemas — Task 14.

The pilot tick reducer (Task 21) builds a ``ModelSOPilotObservation`` per
living mech per tick, calls ``PilotProtocol.decide``, and emits the returned
``ModelSOPilotDecision`` as the ``PILOT_DECISION_MADE`` payload.

Invariants enforced here:
- ``confidence`` is clamped to [0, 1] (not rejected — heuristics may emit raw
  scores outside the band and rely on the clamp).
- ``considered_actions`` must include the chosen action.
- A decision must reference an action that is available given the current
  observation (``validate_decision_against_observation``); e.g. SWITCH_MODE
  requires ``mode_lock_expired`` and FIRE_WEAPON requires a ready weapon the
  boiler can afford. Finer-grained validation (which mode, which target) is
  owned by the downstream intent reducers.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.contracts.card import ModelSOCard

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class SOPilotAction(StrEnum):
    """Action a pilot may choose for a tick."""

    REMAIN = "remain"
    MOVE = "move"
    FIRE_WEAPON = "fire_weapon"
    ACTIVATE_MODULE = "activate_module"
    VENT = "vent"
    SWITCH_MODE = "switch_mode"
    EMERGENCY_SHUTDOWN = "emergency_shutdown"
    DISENGAGE = "disengage"


class SOPilotReasonCode(StrEnum):
    """Why the pilot chose its action (telemetry + decision inspector)."""

    TARGET_IN_RANGE = "target_in_range"
    MODE_ADVANTAGE = "mode_advantage"
    HEAT_CRITICAL = "heat_critical"
    CLOSING_DISTANCE = "closing_distance"
    MAINTAIN_RANGE = "maintain_range"
    LOW_HP_RETREAT = "low_hp_retreat"
    LOW_CONFIDENCE_HOLD = "low_confidence_hold"
    PRESSURE_RECOVERY = "pressure_recovery"
    PREDICTED_INTERCEPT = "predicted_intercept"
    EVADE_SENSOR_LOCK = "evade_sensor_lock"
    NO_VIABLE_ACTION = "no_viable_action"
    # LLM-pilot-specific: a decision made by the LLM, or a REMAIN fallback when
    # the LLM call failed / returned an invalid action.
    LLM_DECISION = "llm_decision"
    LLM_FALLBACK = "llm_fallback"
    # Card system (Phase 1): the pilot's preferred action's card category was
    # not playable in hand, so it substituted the best available card or held.
    NO_CARD_IN_HAND = "no_card_in_hand"
    # Card system (Phase 1): the LLM named a card it does not hold (or one that
    # cannot resolve this tick); a distinct, honestly-logged REMAIN fallback.
    LLM_ILLEGAL_CARD = "llm_illegal_card"
    # Human pilot (`so play`): a decision the human entered at the terminal, or
    # a REMAIN fallback when the input stream closed mid-match (EOF). The same
    # decision/fallback split the LLM codes use — a fallback is never laundered
    # into a "the human chose this" record.
    HUMAN_DECISION = "human_decision"
    HUMAN_FALLBACK = "human_fallback"


# ---------------------------------------------------------------------------
# Observation sub-models
# ---------------------------------------------------------------------------


class ModelSOPosition(BaseModel):
    """Integer grid position (Chebyshev-distance arena, Task 19)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    x: int
    y: int


class SOCompassDirection(StrEnum):
    """The eight king-move directions from a grid cell (terrain awareness)."""

    N = "n"
    NE = "ne"
    E = "e"
    SE = "se"
    S = "s"
    SW = "sw"
    W = "w"
    NW = "nw"


class ModelSOPilotWeaponView(BaseModel):
    """Per-weapon readiness view exposed to the pilot."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    weapon_id: str
    damage: int = Field(ge=0)
    range: int = Field(ge=0)
    pressure_cost: int = Field(ge=0)
    heat_generated: int = Field(ge=0)
    cooldown_remaining_ticks: int = Field(ge=0, description="0 means ready to fire")


class ModelSOSensorReading(BaseModel):
    """One sensor observation of an enemy mech (SENSOR_OBSERVATION payload view)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    enemy_mech_id: str
    tick: int = Field(ge=0, description="Tick at which the observation was made")
    distance_estimate: float = Field(ge=0.0)
    confidence: float = Field(ge=0.0, le=1.0)
    cover_cells: int = Field(
        default=0,
        ge=0,
        description=(
            "Cover cells between observer and target when the reading was taken "
            "(terrain Rev 2) — the signal that degraded this reading's confidence"
        ),
    )
    heat_estimate: float | None = Field(
        default=None, description="Present iff a thermal sensor resolved target heat"
    )
    mode_estimate: str | None = Field(
        default=None, description="Present iff an acoustic sensor resolved target mode"
    )


# ---------------------------------------------------------------------------
# Observation
# ---------------------------------------------------------------------------


class ModelSOPilotObservation(BaseModel):
    """The full view passed to a pilot for one tick.

    This is everything the pilot is allowed to know: its own state plus
    noisy sensor readings of the enemy. Pilots never see ground truth.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["0.1.0"] = "0.1.0"
    kind: Literal["steel_onslaught.pilot_observation"] = "steel_onslaught.pilot_observation"

    match_id: str
    mech_id: str
    tick: int = Field(ge=0)
    match_elapsed_ticks: int = Field(ge=0)

    # Own state.
    boiler: ModelSOBoilerState
    weapons: list[ModelSOPilotWeaponView]
    current_mode: str = Field(description="Mode name without prefix, e.g. 'recon'")
    mode_lock_expired: bool
    position: ModelSOPosition
    hp_percent: float = Field(ge=0.0, le=100.0)
    under_sensor_lock: bool

    # Terrain awareness (terrain Rev 2 — cover, not walls). Cheap, typed,
    # additive. One cover signal, several honest views of it:
    #   - ``cover_cells_to_enemy``: covered cells on the firing line to the
    #     nearest living enemy — the raw signal that degrades both hit
    #     probability and lock confidence.
    #   - ``has_line_of_sight_to_enemy``: the clean-lane boolean
    #     (cover_cells_to_enemy == 0). Cover never hard-blocks a shot.
    #   - ``blocked_directions``: king-moves that leave the arena — the only
    #     steps a mech can truly never take.
    #   - ``cover_directions``: king-moves into adjacent cover cells (legal,
    #     +clamber cost — the cells a cover-seeking pilot wants to hold).
    #   - ``estimated_hit_probability``: the pilot's own computed shot quality
    #     against the nearest enemy (best ready weapon's curve at the newest
    #     distance estimate x best lock confidence x cover penalty). Built
    #     from estimates only — never ground truth. None when no reading or
    #     no ready weapon reaches.
    has_line_of_sight_to_enemy: bool = False
    cover_cells_to_enemy: int = Field(default=0, ge=0)
    blocked_directions: tuple[SOCompassDirection, ...] = ()
    cover_directions: tuple[SOCompassDirection, ...] = ()
    estimated_hit_probability: float | None = Field(default=None, ge=0.0, le=1.0)

    # Card system (Phase 1). The seat's current hand as typed card contracts.
    # Empty for non-card matches — pilots then behave exactly as before (the
    # hand constraint is a no-op on an empty hand). When present, the pilot may
    # only act via a card in this hand; REMAIN is always legal and is not a card.
    hand: tuple[ModelSOCard, ...] = ()

    # Enemy state as observed (noisy, possibly stale; newest last).
    enemy_observations: list[ModelSOSensorReading]


# ---------------------------------------------------------------------------
# Decision
# ---------------------------------------------------------------------------


class ModelSOConsideredAction(BaseModel):
    """One scored candidate from the pilot's decision process."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: SOPilotAction
    score: float


class ModelSOPilotDecision(BaseModel):
    """The pilot's chosen action for a tick, with full decision telemetry."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["0.1.0"] = "0.1.0"
    kind: Literal["steel_onslaught.pilot_decision"] = "steel_onslaught.pilot_decision"

    action: SOPilotAction
    action_params: dict[str, Any] = Field(
        default_factory=dict, description="Kwargs for the chosen action, per action type"
    )
    # Card system (Phase 1): the card played from hand to produce this action
    # (None for REMAIN — REMAIN is not a card — and for non-card matches). The
    # runner reads this to drive the discard + draw lifecycle and to surface the
    # played card in the ledger; it is EXCLUDED from model_dump so the canonical
    # decision serialization (and the pre-card golden oracles) stay byte-stable.
    card_id: str | None = Field(default=None, exclude=True)
    reason_code: SOPilotReasonCode
    confidence: float
    considered_actions: list[ModelSOConsideredAction]
    rationale: str | None = Field(
        default=None,
        description="Freeform natural-language reasoning (LLM pilots); None for heuristics.",
    )

    @field_validator("confidence")
    @classmethod
    def _clamp_confidence(cls, v: float) -> float:
        """Clamp (not reject): heuristic scores outside [0, 1] saturate."""
        return min(1.0, max(0.0, v))

    @model_validator(mode="after")
    def _chosen_action_in_considered(self) -> ModelSOPilotDecision:
        if self.action not in {candidate.action for candidate in self.considered_actions}:
            raise ValueError(
                f"considered_actions must include the chosen action {self.action!r}; "
                f"got {[candidate.action for candidate in self.considered_actions]!r}"
            )
        return self


# ---------------------------------------------------------------------------
# Availability invariant
# ---------------------------------------------------------------------------

_ALWAYS_AVAILABLE: frozenset[SOPilotAction] = frozenset(
    {
        SOPilotAction.REMAIN,
        SOPilotAction.MOVE,
        SOPilotAction.VENT,
        SOPilotAction.ACTIVATE_MODULE,
        SOPilotAction.EMERGENCY_SHUTDOWN,
        SOPilotAction.DISENGAGE,
    }
)


def available_actions(observation: ModelSOPilotObservation) -> frozenset[SOPilotAction]:
    """Actions the schema layer can prove available for this observation.

    When the observation carries a hand (a card match), the action space is
    HAND-CONSTRAINED: only REMAIN plus the actions a playable card in hand
    enables. With an empty hand (non-card match) the legacy unconstrained rules
    apply, so pre-card behavior — and the golden pilot batteries — are exact:

    - SWITCH_MODE requires the mode lock to have expired.
    - FIRE_WEAPON requires at least one weapon off cooldown whose pressure
      cost the boiler can currently afford.
    - Everything else is always schema-available; downstream intent reducers
      own the finer-grained checks (target validity, module state, etc.).
    """
    if observation.hand:
        # Deferred import: steel_onslaught.cards.play imports this module, so a
        # top-level import would be circular. Only reached on card matches.
        from steel_onslaught.cards.play import hand_constrained_actions

        return hand_constrained_actions(observation)

    actions = set(_ALWAYS_AVAILABLE)
    if observation.mode_lock_expired:
        actions.add(SOPilotAction.SWITCH_MODE)
    if any(
        weapon.cooldown_remaining_ticks == 0
        and observation.boiler.pressure_current >= weapon.pressure_cost
        for weapon in observation.weapons
    ):
        actions.add(SOPilotAction.FIRE_WEAPON)
    return frozenset(actions)


def validate_decision_against_observation(
    observation: ModelSOPilotObservation, decision: ModelSOPilotDecision
) -> None:
    """Raise ``ValueError`` if the decision's action is not available.

    Called by the pilot tick reducer (Task 21) before translating a decision
    into intent events.
    """
    actions = available_actions(observation)
    if decision.action not in actions:
        raise ValueError(
            f"action {decision.action.value!r} is not available for mech "
            f"{observation.mech_id!r} at tick {observation.tick}; "
            f"available: {sorted(action.value for action in actions)}"
        )


# ---------------------------------------------------------------------------
# Pilot protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class PilotProtocol(Protocol):
    """A pilot archetype: deterministic mapping observation -> decision."""

    def decide(self, observation: ModelSOPilotObservation) -> ModelSOPilotDecision: ...
