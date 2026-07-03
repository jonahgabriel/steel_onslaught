/**
 * Card-system pure logic — cards.ts id helpers, hands.ts fold, and river.ts
 * summaries for the four card events.  Fixture-driven: the fold reads the
 * Python-emitted parity fixtures (`hand_dealt` / `cards_discarded` /
 * `register_resolved` / `plan_committed`) so the UI stays pinned to the real
 * wire shape, exactly like `types_parity.test.ts`.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { cardCategoryOf, cardLabelOf } from "../lib/cards";
import { applyCardPriority, applyHandEvent, type Hands } from "../lib/hands";
import { groupOf, summarizeEnvelope } from "../lib/river";
import { parseEnvelope, type SOEventEnvelope } from "../types";
import { makeEnvelope } from "./helpers";

const FIXTURES_DIR = join(process.cwd(), "src/__tests__/fixtures");
function fixture(name: string): SOEventEnvelope {
  return parseEnvelope(JSON.parse(readFileSync(join(FIXTURES_DIR, `${name}.json`), "utf-8")));
}

describe("cards.ts — id helpers", () => {
  it("derives category from the second dotted segment", () => {
    expect(cardCategoryOf("card.attack.fire_primary")).toBe("attack");
    expect(cardCategoryOf("card.movement.advance")).toBe("movement");
    expect(cardCategoryOf("card.vent.emergency_vent")).toBe("vent");
    expect(cardCategoryOf("card.special.mode_evasion")).toBe("special");
    expect(cardCategoryOf("card.rotate.spin_left")).toBe("rotate");
  });

  it("falls back to special for unknown / malformed ids (never crashes)", () => {
    expect(cardCategoryOf("card.frobnicate.x")).toBe("special");
    expect(cardCategoryOf("garbage")).toBe("special");
    expect(cardCategoryOf("card..x")).toBe("special");
  });

  it("title-cases the last segment for the label", () => {
    expect(cardLabelOf("card.attack.fire_primary")).toBe("Fire Primary");
    expect(cardLabelOf("card.movement.advance")).toBe("Advance");
    expect(cardLabelOf("card.special.mode_evasion")).toBe("Mode Evasion");
  });
});

describe("hands.ts — fold (fixture-driven)", () => {
  it("replaces the seat's hand with the spawn deal's full snapshot, keyed by subject mech", () => {
    const hands = applyHandEvent({}, fixture("hand_dealt"));
    const hand = hands["mech.a.01"];
    expect(hand).toBeDefined();
    expect(hand?.seat).toBe("a");
    expect(hand?.deckId).toBe("deck.standard.v1");
    expect(hand?.handSize).toBe(5);
    expect(hand?.deckRemaining).toBe(21);
    expect(hand?.cardIds).toHaveLength(5);
  });

  it("treats cards_discarded as a hand no-op (HAND_DEALT is authoritative)", () => {
    // The spawn hand carries TWO copies of card.vent.emergency_vent.
    let hands: Hands = applyHandEvent({}, fixture("hand_dealt"));
    expect(hands["mech.a.01"]?.cardIds).toHaveLength(5);
    // A discard does NOT mutate hand state: the paired per-tick HAND_DEALT the
    // runner emits already reflects the post-discard hand (same invariant the
    // backend fold enforces — cards_discarded is a fold no-op). Folding the
    // discard here too would double-count and shrink/balloon the hand.
    hands = applyHandEvent(hands, fixture("cards_discarded"));
    const hand = hands["mech.a.01"];
    expect(hand?.cardIds).toHaveLength(5);
    expect(hand?.cardIds).toContain("card.special.mode_evasion");
    expect(hand?.cardIds.filter((c) => c === "card.vent.emergency_vent")).toHaveLength(2);
  });

  it("replaces the hand on every per-tick deal — the snapshot never balloons", () => {
    // Regression guard for the uiHandStrip balloon: the runner re-emits the
    // FULL post-play hand every tick as a snapshot (not a single-card delta),
    // so the fold must REPLACE. Ten consecutive per-tick deals keep |hand| at
    // hand_size — an append fold would grow it to ~55.
    let hands = applyHandEvent({}, fixture("hand_dealt"));
    for (let tick = 1; tick <= 10; tick++) {
      hands = applyHandEvent(
        hands,
        makeEnvelope(
          "hand_dealt",
          {
            seat: "a",
            deck_id: "deck.standard.v1",
            card_ids: [
              "card.attack.fire_secondary",
              "card.movement.advance",
              "card.movement.advance",
              "card.vent.emergency_vent",
              "card.attack.fire_primary",
            ],
            hand_size: 5,
            deck_remaining: 20 - tick,
            reshuffled: false,
          },
          { mechId: "mech.a.01", playerId: "player.a" },
        ),
      );
    }
    const hand = hands["mech.a.01"];
    expect(hand?.cardIds).toHaveLength(5);
    expect(hand?.cardIds).toContain("card.attack.fire_secondary");
    expect(hand?.deckRemaining).toBe(10);
  });

  it("ignores a discard for a mech with no folded hand", () => {
    const hands = applyHandEvent({}, fixture("cards_discarded"));
    expect(hands["mech.a.01"]).toBeUndefined();
  });

  it("keeps seats independent (deals are by seat)", () => {
    let hands = applyHandEvent({}, fixture("hand_dealt")); // seat a → mech.a.01
    hands = applyHandEvent(
      hands,
      makeEnvelope(
        "hand_dealt",
        {
          seat: "b",
          deck_id: "deck.standard.v1",
          card_ids: ["card.vent.emergency_vent", "card.attack.fire_primary"],
          hand_size: 5,
          deck_remaining: 20,
          reshuffled: false,
        },
        { mechId: "mech.b.01", playerId: "player.b" },
      ),
    );
    expect(hands["mech.a.01"]?.cardIds).toHaveLength(5);
    expect(hands["mech.b.01"]?.cardIds).toHaveLength(2);
    expect(hands["mech.b.01"]?.seat).toBe("b");
  });
});

describe("hands.ts — priority fold (event-sourced, not hardcoded)", () => {
  it("learns a card's priority from register_resolved", () => {
    const priorities = applyCardPriority({}, fixture("register_resolved"));
    expect(priorities["card.special.mode_evasion"]).toBe(480);
  });

  it("ignores an auto-REMAIN register (no card)", () => {
    const remain = makeEnvelope("register_resolved", {
      seat: "a",
      register_index: 4,
      card_id: null,
      action: "remain",
      outcome: "auto_remain",
      priority: 0,
      priority_rank: 4,
      fill_reason: "short_deck",
    });
    expect(applyCardPriority({}, remain)).toEqual({});
  });
});

describe("river.ts — card-event grouping + summaries", () => {
  it("groups all four card events under decisions", () => {
    for (const name of ["hand_dealt", "cards_discarded", "plan_committed", "register_resolved"]) {
      expect(groupOf(fixture(name))).toBe("decisions");
    }
  });

  it("summarizes hand_dealt with the card count", () => {
    expect(summarizeEnvelope(fixture("hand_dealt"))).toContain("5 cards");
  });

  it("summarizes cards_discarded with count + reason", () => {
    const summary = summarizeEnvelope(fixture("cards_discarded"));
    expect(summary).toContain("1 card");
    expect(summary).toContain("played");
  });

  it("summarizes plan_committed with register count + confidence", () => {
    const summary = summarizeEnvelope(fixture("plan_committed"));
    expect(summary).toContain("5 registers");
    expect(summary).toContain("80%");
  });

  it("summarizes register_resolved with index + card + action", () => {
    const summary = summarizeEnvelope(fixture("register_resolved"));
    expect(summary).toContain("reg 0");
    expect(summary).toContain("mode_evasion");
    expect(summary).toContain("switch_mode");
  });
});
