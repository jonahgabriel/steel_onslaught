"""Card play resolution + hand constraint (Phase 1 pilot seam).

This module is the single place that binds a hand of ``ModelSOCard`` contracts
to the pilot decision seam:

- ``resolve_card_to_action`` translates a power-neutral card verb + the current
  observation into a concrete ``(SOPilotAction, action_params)`` the runner's
  intent resolver already understands (mapping ``away_from_enemy`` movement to
  the runner's ``defensive`` direction and an attack card's ``weapon_slot`` to
  the loadout's ``weapon_id``).
- ``card_is_playable`` gates a card on the same resource facts the unconstrained
  ``available_actions`` used (weapon ready + affordable, mode lock expired).
- ``hand_constrained_actions`` is what ``available_actions`` returns once a hand
  is present: REMAIN plus every action a *playable* hand card enables.
- ``constrain_decision_to_hand`` is the heuristic/stub path: it takes a pilot's
  preferred (unconstrained) decision and realizes it via an in-hand card,
  substituting the best available card when the preferred category is not in
  hand, and falling back to REMAIN (never crashing, always honestly logged).

REMAIN is always legal and is deliberately NOT a card. Cards stay power-neutral
verbs — all damage/heat balance lives in the weapon/chassis contracts.
"""

from __future__ import annotations

from typing import Any

from steel_onslaught.contracts.card import ModelSOCard, SOCardCategory
from steel_onslaught.pilots.schemas import (
    ModelSOConsideredAction,
    ModelSOPilotDecision,
    ModelSOPilotObservation,
    SOPilotAction,
    SOPilotReasonCode,
)

# Map a card's power-neutral effect direction onto the two directions the
# runner's ``_resolve_move`` accepts. ``away_from_enemy`` on a card is the
# runner's ``defensive`` (open distance) move.
_CARD_DIRECTION_TO_INTENT: dict[str, str] = {
    "toward_enemy": "toward_enemy",
    "away_from_enemy": "defensive",
}

# Pilot actions that collapse onto a card category when constraining a decision.
_MOVE_ACTIONS = frozenset({SOPilotAction.MOVE, SOPilotAction.DISENGAGE})


def resolve_card_to_action(
    card: ModelSOCard, observation: ModelSOPilotObservation
) -> tuple[SOPilotAction, dict[str, Any]]:
    """Translate a hand card + observation into a runner-compatible action.

    The card is a power-neutral verb; this fills the concrete parameters from
    the observation (e.g. an attack card's ``weapon_slot`` becomes the actual
    ``weapon_id`` at that slot in the mech's weapon list). Returns the resolving
    ``SOPilotAction`` and its ``action_params`` (empty dict for REMAIN-like).
    """
    effect = card.effect
    match card.category:
        case SOCardCategory.MOVEMENT | SOCardCategory.ROTATE:
            raw_direction = effect.direction or "toward_enemy"
            direction = _CARD_DIRECTION_TO_INTENT.get(raw_direction, "toward_enemy")
            return SOPilotAction.MOVE, {"direction": direction}
        case SOCardCategory.ATTACK:
            slot = effect.weapon_slot
            weapon_id = (
                observation.weapons[slot].weapon_id
                if slot is not None and 0 <= slot < len(observation.weapons)
                else ""
            )
            return SOPilotAction.FIRE_WEAPON, {"weapon_id": weapon_id}
        case SOCardCategory.VENT:
            return SOPilotAction.VENT, {}
        case SOCardCategory.SPECIAL:
            return SOPilotAction.SWITCH_MODE, {"target_mode": effect.target_mode}


def card_is_playable(card: ModelSOCard, observation: ModelSOPilotObservation) -> bool:
    """Whether *card*'s action can actually resolve this tick.

    Mirrors the resource gates of the unconstrained ``available_actions``:
    an attack card needs its slot's weapon ready (cooldown 0) and affordable; a
    special (mode-switch) card needs the mode lock expired and must not target
    the current mode (a same-mode switch the runner would drop). Movement and
    vent cards are always playable.
    """
    action, params = resolve_card_to_action(card, observation)
    if action is SOPilotAction.FIRE_WEAPON:
        weapon_id = params.get("weapon_id")
        if not weapon_id:
            return False
        for weapon in observation.weapons:
            if weapon.weapon_id == weapon_id:
                return (
                    weapon.cooldown_remaining_ticks == 0
                    and observation.boiler.pressure_current >= weapon.pressure_cost
                )
        return False
    if action is SOPilotAction.SWITCH_MODE:
        target_mode = params.get("target_mode")
        return (
            observation.mode_lock_expired
            and target_mode is not None
            and target_mode != observation.current_mode
        )
    return True  # MOVE / VENT — always resolvable


def playable_hand_cards(observation: ModelSOPilotObservation) -> list[ModelSOCard]:
    """The subset of the hand whose action can resolve this tick."""
    return [card for card in observation.hand if card_is_playable(card, observation)]


def hand_constrained_actions(
    observation: ModelSOPilotObservation,
) -> frozenset[SOPilotAction]:
    """REMAIN plus every action a *playable* hand card enables.

    This is the hand-constrained action space ``available_actions`` returns once
    a hand is present. With an empty hand this returns just ``{REMAIN}`` — but
    ``available_actions`` never calls this on an empty hand (it keeps the legacy
    unconstrained behavior there).
    """
    actions: set[SOPilotAction] = {SOPilotAction.REMAIN}
    for card in observation.hand:
        if card_is_playable(card, observation):
            action, _params = resolve_card_to_action(card, observation)
            actions.add(action)
    return frozenset(actions)


def _decision(
    action: SOPilotAction,
    params: dict[str, Any],
    *,
    card_id: str | None,
    reason_code: SOPilotReasonCode,
    confidence: float,
    rationale: str | None,
) -> ModelSOPilotDecision:
    considered = [ModelSOConsideredAction(action=action, score=confidence)]
    if action is not SOPilotAction.REMAIN:
        considered.append(ModelSOConsideredAction(action=SOPilotAction.REMAIN, score=0.0))
    return ModelSOPilotDecision(
        action=action,
        action_params=params,
        card_id=card_id,
        reason_code=reason_code,
        confidence=confidence,
        considered_actions=considered,
        rationale=rationale,
    )


def _remain(
    *, reason_code: SOPilotReasonCode, confidence: float, rationale: str | None
) -> ModelSOPilotDecision:
    return _decision(
        SOPilotAction.REMAIN,
        {},
        card_id=None,
        reason_code=reason_code,
        confidence=confidence,
        rationale=rationale,
    )


def _match_card_for_action(
    raw: ModelSOPilotDecision,
    observation: ModelSOPilotObservation,
    playable: list[ModelSOCard],
) -> ModelSOCard | None:
    """Find the playable hand card that best realizes *raw*'s preferred action.

    Prefers a card whose concrete parameters match the pilot's intent (a
    movement card in the requested direction, an attack card for the requested
    weapon, a special card for the requested mode); otherwise falls back to the
    highest-priority playable card of the matching category. Returns ``None``
    when no playable card of the preferred category exists.
    """
    action = raw.action
    params = raw.action_params

    def _highest(cards: list[ModelSOCard]) -> ModelSOCard | None:
        return max(cards, key=lambda c: c.priority) if cards else None

    if action in _MOVE_ACTIONS:
        movers = [
            c for c in playable if c.category in (SOCardCategory.MOVEMENT, SOCardCategory.ROTATE)
        ]
        want_direction = params.get("direction")
        if want_direction:
            exact = [
                c
                for c in movers
                if resolve_card_to_action(c, observation)[1].get("direction") == want_direction
            ]
            if exact:
                return _highest(exact)
        return _highest(movers)

    if action is SOPilotAction.FIRE_WEAPON:
        attackers = [c for c in playable if c.category is SOCardCategory.ATTACK]
        want_weapon = params.get("weapon_id")
        if want_weapon:
            exact = [
                c
                for c in attackers
                if resolve_card_to_action(c, observation)[1].get("weapon_id") == want_weapon
            ]
            if exact:
                return _highest(exact)
        return _highest(attackers)

    if action is SOPilotAction.VENT:
        return _highest([c for c in playable if c.category is SOCardCategory.VENT])

    if action is SOPilotAction.SWITCH_MODE:
        want_mode = params.get("target_mode")
        specials = [
            c
            for c in playable
            if c.category is SOCardCategory.SPECIAL and c.effect.target_mode == want_mode
        ]
        return _highest(specials)

    return None  # REMAIN / ACTIVATE_MODULE / EMERGENCY_SHUTDOWN: no card


def _best_substitute(playable: list[ModelSOCard]) -> ModelSOCard | None:
    """Highest-priority playable non-special card (the adaptation fallback).

    Special (mode-switch) cards are excluded here: switching to an unwanted mode
    is a sticky, locking commitment, so a pilot whose preferred verb is not in
    hand adapts with a movement/attack/vent card rather than an arbitrary mode
    change. A special is only reached as a *last resort* (``_last_resort_play``)
    when the hand offers nothing else playable. Deterministic (priority descending).
    """
    non_special = [c for c in playable if c.category is not SOCardCategory.SPECIAL]
    return max(non_special, key=lambda c: c.priority) if non_special else None


def _last_resort_play(playable: list[ModelSOCard]) -> ModelSOCard | None:
    """Highest-priority playable card of ANY category, used only when nothing
    else adapts (the whole hand is sticky mode-switch cards this tick).

    Why this exists: a played card is discarded and refilled, but REMAIN plays
    nothing — so a hand that holds ONLY currently-unplayable-by-doctrine cards
    (e.g. a berserker sitting on five mode cards it never chooses) never cycles
    and freezes the pilot permanently. Playing the best available card here
    cycles the hand toward a combat card next tick instead of locking up.
    Deterministic (priority descending). Returns None only for an empty hand.
    """
    return max(playable, key=lambda c: c.priority) if playable else None


def constrain_decision_to_hand(
    raw: ModelSOPilotDecision, observation: ModelSOPilotObservation
) -> ModelSOPilotDecision:
    """Realize a pilot's preferred decision as an in-hand card play.

    No-op when the observation carries no hand (non-card matches keep their
    exact heuristic behavior — the golden batteries are unaffected). Otherwise:

    1. A REMAIN preference stays REMAIN (holding is always legal).
    2. If a playable hand card realizes the preferred action, play it (keeping
       the pilot's original reason_code + confidence + rationale).
    3. Else substitute the best playable non-special card (reason
       ``NO_CARD_IN_HAND``) — adapt with a movement/attack/vent verb.
    4. Else play the best playable card of any category as a last resort
       (reason ``NO_CARD_IN_HAND``) so a hand of only mode cards still cycles
       instead of freezing the pilot.
    5. Else REMAIN (reason ``NO_CARD_IN_HAND``) — the hand offered nothing
       playable at all.
    """
    if not observation.hand:
        return raw
    if raw.action is SOPilotAction.REMAIN:
        return raw

    playable = playable_hand_cards(observation)

    matched = _match_card_for_action(raw, observation, playable)
    if matched is not None:
        action, params = resolve_card_to_action(matched, observation)
        return _decision(
            action,
            params,
            card_id=matched.id,
            reason_code=raw.reason_code,
            confidence=raw.confidence,
            rationale=raw.rationale,
        )

    substitute = _best_substitute(playable) or _last_resort_play(playable)
    if substitute is not None:
        action, params = resolve_card_to_action(substitute, observation)
        return _decision(
            action,
            params,
            card_id=substitute.id,
            reason_code=SOPilotReasonCode.NO_CARD_IN_HAND,
            confidence=raw.confidence,
            rationale=raw.rationale,
        )

    return _remain(
        reason_code=SOPilotReasonCode.NO_CARD_IN_HAND,
        confidence=raw.confidence,
        rationale=raw.rationale,
    )


__all__ = [
    "card_is_playable",
    "constrain_decision_to_hand",
    "hand_constrained_actions",
    "playable_hand_cards",
    "resolve_card_to_action",
]
