/**
 * Live plan-phase detector — the browser's cue that it's the human's turn.
 *
 * In a `so play-web` match the engine blocks at each plan phase waiting for the
 * human seat's commit. The browser learns its turn is open by folding the event
 * stream: each round deals the seat a hand (`hand_dealt`) and then records its
 * program (`plan_committed`). While a seat has one more `hand_dealt` than
 * `plan_committed`, its plan phase is OPEN — render the writable register strip;
 * once they balance, the round is committed.
 *
 * Pure + deterministic: `foldPlanPhase` is a reducer over released envelopes, so
 * the `useLivePlanPhase` hook and its tests share one source of truth.
 */
import { useEffect, useState } from "react";
import type { SOEventEnvelope } from "../types";
import type { EnvelopeHandler } from "./event_stream";

export interface PlanPhaseState {
  /** The seat's current hand (card ids) from the latest `hand_dealt`. */
  readonly hand: readonly string[];
  /** The deck's hand size — the register-count proxy for the strip (see below). */
  readonly handSize: number;
  /** Count of `hand_dealt` seen for the human seat. */
  readonly dealt: number;
  /** Count of `plan_committed` seen for the human seat. */
  readonly committed: number;
}

export const INITIAL_PLAN_PHASE: PlanPhaseState = {
  hand: [],
  handSize: 0,
  dealt: 0,
  committed: 0,
};

/** An open plan phase — the human owes a commit for `freeIndices`. */
export interface OpenPlanPhase {
  readonly seat: string;
  readonly hand: readonly string[];
  readonly freeIndices: number[];
}

/** Fold one released envelope into the human seat's plan-phase counters. */
export function foldPlanPhase(
  state: PlanPhaseState,
  env: SOEventEnvelope,
  humanMech: string,
): PlanPhaseState {
  if (env.subject.mech_id !== humanMech) return state;
  if (env.event_type === "hand_dealt") {
    return {
      hand: [...env.payload.card_ids],
      handSize: env.payload.hand_size,
      dealt: state.dealt + 1,
      committed: state.committed,
    };
  }
  if (env.event_type === "plan_committed") {
    return { ...state, committed: state.committed + 1 };
  }
  return state;
}

/**
 * The open plan phase for `seat`, or `null` when the round is already committed.
 *
 * `freeIndices` is `range(handSize)` — correct for a non-heat-locked seat on the
 * standard deck (register_count == hand_size). A redline-locked round frees
 * fewer registers; deriving that from the boiler streak is a follow-up, and
 * until then an over-covering commit is simply rejected by the backend ingress
 * (the strip stays open), never a silent bad program.
 */
export function openPlanPhase(state: PlanPhaseState, seat: string): OpenPlanPhase | null {
  if (state.dealt <= state.committed || state.handSize === 0) return null;
  return {
    seat,
    hand: state.hand,
    freeIndices: Array.from({ length: state.handSize }, (_v, i) => i),
  };
}

/**
 * Track the human seat's open plan phase over the released envelope feed.
 *
 * `humanMech`/`seat` identify the browser's seat (`null` seat = spectator, never
 * an open phase). Returns the open plan phase or `null`.
 */
export function useLivePlanPhase(
  subscribe: (handler: EnvelopeHandler) => () => void,
  humanSeat: string | null,
): OpenPlanPhase | null {
  const [state, setState] = useState<PlanPhaseState>(INITIAL_PLAN_PHASE);
  const humanMech = humanSeat === null ? null : `mech.${humanSeat}.01`;

  useEffect(() => {
    if (humanMech === null) return;
    return subscribe((env) => setState((prev) => foldPlanPhase(prev, env, humanMech)));
  }, [subscribe, humanMech]);

  if (humanSeat === null) return null;
  return openPlanPhase(state, humanSeat);
}
