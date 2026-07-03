"""Deck contract model — card system Phase 1 (docs/plans/2026-07-03-card-system-design.md).

A deck declares its card composition (per-card counts) plus the two
action-economy fields the design's 2026-07-03 decision fixes as CONTRACT DATA,
not code constants: ``hand_size`` (cards dealt to a seat's hand) and
``register_count`` (programmed registers per round). ``DealerCompute`` and the
Phase-2 register-execution reducer read both from here — never hardcoded — so
per-chassis action-economy asymmetry becomes a YAML-only experiment. Phase 1
ships a uniform ``hand_size: 5`` / ``register_count: 5`` default deck.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_DECK_ID_PATTERN = re.compile(r"^deck\.[a-z0-9_]+(\.[a-z0-9_]+)*$")
_CARD_ID_PATTERN = re.compile(r"^card\.[a-z0-9_]+(\.[a-z0-9_]+)*$")


class ModelSODeckEntry(BaseModel):
    """One card type and how many copies of it the deck contains."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    card_id: str
    count: int = Field(ge=1, description="Number of copies of this card in the deck.")

    @field_validator("card_id")
    @classmethod
    def _validate_card_id(cls, v: str) -> str:
        if not _CARD_ID_PATTERN.match(v):
            raise ValueError(f"deck entry card_id {v!r} does not match required pattern ^card.…")
        return v


class ModelSODeck(BaseModel):
    """Contract spec for one deck (``contracts_data/decks/*.yaml``)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["0.1.0"] = "0.1.0"
    kind: Literal["steel_onslaught.deck"] = "steel_onslaught.deck"

    id: str = Field(description="Unique deck id, e.g. deck.standard.v1")
    display_name: str
    hand_size: int = Field(
        ge=1,
        description="Cards dealt to a seat's hand. Read by DealerCompute — never hardcoded.",
    )
    register_count: int = Field(
        ge=1,
        description=(
            "Programmed registers per round (Phase 2). Declared now per the 2026-07-03 decision; "
            "unused by Phase 1's per-tick loop."
        ),
    )
    cards: tuple[ModelSODeckEntry, ...] = Field(min_length=1)

    @field_validator("id")
    @classmethod
    def _validate_id_pattern(cls, v: str) -> str:
        if not _DECK_ID_PATTERN.match(v):
            raise ValueError(
                f"deck id {v!r} does not match required pattern "
                r"^deck.[a-z0-9_]+(.[a-z0-9_]+)*$"
            )
        return v

    @model_validator(mode="after")
    def _validate_composition(self) -> ModelSODeck:
        card_ids = [entry.card_id for entry in self.cards]
        duplicates = sorted({cid for cid in card_ids if card_ids.count(cid) > 1})
        if duplicates:
            raise ValueError(f"deck {self.id!r} declares duplicate card entries: {duplicates}")
        total = sum(entry.count for entry in self.cards)
        if total < self.hand_size:
            raise ValueError(
                f"deck {self.id!r} has {total} cards but hand_size is {self.hand_size}; "
                "a deck must hold at least hand_size cards"
            )
        return self

    def card_multiset(self) -> tuple[str, ...]:
        """Expand per-card counts into a flat tuple of card ids (declaration order).

        The order is deterministic (entry order, then copies) so a seeded
        Fisher-Yates shuffle of this multiset is fully replay-reproducible.
        """
        expanded: list[str] = []
        for entry in self.cards:
            expanded.extend([entry.card_id] * entry.count)
        return tuple(expanded)

    def total_cards(self) -> int:
        """Total number of physical cards in the deck."""
        return sum(entry.count for entry in self.cards)
