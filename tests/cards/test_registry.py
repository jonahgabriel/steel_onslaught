"""Card + deck registry tests — card system Phase 1.

Loads the real shipped ``contracts_data/cards`` + ``contracts_data/decks`` so a
malformed contract or a deck referencing an unknown card fails here.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from steel_onslaught.cards.registry import (
    DEFAULT_DECK_ID,
    CardRegistry,
    DeckRegistry,
    DeckResolutionError,
)
from steel_onslaught.contracts.loadout import (
    ModelSOLoadout,
    ModelSOLoadoutBudgets,
    ModelSOLoadoutModules,
)


def _loadout(deck_id: str | None) -> ModelSOLoadout:
    return ModelSOLoadout(
        id="loadout.test.deck_ref",
        chassis_id="chassis.light.scout_mk1",
        boiler_id="boiler.compact.v1",
        pilot_id="pilot.example.aggressive_v1",
        deck_id=deck_id,
        modules=ModelSOLoadoutModules(weapons=["weapon.light.machine_gun"]),
        budgets=ModelSOLoadoutBudgets(
            points_used=10,
            points_max=100,
            mass_used=10,
            mass_max=60,
            slots_used=1,
            slots_max=4,
            expected_heat_peak=0,
            expected_signature=10,
        ),
    )


@pytest.mark.unit
def test_shipped_cards_load() -> None:
    cards = CardRegistry.load()
    assert cards.require("card.attack.fire_primary").priority == 600
    assert "card.vent.emergency_vent" in cards.ids()


@pytest.mark.unit
def test_shipped_default_deck_loads() -> None:
    decks = DeckRegistry.load()
    deck = decks.default()
    assert deck.id == DEFAULT_DECK_ID
    assert deck.hand_size == 5
    assert deck.register_count == 5
    assert deck.total_cards() >= deck.hand_size


@pytest.mark.unit
def test_default_deck_only_references_known_cards() -> None:
    decks = DeckRegistry.load()
    cards = CardRegistry.load()
    # Fails loudly if any deck references a card id not shipped.
    decks.validate_against_cards(cards)


@pytest.mark.unit
def test_deck_registry_resolves_loadout_reference() -> None:
    decks = DeckRegistry.load()
    # Explicit deck_id resolves to that deck.
    assert decks.resolve(_loadout(DEFAULT_DECK_ID)).id == DEFAULT_DECK_ID
    # Omitted deck_id resolves to the default deck (the reference pattern).
    assert decks.resolve(_loadout(None)).id == DEFAULT_DECK_ID


@pytest.mark.unit
def test_unknown_deck_id_raises() -> None:
    decks = DeckRegistry.load()
    with pytest.raises(DeckResolutionError, match="unknown deck id"):
        decks.require("deck.does_not_exist")


@pytest.mark.unit
def test_validate_against_cards_catches_missing_card(tmp_path: Path) -> None:
    (tmp_path / "bad_deck.yaml").write_text(
        "schema_version: '0.1.0'\n"
        "kind: steel_onslaught.deck\n"
        "id: deck.bad.v1\n"
        "display_name: Bad\n"
        "hand_size: 1\n"
        "register_count: 1\n"
        "cards:\n"
        "  - card_id: card.nonexistent.ghost\n"
        "    count: 3\n"
    )
    decks = DeckRegistry.load(tmp_path)
    cards = CardRegistry.load()
    with pytest.raises(DeckResolutionError, match="unknown card"):
        decks.validate_against_cards(cards)
