// @vitest-environment jsdom
/**
 * HandStrip + card-face rendering — card system Phase 1.
 *
 * Fixture-replay: fold match_started + the Python-emitted card fixtures through
 * the same `lib/hands.ts` fold the deck uses, then assert the spec panel renders
 * each seat's hand as card faces (category glyph, side accent), the header
 * count, the empty state, and the event-sourced priority corner.  A second block
 * drives a card event through EventRow to prove the river row + decision-group
 * styling.  Both hands render — the single-observer ledger keeps no hidden state.
 */
import "./setup-dom";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { initGauges } from "../lib/gauges";
import { applyHandEvent, type CardPriorities, type Hands } from "../lib/hands";
import { buildSideMap, sideOf } from "../lib/river";
import { parseEnvelope, type SOEventEnvelope } from "../types";
import EventRow from "../views/EventRow";
import HandStrip from "../views/HandStrip";
import SpecPanel from "../views/SpecPanel";

const FIXTURES_DIR = join(process.cwd(), "src/__tests__/fixtures");
function fixture(name: string): SOEventEnvelope {
  return parseEnvelope(JSON.parse(readFileSync(join(FIXTURES_DIR, `${name}.json`), "utf-8")));
}

afterEach(cleanup);

function foldedFixtureHands(): Hands {
  return applyHandEvent({}, fixture("hand_dealt")); // seat a → mech.a.01, 5 cards
}

describe("HandStrip — standalone", () => {
  it("renders a card face per card in the folded hand", () => {
    render(<HandStrip mechId="mech.a.01" hand={foldedFixtureHands()["mech.a.01"]} side="red" />);
    const cards = screen.getByTestId("hand-cards-mech.a.01");
    // The spawn hand has 5 cards (two of them are duplicates → 5 faces).
    expect(within(cards).getAllByTestId(/^card-face-/)).toHaveLength(5);
    expect(screen.getByTestId("hand-count-mech.a.01").textContent).toBe("5/5");
  });

  it("renders the category glyph for a card face", () => {
    render(<HandStrip mechId="mech.a.01" hand={foldedFixtureHands()["mech.a.01"]} side="red" />);
    // card.attack.fire_primary → the attack category glyph.
    const face = screen.getByTestId("card-face-card.attack.fire_primary");
    expect(face).toHaveAttribute("data-category", "attack");
    expect(within(face).getByTestId("glyph-card-attack")).toBeInTheDocument();
  });

  it("shows an awaiting-deal empty state before any hand_dealt", () => {
    render(<HandStrip mechId="mech.b.01" hand={undefined} side="blue" />);
    expect(screen.getByTestId("hand-empty-mech.b.01").textContent).toContain("awaiting");
  });

  it("renders a priority corner only when the priority is known (event-sourced)", () => {
    const hand = foldedFixtureHands()["mech.a.01"];
    // No priorities → no corner (Phase 1).
    const { unmount } = render(<HandStrip mechId="mech.a.01" hand={hand} side="red" />);
    expect(screen.queryByTestId("card-prio-card.special.mode_evasion")).toBeNull();
    unmount();
    // With an event-sourced priority (Phase 2) → the corner renders it.
    const priorities: CardPriorities = { "card.special.mode_evasion": 480 };
    render(<HandStrip mechId="mech.a.01" hand={hand} side="red" priorities={priorities} />);
    expect(screen.getByTestId("card-prio-card.special.mode_evasion").textContent).toBe("480");
  });
});

describe("SpecPanel — hand integration (both hands render)", () => {
  function setup(): { gauges: ReturnType<typeof initGauges>; hands: Hands } {
    const started = fixture("match_started");
    if (started.event_type !== "match_started") throw new Error("not match_started");
    const sides = buildSideMap(started.payload.mechs);
    const gauges = initGauges(started.payload.mechs, sides);
    const hands = applyHandEvent({}, fixture("hand_dealt")); // seat a only
    return { gauges, hands };
  }

  it("renders seat A's dealt hand inside its spec panel", () => {
    const { gauges, hands } = setup();
    render(<SpecPanel gauges={Object.values(gauges)} hands={hands} />);
    const specA = screen.getByTestId("spec-mech.a.01");
    expect(within(specA).getByTestId("hand-mech.a.01")).toBeInTheDocument();
    expect(within(specA).getAllByTestId(/^card-face-/)).toHaveLength(5);
  });

  it("shows the opponent (seat B) an awaiting-deal hand — both hands present", () => {
    const { gauges, hands } = setup();
    render(<SpecPanel gauges={Object.values(gauges)} hands={hands} />);
    const specB = screen.getByTestId("spec-mech.b.01");
    expect(within(specB).getByTestId("hand-empty-mech.b.01")).toBeInTheDocument();
  });

  it("renders with no hands prop (Phase-1-optional; pre-existing tests unaffected)", () => {
    const { gauges } = setup();
    render(<SpecPanel gauges={Object.values(gauges)} />);
    expect(screen.getByTestId("hand-mech.a.01")).toBeInTheDocument();
    expect(screen.getByTestId("hand-empty-mech.a.01")).toBeInTheDocument();
  });
});

describe("EventRow — card events in the river", () => {
  it("renders hand_dealt as a decision-group row with a card-count summary", () => {
    const env = fixture("hand_dealt");
    render(
      <EventRow env={env} side={sideOf(env)} lane={0} parentLane={null} onSelect={() => {}} />,
    );
    const row = screen.getByTestId(`event-row-${env.event_id}`);
    expect(row).toHaveAttribute("data-group", "decisions");
    expect(row.textContent).toContain("hand dealt");
    expect(row.textContent).toContain("5 cards");
  });
});
