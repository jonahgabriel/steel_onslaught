/**
 * RegisterProgrammer — the writable register strip (W-F2 person-vs-AI).
 *
 * The browser's plan-phase seam: given this round's hand and the FREE register
 * indices, the human assigns one in-hand card to each free register and commits.
 * Committing builds a {@link PlanCommand} and hands it to `onCommit` (the App
 * thin-publishes it over the WebSocket ingress). Presentational + deterministic:
 * all wiring (socket, plan-phase detection) lives in the caller, so this renders
 * and unit-tests without a live match.
 */
import type React from "react";
import { useMemo, useState } from "react";
import { cardCategoryOf, cardLabelOf } from "../lib/cards";
import { buildPlanCommand, type PlanCommand } from "../lib/plan_command";

export interface RegisterProgrammerProps {
  seat: string;
  /** This round's hand (card ids), in dealt order. */
  hand: readonly string[];
  /** The register indices free to program this round (heat-lock may narrow). */
  freeIndices: readonly number[];
  /** Called with the built command when the human commits the plan. */
  onCommit: (command: PlanCommand) => void;
  /** Disable the strip (e.g. after committing, until the next plan phase). */
  disabled?: boolean;
}

/** The default assignment: the first free-register-count cards, in dealt order. */
function defaultAssignments(hand: readonly string[], freeCount: number): string[] {
  return freeIndicesRange(freeCount).map((i) => hand[i] ?? hand[0] ?? "");
}

function freeIndicesRange(n: number): number[] {
  return Array.from({ length: n }, (_v, i) => i);
}

export default function RegisterProgrammer({
  seat,
  hand,
  freeIndices,
  onCommit,
  disabled = false,
}: RegisterProgrammerProps): React.JSX.Element {
  const initial = useMemo(
    () => defaultAssignments(hand, freeIndices.length),
    [hand, freeIndices.length],
  );
  const [assignments, setAssignments] = useState<string[]>(initial);

  // Re-seed when a fresh hand / free set arrives (a new plan phase).
  const signature = `${hand.join(",")}|${freeIndices.join(",")}`;
  const [seenSignature, setSeenSignature] = useState(signature);
  if (signature !== seenSignature) {
    setSeenSignature(signature);
    setAssignments(initial);
  }

  const setRegister = (slot: number, cardId: string): void => {
    setAssignments((prev) => {
      const next = [...prev];
      next[slot] = cardId;
      return next;
    });
  };

  const commit = (): void => {
    onCommit(buildPlanCommand({ seat, freeIndices, cardIds: assignments }));
  };

  const canCommit =
    !disabled &&
    assignments.length === freeIndices.length &&
    assignments.every((cardId) => cardId !== "");

  return (
    <section className="register-programmer" aria-label={`program registers for seat ${seat}`}>
      <h3>Program your registers</h3>
      <ol className="register-slots">
        {freeIndices.map((registerIndex, slot) => (
          <li key={registerIndex} className="register-slot">
            <label htmlFor={`register-${registerIndex}`}>Register {registerIndex}</label>
            <select
              id={`register-${registerIndex}`}
              value={assignments[slot] ?? ""}
              disabled={disabled}
              onChange={(e) => setRegister(slot, e.target.value)}
            >
              {hand.map((cardId, handPos) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: hand may hold duplicate card ids; dealt position disambiguates option keys
                <option key={`${cardId}-${handPos}`} value={cardId}>
                  {cardLabelOf(cardId)} · {cardCategoryOf(cardId)}
                </option>
              ))}
            </select>
          </li>
        ))}
      </ol>
      <button type="button" className="commit-plan" disabled={!canCommit} onClick={commit}>
        Commit plan
      </button>
    </section>
  );
}
