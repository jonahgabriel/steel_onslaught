"""DealerCompute — pure COMPUTE node for seeded shuffle + draw (Phase 1).

``DealerCompute`` is a pure, deterministic COMPUTE node (contract:
``steel_onslaught/cards/contract.yaml``). It performs a **seeded Fisher-Yates
shuffle** and card draw that is a pure function of
``(match_seed, tick, seat, deck_state)`` via the existing ``MatchRng`` pattern —
no wall-clock, no global randomness, no I/O. Deals are keyed BY SEAT (not by
pilot) so the evaluator's side-swap batteries stay symmetric.

It **computes only**: it returns the dealt hand and the remaining deck state.
Publishing the ``HAND_DEALT`` / ``CARDS_DISCARDED`` evidence events belongs to
the runner/reducer (a later phase), never here.

``hand_size`` is read from the deck contract (``ModelSODeck.hand_size``) — it is
never hardcoded, so per-chassis action-economy asymmetry stays a YAML-only
experiment (2026-07-03 decision).
"""

from __future__ import annotations

from random import Random

from pydantic import BaseModel, ConfigDict, Field

from steel_onslaught.contracts.deck import ModelSODeck
from steel_onslaught.match.rng import MatchRng

# MatchRng ``kind`` discriminators — distinct sub-seeds for the opening shuffle
# and any mid-match reshuffle so the two never collide for a given (tick, seat).
_OPEN_SHUFFLE_KIND = "card_open_shuffle"
_RESHUFFLE_KIND = "card_reshuffle"


class ModelSODeckState(BaseModel):
    """A seat's live deck state: the draw pile and the discard pile.

    ``draw_pile`` is post-shuffle order (index 0 is the next card drawn).
    Both piles are card ids. Frozen/immutable — the dealer returns new states,
    never mutating an input (keeps the fold's replay determinism honest).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    draw_pile: tuple[str, ...] = ()
    discard_pile: tuple[str, ...] = ()


class ModelSODealResult(BaseModel):
    """Result of a draw: the dealt hand and the resulting deck state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    hand: tuple[str, ...]
    state: ModelSODeckState
    reshuffled: bool = Field(
        description="True iff the discard pile was seed-reshuffled into the draw pile mid-deal."
    )


class DealerCompute:
    """Pure COMPUTE handler: seeded Fisher-Yates shuffle + draw.

    All methods are side-effect-free and deterministic given their inputs. The
    only source of randomness is the injected ``random.Random`` (seeded from
    ``MatchRng``); there is no wall-clock, no global ``random`` use, and no I/O.
    """

    @staticmethod
    def fisher_yates(cards: tuple[str, ...], rng: Random) -> tuple[str, ...]:
        """Return a seeded Fisher-Yates shuffle of ``cards`` (does not mutate input)."""
        arr = list(cards)
        for i in range(len(arr) - 1, 0, -1):
            j = rng.randint(0, i)
            arr[i], arr[j] = arr[j], arr[i]
        return tuple(arr)

    def open_deck(self, deck: ModelSODeck, rng: Random) -> ModelSODeckState:
        """Shuffle a fresh deck's full multiset into a draw pile; empty discard."""
        return ModelSODeckState(draw_pile=self.fisher_yates(deck.card_multiset(), rng))

    def draw(
        self, state: ModelSODeckState, count: int, *, reshuffle_rng: Random
    ) -> ModelSODealResult:
        """Draw ``count`` cards from the top of the draw pile.

        When the draw pile empties before ``count`` cards are drawn, the discard
        pile is seed-reshuffled (via ``reshuffle_rng``) into a fresh draw pile
        and drawing continues (``reshuffled=True``). If both piles are exhausted,
        the deal stops short — an honest short hand rather than a crash.
        """
        if count < 0:
            raise ValueError(f"draw count must be non-negative, got {count}")
        draw_pile = list(state.draw_pile)
        discard_pile = list(state.discard_pile)
        hand: list[str] = []
        reshuffled = False
        for _ in range(count):
            if not draw_pile:
                if not discard_pile:
                    break  # deck fully exhausted — deal what we have
                draw_pile = list(self.fisher_yates(tuple(discard_pile), reshuffle_rng))
                discard_pile = []
                reshuffled = True
            hand.append(draw_pile.pop(0))
        return ModelSODealResult(
            hand=tuple(hand),
            state=ModelSODeckState(draw_pile=tuple(draw_pile), discard_pile=tuple(discard_pile)),
            reshuffled=reshuffled,
        )

    # ------------------------------------------------------------------
    # Seat-keyed convenience (deals BY SEAT — side-swap symmetry)
    # ------------------------------------------------------------------

    def open_deck_for_seat(
        self, *, deck: ModelSODeck, match_rng: MatchRng, tick: int, seat: str
    ) -> ModelSODeckState:
        """Open + shuffle ``deck`` for ``seat`` using its seat-keyed sub-seed."""
        rng = match_rng.for_event(tick=tick, mech_id=seat, kind=_OPEN_SHUFFLE_KIND)
        return self.open_deck(deck, rng)

    def deal_hand_for_seat(
        self,
        *,
        deck: ModelSODeck,
        state: ModelSODeckState,
        match_rng: MatchRng,
        tick: int,
        seat: str,
        count: int | None = None,
    ) -> ModelSODealResult:
        """Draw a hand for ``seat``; ``count`` defaults to ``deck.hand_size`` (contract-read)."""
        n = deck.hand_size if count is None else count
        rng = match_rng.for_event(tick=tick, mech_id=seat, kind=_RESHUFFLE_KIND)
        return self.draw(state, n, reshuffle_rng=rng)

    def spawn_deal_for_seat(
        self, *, deck: ModelSODeck, match_rng: MatchRng, seat: str, tick: int = 0
    ) -> ModelSODealResult:
        """Spawn-time deal: open + shuffle a fresh deck and draw the opening hand.

        The hand size is ``deck.hand_size`` — read from the deck contract, never
        hardcoded. Pure in ``(match_seed, tick, seat, deck)``.
        """
        state = self.open_deck_for_seat(deck=deck, match_rng=match_rng, tick=tick, seat=seat)
        return self.deal_hand_for_seat(
            deck=deck, state=state, match_rng=match_rng, tick=tick, seat=seat
        )
