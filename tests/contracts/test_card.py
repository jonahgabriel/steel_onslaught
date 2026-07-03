"""Card contract model tests — card system Phase 1."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from steel_onslaught.contracts.card import ModelSOCard, ModelSOCardEffect, SOCardCategory


@pytest.mark.unit
def test_attack_card_requires_weapon_slot() -> None:
    card = ModelSOCard(
        id="card.attack.fire_primary",
        display_name="Fire Primary",
        category=SOCardCategory.ATTACK,
        priority=600,
        heat_cost=0,
        effect=ModelSOCardEffect(weapon_slot=0),
    )
    assert card.category is SOCardCategory.ATTACK
    assert card.effect.weapon_slot == 0


@pytest.mark.unit
def test_attack_card_without_weapon_slot_rejected() -> None:
    with pytest.raises((ValueError, ValidationError), match="weapon_slot"):
        ModelSOCard(
            id="card.attack.fire_primary",
            display_name="Fire Primary",
            category=SOCardCategory.ATTACK,
            priority=600,
            heat_cost=0,
        )


@pytest.mark.unit
def test_movement_card_requires_direction_and_speed() -> None:
    card = ModelSOCard(
        id="card.movement.advance",
        display_name="Advance",
        category=SOCardCategory.MOVEMENT,
        priority=400,
        heat_cost=0,
        effect=ModelSOCardEffect(direction="toward_enemy", speed="full"),
    )
    assert card.effect.direction == "toward_enemy"


@pytest.mark.unit
def test_movement_card_may_not_set_weapon_slot() -> None:
    with pytest.raises((ValueError, ValidationError), match="weapon_slot"):
        ModelSOCard(
            id="card.movement.advance",
            display_name="Advance",
            category=SOCardCategory.MOVEMENT,
            priority=400,
            heat_cost=0,
            effect=ModelSOCardEffect(direction="toward_enemy", speed="full", weapon_slot=1),
        )


@pytest.mark.unit
def test_vent_card_forbids_all_effect_fields() -> None:
    ok = ModelSOCard(
        id="card.vent.emergency_vent",
        display_name="Emergency Vent",
        category=SOCardCategory.VENT,
        priority=200,
        heat_cost=0,
    )
    assert ok.effect == ModelSOCardEffect()
    with pytest.raises((ValueError, ValidationError)):
        ModelSOCard(
            id="card.vent.emergency_vent",
            display_name="Emergency Vent",
            category=SOCardCategory.VENT,
            priority=200,
            heat_cost=0,
            effect=ModelSOCardEffect(direction="toward_enemy"),
        )


@pytest.mark.unit
def test_special_card_requires_target_mode() -> None:
    card = ModelSOCard(
        id="card.special.mode_assault",
        display_name="Switch to Assault",
        category=SOCardCategory.SPECIAL,
        priority=500,
        heat_cost=0,
        effect=ModelSOCardEffect(target_mode="assault"),
    )
    assert card.effect.target_mode == "assault"


@pytest.mark.unit
def test_bad_card_id_rejected() -> None:
    with pytest.raises((ValueError, ValidationError), match="pattern"):
        ModelSOCard(
            id="not_a_card",
            display_name="X",
            category=SOCardCategory.VENT,
            priority=1,
            heat_cost=0,
        )


@pytest.mark.unit
def test_card_is_frozen_and_forbids_extra() -> None:
    card = ModelSOCard(
        id="card.vent.emergency_vent",
        display_name="Emergency Vent",
        category=SOCardCategory.VENT,
        priority=200,
        heat_cost=0,
    )
    with pytest.raises((TypeError, ValidationError)):
        card.priority = 99
    with pytest.raises((ValueError, ValidationError)):
        ModelSOCard(
            id="card.vent.emergency_vent",
            display_name="Emergency Vent",
            category=SOCardCategory.VENT,
            priority=200,
            heat_cost=0,
            bogus=1,  # type: ignore[call-arg]
        )


@pytest.mark.unit
def test_negative_heat_cost_rejected() -> None:
    with pytest.raises((ValueError, ValidationError)):
        ModelSOCard(
            id="card.vent.emergency_vent",
            display_name="Emergency Vent",
            category=SOCardCategory.VENT,
            priority=200,
            heat_cost=-1,
        )
