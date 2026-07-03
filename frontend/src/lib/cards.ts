/**
 * Card-id helpers — PRESSURE DECK (card system Phase 1).
 *
 * Card ids arrive as `card.<category>.<name>` strings on `hand_dealt`,
 * `cards_discarded`, `plan_committed` and `register_resolved`.  Following the
 * `lib/weapons.ts` precedent, this module derives the card's DISPLAY facts
 * STRUCTURALLY from the id (category, human label) rather than mirroring the
 * backend card contracts (`contracts_data/cards/*.yaml`).  Deriving from the id
 * cannot drift from the backend the way a hardcoded catalog would.
 *
 * Priority is deliberately NOT resolved here: it is a card-contract field that
 * the `hand_dealt` wire does not carry, and hardcoding the numeric priorities
 * into the UI would silently drift from the YAML.  Priority is instead
 * event-sourced from `register_resolved` (the only event that carries it) — see
 * `lib/hands.ts` `applyCardPriority`.  Phase 1 emits none, so card faces render
 * without a priority corner until Phase 2 register execution lands.
 */

/** The five card categories declared by the card system design. */
export type CardCategory = "movement" | "rotate" | "attack" | "vent" | "special";

export const CARD_CATEGORIES: readonly CardCategory[] = [
  "movement",
  "rotate",
  "attack",
  "vent",
  "special",
] as const;

const KNOWN_CATEGORIES = new Set<string>(CARD_CATEGORIES);

/**
 * The category of a card id — its second dotted segment
 * (`card.attack.fire_primary` → `attack`).  Structural (never a mirrored
 * catalog), so it cannot drift from the backend id.  An unknown or malformed
 * segment falls back to `special`, the catch-all category — the deck never
 * crashes on an id from a future content pack.
 */
export function cardCategoryOf(cardId: string): CardCategory {
  const parts = cardId.split(".");
  const segment = parts.length >= 2 ? parts[1] : undefined;
  return segment !== undefined && KNOWN_CATEGORIES.has(segment)
    ? (segment as CardCategory)
    : "special";
}

/**
 * A short, human card label — the last dotted segment title-cased
 * (`card.attack.fire_primary` → `Fire Primary`).  Derived from the id, not the
 * contract `display_name`, so it stays drift-free (this is a cosmetic label,
 * never a mechanic).
 */
export function cardLabelOf(cardId: string): string {
  const last = cardId.slice(cardId.lastIndexOf(".") + 1);
  if (last.length === 0) return cardId;
  return last
    .split("_")
    .filter((word) => word.length > 0)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}
