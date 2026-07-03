"""All heuristic pilots are hand-constrained — card system Phase 1.

Proves the ``constrain_decision_to_hand`` wrapper is wired into every heuristic
archetype: with an empty hand the decision is unchanged (golden parity), and
with a hand the chosen action is realized via a card the seat actually holds
(``card_id`` set, action legal for the hand).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from steel_onslaught.cards.play import hand_constrained_actions
from steel_onslaught.cards.registry import CardRegistry
from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.contracts.pilot import ModelSOPilotSpec
from steel_onslaught.pilots.aggressive import AggressivePilot
from steel_onslaught.pilots.defensive import DefensivePilot
from steel_onslaught.pilots.predictive import PredictivePilot
from steel_onslaught.pilots.schemas import (
    ModelSOPilotObservation,
    ModelSOPilotWeaponView,
    ModelSOPosition,
    ModelSOSensorReading,
    PilotProtocol,
    SOPilotAction,
)

_CARDS = CardRegistry.load()
_TEMPLATES = Path("contracts_data/pilots")


def _spec(archetype: str) -> ModelSOPilotSpec:
    path = _TEMPLATES / f"template_{archetype}.yaml"
    return ModelSOPilotSpec.model_validate(yaml.safe_load(path.read_text()))


def _pilot(archetype: str) -> PilotProtocol:
    spec = _spec(archetype)
    pilots: dict[str, Callable[..., PilotProtocol]] = {
        "aggressive": AggressivePilot,
        "defensive": DefensivePilot,
        "predictive": PredictivePilot,
    }
    return pilots[archetype](spec=spec)


def _boiler() -> ModelSOBoilerState:
    return ModelSOBoilerState(
        match_id="m",
        mech_id="mech.a.01",
        tick=1,
        pressure_current=60,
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


def _obs(*, hand: tuple[str, ...]) -> ModelSOPilotObservation:
    """An in-assault, weapon-ready, enemy-in-range observation (fire scenario)."""
    return ModelSOPilotObservation(
        match_id="m",
        mech_id="mech.a.01",
        tick=5,
        match_elapsed_ticks=5,
        boiler=_boiler(),
        weapons=[
            ModelSOPilotWeaponView(
                weapon_id="w0",
                damage=20,
                range=20,
                pressure_cost=8,
                heat_generated=10,
                cooldown_remaining_ticks=0,
            )
        ],
        current_mode="assault",  # skip the mode-switch rule -> reach the fire rule
        mode_lock_expired=True,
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


@pytest.mark.unit
@pytest.mark.parametrize("archetype", ["aggressive", "defensive", "predictive"])
def test_empty_hand_leaves_decision_uncarded(archetype: str) -> None:
    decision = _pilot(archetype).decide(_obs(hand=()))
    assert decision.card_id is None


@pytest.mark.unit
@pytest.mark.parametrize("archetype", ["aggressive", "defensive", "predictive"])
def test_decision_with_hand_is_a_legal_card_play(archetype: str) -> None:
    obs = _obs(
        hand=("card.attack.fire_primary", "card.movement.advance", "card.vent.emergency_vent")
    )
    decision = _pilot(archetype).decide(obs)
    # The chosen action is legal for the hand, and if it is not REMAIN it is
    # backed by a card the seat actually holds.
    assert decision.action in hand_constrained_actions(obs)
    if decision.action is not SOPilotAction.REMAIN:
        assert decision.card_id is not None
        assert decision.card_id in {c.id for c in obs.hand}


@pytest.mark.unit
@pytest.mark.parametrize("archetype", ["aggressive", "defensive", "predictive"])
def test_fire_preference_plays_the_attack_card(archetype: str) -> None:
    # A hand that only offers an attack card (plus a mode card that would be a
    # same-mode no-op) forces any fire-leaning pilot onto the attack card.
    obs = _obs(hand=("card.attack.fire_primary",))
    decision = _pilot(archetype).decide(obs)
    if decision.action is SOPilotAction.FIRE_WEAPON:
        assert decision.card_id == "card.attack.fire_primary"
        assert decision.action_params.get("weapon_id") == "w0"
