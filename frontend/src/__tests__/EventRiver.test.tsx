// @vitest-environment jsdom
/**
 * EventRiver — within-tick reveal stagger.
 *
 * River rows for the same tick must fade in sequentially (a subtle
 * animation-delay stagger by within-tick index) rather than popping in as one
 * block, and the index must reset at each tick boundary — see `EventRow`'s
 * `--pd-row-stagger` custom property and `.pd-row` in deck.css.
 */
import "./setup-dom";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { groupByTick, type RiverRow } from "../lib/river";
import type { SOEventEnvelope } from "../types";
import EventRiver from "../views/EventRiver";
import { makeEnvelope } from "./helpers";

afterEach(cleanup);

const RIVER_PROPS = {
  hiddenCount: 0,
  sides: { byMech: new Map(), byPlayer: new Map() },
  laneMap: new Map<string, number>(),
  highlight: null,
  unresolved: new Set<string>(),
  focusedEventId: null,
  bottomKey: null,
  onSelect: () => {},
  onHover: () => {},
} as const;

function rowsOf(envs: SOEventEnvelope[]): RiverRow[] {
  return envs.map((env, arrival) => ({ env, arrival }));
}

function staggerOf(el: Element): string {
  return (el as HTMLElement).style.getPropertyValue("--pd-row-stagger");
}

describe("EventRiver — within-tick stagger", () => {
  it("assigns a sequential --pd-row-stagger index to rows sharing a tick", () => {
    const envs = [
      makeEnvelope("match_tick", {}, { tick: 3, seq: 0 }),
      makeEnvelope("match_tick", {}, { tick: 3, seq: 1 }),
      makeEnvelope("match_tick", {}, { tick: 3, seq: 2 }),
    ];
    const groups = groupByTick(rowsOf(envs));
    render(<EventRiver groups={groups} {...RIVER_PROPS} />);

    const rows = envs.map((env) => screen.getByTestId(`event-row-${env.event_id}`));
    expect(rows.map(staggerOf)).toEqual(["0", "1", "2"]);
  });

  it("resets the stagger index at each new tick boundary", () => {
    const tick5a = makeEnvelope("match_tick", {}, { tick: 5, seq: 0 });
    const tick5b = makeEnvelope("match_tick", {}, { tick: 5, seq: 1 });
    const tick6a = makeEnvelope("match_tick", {}, { tick: 6, seq: 0 });
    const groups = groupByTick(rowsOf([tick5a, tick5b, tick6a]));
    render(<EventRiver groups={groups} {...RIVER_PROPS} />);

    expect(staggerOf(screen.getByTestId(`event-row-${tick5a.event_id}`))).toBe("0");
    expect(staggerOf(screen.getByTestId(`event-row-${tick5b.event_id}`))).toBe("1");
    // New tick (6) — index resets to 0 rather than continuing to 2.
    expect(staggerOf(screen.getByTestId(`event-row-${tick6a.event_id}`))).toBe("0");
  });

  it("clamps the stagger index so a busy tick never accrues an unbounded delay", () => {
    const envs = Array.from({ length: 12 }, (_, i) =>
      makeEnvelope("match_tick", {}, { tick: 1, seq: i }),
    );
    const groups = groupByTick(rowsOf(envs));
    render(<EventRiver groups={groups} {...RIVER_PROPS} />);

    const last = envs.at(-1);
    if (last === undefined) throw new Error("expected at least one envelope");
    // Index 11 clamps to the row's cap rather than growing unbounded.
    const value = Number(staggerOf(screen.getByTestId(`event-row-${last.event_id}`)));
    expect(value).toBeLessThan(11);
    expect(value).toBeGreaterThanOrEqual(0);
  });
});
