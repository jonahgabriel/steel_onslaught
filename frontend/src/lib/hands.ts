/**
 * Hand fold — PRESSURE DECK (card system Phase 1).
 *
 * Derives each seat's current hand from the SAME envelope stream every other
 * panel reads — a pure projection, no separate data source, no hidden card
 * state.  Deals are BY SEAT (side-swap evaluator symmetry); the seat maps to a
 * rendered mech through the event `subject.mech_id` (both `hand_dealt` and
 * `cards_discarded` carry it), so the hand is keyed by `mech_id` exactly like
 * `lib/gauges.ts` keys vitals.
 *
 * BOTH hands live in the one single-observer ledger — the design keeps no
 * hidden engine state, so this fold reconstructs every seat's hand.  Hiding the
 * opponent's hand is a later, presentation-only concern; Phase 1 renders both.
 *
 * Fold model — mirrors the backend canonical fold (`match/fold.py`
 * `_on_hand_dealt`): every `HAND_DEALT` carries the seat's FULL post-deal hand
 * as a snapshot (at spawn the opening `hand_size` cards; after a per-tick play
 * the post-discard-plus-draw hand), so this fold REPLACES the seat's hand with
 * the event's `card_ids` — it never appends.  `CARDS_DISCARDED` is a hand
 * no-op: the paired `HAND_DEALT` the runner emits in the same tick already
 * reflects the post-discard hand, so folding discards separately would
 * double-count and unbound the hand.  (The discard still renders as a river
 * row; it just does not mutate hand state.)  Replacing keeps this projection
 * byte-identical to the backend fold and to replay — the last `HAND_DEALT` per
 * mech fully determines its hand.
 */

import type { SOEventEnvelope } from "../types";

export interface HandState {
  /** The rendered mech this hand belongs to (from the event subject). */
  readonly mechId: string;
  /** The dealing SEAT (`a` / `b`) — deals are by seat, not by pilot. */
  readonly seat: string;
  /** The deck contract the hand was dealt from. */
  readonly deckId: string;
  /** The seat's current hand — the full snapshot carried by the latest `hand_dealt`. */
  readonly cardIds: readonly string[];
  /**
   * The deck contract's target hand size, echoed by the latest `hand_dealt`.
   * `hand_size` is a DECK-CONTRACT FIELD (never hardcoded in the UI), so a
   * per-chassis action-economy asymmetry experiment surfaces here as data.
   */
  readonly handSize: number;
  /** Cards left in the draw pile after the latest deal. */
  readonly deckRemaining: number;
  /** True iff the latest deal reshuffled the discard pile to refill the draw pile. */
  readonly reshuffled: boolean;
}

/** All seats' hands, keyed by `mech_id`. */
export type Hands = Readonly<Record<string, HandState>>;

/**
 * Each card's authoritative resolution priority, learned from
 * `register_resolved` (the only event carrying it).  Never hardcoded from the
 * card contracts — that would silently drift from the YAML.
 */
export type CardPriorities = Readonly<Record<string, number>>;

/**
 * Apply one envelope to the hand map, returning a new map (or the same when the
 * event does not touch a hand).  `hand_dealt` REPLACES the seat's hand with the
 * event's full-snapshot `card_ids` (mirroring the backend fold).  Every other
 * event — `cards_discarded` included — leaves hand state untouched: the paired
 * `hand_dealt` already reflects the post-discard hand.
 */
export function applyHandEvent(hands: Hands, env: SOEventEnvelope): Hands {
  if (env.event_type !== "hand_dealt") {
    return hands;
  }
  const mechId = env.subject.mech_id;
  const payload = env.payload;
  return {
    ...hands,
    [mechId]: {
      mechId,
      seat: payload.seat,
      deckId: payload.deck_id,
      cardIds: [...payload.card_ids],
      handSize: payload.hand_size,
      deckRemaining: payload.deck_remaining,
      reshuffled: payload.reshuffled,
    },
  };
}

/**
 * Learn a card's resolution priority from `register_resolved` (the only event
 * carrying it).  Auto-REMAIN registers have no card, so they contribute
 * nothing.  Phase 1 emits no register events, so this stays empty and card
 * faces render without a priority corner (priority lights up in Phase 2).
 */
export function applyCardPriority(
  priorities: CardPriorities,
  env: SOEventEnvelope,
): CardPriorities {
  if (env.event_type !== "register_resolved") return priorities;
  const { card_id, priority } = env.payload;
  if (card_id === null) return priorities;
  if (priorities[card_id] === priority) return priorities;
  return { ...priorities, [card_id]: priority };
}
