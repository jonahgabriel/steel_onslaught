/**
 * Card assets — PRESSURE DECK (card system Phase 1).
 *
 * The hand-strip card face: a notched-plate frame (the deck's 45° signature
 * notch, rendered as inline SVG), a category glyph, an optional priority
 * number, and a side accent flowed in via the `--so-side` custom property.
 * Consistent with the Rev 2 asset pack — inline SVG, `currentColor`, no images.
 *
 * Category glyphs are 16×16 mono-line icons matching `glyphs.tsx` conventions
 * (`stroke: currentColor`, 1.5 stroke, `data-testid="glyph-card-<category>"`).
 * The card's category + label are derived STRUCTURALLY from the card id
 * (`lib/cards.ts`), never mirrored from the backend card contracts — so the
 * face cannot drift from the id.  Priority is optional: it is event-sourced
 * from `register_resolved` (Phase 2) and simply absent in Phase 1.
 */
import type { JSX, ReactNode } from "react";
import { type CardCategory, cardCategoryOf, cardLabelOf } from "../lib/cards";
import { SIDE_ACCENT, type Side, sideStyle } from "./theme";

export interface CardGlyphProps {
  size?: number;
  title?: string;
  className?: string;
}

function CardGlyph({
  name,
  title,
  size = 16,
  className,
  children,
  fill = false,
}: CardGlyphProps & { name: string; children: ReactNode; fill?: boolean }): JSX.Element {
  return (
    <svg
      data-testid={`glyph-card-${name}`}
      data-glyph={`card-${name}`}
      width={size}
      height={size}
      viewBox="0 0 16 16"
      role="img"
      aria-label={title ?? name}
      fill={fill ? "currentColor" : "none"}
      stroke={fill ? "none" : "currentColor"}
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
    >
      <title>{title ?? name}</title>
      {children}
    </svg>
  );
}

// ---- category glyphs ------------------------------------------------------

export const GlyphCardMovement = (p: CardGlyphProps): JSX.Element => (
  <CardGlyph name="movement" title="movement" {...p}>
    <path d="M8 14 V3" />
    <path d="M4 6.5 L8 2.5 L12 6.5" />
  </CardGlyph>
);

export const GlyphCardRotate = (p: CardGlyphProps): JSX.Element => (
  <CardGlyph name="rotate" title="rotate" {...p}>
    <path d="M12.5 6 A5 5 0 1 0 13.5 9.5" />
    <path d="M9.5 5.5 L12.7 5.6 L12.4 2.4" />
  </CardGlyph>
);

export const GlyphCardAttack = (p: CardGlyphProps): JSX.Element => (
  <CardGlyph name="attack" title="attack" {...p}>
    <circle cx={8} cy={8} r={5} />
    <path d="M8 1 V4 M8 12 V15 M1 8 H4 M12 8 H15" />
    <circle cx={8} cy={8} r={1.1} fill="currentColor" stroke="none" />
  </CardGlyph>
);

export const GlyphCardVent = (p: CardGlyphProps): JSX.Element => (
  <CardGlyph name="vent" title="vent" {...p}>
    <path d="M4 13 C4 9 8 10 8 7 C8 4 6 4 6 2" />
    <path d="M9 13 C9 9 13 10 13 7 C13 5 11.5 5 11.5 3" />
  </CardGlyph>
);

export const GlyphCardSpecial = (p: CardGlyphProps): JSX.Element => (
  <CardGlyph name="special" title="special" {...p}>
    <path d="M8 1.5 L9.4 6.6 L14.5 8 L9.4 9.4 L8 14.5 L6.6 9.4 L1.5 8 L6.6 6.6 Z" />
  </CardGlyph>
);

/** Card category → its glyph component. */
export const CARD_CATEGORY_GLYPH: Record<CardCategory, (p: CardGlyphProps) => JSX.Element> = {
  movement: GlyphCardMovement,
  rotate: GlyphCardRotate,
  attack: GlyphCardAttack,
  vent: GlyphCardVent,
  special: GlyphCardSpecial,
};

// ---- card face ------------------------------------------------------------

export interface CardFaceProps {
  /** The card id (`card.<category>.<name>`). */
  cardId: string;
  /** Side accent (RED/BLUE); omit for a neutral/`currentColor` accent. */
  side?: Side;
  /**
   * The card's resolution priority, when known.  Event-sourced from
   * `register_resolved` (Phase 2) — absent in Phase 1, in which case no
   * priority corner renders (never hardcoded from the card contract).
   */
  priority?: number;
  size?: number;
}

/**
 * One small hand-strip card face.  The notched-plate frame is inline SVG (the
 * deck signature detail); the category glyph, optional priority, and label are
 * overlaid.  The side accent flows in via `--so-side`.
 */
export function CardFace({ cardId, side, priority, size = 46 }: CardFaceProps): JSX.Element {
  const category = cardCategoryOf(cardId);
  const label = cardLabelOf(cardId);
  const Glyph = CARD_CATEGORY_GLYPH[category];
  const height = Math.round(size * 1.32);
  return (
    <div
      className="pd-card"
      data-testid={`card-face-${cardId}`}
      data-card-id={cardId}
      data-category={category}
      style={sideStyle(side, { width: size, height })}
      title={label}
    >
      <svg
        className="pd-card-plate"
        viewBox="0 0 40 54"
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        <path
          d="M7 1 L39 1 L39 47 L33 53 L1 53 L1 7 Z"
          fill="var(--iron, #16181D)"
          stroke={SIDE_ACCENT}
          strokeWidth={1.4}
        />
        <path d="M5 50 H35" stroke="var(--seam, #262A33)" strokeWidth={1} opacity={0.7} />
      </svg>
      {priority !== undefined ? (
        <span className="pd-card-prio" data-testid={`card-prio-${cardId}`}>
          {priority}
        </span>
      ) : null}
      <span className="pd-card-glyph" data-category={category}>
        <Glyph size={Math.round(size * 0.42)} title={category} />
      </span>
      <span className="pd-card-name">{label}</span>
    </div>
  );
}
