"""Pilot ``program`` seam — card system Phase 2 (RoboRally programmed registers).

Covers the design's pilot seam (docs/plans/2026-07-03-card-system-design.md,
"Pilot seam"): ``program(observation, hand) -> ordered registers``, the default
``decide``-derived programmer, the whole-round ``ProgrammingPilot`` dispatch, and
the free-register computation the runner feeds the reducer. Every produced plan
must be accepted by the register reducer (it programs EXACTLY the free registers).
"""

from __future__ import annotations

import pytest

from steel_onslaught.cards.play import playable_hand_cards, resolve_card_to_action
from steel_onslaught.cards.program import (
    ProgrammingPilot,
    RegisterProgramError,
    build_plan,
    default_program,
    program_for_seat,
)
from steel_onslaught.cards.registers import (
    ModelSOSeatResolutionContext,
    free_register_indices,
    resolve_round,
)
from steel_onslaught.cards.registry import CardRegistry
from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.contracts.card import SOCardCategory
from steel_onslaught.events.card_payloads import ModelSOPlanCommittedPayload
from steel_onslaught.pilots.schemas import (
    ModelSOConsideredAction,
    ModelSOPilotDecision,
    ModelSOPilotObservation,
    ModelSOPosition,
    SOPilotAction,
    SOPilotReasonCode,
)

_CARDS = CardRegistry.load()

_FIRE_PRIMARY = "card.attack.fire_primary"  # priority 600
_FIRE_SECONDARY = "card.attack.fire_secondary"  # priority 550
_ADVANCE = "card.movement.advance"  # priority 400
_REPOSITION = "card.movement.reposition"  # priority 380
_VENT = "card.vent.emergency_vent"  # priority 200


def _boiler(*, pressure: int = 60, heat: int = 0) -> ModelSOBoilerState:
    return ModelSOBoilerState(
        match_id="m",
        mech_id="mech.a.01",
        tick=1,
        pressure_current=pressure,
        pressure_maximum=90,
        regeneration_per_tick=5,
        heat_current=heat,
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


def _obs(*, hand: tuple[str, ...]) -> ModelSOPilotObservation:
    return ModelSOPilotObservation(
        match_id="m",
        mech_id="mech.a.01",
        tick=1,
        match_elapsed_ticks=1,
        boiler=_boiler(),
        weapons=[],
        current_mode="recon",
        mode_lock_expired=True,
        position=ModelSOPosition(x=0, y=0),
        hp_percent=100.0,
        under_sensor_lock=False,
        hand=tuple(_CARDS.require(cid) for cid in hand),
        enemy_observations=[],
    )


class _AttackFirstPilot:
    """decide() plays the highest-priority playable attack card, else REMAIN.

    Enough doctrine to exercise ``default_program``'s decide-loop AND its
    REMAIN fallback (when no attack card remains, the programmer must still fill
    the register from the best remaining card).
    """

    def decide(self, observation: ModelSOPilotObservation) -> ModelSOPilotDecision:
        attack = [
            c for c in playable_hand_cards(observation) if c.category is SOCardCategory.ATTACK
        ]
        if attack:
            card = max(attack, key=lambda c: (c.priority, c.id))
            action, params = resolve_card_to_action(card, observation)
            return ModelSOPilotDecision(
                action=action,
                action_params=params,
                card_id=card.id,
                reason_code=SOPilotReasonCode.TARGET_IN_RANGE,
                confidence=0.9,
                considered_actions=[ModelSOConsideredAction(action=action, score=0.9)],
            )
        return ModelSOPilotDecision(
            action=SOPilotAction.REMAIN,
            action_params={},
            card_id=None,
            reason_code=SOPilotReasonCode.NO_VIABLE_ACTION,
            confidence=0.1,
            considered_actions=[ModelSOConsideredAction(action=SOPilotAction.REMAIN, score=0.1)],
        )


class _FixedProgrammer:
    """A ProgrammingPilot that programs a preset card order (whole-round seam)."""

    def __init__(self, order: tuple[str, ...]) -> None:
        self._order = order

    def decide(
        self, observation: ModelSOPilotObservation
    ) -> ModelSOPilotDecision:  # pragma: no cover
        raise AssertionError("program() path must be used, not decide()")

    def program(
        self,
        observation: ModelSOPilotObservation,
        *,
        seat: str,
        free_indices: tuple[int, ...],
    ) -> ModelSOPlanCommittedPayload:
        return build_plan(
            seat=seat,
            free_indices=free_indices,
            ordered_card_ids=self._order[: len(free_indices)],
            rationale="fixed",
            confidence=0.5,
        )


# ---------------------------------------------------------------------------
# free_register_indices — the reducer input the runner computes
# ---------------------------------------------------------------------------


def test_free_register_indices_all_free_when_unlocked() -> None:
    assert free_register_indices(5, 0) == (0, 1, 2, 3, 4)


def test_free_register_indices_locks_from_the_last_register() -> None:
    # lock_depth 2 locks registers 3 and 4 (the LAST two); 0..2 stay free.
    assert free_register_indices(5, 2) == (0, 1, 2)


def test_free_register_indices_floor_of_one() -> None:
    # Even absurd lock depth leaves exactly ONE free register (never zero agency).
    assert free_register_indices(5, 99) == (0,)
    assert free_register_indices(3, 3) == (0,)
    assert free_register_indices(1, 5) == (0,)


# ---------------------------------------------------------------------------
# build_plan
# ---------------------------------------------------------------------------


def test_build_plan_zips_indices_and_cards() -> None:
    plan = build_plan(
        seat="a",
        free_indices=(0, 1, 2),
        ordered_card_ids=(_FIRE_PRIMARY, _ADVANCE, _VENT),
        rationale="r",
        confidence=0.7,
    )
    assert [(r.register_index, r.card_id) for r in plan.registers] == [
        (0, _FIRE_PRIMARY),
        (1, _ADVANCE),
        (2, _VENT),
    ]
    assert plan.rationale == "r"
    assert plan.confidence == pytest.approx(0.7)


def test_build_plan_rejects_length_mismatch() -> None:
    with pytest.raises(RegisterProgramError):
        build_plan(
            seat="a",
            free_indices=(0, 1, 2),
            ordered_card_ids=(_FIRE_PRIMARY, _ADVANCE),
            rationale=None,
            confidence=0.5,
        )


# ---------------------------------------------------------------------------
# default_program — derives a program from a decide-only pilot
# ---------------------------------------------------------------------------


def test_default_program_covers_exactly_the_free_registers() -> None:
    hand = (_FIRE_PRIMARY, _FIRE_SECONDARY, _ADVANCE, _REPOSITION, _VENT)
    free = (0, 1, 2, 3, 4)
    plan = default_program(_AttackFirstPilot(), _obs(hand=hand), seat="a", free_indices=free)
    assert tuple(r.register_index for r in plan.registers) == free
    # One real card per free register, no card programmed twice.
    card_ids = [r.card_id for r in plan.registers]
    assert len(card_ids) == len(set(card_ids)) == len(free)


def test_default_program_respects_doctrine_then_falls_back() -> None:
    # Two attack cards exist; the attack-first pilot programs BOTH first (highest
    # priority leads), then falls back to the best remaining cards for the rest.
    hand = (_ADVANCE, _FIRE_PRIMARY, _VENT, _FIRE_SECONDARY, _REPOSITION)
    plan = default_program(
        _AttackFirstPilot(), _obs(hand=hand), seat="a", free_indices=(0, 1, 2, 3, 4)
    )
    order = [r.card_id for r in plan.registers]
    assert order[0] == _FIRE_PRIMARY  # highest-priority attack first
    assert order[1] == _FIRE_SECONDARY  # then the next attack
    # Remaining slots are the fallback (highest-priority remaining), no duplicates.
    assert set(order[2:]) == {_ADVANCE, _REPOSITION, _VENT}


def test_default_program_is_deterministic() -> None:
    hand = (_FIRE_PRIMARY, _ADVANCE, _VENT, _FIRE_SECONDARY, _REPOSITION)
    obs = _obs(hand=hand)
    a = default_program(_AttackFirstPilot(), obs, seat="a", free_indices=(0, 1, 2, 3, 4))
    b = default_program(_AttackFirstPilot(), obs, seat="a", free_indices=(0, 1, 2, 3, 4))
    assert a == b


def test_default_program_fewer_free_registers_than_hand() -> None:
    # Heat-locked round: only 2 free registers, 5-card hand — programs exactly 2.
    hand = (_FIRE_PRIMARY, _FIRE_SECONDARY, _ADVANCE, _REPOSITION, _VENT)
    plan = default_program(_AttackFirstPilot(), _obs(hand=hand), seat="a", free_indices=(0, 1))
    assert tuple(r.register_index for r in plan.registers) == (0, 1)


def test_default_program_raises_when_hand_too_small() -> None:
    # 2 cards but 3 free registers — a Phase-2 deck must deal hand_size >= register_count.
    with pytest.raises(RegisterProgramError):
        default_program(
            _AttackFirstPilot(),
            _obs(hand=(_FIRE_PRIMARY, _ADVANCE)),
            seat="a",
            free_indices=(0, 1, 2),
        )


def test_default_program_output_is_accepted_by_the_reducer() -> None:
    # The produced plan must program exactly the free registers — the reducer's
    # own validation is the acceptance test (fails loud otherwise).
    hand = (_FIRE_PRIMARY, _FIRE_SECONDARY, _ADVANCE, _REPOSITION, _VENT)
    plan = default_program(
        _AttackFirstPilot(), _obs(hand=hand), seat="a", free_indices=(0, 1, 2, 3, 4)
    )
    ctx = ModelSOSeatResolutionContext(
        seat="a", register_count=5, initiative=100, lock_depth=0, plan=plan
    )
    resolved = resolve_round((ctx,), 5, _CARDS)
    assert len(resolved) == 5  # one row per register, no RegisterPlanError raised


# ---------------------------------------------------------------------------
# program_for_seat dispatch
# ---------------------------------------------------------------------------


def test_program_for_seat_dispatches_to_programming_pilot() -> None:
    order = (_VENT, _ADVANCE, _FIRE_PRIMARY, _REPOSITION, _FIRE_SECONDARY)
    pilot = _FixedProgrammer(order)
    assert isinstance(pilot, ProgrammingPilot)
    plan = program_for_seat(pilot, _obs(hand=order), seat="a", free_indices=(0, 1, 2, 3, 4))
    assert plan.rationale == "fixed"
    assert tuple(r.card_id for r in plan.registers) == order


def test_program_for_seat_falls_back_to_default_for_decide_only_pilot() -> None:
    pilot = _AttackFirstPilot()
    assert not isinstance(pilot, ProgrammingPilot)
    hand = (_FIRE_PRIMARY, _FIRE_SECONDARY, _ADVANCE, _REPOSITION, _VENT)
    plan = program_for_seat(pilot, _obs(hand=hand), seat="a", free_indices=(0, 1, 2, 3, 4))
    assert plan.registers[0].card_id == _FIRE_PRIMARY  # doctrine applied via default_program
