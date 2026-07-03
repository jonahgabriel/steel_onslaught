"""LLM pilot hand-constraint tests — card system Phase 1 (execution step 2)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from steel_onslaught.cards.registry import CardRegistry
from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.llm.personas import get_persona
from steel_onslaught.llm.pilot import LLMPilot, _serialize_observation
from steel_onslaught.llm.schemas import LlmResponse
from steel_onslaught.pilots.schemas import (
    ModelSOPilotObservation,
    ModelSOPilotWeaponView,
    ModelSOPosition,
    SOPilotAction,
    SOPilotReasonCode,
)

_CARDS = CardRegistry.load()


class _CannedClient:
    """A ProtocolLlmClient that returns one fixed JSON body."""

    def __init__(self, body: dict[str, Any]) -> None:
        self._body = body

    def complete(self, system_prompt: str, user_prompt: str, **opts: Any) -> LlmResponse:
        return LlmResponse(text=json.dumps(self._body), model="canned", finish_reason="stop")


def _boiler() -> ModelSOBoilerState:
    return ModelSOBoilerState(
        match_id="m",
        mech_id="mech.a.01",
        tick=1,
        pressure_current=60,
        pressure_maximum=90,
        regeneration_per_tick=5,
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


def _obs(*, hand: tuple[str, ...], weapon_cooldown: int = 0) -> ModelSOPilotObservation:
    return ModelSOPilotObservation(
        match_id="m",
        mech_id="mech.a.01",
        tick=1,
        match_elapsed_ticks=1,
        boiler=_boiler(),
        weapons=[
            ModelSOPilotWeaponView(
                weapon_id="w0",
                damage=15,
                range=20,
                pressure_cost=8,
                heat_generated=10,
                cooldown_remaining_ticks=weapon_cooldown,
            )
        ],
        current_mode="recon",
        mode_lock_expired=True,
        position=ModelSOPosition(x=0, y=0),
        hp_percent=100.0,
        under_sensor_lock=False,
        hand=tuple(_CARDS.require(cid) for cid in hand),
        enemy_observations=[],
    )


def _pilot(client: _CannedClient) -> LLMPilot:
    return LLMPilot(client=client, persona=get_persona("berserker"))


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_prompt_lists_the_hand_with_ids_and_categories() -> None:
    text = _serialize_observation(
        _obs(hand=("card.attack.fire_primary", "card.vent.emergency_vent"))
    )
    assert "YOUR HAND" in text
    assert "card.attack.fire_primary" in text
    assert "card.vent.emergency_vent" in text
    assert "category=attack" in text
    assert '"card"' in text  # instructs choosing a card by card_id


@pytest.mark.unit
def test_prompt_has_no_hand_section_without_a_hand() -> None:
    text = _serialize_observation(_obs(hand=()))
    assert "YOUR HAND" not in text


# ---------------------------------------------------------------------------
# Explicit card choice
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_explicit_legal_card_is_played() -> None:
    pilot = _pilot(_CannedClient({"card": "card.attack.fire_primary", "confidence": 0.9}))
    decision = pilot.decide(_obs(hand=("card.attack.fire_primary", "card.movement.advance")))
    assert decision.action is SOPilotAction.FIRE_WEAPON
    assert decision.card_id == "card.attack.fire_primary"
    assert decision.action_params == {"weapon_id": "w0"}
    assert decision.reason_code is SOPilotReasonCode.LLM_DECISION


@pytest.mark.unit
def test_illegal_card_not_in_hand_falls_back_to_remain() -> None:
    pilot = _pilot(_CannedClient({"card": "card.attack.fire_primary", "rationale": "burn it"}))
    # fire_primary is NOT in this hand.
    decision = pilot.decide(_obs(hand=("card.movement.advance", "card.vent.emergency_vent")))
    assert decision.action is SOPilotAction.REMAIN
    assert decision.card_id is None
    assert decision.reason_code is SOPilotReasonCode.LLM_ILLEGAL_CARD
    assert "not in hand" in (decision.rationale or "")


@pytest.mark.unit
def test_card_in_hand_but_unplayable_falls_back_to_remain() -> None:
    pilot = _pilot(_CannedClient({"card": "card.attack.fire_primary"}))
    # In hand, but the weapon is on cooldown -> cannot resolve this tick.
    decision = pilot.decide(_obs(hand=("card.attack.fire_primary",), weapon_cooldown=3))
    assert decision.action is SOPilotAction.REMAIN
    assert decision.reason_code is SOPilotReasonCode.LLM_ILLEGAL_CARD
    assert "cannot resolve" in (decision.rationale or "")


# ---------------------------------------------------------------------------
# Action-named (stub-persona style) responses get mapped onto the hand
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_named_action_maps_onto_an_in_hand_card() -> None:
    pilot = _pilot(_CannedClient({"action": "fire_weapon", "confidence": 0.8}))
    decision = pilot.decide(_obs(hand=("card.movement.advance", "card.attack.fire_primary")))
    assert decision.action is SOPilotAction.FIRE_WEAPON
    assert decision.card_id == "card.attack.fire_primary"


@pytest.mark.unit
def test_named_action_without_matching_card_substitutes() -> None:
    pilot = _pilot(_CannedClient({"action": "fire_weapon"}))
    # No attack card in hand -> substitute best playable non-special card.
    decision = pilot.decide(_obs(hand=("card.movement.advance",)))
    assert decision.action is SOPilotAction.MOVE
    assert decision.card_id == "card.movement.advance"
    assert decision.reason_code is SOPilotReasonCode.NO_CARD_IN_HAND


# ---------------------------------------------------------------------------
# Empty hand -> legacy path unchanged
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_empty_hand_uses_legacy_action_path() -> None:
    pilot = _pilot(
        _CannedClient({"action": "move", "action_params": {"direction": "toward_enemy"}})
    )
    decision = pilot.decide(_obs(hand=()))
    assert decision.action is SOPilotAction.MOVE
    assert decision.card_id is None
    assert decision.reason_code is SOPilotReasonCode.LLM_DECISION
