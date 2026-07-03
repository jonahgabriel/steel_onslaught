"""Typed payloads for the four card-system events (Phase 1).

These mirror the ``SOEventType`` members added in ``envelope.py``:

- ``HAND_DEALT``        — a seat's freshly dealt hand (seeded by DealerCompute).
- ``PLAN_COMMITTED``    — a seat's ordered register program + rationale +
                          confidence (Phase 2 uses it; the shape lands now).
- ``REGISTER_RESOLVED`` — one register's resolution (index, card, outcome,
                          priority order; carries an auto-fill reason for the
                          empty-register rule).
- ``CARDS_DISCARDED``   — cards leaving a hand (played / end of round).

The pure fold ignores all four (its default no-op case), so state equality and
replay-validity are untouched. Payloads are closed (``extra="forbid"``, frozen)
and kept free of the pilot action enum (``action`` is the plain action value
string) so the events package never depends on ``pilots``.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class SORegisterOutcome(StrEnum):
    """How a register resolved (REGISTER_RESOLVED ``outcome``)."""

    RESOLVED = "resolved"
    # Empty-register rule: a register beyond the deck's register_count auto-fills
    # with REMAIN. Deliberately distinct from HEAT_LOCKED (repeat-last), so the
    # ledger stays honest about why a register fired.
    AUTO_REMAIN = "auto_remain"
    # Heat-lock (Phase 2): a redline-locked register repeats its previous program.
    HEAT_LOCKED = "heat_locked"


class SORegisterFillReason(StrEnum):
    """Why a register was auto-filled (only set when ``outcome`` is AUTO_REMAIN)."""

    SHORT_DECK = "short_deck"


class ModelSOHandDealtPayload(BaseModel):
    """HAND_DEALT — a seat's freshly dealt hand.

    Deals are BY SEAT (not by pilot) for side-swap evaluator symmetry.
    ``hand_size`` echoes the deck contract's value (never hardcoded).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    seat: str
    deck_id: str
    card_ids: tuple[str, ...]
    hand_size: int = Field(ge=0)
    deck_remaining: int = Field(ge=0, description="Cards left in the draw pile after the deal.")
    reshuffled: bool = Field(description="True iff the discard was reshuffled to fill the hand.")


class ModelSOPlanRegister(BaseModel):
    """One entry in a committed plan: a card assigned to a register slot."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    register_index: int = Field(ge=0)
    card_id: str


class ModelSOPlanCommittedPayload(BaseModel):
    """PLAN_COMMITTED — a seat's ordered register program (Phase 2 payoff)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    seat: str
    registers: tuple[ModelSOPlanRegister, ...]
    rationale: str | None = Field(
        default=None, description="Freeform reasoning (LLM/human seats); None for heuristics."
    )
    confidence: float = Field(ge=0.0, le=1.0)


class ModelSORegisterResolvedPayload(BaseModel):
    """REGISTER_RESOLVED — one register's resolution in priority order."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    seat: str
    register_index: int = Field(ge=0)
    card_id: str | None = Field(
        default=None,
        description="The card that fired; None for an auto-REMAIN register (REMAIN is not a card).",
    )
    action: str = Field(
        description="The resolving pilot action value, e.g. 'fire_weapon' / 'remain'."
    )
    outcome: SORegisterOutcome
    priority: int = Field(ge=0, description="The card's resolution priority (0 for auto-REMAIN).")
    priority_rank: int = Field(
        ge=0, description="This register's rank in the simultaneous priority order (0 = first)."
    )
    fill_reason: SORegisterFillReason | None = Field(
        default=None, description="Set only when outcome is AUTO_REMAIN (empty-register rule)."
    )


class ModelSOCardsDiscardedPayload(BaseModel):
    """CARDS_DISCARDED — cards leaving a seat's hand (played / end of round)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    seat: str
    card_ids: tuple[str, ...]
    reason: str = Field(description="Why the cards were discarded, e.g. 'played' / 'end_of_round'.")
