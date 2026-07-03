"""Typed card-event payload tests — card system Phase 1.

Pins the payload shapes the TS mirror (`frontend/src/types.ts`) parses: closed
(extra forbidden), frozen, and JSON-round-trippable.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from steel_onslaught.events.card_payloads import (
    ModelSOCardsDiscardedPayload,
    ModelSOHandDealtPayload,
    ModelSOPlanCommittedPayload,
    ModelSOPlanRegister,
    ModelSORegisterResolvedPayload,
    SORegisterFillReason,
    SORegisterOutcome,
)


@pytest.mark.unit
def test_hand_dealt_round_trips_and_dumps_expected_fields() -> None:
    payload = ModelSOHandDealtPayload(
        seat="a",
        deck_id="deck.standard.v1",
        card_ids=("card.attack.fire_primary", "card.movement.advance"),
        hand_size=5,
        deck_remaining=20,
        reshuffled=False,
    )
    dumped = payload.model_dump(mode="json")
    assert set(dumped) == {
        "seat",
        "deck_id",
        "card_ids",
        "hand_size",
        "deck_remaining",
        "reshuffled",
    }
    assert dumped["card_ids"] == ["card.attack.fire_primary", "card.movement.advance"]
    assert ModelSOHandDealtPayload.model_validate(dumped) == payload


@pytest.mark.unit
def test_plan_committed_registers_and_nullable_rationale() -> None:
    payload = ModelSOPlanCommittedPayload(
        seat="a",
        registers=(
            ModelSOPlanRegister(register_index=0, card_id="card.attack.fire_primary"),
            ModelSOPlanRegister(register_index=1, card_id="card.vent.emergency_vent"),
        ),
        rationale=None,
        confidence=0.5,
    )
    dumped = payload.model_dump(mode="json")
    assert set(dumped) == {"seat", "registers", "rationale", "confidence"}
    assert dumped["rationale"] is None
    assert dumped["registers"][0] == {"register_index": 0, "card_id": "card.attack.fire_primary"}


@pytest.mark.unit
def test_register_resolved_auto_remain_shape() -> None:
    payload = ModelSORegisterResolvedPayload(
        seat="b",
        register_index=4,
        card_id=None,
        action="remain",
        outcome=SORegisterOutcome.AUTO_REMAIN,
        priority=0,
        priority_rank=3,
        fill_reason=SORegisterFillReason.SHORT_DECK,
    )
    dumped = payload.model_dump(mode="json")
    assert dumped["card_id"] is None
    assert dumped["outcome"] == "auto_remain"
    assert dumped["fill_reason"] == "short_deck"
    assert ModelSORegisterResolvedPayload.model_validate(dumped) == payload


@pytest.mark.unit
def test_confidence_out_of_band_rejected() -> None:
    with pytest.raises((ValueError, ValidationError)):
        ModelSOPlanCommittedPayload(seat="a", registers=(), rationale=None, confidence=1.5)


@pytest.mark.unit
def test_cards_discarded_shape() -> None:
    payload = ModelSOCardsDiscardedPayload(
        seat="a", card_ids=("card.attack.fire_primary",), reason="played"
    )
    dumped = payload.model_dump(mode="json")
    assert set(dumped) == {"seat", "card_ids", "reason"}


@pytest.mark.unit
def test_payloads_forbid_extra_fields() -> None:
    with pytest.raises((ValueError, ValidationError)):
        ModelSOCardsDiscardedPayload(
            seat="a",
            card_ids=(),
            reason="played",
            bogus=1,  # type: ignore[call-arg]
        )
