/**
 * live_plan_phase — the browser's "it's your turn" detector (W-F2).
 *
 * Folds the released event stream to track, per human seat, whether a hand has
 * been dealt but not yet programmed (an OPEN plan phase). Proves the round
 * lifecycle (dealt → open → committed → closed), the spectator case, and the
 * free-index derivation.
 */
import { describe, expect, it } from "vitest";
import {
  foldPlanPhase,
  INITIAL_PLAN_PHASE,
  openPlanPhase,
  type PlanPhaseState,
} from "../lib/live_plan_phase";
import type { SOEventEnvelope } from "../types";

const HAND = ["card.attack.fire_primary", "card.movement.advance", "card.vent.emergency_vent"];

function handDealt(mech: string, seat: string, cardIds: string[]): SOEventEnvelope {
  return {
    event_type: "hand_dealt",
    subject: { mech_id: mech },
    payload: { seat, card_ids: cardIds, hand_size: cardIds.length },
  } as unknown as SOEventEnvelope;
}

function planCommitted(mech: string, seat: string): SOEventEnvelope {
  return {
    event_type: "plan_committed",
    subject: { mech_id: mech },
    payload: { seat, registers: [], confidence: 1 },
  } as unknown as SOEventEnvelope;
}

function fold(events: SOEventEnvelope[], mech: string): PlanPhaseState {
  return events.reduce((s, e) => foldPlanPhase(s, e, mech), INITIAL_PLAN_PHASE);
}

describe("foldPlanPhase + openPlanPhase", () => {
  it("opens when a hand is dealt to the human seat", () => {
    const state = fold([handDealt("mech.a.01", "a", HAND)], "mech.a.01");
    const open = openPlanPhase(state, "a");
    expect(open).not.toBeNull();
    expect(open?.seat).toBe("a");
    expect(open?.hand).toEqual(HAND);
    expect(open?.freeIndices).toEqual([0, 1, 2]);
  });

  it("closes when the seat's plan is committed", () => {
    const state = fold(
      [handDealt("mech.a.01", "a", HAND), planCommitted("mech.a.01", "a")],
      "mech.a.01",
    );
    expect(openPlanPhase(state, "a")).toBeNull();
  });

  it("re-opens on the next round's deal", () => {
    const state = fold(
      [
        handDealt("mech.a.01", "a", HAND),
        planCommitted("mech.a.01", "a"),
        handDealt("mech.a.01", "a", ["card.movement.reposition", "card.attack.fire_secondary"]),
      ],
      "mech.a.01",
    );
    const open = openPlanPhase(state, "a");
    expect(open?.hand).toEqual(["card.movement.reposition", "card.attack.fire_secondary"]);
    expect(open?.freeIndices).toEqual([0, 1]);
  });

  it("ignores the opponent seat's events", () => {
    const state = fold(
      [handDealt("mech.b.01", "b", HAND), planCommitted("mech.b.01", "b")],
      "mech.a.01",
    );
    expect(state).toEqual(INITIAL_PLAN_PHASE);
    expect(openPlanPhase(state, "a")).toBeNull();
  });

  it("has no open phase before any hand is dealt", () => {
    expect(openPlanPhase(INITIAL_PLAN_PHASE, "a")).toBeNull();
  });
});
