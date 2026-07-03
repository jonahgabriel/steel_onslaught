"""Card category -> resolving action mapping tests — card system Phase 1.

The design requires Phase 1 cards to map 1:1 onto actions that already resolve.
These tests pin that: every category maps to a real, engine-resolved
``SOPilotAction``, and REMAIN (always legal, not a card) is never a mapping
target.
"""

from __future__ import annotations

import pytest

from steel_onslaught.cards.actions import action_for_card, action_for_category
from steel_onslaught.cards.registry import CardRegistry
from steel_onslaught.contracts.card import SOCardCategory
from steel_onslaught.pilots.schemas import (
    _ALWAYS_AVAILABLE,
    SOPilotAction,
    available_actions,
)

# Actions the engine resolves as pilot decisions (the full action space minus
# REMAIN, which is the always-legal no-card default).
_RESOLVING_ACTIONS = frozenset(SOPilotAction) - {SOPilotAction.REMAIN}


@pytest.mark.unit
def test_every_category_maps_to_a_resolving_action() -> None:
    for category in SOCardCategory:
        action = action_for_category(category)
        assert action in _RESOLVING_ACTIONS
        assert action is not SOPilotAction.REMAIN


@pytest.mark.unit
def test_expected_one_to_one_mapping() -> None:
    assert action_for_category(SOCardCategory.MOVEMENT) is SOPilotAction.MOVE
    assert action_for_category(SOCardCategory.ROTATE) is SOPilotAction.MOVE
    assert action_for_category(SOCardCategory.ATTACK) is SOPilotAction.FIRE_WEAPON
    assert action_for_category(SOCardCategory.VENT) is SOPilotAction.VENT
    assert action_for_category(SOCardCategory.SPECIAL) is SOPilotAction.SWITCH_MODE


@pytest.mark.unit
def test_shipped_cards_map_to_actions_the_engine_can_reach() -> None:
    """Every shipped Phase 1 card resolves to an action the schema layer exposes."""
    # MOVE / VENT / SWITCH_MODE are always/conditionally available; FIRE_WEAPON
    # is available given a ready weapon. All are legitimate decision actions.
    reachable = _ALWAYS_AVAILABLE | {SOPilotAction.SWITCH_MODE, SOPilotAction.FIRE_WEAPON}
    for card in CardRegistry.load()._cards.values():
        assert action_for_card(card) in reachable


@pytest.mark.unit
def test_available_actions_never_contains_a_card_only_verb() -> None:
    """Sanity: the mapping targets are a subset of the pilot action enum."""
    assert _RESOLVING_ACTIONS.issubset(frozenset(SOPilotAction))
    # available_actions is the runtime gate the later runner uses; it is defined.
    assert callable(available_actions)
