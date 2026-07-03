"""Card + deck registries — mirror ``PilotSpecRegistry`` (Phase 1).

``CardRegistry`` and ``DeckRegistry`` scan ``contracts_data/cards/*.yaml`` and
``contracts_data/decks/*.yaml`` once and index them by id — the same registry
convention as ``PilotSpecRegistry`` (``contracts/pilot_registry.py``). A
loadout references a deck via its optional ``deck_id``; ``DeckRegistry.resolve``
returns that deck or the default deck (the reference pattern the design calls
for). Theme/content packs are just more YAMLs the registries pick up.
"""

from __future__ import annotations

from pathlib import Path

import yaml  # type: ignore[import-untyped]

from steel_onslaught.contracts.card import ModelSOCard
from steel_onslaught.contracts.deck import ModelSODeck
from steel_onslaught.contracts.loadout import ModelSOLoadout

_CONTRACTS_DATA = Path(__file__).parent.parent.parent.parent / "contracts_data"
DEFAULT_CARDS_DIR = _CONTRACTS_DATA / "cards"
DEFAULT_DECKS_DIR = _CONTRACTS_DATA / "decks"

# Phase 1's uniform default deck (hand_size 5). A loadout with no deck_id
# resolves here.
DEFAULT_DECK_ID = "deck.standard.v1"


class CardResolutionError(ValueError):
    """A card id could not be resolved to a registered card contract."""


class DeckResolutionError(ValueError):
    """A deck id could not be resolved to a registered deck contract."""


def load_card(path: Path) -> ModelSOCard:
    """Load and validate one card contract YAML."""
    return ModelSOCard.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def load_deck(path: Path) -> ModelSODeck:
    """Load and validate one deck contract YAML."""
    return ModelSODeck.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class CardRegistry:
    """Index of shipped card contracts, keyed by card ``id``."""

    def __init__(self, cards: dict[str, ModelSOCard]) -> None:
        self._cards = dict(cards)

    @classmethod
    def load(cls, cards_dir: Path | None = None) -> CardRegistry:
        """Scan *cards_dir* (default ``contracts_data/cards/``) for card YAMLs."""
        data_dir = cards_dir if cards_dir is not None else DEFAULT_CARDS_DIR
        cards: dict[str, ModelSOCard] = {}
        for path in sorted(data_dir.glob("*.yaml")):
            card = load_card(path)
            if card.id in cards:
                raise CardResolutionError(
                    f"duplicate_card_id: {card.id!r} declared more than once under {data_dir}"
                )
            cards[card.id] = card
        return cls(cards)

    def get(self, card_id: str) -> ModelSOCard | None:
        """Return the registered card for *card_id*, or ``None``."""
        return self._cards.get(card_id)

    def require(self, card_id: str) -> ModelSOCard:
        """Return the registered card for *card_id*, or raise ``CardResolutionError``."""
        card = self._cards.get(card_id)
        if card is None:
            raise CardResolutionError(f"unknown card id {card_id!r}")
        return card

    def ids(self) -> frozenset[str]:
        """All registered card ids."""
        return frozenset(self._cards)


class DeckRegistry:
    """Index of shipped deck contracts, keyed by deck ``id``."""

    def __init__(
        self, decks: dict[str, ModelSODeck], default_deck_id: str = DEFAULT_DECK_ID
    ) -> None:
        self._decks = dict(decks)
        self._default_deck_id = default_deck_id

    @classmethod
    def load(
        cls, decks_dir: Path | None = None, *, default_deck_id: str = DEFAULT_DECK_ID
    ) -> DeckRegistry:
        """Scan *decks_dir* (default ``contracts_data/decks/``) for deck YAMLs."""
        data_dir = decks_dir if decks_dir is not None else DEFAULT_DECKS_DIR
        decks: dict[str, ModelSODeck] = {}
        for path in sorted(data_dir.glob("*.yaml")):
            deck = load_deck(path)
            if deck.id in decks:
                raise DeckResolutionError(
                    f"duplicate_deck_id: {deck.id!r} declared more than once under {data_dir}"
                )
            decks[deck.id] = deck
        return cls(decks, default_deck_id=default_deck_id)

    def get(self, deck_id: str) -> ModelSODeck | None:
        """Return the registered deck for *deck_id*, or ``None``."""
        return self._decks.get(deck_id)

    def require(self, deck_id: str) -> ModelSODeck:
        """Return the registered deck for *deck_id*, or raise ``DeckResolutionError``."""
        deck = self._decks.get(deck_id)
        if deck is None:
            raise DeckResolutionError(f"unknown deck id {deck_id!r}")
        return deck

    def default(self) -> ModelSODeck:
        """Return the default deck (Phase 1's uniform ``deck.standard.v1``)."""
        return self.require(self._default_deck_id)

    def resolve(self, loadout: ModelSOLoadout) -> ModelSODeck:
        """Resolve *loadout*'s deck: its ``deck_id`` if set, else the default deck.

        This is the design's reference pattern — a loadout (and, through it, a
        chassis class) selects a deck by id; omitting ``deck_id`` opts into the
        uniform default.
        """
        if loadout.deck_id is not None:
            return self.require(loadout.deck_id)
        return self.default()

    def validate_against_cards(self, cards: CardRegistry) -> None:
        """Fail fast if any deck references a card id not present in *cards*."""
        known = cards.ids()
        for deck in self._decks.values():
            missing = sorted({entry.card_id for entry in deck.cards if entry.card_id not in known})
            if missing:
                raise DeckResolutionError(
                    f"deck {deck.id!r} references unknown card id(s): {missing}"
                )
