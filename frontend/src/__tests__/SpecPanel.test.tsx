// @vitest-environment jsdom
/**
 * SpecPanel tests — Rev 2 mech spec panels.
 *
 * Fixture-replay: fold the match_started fixture + a synthetic event sequence
 * through `lib/gauges.ts` (the same fold the deck uses) and assert the rendered
 * spec panel surfaces hp / armor / heat / redline / overload / mode + transition
 * / per-weapon cooldowns / tallies / pilot line / status — the Rev 2 acceptance
 * list. A second block drives cooldown-countdown + destroyed rendering from a
 * hand-built GaugeState.
 */
import "./setup-dom";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { applyGaugeEvent, type GaugeState, initGauges } from "../lib/gauges";
import { buildSideMap } from "../lib/river";
import { parseEnvelope, type SOEventEnvelope, type SOResolvedPilotRecord } from "../types";
import SpecPanel from "../views/SpecPanel";
import { makeDecision, makeEnvelope, makeLlmRequest, makeLlmResolved } from "./helpers";

const FIXTURES_DIR = join(process.cwd(), "src/__tests__/fixtures");
function fixtureText(name: string): string {
  return readFileSync(join(FIXTURES_DIR, `${name}.json`), "utf-8");
}

afterEach(cleanup);

function foldedGauges(): GaugeState[] {
  const started = parseEnvelope(JSON.parse(fixtureText("match_started")));
  if (started.event_type !== "match_started") throw new Error("fixture is not match_started");
  const sides = buildSideMap(started.payload.mechs);
  let gauges = initGauges(started.payload.mechs, sides, started.payload.pilots);

  const events: SOEventEnvelope[] = [
    makeEnvelope(
      "weapon_fired",
      {
        weapon_id: "module.weapon.machine_gun",
        target_id: "mech.b.01",
        hit_probability: 0.6,
        pressure_cost: 4,
        heat_generated: 6,
      },
      { mechId: "mech.a.01", playerId: "player.a" },
    ),
    makeDecision({ mechId: "mech.a.01", playerId: "player.a" }),
    makeEnvelope(
      "boiler_overloaded",
      {
        heat: 78,
        redline_threshold: 70,
        redline_consecutive_ticks: 3,
        accuracy_penalty_next_fire: 0.25,
        mode_switch_disabled_until: 14,
      },
      { mechId: "mech.a.01", playerId: "player.a" },
    ),
    makeEnvelope(
      "boiler_updated",
      { pressure_before: 45, pressure_after: 40, heat_before: 60, heat_after: 80 },
      { mechId: "mech.a.01", playerId: "player.a" },
    ),
    makeEnvelope(
      "mode_transition_started",
      {
        from_mode: "recon",
        to_mode: "assault",
        costs: { pressure: 10, heat: 5, transition_ticks: 2 },
        sensor_dropout_ticks: 1,
        evasion_penalty: 0.2,
      },
      { mechId: "mech.a.01", playerId: "player.a" },
    ),
    makeLlmRequest({ mechId: "mech.a.01", persona: "berserker" }),
    makeLlmResolved({ mechId: "mech.a.01", model: "stub" }),
    makeEnvelope(
      "damage_applied",
      {
        target_id: "mech.b.01",
        damage: 8,
        cause: "weapon_hit",
        hp_after: 92,
        source_mech_id: "mech.a.01",
        radius_cells: 0,
      },
      { mechId: "mech.b.01", playerId: "player.b" },
    ),
    makeEnvelope(
      "armor_absorbed",
      { target_id: "mech.b.01", absorbed_amount: 4, armor_after: 6 },
      { mechId: "mech.a.01", playerId: "player.a" },
    ),
  ];
  for (const e of events) gauges = applyGaugeEvent(gauges, e);
  return Object.values(gauges);
}

describe("SpecPanel — fixture replay", () => {
  it("renders both mech spec panels (RED over BLUE)", () => {
    render(<SpecPanel gauges={foldedGauges()} />);
    expect(screen.getByTestId("spec-mech.a.01")).toBeInTheDocument();
    expect(screen.getByTestId("spec-mech.b.01")).toBeInTheDocument();
  });

  it("folds attacker tallies (shots, decisions, damage dealt)", () => {
    render(<SpecPanel gauges={foldedGauges()} />);
    const a = screen.getByTestId("spec-mech.a.01");
    expect(within(a).getByTestId("spec-shots-mech.a.01").textContent).toContain("1");
    expect(within(a).getByTestId("spec-decisions-mech.a.01").textContent).toContain("1");
    expect(within(a).getByTestId("spec-dmg-dealt-mech.a.01").textContent).toContain("8");
  });

  it("folds victim hp, damage taken and armor pool", () => {
    render(<SpecPanel gauges={foldedGauges()} />);
    const b = screen.getByTestId("spec-mech.b.01");
    expect(within(b).getByTestId("spec-hp-mech.b.01")).toHaveAttribute("data-hp-pct", "92");
    expect(within(b).getByTestId("spec-hp-mech.b.01").textContent).toContain("92/100");
    expect(within(b).getByTestId("spec-dmg-taken-mech.b.01").textContent).toContain("8");
    expect(within(b).getByTestId("spec-armor-mech.b.01")).toHaveAttribute("data-armor", "6");
  });

  it("surfaces overload + redline warning + heat redline", () => {
    render(<SpecPanel gauges={foldedGauges()} />);
    const a = screen.getByTestId("spec-mech.a.01");
    expect(within(a).getByTestId("spec-overloaded-mech.a.01")).toBeInTheDocument();
    expect(within(a).getByTestId("spec-redline-mech.a.01").textContent).toContain("3");
    const heat = within(a).getByTestId("spec-heat-mech.a.01");
    expect(heat.querySelector('[data-heat-level="redline"]')).toBeInTheDocument();
  });

  it("shows current mode + transition countdown", () => {
    render(<SpecPanel gauges={foldedGauges()} />);
    const mode = within(screen.getByTestId("spec-mech.a.01")).getByTestId("spec-mode-mech.a.01");
    expect(mode.textContent).toContain("recon");
    expect(mode.textContent).toContain("assault");
    expect(mode.textContent).toContain("2t");
  });

  it("shows the LLM pilot line with persona + model", () => {
    render(<SpecPanel gauges={foldedGauges()} />);
    const pilot = within(screen.getByTestId("spec-mech.a.01")).getByTestId("spec-pilot-mech.a.01");
    expect(pilot.textContent).toContain("berserker");
    expect(pilot.textContent).toContain("stub");
    expect(pilot.textContent).toContain("LLM");
  });

  it("renders a READY weapon cooldown row from weapon_cooldowns", () => {
    render(<SpecPanel gauges={foldedGauges()} />);
    const row = within(screen.getByTestId("spec-mech.a.01")).getByTestId(
      "spec-weapon-mech.a.01-machine_gun",
    );
    expect(row).toHaveAttribute("data-ready", "true");
    expect(row.textContent).toContain("READY");
  });
});

describe("SpecPanel — resolved pilot record overrides stale runtime pilot_id", () => {
  // Root cause of the bea70c2 display debt: a `so play` human seat's mech
  // runtime state keeps the LOADOUT's originally-configured (heuristic)
  // pilot_id — only the separate MATCH_STARTED provenance record
  // (`payload.pilots[].pilot_spec_id`) is repinned to `pilot.template.human`.
  // `initGauges` must prefer the provenance record over the stale runtime
  // field, or the human seat reads HEURISTIC forever (never fed a
  // llm_completion_* event, so there is no later fold to correct it).
  it("labels a human-overridden seat HUMAN even though its mech runtime pilot_id is still a heuristic archetype id", () => {
    const started = parseEnvelope(JSON.parse(fixtureText("match_started")));
    if (started.event_type !== "match_started") throw new Error("fixture is not match_started");
    const sides = buildSideMap(started.payload.mechs);
    // The fixture's mech.a.01 runtime state carries pilot_id "pilot.aggressive"
    // (see fixtures/match_started.json) — never touched here, exactly like the
    // real `so play` ledger where the runtime state is unaware of the override.
    const humanOverride: SOResolvedPilotRecord[] = [
      {
        mech_id: "mech.a.01",
        pilot_spec_id: "pilot.template.human",
        pilot_spec_hash: "0".repeat(64),
        overlays: [],
        exemplar_packs: [],
      },
    ];
    const gauges = initGauges(started.payload.mechs, sides, humanOverride);
    render(<SpecPanel gauges={Object.values(gauges)} />);
    const pilot = screen.getByTestId("spec-pilot-mech.a.01");
    expect(pilot.textContent).toContain("HUMAN");
    expect(pilot.textContent).not.toContain("HEURISTIC");
    expect(pilot.textContent).not.toContain("LLM");
  });
});

describe("SpecPanel — synthetic state", () => {
  function gauge(overrides: Partial<GaugeState>): GaugeState {
    return {
      mechId: "mech.x.01",
      playerId: "player.x",
      side: "red",
      displayName: "X-01",
      chassisClass: "heavy",
      chassisId: "chassis.heavy.ironclad_mk1",
      pilotId: "pilot.tactician",
      isLlm: false,
      persona: null,
      model: null,
      heat: 20,
      redlineThreshold: 70,
      ruptureThreshold: 100,
      redlineConsecutiveTicks: 0,
      overloaded: false,
      pressureCurrent: 45,
      pressureMaximum: 90,
      hp: 40,
      hpMax: 100,
      armorValue: 8,
      armorMax: 10,
      mode: "assault",
      transitionToMode: null,
      transitionTicksRemaining: 0,
      weaponCooldowns: { "module.weapon.steam_cannon": 2 },
      damageDealt: 0,
      damageTaken: 60,
      shotsFired: 0,
      decisions: 0,
      status: "alive",
      ...overrides,
    };
  }

  it("renders a countdown weapon row (N ticks, not ready)", () => {
    render(<SpecPanel gauges={[gauge({})]} />);
    const row = screen.getByTestId("spec-weapon-mech.x.01-steam_cannon");
    expect(row).toHaveAttribute("data-ready", "false");
    expect(row).toHaveAttribute("data-cooldown", "2");
    expect(row.textContent).toContain("2t");
  });

  it("labels an LLM pilot from its pilot_id before any LLM evidence folds (D4)", () => {
    // pilot.llm.berserker classified LLM at match_started — must NOT read
    // "HEURISTIC · llm.berserker" during the opening ticks (the reported bug).
    render(<SpecPanel gauges={[gauge({ pilotId: "pilot.llm.berserker", isLlm: true })]} />);
    const pilot = screen.getByTestId("spec-pilot-mech.x.01");
    expect(pilot.textContent).toContain("LLM");
    expect(pilot.textContent).toContain("berserker");
    expect(pilot.textContent).not.toContain("HEURISTIC");
  });

  it("shows a heuristic pilot archetype when there is no LLM evidence", () => {
    render(<SpecPanel gauges={[gauge({})]} />);
    const pilot = screen.getByTestId("spec-pilot-mech.x.01");
    expect(pilot.textContent).toContain("HEURISTIC");
    expect(pilot.textContent).toContain("tactician");
  });

  it("labels the human seat HUMAN, never HEURISTIC (bea70c2 display debt)", () => {
    // pilot.template.human carries the `human` segment — the spec panel must
    // read it as a distinct HUMAN kind, not fall through to the heuristic
    // bucket just because it also isn't an LLM pilot.
    render(<SpecPanel gauges={[gauge({ pilotId: "pilot.template.human", isLlm: false })]} />);
    const pilot = screen.getByTestId("spec-pilot-mech.x.01");
    expect(pilot.textContent).toContain("HUMAN");
    expect(pilot.textContent).not.toContain("HEURISTIC");
  });

  it("marks a destroyed mech in the status lamp + section", () => {
    render(<SpecPanel gauges={[gauge({ status: "destroyed" })]} />);
    expect(screen.getByTestId("spec-mech.x.01")).toHaveAttribute("data-status", "destroyed");
    expect(screen.getByTestId("spec-status-mech.x.01").textContent).toContain("DESTROYED");
  });
});
