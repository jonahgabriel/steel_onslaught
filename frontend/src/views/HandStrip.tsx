/**
 * HandStrip — PRESSURE DECK mech spec panel hand readout (card system Phase 1).
 *
 * Renders one seat's current hand as small card faces (SVG asset-pack
 * extension).  Pure presentation: the hand is folded upstream by
 * `lib/hands.ts` from the same envelope stream every panel reads, then passed
 * in — no subscription, no game state here.
 *
 * BOTH hands render.  The design keeps a single-observer ledger with no hidden
 * engine state, so the opponent's hand is fully reconstructable; hiding it is a
 * later presentation-only concern (not Phase 1).
 */
import type React from "react";
import { CardFace } from "../assets";
import type { CardPriorities, HandState, PlayedCardBeat } from "../lib/hands";
import type { Side } from "../lib/river";

export interface HandStripProps {
  /** The owning mech — the strip's stable identity even before a deal folds. */
  mechId: string;
  /** The seat's folded hand, or undefined before its first `hand_dealt`. */
  hand: HandState | undefined;
  /** River side of the owning mech (RED/BLUE/neutral). */
  side: Side;
  /** Event-sourced card priorities (Phase 2); empty in Phase 1. */
  priorities?: CardPriorities;
  /**
   * The seat's latest played card (folded from `cards_discarded`
   * reason=played).  Renders as the "PLAYED" beat: the card face flashes on
   * arrival — keyed on `playKey` so every play re-runs the animation — then
   * settles and stays visible as the last-played slot.
   */
  played?: PlayedCardBeat;
}

/** The asset-pack side accent for a river side (neutral → currentColor). */
function accentSide(side: Side): "red" | "blue" | undefined {
  return side === "neutral" ? undefined : side;
}

export default function HandStrip({
  mechId,
  hand,
  side,
  priorities = {},
  played,
}: HandStripProps): React.JSX.Element {
  const cardIds = hand?.cardIds ?? [];
  const accent = accentSide(side);

  return (
    <section className="pd-hand" data-testid={`hand-${mechId}`} data-side={side}>
      {played !== undefined ? (
        <div
          // Remount per play so the flash animation re-runs even when the same
          // card id is played twice in a row (the beat is the play, not the card).
          key={`play-${played.playKey}`}
          className="pd-played"
          data-testid={`played-${mechId}`}
          data-card-id={played.cardId}
          data-play-key={played.playKey}
          data-side={side}
        >
          <span className="pd-played-label">PLAYED</span>
          <CardFace cardId={played.cardId} side={accent} priority={priorities[played.cardId]} />
        </div>
      ) : null}
      <div className="pd-hand-head">
        <span className="pd-hand-label">HAND</span>
        {hand !== undefined ? (
          <span className="pd-hand-meta" data-testid={`hand-meta-${mechId}`}>
            <span className="pd-hand-count" data-testid={`hand-count-${mechId}`}>
              {cardIds.length}/{hand.handSize}
            </span>
            <span className="pd-hand-deck">· deck {hand.deckRemaining}</span>
            {hand.reshuffled ? (
              <span className="pd-hand-reshuffle" data-testid={`hand-reshuffle-${mechId}`}>
                ⟳
              </span>
            ) : null}
          </span>
        ) : null}
      </div>
      {cardIds.length === 0 ? (
        <div className="pd-hand-empty" data-testid={`hand-empty-${mechId}`}>
          {hand === undefined ? "awaiting deal…" : "no cards"}
        </div>
      ) : (
        <div className="pd-cards" data-testid={`hand-cards-${mechId}`}>
          {cardIds.map((cardId, index) => (
            <CardFace
              // biome-ignore lint/suspicious/noArrayIndexKey: a hand is a multiset (duplicate card ids are legal), so id+index is the stable key
              key={`${cardId}-${index}`}
              cardId={cardId}
              side={accent}
              priority={priorities[cardId]}
            />
          ))}
        </div>
      )}
    </section>
  );
}
