"""Deck contract model tests — card system Phase 1."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from steel_onslaught.contracts.deck import ModelSODeck, ModelSODeckEntry


def _deck(**overrides: object) -> ModelSODeck:
    base: dict[str, object] = {
        "id": "deck.test.v1",
        "display_name": "Test Deck",
        "hand_size": 5,
        "register_count": 5,
        "cards": (
            ModelSODeckEntry(card_id="card.attack.fire_primary", count=4),
            ModelSODeckEntry(card_id="card.movement.advance", count=3),
        ),
    }
    base.update(overrides)
    return ModelSODeck(**base)  # type: ignore[arg-type]


@pytest.mark.unit
def test_deck_declares_hand_and_register_fields() -> None:
    deck = _deck()
    assert deck.hand_size == 5
    assert deck.register_count == 5


@pytest.mark.unit
def test_card_multiset_expands_counts_in_declaration_order() -> None:
    deck = _deck()
    multiset = deck.card_multiset()
    assert multiset == (
        "card.attack.fire_primary",
        "card.attack.fire_primary",
        "card.attack.fire_primary",
        "card.attack.fire_primary",
        "card.movement.advance",
        "card.movement.advance",
        "card.movement.advance",
    )
    assert deck.total_cards() == 7


@pytest.mark.unit
def test_duplicate_card_entry_rejected() -> None:
    with pytest.raises((ValueError, ValidationError), match="duplicate"):
        _deck(
            cards=(
                ModelSODeckEntry(card_id="card.attack.fire_primary", count=2),
                ModelSODeckEntry(card_id="card.attack.fire_primary", count=1),
            )
        )


@pytest.mark.unit
def test_deck_smaller_than_hand_size_rejected() -> None:
    with pytest.raises((ValueError, ValidationError), match="hand_size"):
        _deck(
            hand_size=5,
            cards=(ModelSODeckEntry(card_id="card.attack.fire_primary", count=2),),
        )


@pytest.mark.unit
def test_bad_deck_id_rejected() -> None:
    with pytest.raises((ValueError, ValidationError), match="pattern"):
        _deck(id="standard")


@pytest.mark.unit
def test_bad_entry_card_id_rejected() -> None:
    with pytest.raises((ValueError, ValidationError)):
        ModelSODeckEntry(card_id="fire_primary", count=1)


@pytest.mark.unit
def test_zero_count_entry_rejected() -> None:
    with pytest.raises((ValueError, ValidationError)):
        ModelSODeckEntry(card_id="card.attack.fire_primary", count=0)


@pytest.mark.unit
def test_empty_cards_rejected() -> None:
    with pytest.raises((ValueError, ValidationError)):
        _deck(cards=())
