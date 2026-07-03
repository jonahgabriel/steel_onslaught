"""Runner-level card dealing tests — card system Phase 1 (execution step 2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.match.runner import MatchRunner, load_loadout
from steel_onslaught.match.state import SOMatchStatus

LOADOUT_A = Path("contracts_data/loadouts/example_aggressive_light.yaml")
LOADOUT_B = Path("contracts_data/loadouts/example_predictive_heavy.yaml")

MATCH_ID = "match.test.runner-cards"
_HAND_SIZE = 5  # deck.standard.v1


def _run(
    *, seed: int = 4242, max_ticks: int = 10, cards_enabled: bool = True
) -> tuple[Any, list[ModelSOEventEnvelope]]:
    bus = InProcessEventBus()
    collected: list[ModelSOEventEnvelope] = []
    bus.subscribe(collected.append)
    runner = MatchRunner(
        match_id=MATCH_ID,
        seed=seed,
        loadout_a=load_loadout(LOADOUT_A),
        loadout_b=load_loadout(LOADOUT_B),
        bus=bus,
        max_ticks=max_ticks,
        cards_enabled=cards_enabled,
    )
    final = runner.run()
    return final, collected


def _by_type(events: list[ModelSOEventEnvelope], t: SOEventType) -> list[ModelSOEventEnvelope]:
    return [e for e in events if e.event_type is t]


@pytest.mark.integration
def test_card_match_terminates() -> None:
    final, _ = _run(max_ticks=8)
    assert final.status is SOMatchStatus.ENDED


@pytest.mark.integration
def test_opening_hands_dealt_by_seat_at_spawn() -> None:
    _, events = _run(max_ticks=6)
    # The first two HAND_DEALT events are the spawn deals, at tick 0, one per seat.
    hand_dealt = _by_type(events, SOEventType.HAND_DEALT)
    assert len(hand_dealt) >= 2
    spawn = hand_dealt[:2]
    assert {e.tick for e in spawn} == {0}
    assert {e.payload["seat"] for e in spawn} == {"a", "b"}
    assert {e.subject.mech_id for e in spawn} == {"mech.a.01", "mech.b.01"}
    for e in spawn:
        assert len(e.payload["card_ids"]) == _HAND_SIZE
        assert e.payload["hand_size"] == _HAND_SIZE
        assert e.payload["reshuffled"] is False


@pytest.mark.integration
def test_every_hand_dealt_is_a_full_hand() -> None:
    """Played card → discard + draw keeps each hand at hand_size (deck not empty)."""
    _, events = _run(max_ticks=10)
    for e in _by_type(events, SOEventType.HAND_DEALT):
        assert len(e.payload["card_ids"]) == _HAND_SIZE


@pytest.mark.integration
def test_cards_discarded_matches_a_played_card() -> None:
    _, events = _run(max_ticks=10)
    discards = _by_type(events, SOEventType.CARDS_DISCARDED)
    assert discards, "expected at least one card played during the match"
    for e in discards:
        assert e.payload["reason"] == "played"
        assert len(e.payload["card_ids"]) == 1
    # Every discarded card was surfaced as the card_id on a PILOT_DECISION_MADE.
    played_from_decisions = {
        e.payload["card_id"]
        for e in _by_type(events, SOEventType.PILOT_DECISION_MADE)
        if e.payload.get("card_id") is not None
    }
    for e in discards:
        assert e.payload["card_ids"][0] in played_from_decisions


@pytest.mark.integration
def test_final_state_carries_folded_hands() -> None:
    final, _ = _run(max_ticks=8)
    assert set(final.hands) == {"mech.a.01", "mech.b.01"}
    for hand in final.hands.values():
        assert len(hand) == _HAND_SIZE


@pytest.mark.integration
def test_same_seed_identical_card_stream() -> None:
    _, one = _run(seed=99, max_ticks=10)
    _, two = _run(seed=99, max_ticks=10)

    def fingerprint(
        events: list[ModelSOEventEnvelope],
    ) -> list[tuple[int, int, SOEventType, dict[str, Any]]]:
        return [(e.tick, e.sequence_in_tick, e.event_type, e.payload) for e in events]

    assert fingerprint(one) == fingerprint(two)


@pytest.mark.integration
def test_cards_disabled_emits_no_card_events() -> None:
    """The default (cards-off) path emits no card events — non-card matches unchanged."""
    final, events = _run(max_ticks=8, cards_enabled=False)
    card_types = {
        SOEventType.HAND_DEALT,
        SOEventType.CARDS_DISCARDED,
        SOEventType.PLAN_COMMITTED,
        SOEventType.REGISTER_RESOLVED,
    }
    assert not [e for e in events if e.event_type in card_types]
    assert final.hands == {}
    # PILOT_DECISION_MADE carries card_id None with cards off.
    for e in _by_type(events, SOEventType.PILOT_DECISION_MADE):
        assert e.payload["card_id"] is None
