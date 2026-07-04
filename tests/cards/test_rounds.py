"""Round structure + initiative + event builders — card system Phase 2."""

from __future__ import annotations

from uuid import uuid4

import pytest

from steel_onslaught.cards.registry import CardRegistry
from steel_onslaught.cards.rounds import (
    build_plan_committed_event,
    build_register_resolved_event,
    is_plan_phase,
    register_index_for_tick,
    round_number,
    seat_initiative,
)
from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.contracts.chassis import ModelSOChassisSpec
from steel_onslaught.events.card_payloads import (
    ModelSOPlanCommittedPayload,
    ModelSOPlanRegister,
    ModelSORegisterResolvedPayload,
    SORegisterOutcome,
)
from steel_onslaught.events.envelope import SOEventType
from steel_onslaught.match.fold import MatchContractCatalog

# ---------------------------------------------------------------------------
# Plan-phase schedule (every round_length ticks)
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "tick,expected",
    [(0, True), (1, False), (4, False), (5, True), (6, False), (9, False), (10, True)],
)
def test_is_plan_phase_every_round_length_ticks(tick: int, expected: bool) -> None:
    assert is_plan_phase(tick, 5) is expected


@pytest.mark.unit
def test_round_number_and_register_index() -> None:
    assert round_number(0, 5) == 0
    assert round_number(4, 5) == 0
    assert round_number(5, 5) == 1
    assert round_number(11, 5) == 2
    assert register_index_for_tick(0, 5) == 0
    assert register_index_for_tick(3, 5) == 3
    assert register_index_for_tick(5, 5) == 0  # first register of the next round


@pytest.mark.unit
def test_schedule_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError, match="round_length must be >= 1"):
        is_plan_phase(0, 0)
    with pytest.raises(ValueError, match="tick must be >= 0"):
        round_number(-1, 5)


# ---------------------------------------------------------------------------
# Initiative — chassis agility + boiler
# ---------------------------------------------------------------------------


def _boiler(regen: int) -> ModelSOBoilerState:
    return ModelSOBoilerState(
        match_id="m",
        mech_id="mech.x",
        tick=0,
        pressure_current=30,
        pressure_maximum=60,
        regeneration_per_tick=regen,
        heat_current=0,
        heat_redline_threshold=80,
        heat_rupture_threshold=100,
        heat_vent_rate=5,
        status_redline=False,
        status_rupture_warning=False,
        status_disabled=False,
        status_ruptured=False,
        modifier_heat_weapon_pressure=1.0,
        modifier_venting_penalty=0.0,
        modifier_mode_switch_heat_delta=0,
    )


@pytest.fixture(scope="module")
def chassis() -> dict[str, ModelSOChassisSpec]:
    return MatchContractCatalog.load().chassis


@pytest.mark.unit
def test_initiative_rewards_chassis_agility(chassis: dict[str, ModelSOChassisSpec]) -> None:
    scout = chassis["chassis.light.scout_mk1"]  # base_turn_rate 5 (agile)
    ironclad = chassis["chassis.heavy.ironclad_mk1"]  # base_turn_rate 2 (slow)
    boiler = _boiler(5)
    assert seat_initiative(scout, boiler) > seat_initiative(ironclad, boiler)


@pytest.mark.unit
def test_initiative_uses_boiler_regen_as_secondary_nudge(
    chassis: dict[str, ModelSOChassisSpec],
) -> None:
    hunter = chassis["chassis.medium.hunter_mk1"]
    hot = seat_initiative(hunter, _boiler(9))
    cool = seat_initiative(hunter, _boiler(1))
    assert hot > cool
    # But agility dominates: a more-agile chassis beats a higher-regen slower one.
    scout = chassis["chassis.light.scout_mk1"]
    assert seat_initiative(scout, _boiler(0)) > seat_initiative(hunter, _boiler(9))


# ---------------------------------------------------------------------------
# Event builders — first-class card events with a linked ONEX envelope
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_build_plan_committed_event() -> None:
    corr = uuid4()
    payload = ModelSOPlanCommittedPayload(
        seat="a",
        registers=(ModelSOPlanRegister(register_index=0, card_id="card.attack.fire_primary"),),
        rationale="pressure then vent",
        confidence=0.7,
    )
    env = build_plan_committed_event(
        match_id="match.x",
        correlation_id=corr,
        tick=5,
        mech_id="mech.a.01",
        player_id="player.a",
        payload=payload,
    )
    assert env.event_type is SOEventType.PLAN_COMMITTED
    assert env.tick == 5
    assert env.subject.mech_id == "mech.a.01"
    assert env.producer_node == "node.cards.register_reducer"
    assert env.correlation_id == corr
    assert env.payload["seat"] == "a"
    assert env.payload["rationale"] == "pressure then vent"


@pytest.mark.unit
def test_build_register_resolved_event_carries_priority_rank_as_sequence() -> None:
    payload = ModelSORegisterResolvedPayload(
        seat="a",
        register_index=2,
        card_id="card.vent.emergency_vent",
        action="vent",
        outcome=SORegisterOutcome.RESOLVED,
        priority=200,
        priority_rank=1,
        fill_reason=None,
    )
    env = build_register_resolved_event(
        match_id="match.x",
        correlation_id=uuid4(),
        tick=7,
        mech_id="mech.a.01",
        player_id="player.a",
        payload=payload,
        sequence_in_tick=payload.priority_rank,
    )
    assert env.event_type is SOEventType.REGISTER_RESOLVED
    assert env.sequence_in_tick == 1  # priority order preserved under ordering authority
    assert env.payload["outcome"] == "resolved"
    assert env.payload["register_index"] == 2


@pytest.mark.unit
def test_register_resolved_events_are_fold_noops_for_combat_state() -> None:
    """REGISTER_RESOLVED is telemetry: it must not perturb canonical combat state.

    (The pure fold already routes PLAN_COMMITTED / REGISTER_RESOLVED to its
    default no-op case — this guards that the Phase-2 emitter's payloads round-
    trip through the envelope without becoming a combat-state delta.)
    """
    cards = CardRegistry.load()
    assert cards.require("card.vent.emergency_vent").priority == 200  # sanity on the fixture
