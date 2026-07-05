/**
 * App — PRESSURE DECK shell.
 *
 * Owns the client-side match transport (via `useTransport`): the WebSocket is a
 * full-speed stream, and the transport paces it. The deck folds ONLY the
 * envelopes the transport releases, so pause/step/speed/match-switch affect the
 * arena, spec panels, river and odometer together.
 *
 * Two modes:
 * - Spectator (default): a pure projection — the UI sends nothing back.
 * - Person-vs-AI (`?seat=a` / `?seat=b`): the browser pilots that seat. It
 *   follows the live match, and when the engine opens its plan phase (a hand is
 *   dealt but not yet programmed) it renders the writable {@link RegisterProgrammer}
 *   strip and thin-publishes the committed plan back over the same socket.
 */
import { useEffect, useState } from "react";
import { useLivePlanPhase } from "./lib/live_plan_phase";
import type { PlanCommand } from "./lib/plan_command";
import { useTransport } from "./lib/useTransport";
import PressureDeck from "./views/PressureDeck";
import RegisterProgrammer from "./views/RegisterProgrammer";

/** The seat the browser pilots, from `?seat=a|b`; `null` = spectator. */
export function resolveHumanSeat(): string | null {
  if (typeof window === "undefined") return null;
  const seat = new URLSearchParams(window.location.search).get("seat");
  return seat === "a" || seat === "b" ? seat : null;
}

export default function App(): React.JSX.Element {
  const humanSeat = resolveHumanSeat();
  const { subscribe, snapshot, controls, send } = useTransport();
  const planPhase = useLivePlanPhase(subscribe, humanSeat);
  const [committedSig, setCommittedSig] = useState<string | null>(null);

  // A person-vs-AI seat follows the live match (immediate release), not a paced
  // replay from tick 0 — the human must see the current hand to commit.
  useEffect(() => {
    if (humanSeat !== null) controls.goLive();
  }, [humanSeat, controls]);

  const openSig = planPhase ? planPhase.hand.join(",") : null;
  const alreadyCommitted = openSig !== null && openSig === committedSig;

  const onCommit = (command: PlanCommand): void => {
    send(command);
    setCommittedSig(openSig);
  };

  return (
    <>
      <PressureDeck subscribe={subscribe} transport={snapshot} controls={controls} />
      {planPhase !== null && (
        <RegisterProgrammer
          seat={planPhase.seat}
          hand={planPhase.hand}
          freeIndices={planPhase.freeIndices}
          onCommit={onCommit}
          disabled={alreadyCommitted}
        />
      )}
    </>
  );
}
