"""Unit tests for the card-play + hand-constraint seam (card system Phase 1)."""

from __future__ import annotations

import pytest

from steel_onslaught.cards.play import (
    card_is_playable,
    constrain_decision_to_hand,
    hand_constrained_actions,
    resolve_card_to_action,
)
from steel_onslaught.cards.registry import CardRegistry
from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.pilots.schemas import (
    ModelSOConsideredAction,
    ModelSOPilotDecision,
    ModelSOPilotObservation,
    ModelSOPilotWeaponView,
    ModelSOPosition,
    SOPilotAction,
    SOPilotReasonCode,
    available_actions,
)

_CARDS = CardRegistry.load()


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


def _weapon(weapon_id: str, *, cooldown: int = 0, cost: int = 8) -> ModelSOPilotWeaponView:
    return ModelSOPilotWeaponView(
        weapon_id=weapon_id,
        damage=15,
        range=20,
        pressure_cost=cost,
        heat_generated=10,
        cooldown_remaining_ticks=cooldown,
    )


def _obs(
    *,
    hand: tuple[str, ...] = (),
    weapons: tuple[ModelSOPilotWeaponView, ...] = (),
    mode: str = "recon",
    mode_lock_expired: bool = True,
    pressure: int = 60,
    heat: int = 0,
) -> ModelSOPilotObservation:
    return ModelSOPilotObservation(
        match_id="m",
        mech_id="mech.a.01",
        tick=1,
        match_elapsed_ticks=1,
        boiler=_boiler(pressure=pressure, heat=heat),
        weapons=list(weapons),
        current_mode=mode,
        mode_lock_expired=mode_lock_expired,
        position=ModelSOPosition(x=0, y=0),
        hp_percent=100.0,
        under_sensor_lock=False,
        hand=tuple(_CARDS.require(cid) for cid in hand),
        enemy_observations=[],
    )


# ---------------------------------------------------------------------------
# resolve_card_to_action
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_movement_advance_resolves_toward_enemy() -> None:
    obs = _obs(hand=("card.movement.advance",))
    action, params = resolve_card_to_action(obs.hand[0], obs)
    assert action is SOPilotAction.MOVE
    assert params == {"direction": "toward_enemy"}


@pytest.mark.unit
def test_movement_reposition_maps_away_to_defensive() -> None:
    """The card's 'away_from_enemy' must map to the runner's 'defensive' direction."""
    obs = _obs(hand=("card.movement.reposition",))
    action, params = resolve_card_to_action(obs.hand[0], obs)
    assert action is SOPilotAction.MOVE
    assert params == {"direction": "defensive"}


@pytest.mark.unit
def test_attack_card_slot_resolves_to_weapon_id() -> None:
    obs = _obs(hand=("card.attack.fire_secondary",), weapons=(_weapon("w0"), _weapon("w1")))
    # fire_secondary has weapon_slot 1 -> the second weapon.
    action, params = resolve_card_to_action(obs.hand[0], obs)
    assert action is SOPilotAction.FIRE_WEAPON
    assert params == {"weapon_id": "w1"}


@pytest.mark.unit
def test_attack_card_out_of_range_slot_yields_empty_weapon() -> None:
    obs = _obs(hand=("card.attack.fire_secondary",), weapons=(_weapon("w0"),))
    _action, params = resolve_card_to_action(obs.hand[0], obs)
    assert params == {"weapon_id": ""}


@pytest.mark.unit
def test_special_card_resolves_target_mode() -> None:
    obs = _obs(hand=("card.special.mode_assault",))
    action, params = resolve_card_to_action(obs.hand[0], obs)
    assert action is SOPilotAction.SWITCH_MODE
    assert params == {"target_mode": "assault"}


@pytest.mark.unit
def test_vent_card_resolves_vent() -> None:
    obs = _obs(hand=("card.vent.emergency_vent",))
    action, params = resolve_card_to_action(obs.hand[0], obs)
    assert action is SOPilotAction.VENT
    assert params == {}


# ---------------------------------------------------------------------------
# card_is_playable
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_attack_card_playable_only_when_weapon_ready_and_affordable() -> None:
    ready = _obs(hand=("card.attack.fire_primary",), weapons=(_weapon("w0", cooldown=0),))
    assert card_is_playable(ready.hand[0], ready) is True

    cooling = _obs(hand=("card.attack.fire_primary",), weapons=(_weapon("w0", cooldown=3),))
    assert card_is_playable(cooling.hand[0], cooling) is False

    broke = _obs(hand=("card.attack.fire_primary",), weapons=(_weapon("w0", cost=40),), pressure=10)
    assert card_is_playable(broke.hand[0], broke) is False


@pytest.mark.unit
def test_special_card_not_playable_when_mode_locked_or_same_mode() -> None:
    locked = _obs(hand=("card.special.mode_assault",), mode_lock_expired=False)
    assert card_is_playable(locked.hand[0], locked) is False

    same_mode = _obs(hand=("card.special.mode_recon",), mode="recon")
    assert card_is_playable(same_mode.hand[0], same_mode) is False

    switchable = _obs(hand=("card.special.mode_assault",), mode="recon")
    assert card_is_playable(switchable.hand[0], switchable) is True


@pytest.mark.unit
def test_movement_and_vent_always_playable() -> None:
    obs = _obs(hand=("card.movement.advance", "card.vent.emergency_vent"))
    assert card_is_playable(obs.hand[0], obs) is True
    assert card_is_playable(obs.hand[1], obs) is True


# ---------------------------------------------------------------------------
# hand_constrained_actions / available_actions
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_hand_constrained_actions_reflect_playable_hand() -> None:
    obs = _obs(
        hand=("card.movement.advance", "card.attack.fire_primary", "card.special.mode_assault"),
        weapons=(_weapon("w0", cooldown=0),),
        mode="recon",
    )
    actions = hand_constrained_actions(obs)
    assert SOPilotAction.REMAIN in actions  # always legal
    assert SOPilotAction.MOVE in actions
    assert SOPilotAction.FIRE_WEAPON in actions
    assert SOPilotAction.SWITCH_MODE in actions
    assert SOPilotAction.VENT not in actions  # no vent card in hand


@pytest.mark.unit
def test_available_actions_is_hand_constrained_when_hand_present() -> None:
    # A hand of only movement cards: FIRE_WEAPON is NOT available even though a
    # weapon is ready (no attack card in hand). REMAIN + MOVE only.
    obs = _obs(hand=("card.movement.advance",), weapons=(_weapon("w0", cooldown=0),))
    actions = available_actions(obs)
    assert actions == frozenset({SOPilotAction.REMAIN, SOPilotAction.MOVE})


@pytest.mark.unit
def test_available_actions_empty_hand_uses_legacy_rules() -> None:
    # No hand -> legacy behavior: a ready weapon makes FIRE_WEAPON available.
    obs = _obs(weapons=(_weapon("w0", cooldown=0),))
    actions = available_actions(obs)
    assert SOPilotAction.FIRE_WEAPON in actions
    assert SOPilotAction.MOVE in actions  # always available in legacy mode


# ---------------------------------------------------------------------------
# constrain_decision_to_hand
# ---------------------------------------------------------------------------


def _raw(action: SOPilotAction, **params: object) -> ModelSOPilotDecision:
    return ModelSOPilotDecision(
        action=action,
        action_params=dict(params),
        reason_code=SOPilotReasonCode.TARGET_IN_RANGE,
        confidence=0.9,
        considered_actions=[ModelSOConsideredAction(action=action, score=0.9)],
    )


@pytest.mark.unit
def test_constraint_is_noop_on_empty_hand() -> None:
    raw = _raw(SOPilotAction.FIRE_WEAPON, weapon_id="w0")
    obs = _obs(weapons=(_weapon("w0"),))  # empty hand
    assert constrain_decision_to_hand(raw, obs) is raw


@pytest.mark.unit
def test_constraint_preserves_remain_preference() -> None:
    raw = ModelSOPilotDecision(
        action=SOPilotAction.REMAIN,
        action_params={},
        reason_code=SOPilotReasonCode.NO_VIABLE_ACTION,
        confidence=0.3,
        considered_actions=[ModelSOConsideredAction(action=SOPilotAction.REMAIN, score=0.3)],
    )
    obs = _obs(hand=("card.attack.fire_primary",), weapons=(_weapon("w0"),))
    out = constrain_decision_to_hand(raw, obs)
    assert out.action is SOPilotAction.REMAIN
    assert out.card_id is None
    assert out.reason_code is SOPilotReasonCode.NO_VIABLE_ACTION


@pytest.mark.unit
def test_constraint_plays_matching_card_and_keeps_reason() -> None:
    raw = _raw(SOPilotAction.FIRE_WEAPON, weapon_id="w0")
    obs = _obs(
        hand=("card.movement.advance", "card.attack.fire_primary"),
        weapons=(_weapon("w0", cooldown=0),),
    )
    out = constrain_decision_to_hand(raw, obs)
    assert out.action is SOPilotAction.FIRE_WEAPON
    assert out.card_id == "card.attack.fire_primary"
    assert out.action_params == {"weapon_id": "w0"}
    assert out.reason_code is SOPilotReasonCode.TARGET_IN_RANGE  # original reason preserved


@pytest.mark.unit
def test_constraint_substitutes_when_preferred_category_absent() -> None:
    # Prefers FIRE_WEAPON but the hand has no attack card -> substitute the best
    # playable non-special card (a movement card here), reason NO_CARD_IN_HAND.
    raw = _raw(SOPilotAction.FIRE_WEAPON, weapon_id="w0")
    obs = _obs(hand=("card.movement.advance",), weapons=(_weapon("w0", cooldown=0),))
    out = constrain_decision_to_hand(raw, obs)
    assert out.action is SOPilotAction.MOVE
    assert out.card_id == "card.movement.advance"
    assert out.reason_code is SOPilotReasonCode.NO_CARD_IN_HAND


@pytest.mark.unit
def test_constraint_plays_special_last_resort_when_only_special_available() -> None:
    # Special cards are excluded from the primary (non-special) substitution, but
    # when the ONLY playable card is a mode switch the pilot plays it as a last
    # resort rather than REMAIN. REMAIN discards nothing, so a hand of only mode
    # cards would never cycle and would freeze the pilot permanently; playing the
    # special cycles the hand toward a combat card next tick.
    raw = _raw(SOPilotAction.FIRE_WEAPON, weapon_id="w0")
    obs = _obs(hand=("card.special.mode_assault",), mode="recon", weapons=(_weapon("w0"),))
    out = constrain_decision_to_hand(raw, obs)
    assert out.action is SOPilotAction.SWITCH_MODE
    assert out.card_id == "card.special.mode_assault"
    assert out.action_params == {"target_mode": "assault"}
    assert out.reason_code is SOPilotReasonCode.NO_CARD_IN_HAND


@pytest.mark.unit
def test_constraint_remains_when_hand_has_nothing_playable() -> None:
    # A same-mode switch is unplayable (already in that mode) and there is no
    # other card — the hand offers nothing this tick, so hold. REMAIN here is
    # transient (the mode lock / mode will change) rather than a permanent lock.
    raw = _raw(SOPilotAction.FIRE_WEAPON, weapon_id="w0")
    obs = _obs(hand=("card.special.mode_assault",), mode="assault", weapons=(_weapon("w0"),))
    out = constrain_decision_to_hand(raw, obs)
    assert out.action is SOPilotAction.REMAIN
    assert out.card_id is None
    assert out.reason_code is SOPilotReasonCode.NO_CARD_IN_HAND


@pytest.mark.unit
def test_constraint_prefers_direction_matching_movement_card() -> None:
    # A DISENGAGE (defensive) preference should pick the away-facing card when both
    # movement cards are in hand.
    raw = _raw(SOPilotAction.DISENGAGE, direction="defensive")
    obs = _obs(hand=("card.movement.advance", "card.movement.reposition"))
    out = constrain_decision_to_hand(raw, obs)
    assert out.action is SOPilotAction.MOVE
    assert out.card_id == "card.movement.reposition"
    assert out.action_params == {"direction": "defensive"}
