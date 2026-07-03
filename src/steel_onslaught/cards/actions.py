"""Card category -> resolving pilot action mapping (Phase 1).

The design requires Phase 1 cards to map **1:1 onto actions that already
resolve** in the engine. This module is the single, tested declaration of that
mapping: every ``SOCardCategory`` resolves to a concrete ``SOPilotAction`` the
pilot tick already handles (MOVE / FIRE_WEAPON / VENT / SWITCH_MODE). REMAIN is
deliberately absent — it is always legal and is not a card.

Kept out of the card *contract model* (``steel_onslaught.contracts.card``) so
the data contract stays free of the pilot action enum; the mapping is code that
binds cards to the existing action space.
"""

from __future__ import annotations

from steel_onslaught.contracts.card import ModelSOCard, SOCardCategory
from steel_onslaught.pilots.schemas import SOPilotAction

# Each category resolves to exactly one action the engine already executes.
_CATEGORY_TO_ACTION: dict[SOCardCategory, SOPilotAction] = {
    SOCardCategory.MOVEMENT: SOPilotAction.MOVE,
    SOCardCategory.ROTATE: SOPilotAction.MOVE,
    SOCardCategory.ATTACK: SOPilotAction.FIRE_WEAPON,
    SOCardCategory.VENT: SOPilotAction.VENT,
    SOCardCategory.SPECIAL: SOPilotAction.SWITCH_MODE,
}


def action_for_category(category: SOCardCategory) -> SOPilotAction:
    """Return the resolving ``SOPilotAction`` for a card category."""
    return _CATEGORY_TO_ACTION[category]


def action_for_card(card: ModelSOCard) -> SOPilotAction:
    """Return the resolving ``SOPilotAction`` a card plays when it fires."""
    return action_for_category(card.category)
