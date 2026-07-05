"""HumanPilot — the `so play` terminal archetype (scripted, non-interactive).

Drives ``HumanPilot.decide`` with piped ``StringIO`` streams and proves:

- the SAME in-hand legality the LLM pilot gets (playable-in-hand cards only,
  REMAIN always legal) — with the terminal's re-prompt instead of the LLM's
  logged-illegal REMAIN;
- non-card matches validate against ``available_actions`` (the LLM's check);
- EOF degrades to an honestly-labelled HUMAN_FALLBACK REMAIN (never a fake
  "the human chose this" record) and stays quiet for the rest of the match;
- the ``human`` archetype exists as a contract (params model + committed
  ``pilot.template.human`` spec) but is NOT spec-constructible — `so play`
  injects it; loadout/battery resolution refuses it.
"""

from __future__ import annotations

import io

import pytest

from steel_onslaught.cards.program import ProgrammingPilot
from steel_onslaught.cards.registry import CardRegistry
from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.contracts.pilot import ModelSOHumanPilotParams, ModelSOPilotSpec
from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry
from steel_onslaught.match.runner import pilot_from_spec
from steel_onslaught.pilots.human import HumanPilot
from steel_onslaught.pilots.schemas import (
    ModelSOPilotObservation,
    ModelSOPilotWeaponView,
    ModelSOPosition,
    ModelSOSensorReading,
    SOPilotAction,
    SOPilotReasonCode,
    validate_decision_against_observation,
)

_CARDS = CardRegistry.load()


def _boiler(*, pressure: int = 60) -> ModelSOBoilerState:
    return ModelSOBoilerState(
        match_id="m",
        mech_id="mech.a.01",
        tick=1,
        pressure_current=pressure,
        pressure_maximum=90,
        regeneration_per_tick=5,
        heat_current=10,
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


def _obs(
    *,
    hand: tuple[str, ...] = (),
    weapon_cooldown: int = 0,
    pressure: int = 60,
    mode_lock_expired: bool = True,
) -> ModelSOPilotObservation:
    return ModelSOPilotObservation(
        match_id="m",
        mech_id="mech.a.01",
        tick=5,
        match_elapsed_ticks=5,
        boiler=_boiler(pressure=pressure),
        weapons=[
            ModelSOPilotWeaponView(
                weapon_id="w0",
                damage=20,
                range=20,
                pressure_cost=8,
                heat_generated=10,
                cooldown_remaining_ticks=weapon_cooldown,
            )
        ],
        current_mode="assault",
        mode_lock_expired=mode_lock_expired,
        position=ModelSOPosition(x=0, y=0),
        hp_percent=100.0,
        under_sensor_lock=False,
        hand=tuple(_CARDS.require(cid) for cid in hand),
        enemy_observations=[
            ModelSOSensorReading(
                enemy_mech_id="mech.b.01", tick=5, distance_estimate=5.0, confidence=0.95
            )
        ],
    )


def _pilot(script: str) -> tuple[HumanPilot, io.StringIO]:
    """A HumanPilot fed *script* line-by-line; returns (pilot, stderr sink)."""
    sink = io.StringIO()
    return HumanPilot(input_stream=io.StringIO(script), output_stream=sink), sink


_HAND = ("card.attack.fire_primary", "card.movement.advance", "card.vent.emergency_vent")


# ---------------------------------------------------------------------------
# Card match: same in-hand legality as the LLM pilot
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_card_play_by_index() -> None:
    pilot, _ = _pilot("1\n")
    obs = _obs(hand=_HAND)
    decision = pilot.decide(obs)
    assert decision.action is SOPilotAction.FIRE_WEAPON
    assert decision.card_id == "card.attack.fire_primary"
    assert decision.action_params == {"weapon_id": "w0"}
    assert decision.reason_code is SOPilotReasonCode.HUMAN_DECISION
    validate_decision_against_observation(obs, decision)


@pytest.mark.unit
def test_card_play_by_id() -> None:
    pilot, _ = _pilot("card.movement.advance\n")
    obs = _obs(hand=_HAND)
    decision = pilot.decide(obs)
    assert decision.action is SOPilotAction.MOVE
    assert decision.card_id == "card.movement.advance"
    assert decision.action_params == {"direction": "toward_enemy"}
    validate_decision_against_observation(obs, decision)


@pytest.mark.unit
def test_remain_is_always_legal_and_plays_no_card() -> None:
    pilot, _ = _pilot("remain\n")
    decision = pilot.decide(_obs(hand=_HAND))
    assert decision.action is SOPilotAction.REMAIN
    assert decision.card_id is None
    assert decision.reason_code is SOPilotReasonCode.HUMAN_DECISION


@pytest.mark.unit
def test_card_not_in_hand_reprompts() -> None:
    pilot, sink = _pilot("card.special.mode_evasion\n2\n")
    decision = pilot.decide(_obs(hand=_HAND))
    assert decision.card_id == "card.movement.advance"
    assert "not in hand" in sink.getvalue()


@pytest.mark.unit
def test_unplayable_card_reprompts_same_gate_as_llm() -> None:
    # Weapon on cooldown → the attack card cannot resolve this tick
    # (card_is_playable False — the exact gate the LLM pilot's explicit-card
    # path checks). The human is re-prompted and picks the movement card.
    pilot, sink = _pilot("1\n2\n")
    obs = _obs(hand=_HAND, weapon_cooldown=3)
    decision = pilot.decide(obs)
    assert decision.card_id == "card.movement.advance"
    assert "cannot resolve this tick" in sink.getvalue()
    validate_decision_against_observation(obs, decision)


@pytest.mark.unit
def test_eof_degrades_to_honest_fallback_and_stays_quiet() -> None:
    pilot, sink = _pilot("")
    first = pilot.decide(_obs(hand=_HAND))
    assert first.action is SOPilotAction.REMAIN
    assert first.reason_code is SOPilotReasonCode.HUMAN_FALLBACK
    assert first.confidence == 0.0
    # Subsequent ticks stay silent (no re-rendered menus after the stream died).
    before = sink.getvalue()
    second = pilot.decide(_obs(hand=_HAND))
    assert second.reason_code is SOPilotReasonCode.HUMAN_FALLBACK
    assert sink.getvalue() == before


# ---------------------------------------------------------------------------
# Non-card match: available_actions-constrained (the LLM's same check)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_legacy_fire_picks_ready_weapon() -> None:
    pilot, _ = _pilot("fire\n")
    obs = _obs()
    decision = pilot.decide(obs)
    assert decision.action is SOPilotAction.FIRE_WEAPON
    assert decision.action_params == {"weapon_id": "w0"}
    validate_decision_against_observation(obs, decision)


@pytest.mark.unit
def test_legacy_move_away_maps_to_defensive() -> None:
    pilot, _ = _pilot("move away\n")
    decision = pilot.decide(_obs())
    assert decision.action is SOPilotAction.MOVE
    assert decision.action_params == {"direction": "defensive"}


@pytest.mark.unit
def test_legacy_fire_unavailable_reprompts() -> None:
    # Pressure below the weapon cost → FIRE_WEAPON is not in available_actions;
    # the human's 'fire' is rejected and the re-prompted 'vent' is accepted.
    pilot, sink = _pilot("fire\nvent\n")
    obs = _obs(pressure=2)
    decision = pilot.decide(obs)
    assert decision.action is SOPilotAction.VENT
    assert "not available" in sink.getvalue()
    validate_decision_against_observation(obs, decision)


@pytest.mark.unit
def test_legacy_switch_mode_respects_mode_lock() -> None:
    pilot, sink = _pilot("switch recon\nremain\n")
    obs = _obs(mode_lock_expired=False)
    decision = pilot.decide(obs)
    assert decision.action is SOPilotAction.REMAIN
    assert "not available" in sink.getvalue()


@pytest.mark.unit
def test_legacy_unknown_verb_reprompts() -> None:
    pilot, sink = _pilot("dance\nremain\n")
    decision = pilot.decide(_obs())
    assert decision.action is SOPilotAction.REMAIN
    assert "unknown action" in sink.getvalue()


# ---------------------------------------------------------------------------
# Register match (Phase 2): program a whole round at the plan phase
# ---------------------------------------------------------------------------

_HAND5 = (
    "card.attack.fire_primary",
    "card.movement.advance",
    "card.vent.emergency_vent",
    "card.attack.fire_secondary",
    "card.special.mode_recon",
)


@pytest.mark.unit
def test_human_is_a_programming_pilot() -> None:
    # HumanPilot implements the whole-round ``program`` seam, so the runner
    # dispatches to it (isinstance ProgrammingPilot) instead of deriving a plan
    # from per-register ``decide`` — the same seam the browser HumanPilot uses.
    assert isinstance(HumanPilot(), ProgrammingPilot)


@pytest.mark.unit
def test_program_by_index_commits_human_choices() -> None:
    pilot, _ = _pilot("1\n1\n")
    plan = pilot.program(_obs(hand=_HAND5), seat="a", free_indices=(0, 1))
    assert plan.seat == "a"
    assert [(r.register_index, r.card_id) for r in plan.registers] == [
        (0, "card.attack.fire_primary"),  # working[0] before removal
        (1, "card.movement.advance"),  # working[0] after fire_primary removed
    ]
    assert plan.confidence == 1.0
    assert plan.rationale == "human programmed 2 register(s)"


@pytest.mark.unit
def test_program_by_card_id() -> None:
    pilot, _ = _pilot("card.vent.emergency_vent\ncard.attack.fire_primary\n")
    plan = pilot.program(_obs(hand=_HAND5), seat="b", free_indices=(0, 1))
    assert [r.card_id for r in plan.registers] == [
        "card.vent.emergency_vent",
        "card.attack.fire_primary",
    ]


@pytest.mark.unit
def test_program_card_not_in_hand_reprompts() -> None:
    # mode_evasion is not in the dealt hand → re-prompt (the terminal pushes
    # back), then the '1' picks the first remaining card.
    pilot, sink = _pilot("card.special.mode_evasion\n1\n")
    plan = pilot.program(_obs(hand=_HAND5), seat="a", free_indices=(0,))
    assert [r.card_id for r in plan.registers] == ["card.attack.fire_primary"]
    assert "not in the remaining hand" in sink.getvalue()


@pytest.mark.unit
def test_program_programs_exactly_the_free_indices() -> None:
    # Heat-lock leaves only the LAST registers free (floor of one): the plan
    # must program those indices, not a fixed 0..n-1 range.
    pilot, _ = _pilot("1\n1\n")
    plan = pilot.program(_obs(hand=_HAND5), seat="a", free_indices=(3, 4))
    assert [r.register_index for r in plan.registers] == [3, 4]
    # Distinct cards drawn from the hand (one real card per free register).
    assert len({r.card_id for r in plan.registers}) == 2


@pytest.mark.unit
def test_program_eof_fills_highest_priority_honestly() -> None:
    # Input exhausted before any register is programmed → deterministic
    # highest-priority fill, confidence 0 (nobody chose this), honest rationale.
    pilot, _ = _pilot("")
    plan = pilot.program(_obs(hand=_HAND5), seat="a", free_indices=(0, 1))
    assert len(plan.registers) == 2
    assert [r.register_index for r in plan.registers] == [0, 1]
    assert len({r.card_id for r in plan.registers}) == 2
    assert all(r.card_id in _HAND5 for r in plan.registers)
    assert plan.confidence == 0.0
    assert "EOF" in (plan.rationale or "")


@pytest.mark.unit
def test_program_eof_mid_plan_keeps_human_prefix() -> None:
    # One register programmed by the human, then EOF: the human's choice is
    # kept and the rest fills deterministically. The whole plan is confidence 0
    # (the round was not fully human-chosen).
    pilot, _ = _pilot("1\n")
    plan = pilot.program(_obs(hand=_HAND5), seat="a", free_indices=(0, 1))
    assert plan.registers[0].card_id == "card.attack.fire_primary"
    assert len(plan.registers) == 2
    assert plan.confidence == 0.0
    assert "EOF" in (plan.rationale or "")


@pytest.mark.unit
def test_program_after_prior_eof_falls_back_immediately() -> None:
    # A decide() that hit EOF flips the pilot to fallback; a subsequent program
    # must not block re-reading a dead stream — it fills immediately.
    pilot, sink = _pilot("")
    pilot.decide(_obs(hand=_HAND5))  # trips EOF
    before = sink.getvalue()
    plan = pilot.program(_obs(hand=_HAND5), seat="a", free_indices=(0, 1))
    assert len(plan.registers) == 2
    assert plan.confidence == 0.0
    # No plan-phase prompts were rendered after the stream died.
    assert sink.getvalue() == before


# ---------------------------------------------------------------------------
# Contract surface: archetype exists, is registered, is NOT spec-constructible
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_human_spec_registered_with_human_archetype() -> None:
    spec = PilotSpecRegistry.load().get("pilot.template.human")
    assert spec is not None
    assert spec.archetype == "human"
    assert isinstance(spec.parameters, ModelSOHumanPilotParams)


@pytest.mark.unit
def test_human_params_must_match_archetype() -> None:
    with pytest.raises(ValueError, match="does not match"):
        ModelSOPilotSpec.model_validate(
            {
                "id": "pilot.human.bad",
                "display_name": "Bad",
                "archetype": "human",
                "lineage": {"parent": None},
                "parameters": {"persona": "berserker", "provider": "stub"},
            }
        )


@pytest.mark.unit
def test_pilot_from_spec_refuses_human_archetype() -> None:
    spec = PilotSpecRegistry.load().get("pilot.template.human")
    assert spec is not None
    with pytest.raises(ValueError, match="human_pilot_not_spec_constructible"):
        pilot_from_spec(spec)
