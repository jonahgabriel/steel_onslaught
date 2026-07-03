"""DealerCompute tests — seeded shuffle + draw, determinism, deals-by-seat.

The dealer is the load-bearing determinism surface for the card system: same
seed => same deals => replay holds. These tests pin purity-by-behavior
(identical inputs => identical outputs) alongside the AST purity scan in
``test_dealer_purity.py``.
"""

from __future__ import annotations

from collections import Counter

import pytest

from steel_onslaught.cards.dealer import DealerCompute, ModelSODeckState
from steel_onslaught.cards.registry import DeckRegistry
from steel_onslaught.contracts.deck import ModelSODeck
from steel_onslaught.match.rng import MatchRng


def _deck(hand_size: int = 5) -> ModelSODeck:
    return DeckRegistry.load().default().model_copy(update={"hand_size": hand_size})


@pytest.mark.unit
def test_spawn_deal_uses_hand_size_from_contract() -> None:
    dealer = DealerCompute()
    for hand_size in (3, 5, 7):
        deck = _deck(hand_size=hand_size)
        result = dealer.spawn_deal_for_seat(deck=deck, match_rng=MatchRng(match_seed=1), seat="a")
        assert len(result.hand) == hand_size
        # Remaining draw pile = total - hand (no reshuffle needed).
        assert len(result.state.draw_pile) == deck.total_cards() - hand_size
        assert result.reshuffled is False


@pytest.mark.unit
def test_deal_is_deterministic_for_same_seed_and_seat() -> None:
    deck = _deck()
    a = DealerCompute().spawn_deal_for_seat(deck=deck, match_rng=MatchRng(match_seed=42), seat="a")
    b = DealerCompute().spawn_deal_for_seat(deck=deck, match_rng=MatchRng(match_seed=42), seat="a")
    assert a == b


@pytest.mark.unit
def test_deal_differs_by_seat_and_by_seed() -> None:
    deck = _deck()
    dealer = DealerCompute()
    seat_a = dealer.spawn_deal_for_seat(deck=deck, match_rng=MatchRng(match_seed=42), seat="a")
    seat_b = dealer.spawn_deal_for_seat(deck=deck, match_rng=MatchRng(match_seed=42), seat="b")
    other_seed = dealer.spawn_deal_for_seat(deck=deck, match_rng=MatchRng(match_seed=99), seat="a")
    # Deals are keyed by seat and by seed; the opening shuffle should differ.
    assert seat_a.state.draw_pile != seat_b.state.draw_pile
    assert seat_a.state.draw_pile != other_seed.state.draw_pile


@pytest.mark.unit
def test_shuffle_is_a_permutation_of_the_multiset() -> None:
    deck = _deck()
    state = DealerCompute().open_deck_for_seat(
        deck=deck, match_rng=MatchRng(match_seed=7), tick=0, seat="a"
    )
    assert Counter(state.draw_pile) == Counter(deck.card_multiset())
    assert len(state.discard_pile) == 0


@pytest.mark.unit
def test_fisher_yates_does_not_mutate_input() -> None:
    original = ("a", "b", "c", "d", "e")
    rng = MatchRng(match_seed=3).for_event(tick=0, mech_id="a", kind="card_open_shuffle")
    shuffled = DealerCompute.fisher_yates(original, rng)
    assert original == ("a", "b", "c", "d", "e")  # untouched
    assert Counter(shuffled) == Counter(original)


@pytest.mark.unit
def test_draw_reshuffles_discard_when_draw_pile_empties() -> None:
    dealer = DealerCompute()
    # Draw pile has 1 card; discard has 3. Drawing 3 forces a seeded reshuffle.
    state = ModelSODeckState(draw_pile=("card.x1",), discard_pile=("card.x2", "card.x3", "card.x4"))
    rng = MatchRng(match_seed=5).for_event(tick=1, mech_id="a", kind="card_reshuffle")
    result = dealer.draw(state, 3, reshuffle_rng=rng)
    assert len(result.hand) == 3
    assert result.reshuffled is True
    # Every drawn card came from the union of both piles; nothing invented.
    assert set(result.hand).issubset({"card.x1", "card.x2", "card.x3", "card.x4"})


@pytest.mark.unit
def test_draw_stops_short_when_deck_fully_exhausted() -> None:
    dealer = DealerCompute()
    state = ModelSODeckState(draw_pile=("card.x1", "card.x2"), discard_pile=())
    rng = MatchRng(match_seed=5).for_event(tick=1, mech_id="a", kind="card_reshuffle")
    result = dealer.draw(state, 5, reshuffle_rng=rng)
    assert result.hand == ("card.x1", "card.x2")  # honest short hand
    assert result.state.draw_pile == ()
    assert result.reshuffled is False


@pytest.mark.unit
def test_negative_draw_count_rejected() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        DealerCompute().draw(
            ModelSODeckState(draw_pile=("card.x1",)),
            -1,
            reshuffle_rng=MatchRng(match_seed=1).for_event(tick=0, mech_id="a", kind="k"),
        )
