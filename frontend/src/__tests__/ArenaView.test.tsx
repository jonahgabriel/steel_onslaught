// @vitest-environment jsdom
/**
 * ArenaView tests — Rev 2 (migrated from the 13 pinned TacticalBoard tests).
 *
 * The board evolved into the dominant center arena: chassis SPRITES (by class,
 * facing, damage state), fading movement TRAILS, per-weapon-class TRACERS
 * (weapon_fired → hit_resolved impact), wreck + steam burst on destruction, and
 * range rings on the selected mech. These assertions replace the old
 * marker/firing-line contract; the HeatBar / PressureBar / MechMarker unit
 * coverage below is preserved verbatim (those presentational components remain).
 */
import "./setup-dom";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { EnvelopeHandler, WebSocketLike } from "../lib/event_stream";
import { EventStream } from "../lib/event_stream";
import type { SOArenaBlock, SOMechRuntimeState, SOPosition } from "../types";
import ArenaView, {
  GRID_CELLS,
  spriteOffsets,
  spritePlacements,
  spriteSizePct,
} from "../views/ArenaView";
import { makeEnvelope } from "./helpers";

const FIXTURES_DIR = join(process.cwd(), "src/__tests__/fixtures");

function fixtureText(name: string): string {
  return readFileSync(join(FIXTURES_DIR, `${name}.json`), "utf-8");
}

afterEach(() => {
  cleanup();
});

type MessageListener = (event: { data: unknown }) => void;

class FakeSocket implements WebSocketLike {
  listeners: MessageListener[] = [];
  closed = false;
  addEventListener(_type: "message", listener: MessageListener): void {
    this.listeners.push(listener);
  }
  close(): void {
    this.closed = true;
  }
  emit(data: string): void {
    for (const listener of this.listeners) listener({ data });
  }
}

function makeStubStream(): {
  socket: FakeSocket;
  subscribe: (handler: EnvelopeHandler) => () => void;
} {
  const socket = new FakeSocket();
  const stream = new EventStream({ socket });
  return { socket, subscribe: stream.subscribe.bind(stream) };
}

/**
 * A fully-typed light-scout mech mirroring the `match_started` fixture's mech
 * payload shape — used to build a pre-terrain (no `arena`) match_started via
 * makeEnvelope for the back-compat obstacle test.
 */
function fixtureMech(mechId: string, playerId: string, position: SOPosition): SOMechRuntimeState {
  return {
    schema_version: "0.1.0",
    kind: "steel_onslaught.mech_runtime_state",
    mech_id: mechId,
    player_id: playerId,
    loadout_id: "loadout.fixture.alpha",
    pilot_id: "pilot.aggressive",
    chassis_id: "chassis.light_scout_mk1",
    chassis_class: "light",
    sensor_ids: ["module.sensor.short_range_scanner"],
    gizmo_ids: ["module.gizmo.targeting_assist"],
    base_speed: 3,
    position,
    facing: 90,
    speed: 3,
    hp: 100,
    hp_max: 100,
    armor_value: 10,
    armor_max: 10,
    alive: true,
    pilot_alive: true,
    current_mode: "recon",
    mode_lock_until: 0,
    transition_ticks_remaining: 0,
    transition_to_mode: null,
    sensor_dropout_ticks_remaining: 0,
    mode_switch_disabled_until: 0,
    weapon_cooldowns: { "module.weapon.machine_gun": 0 },
    evasion: 0,
    accuracy_penalty_next_fire: 0,
    jamming_intensity: 0,
    under_sensor_lock: false,
    boiler: {
      schema_version: "0.1.0",
      kind: "steel_onslaught.boiler_state",
      match_id: "match.test.0001",
      mech_id: mechId,
      tick: 0,
      pressure_current: 45,
      pressure_maximum: 90,
      regeneration_per_tick: 5,
      heat_current: 0,
      heat_redline_threshold: 70,
      heat_rupture_threshold: 100,
      heat_vent_rate: 8,
      status_redline: false,
      status_rupture_warning: false,
      status_disabled: false,
      status_ruptured: false,
      modifier_heat_weapon_pressure: 1.0,
      modifier_venting_penalty: 0.0,
      modifier_mode_switch_heat_delta: 0,
    },
    redline_consecutive_ticks: 0,
    overloaded: false,
    overloaded_consecutive_ticks: 0,
  };
}

describe("ArenaView", () => {
  it("renders a chassis sprite for each mech after match_started", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    await act(async () => {
      socket.emit(fixtureText("match_started"));
    });
    const a = screen.getByTestId("arena-mech-mech.a.01");
    const b = screen.getByTestId("arena-mech-mech.b.01");
    expect(a).toBeInTheDocument();
    expect(b).toBeInTheDocument();
    // both fixture mechs are light → scout sprite silhouettes
    expect(a.querySelector('[data-testid="sprite-scout"]')).toBeInTheDocument();
    expect(a).toHaveAttribute("data-chassis-class", "light");
  });

  it("renders the arena plotting grid", async () => {
    const { subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    expect(screen.getByTestId("arena-grid")).toBeInTheDocument();
  });

  it("renders one notched iron block per arena obstacle after match_started", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    await act(async () => {
      socket.emit(fixtureText("match_started"));
    });
    // The foundry fixture carries three obstacle cells: (19,19),(20,20),(10,14).
    expect(screen.getAllByTestId("arena-obstacle")).toHaveLength(3);
  });

  it("drives the plotting grid from arena.size on match_started (60-cell foundry)", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    const arena: SOArenaBlock = {
      arena_id: "foundry",
      size: 60,
      spawn_a: { x: 4, y: 4 },
      spawn_b: { x: 55, y: 55 },
      obstacles: [
        { x: 30, y: 30 },
        { x: 31, y: 30 },
      ],
    };
    const started = makeEnvelope("match_started", {
      seed: 12345,
      max_ticks: 200,
      mechs: [
        fixtureMech("mech.a.01", "player.a", { x: 4, y: 4 }),
        fixtureMech("mech.b.01", "player.b", { x: 55, y: 55 }),
      ],
      arena,
    });
    await act(async () => {
      socket.emit(JSON.stringify(started));
    });
    // The viewBox — grid lines, sector marks, and cell→percent conversion all
    // derive from the same state — spans the contract's 60 cells, not the 40
    // fallback, and a mech beyond the old 40-cell edge still renders.
    expect(screen.getByTestId("arena-grid")).toHaveAttribute("viewBox", "0 0 60 60");
    expect(screen.getAllByTestId("arena-obstacle")).toHaveLength(2);
    expect(screen.getByTestId("arena-mech-mech.b.01")).toBeInTheDocument();
  });

  it("falls back to the 40-cell grid for a pre-terrain match_started", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    const preTerrain = makeEnvelope("match_started", {
      seed: 12345,
      max_ticks: 200,
      mechs: [fixtureMech("mech.a.01", "player.a", { x: 5, y: 5 })],
    });
    await act(async () => {
      socket.emit(JSON.stringify(preTerrain));
    });
    expect(screen.getByTestId("arena-grid")).toHaveAttribute(
      "viewBox",
      `0 0 ${GRID_CELLS} ${GRID_CELLS}`,
    );
  });

  it("renders no obstacles for a pre-terrain match_started (no arena field)", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    const preTerrain = makeEnvelope("match_started", {
      seed: 12345,
      max_ticks: 200,
      mechs: [fixtureMech("mech.a.01", "player.a", { x: 5, y: 5 })],
    });
    await act(async () => {
      socket.emit(JSON.stringify(preTerrain));
    });
    // The mech still renders; the arena simply reads as an open field.
    expect(screen.getByTestId("arena-mech-mech.a.01")).toBeInTheDocument();
    expect(screen.queryAllByTestId("arena-obstacle")).toHaveLength(0);
  });

  it("draws a per-weapon-class tracer after WEAPON_FIRED", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    await act(async () => {
      socket.emit(fixtureText("match_started"));
    });
    await act(async () => {
      socket.emit(fixtureText("weapon_fired"));
    });
    // machine_gun → light tracer style
    expect(screen.getByTestId("tracer-light")).toBeInTheDocument();
  });

  it("shows an impact ring after HIT_RESOLVED on the tracer", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    await act(async () => {
      socket.emit(fixtureText("match_started"));
      socket.emit(fixtureText("weapon_fired"));
    });
    expect(screen.queryByTestId("tracer-impact")).not.toBeInTheDocument();
    await act(async () => {
      socket.emit(fixtureText("hit_resolved"));
    });
    expect(screen.getByTestId("tracer-impact")).toBeInTheDocument();
  });

  it("shows an armor-absorb shimmer after ARMOR_ABSORBED", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    await act(async () => {
      socket.emit(fixtureText("match_started"));
      socket.emit(fixtureText("armor_absorbed"));
    });
    expect(screen.getByTestId("arena-shimmer")).toBeInTheDocument();
  });

  it("leaves a wreck sprite + steam burst after MECH_DESTROYED", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    await act(async () => {
      socket.emit(fixtureText("match_started"));
    });
    expect(screen.getByTestId("arena-mech-mech.b.01")).toHaveAttribute("data-state", "nominal");
    await act(async () => {
      socket.emit(fixtureText("mech_destroyed"));
    });
    const wreck = screen.getByTestId("arena-mech-mech.b.01");
    expect(wreck).toHaveAttribute("data-state", "destroyed");
    expect(wreck.querySelector('[data-testid="sprite-wreck"]')).toBeInTheDocument();
    expect(screen.getByTestId("arena-wreck-mech.b.01")).toBeInTheDocument();
  });

  it("records a fading movement trail after MOVEMENT_RESOLVED", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    await act(async () => {
      socket.emit(fixtureText("match_started"));
      socket.emit(fixtureText("movement_resolved"));
    });
    expect(screen.getAllByTestId("arena-trail-mech.a.01").length).toBeGreaterThan(0);
  });

  it("shows range rings only around the selected mech", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    await act(async () => {
      socket.emit(fixtureText("match_started"));
    });
    expect(screen.queryByTestId("arena-range-ring")).not.toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Select mech.a.01"));
    });
    expect(screen.getAllByTestId("arena-range-ring").length).toBeGreaterThan(0);
  });

  it("transitions sprite damage state as HP falls", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    await act(async () => {
      socket.emit(fixtureText("match_started"));
    });
    const dmg = (hpAfter: number) =>
      makeEnvelope(
        "damage_applied",
        {
          target_id: "mech.b.01",
          damage: 1,
          cause: "weapon_hit",
          hp_after: hpAfter,
          source_mech_id: "mech.a.01",
          radius_cells: 0,
        },
        { mechId: "mech.b.01", playerId: "player.b", tick: 1 },
      );
    await act(async () => {
      socket.emit(JSON.stringify(dmg(50)));
    });
    expect(screen.getByTestId("arena-mech-mech.b.01")).toHaveAttribute("data-state", "damaged");
    await act(async () => {
      socket.emit(JSON.stringify(dmg(10)));
    });
    expect(screen.getByTestId("arena-mech-mech.b.01")).toHaveAttribute("data-state", "critical");
  });

  it("shows the victory banner with the winner player_id", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    await act(async () => {
      socket.emit(fixtureText("match_started"));
      socket.emit(fixtureText("victory_declared"));
    });
    const banner = screen.getByTestId("arena-victory");
    expect(banner).toHaveAttribute("data-winner", "player.a");
    expect(banner.textContent).toContain("player.a");
    // Proof-of-Life projection contract (Task 34): the headless harness waits on
    // [data-testid="victory-banner"][data-winner=…] and reads its text.
    const polBanner = screen.getByTestId("victory-banner");
    expect(polBanner).toHaveAttribute("data-winner", "player.a");
    expect(polBanner.textContent).toContain("player.a");
  });

  it("de-overlaps Chebyshev-adjacent mechs into a legible pair with true-cell anchors", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    const started = makeEnvelope("match_started", {
      seed: 12345,
      max_ticks: 200,
      mechs: [
        fixtureMech("mech.a.01", "player.a", { x: 10, y: 10 }),
        fixtureMech("mech.b.01", "player.b", { x: 11, y: 10 }),
      ],
    });
    await act(async () => {
      socket.emit(JSON.stringify(started));
    });
    const a = screen.getByTestId("arena-mech-mech.a.01");
    const b = screen.getByTestId("arena-mech-mech.b.01");
    // Both units flag paired (outline ring), shrink to the pair scale, and get
    // pushed apart along the separation axis — never the same visual center.
    expect(a).toHaveAttribute("data-paired", "true");
    expect(b).toHaveAttribute("data-paired", "true");
    expect(a.style.transform).toContain("scale(0.85)");
    expect(a.style.left).not.toBe(b.style.left);
    // The nudge is sprite-scaled: a sits LEFT of b, so a is pushed further left
    // of its own cell center while b is pushed right of its base.
    expect(Number.parseFloat(a.style.left)).toBeLessThan(((10 + 0.5) / 40) * 100);
    expect(Number.parseFloat(b.style.left)).toBeGreaterThan(((11 + 0.5) / 40) * 100);
    // The true cell stays inferable: one always-on cell anchor per mech.
    expect(screen.getByTestId("arena-cell-anchor-mech.a.01")).toBeInTheDocument();
    expect(screen.getByTestId("arena-cell-anchor-mech.b.01")).toBeInTheDocument();
  });

  it("applies no de-overlap when mechs are far apart", async () => {
    const { socket, subscribe } = makeStubStream();
    render(<ArenaView subscribe={subscribe} />);
    const started = makeEnvelope("match_started", {
      seed: 12345,
      max_ticks: 200,
      mechs: [
        fixtureMech("mech.a.01", "player.a", { x: 5, y: 5 }),
        fixtureMech("mech.b.01", "player.b", { x: 35, y: 35 }),
      ],
    });
    await act(async () => {
      socket.emit(JSON.stringify(started));
    });
    const a = screen.getByTestId("arena-mech-mech.a.01");
    expect(a).toHaveAttribute("data-paired", "false");
    expect(a.style.transform).toContain("scale(1)");
  });

  it("does not issue any fetch or POST (pure projection)", async () => {
    const fetchCalls: string[] = [];
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (input: RequestInfo | URL, _init?: RequestInit) => {
      fetchCalls.push(String(input));
      return new Response(null, { status: 200 });
    };
    try {
      const { socket, subscribe } = makeStubStream();
      render(<ArenaView subscribe={subscribe} />);
      await act(async () => {
        socket.emit(fixtureText("match_started"));
        socket.emit(fixtureText("weapon_fired"));
        socket.emit(fixtureText("victory_declared"));
      });
      expect(fetchCalls).toHaveLength(0);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});

describe("spriteSizePct", () => {
  it("keeps the classic 10% unit box on the 40-cell grid", () => {
    expect(spriteSizePct(40)).toBe(10);
  });

  it("tracks the cell scale on the 60-cell grid", () => {
    expect(spriteSizePct(60)).toBeCloseTo((4 / 60) * 100, 6);
  });

  it("clamps to the legibility floor on huge grids", () => {
    expect(spriteSizePct(400)).toBe(6);
  });
});

describe("spriteOffsets", () => {
  const anchor = (mechId: string, x: number, y: number) => ({ mechId, position: { x, y } });

  it("pushes co-celled mechs apart along a deterministic diagonal", () => {
    const offsets = spriteOffsets([anchor("mech.a.01", 12, 12), anchor("mech.b.01", 12, 12)]);
    const a = offsets["mech.a.01"];
    const b = offsets["mech.b.01"];
    expect(a?.paired).toBe(true);
    expect(b?.paired).toBe(true);
    // Opposite nudges of equal magnitude — a mirrored, legible pair.
    expect(a?.dx).toBeCloseTo(-(b?.dx ?? 0), 6);
    expect(a?.dy).toBeCloseTo(-(b?.dy ?? 0), 6);
    expect(Math.hypot(a?.dx ?? 0, a?.dy ?? 0)).toBeGreaterThan(0);
  });

  it("pushes Chebyshev-adjacent mechs apart along their separation axis", () => {
    const offsets = spriteOffsets([anchor("mech.a.01", 10, 10), anchor("mech.b.01", 11, 10)]);
    const a = offsets["mech.a.01"];
    const b = offsets["mech.b.01"];
    expect(a?.paired).toBe(true);
    expect(a?.dx).toBeLessThan(0); // a sits left of b → nudged further left
    expect(b?.dx).toBeGreaterThan(0);
    expect(a?.dy).toBeCloseTo(0, 6);
  });

  it("tapers the nudge with distance and stops beyond the pair range", () => {
    const near = spriteOffsets([anchor("mech.a.01", 10, 10), anchor("mech.b.01", 11, 10)]);
    const far = spriteOffsets([anchor("mech.a.01", 10, 10), anchor("mech.b.01", 12, 10)]);
    expect(Math.abs(far["mech.a.01"]?.dx ?? 0)).toBeLessThan(Math.abs(near["mech.a.01"]?.dx ?? 0));
    const out = spriteOffsets([anchor("mech.a.01", 10, 10), anchor("mech.b.01", 13, 10)]);
    expect(out["mech.a.01"]).toEqual({ dx: 0, dy: 0, paired: false });
    expect(out["mech.b.01"]).toEqual({ dx: 0, dy: 0, paired: false });
  });
});

describe("spritePlacements", () => {
  const anchor = (mechId: string, x: number, y: number) => ({ mechId, position: { x, y } });

  it("keeps unpaired sprites exactly on their true cell center", () => {
    const placements = spritePlacements(
      [anchor("mech.a.01", 5, 5), anchor("mech.b.01", 35, 35)],
      40,
    );
    expect(placements["mech.a.01"]).toEqual({
      left: ((5 + 0.5) / 40) * 100,
      top: ((5 + 0.5) / 40) * 100,
      paired: false,
    });
  });

  it("shifts a corner-adjacent pair rigidly back inside the arena", () => {
    // The live corner case: (58,58) vs (59,59) on the 60 grid — the outward
    // nudge would push b past 100% and clip it off the board.
    const placements = spritePlacements(
      [anchor("mech.a.01", 58, 58), anchor("mech.b.01", 59, 59)],
      60,
    );
    const a = placements["mech.a.01"];
    const b = placements["mech.b.01"];
    const half = (spriteSizePct(60) * 0.85) / 2;
    for (const v of [a?.left, a?.top, b?.left, b?.top]) {
      expect(v).toBeGreaterThanOrEqual(half);
      expect(v).toBeLessThanOrEqual(100 - half);
    }
    // Rigid shift preserves the pair separation instead of re-merging the blob.
    const separation = Math.hypot((b?.left ?? 0) - (a?.left ?? 0), (b?.top ?? 0) - (a?.top ?? 0));
    expect(separation).toBeGreaterThan(spriteSizePct(60) * 0.85 * 0.6);
  });
});

describe("HeatBar", () => {
  it("is green when heat is well below redline", async () => {
    const { default: HeatBar } = await import("../views/HeatBar");
    render(<HeatBar heat={10} redlineThreshold={70} ruptureThreshold={100} />);
    const bar = screen.getByTestId("heat-bar");
    expect(bar).toBeInTheDocument();
    expect(bar.getAttribute("data-heat-level")).toBe("normal");
  });

  it("is amber when heat is between redline-10 and redline", async () => {
    const { default: HeatBar } = await import("../views/HeatBar");
    render(<HeatBar heat={65} redlineThreshold={70} ruptureThreshold={100} />);
    const bar = screen.getByTestId("heat-bar");
    expect(bar.getAttribute("data-heat-level")).toBe("warning");
  });

  it("is red when heat exceeds redline", async () => {
    const { default: HeatBar } = await import("../views/HeatBar");
    render(<HeatBar heat={80} redlineThreshold={70} ruptureThreshold={100} />);
    const bar = screen.getByTestId("heat-bar");
    expect(bar.getAttribute("data-heat-level")).toBe("redline");
  });
});

describe("PressureBar", () => {
  it("renders a filled bar proportional to current/max pressure", async () => {
    const { default: PressureBar } = await import("../views/PressureBar");
    render(<PressureBar current={45} maximum={90} />);
    const bar = screen.getByTestId("pressure-bar");
    expect(bar).toBeInTheDocument();
    expect(bar.getAttribute("data-pressure-pct")).toBe("50");
  });
});

describe("MechMarker", () => {
  it("shows chassis-class label", async () => {
    const { default: MechMarker } = await import("../views/MechMarker");
    render(
      <svg role="img" aria-label="test">
        <title>test</title>
        <MechMarker
          mechId="mech.a.01"
          chassisClass="light"
          heat={20}
          redlineThreshold={70}
          ruptureThreshold={100}
          pressureCurrent={45}
          pressureMaximum={90}
          hp={100}
          hpMax={100}
          x={5}
          y={5}
          cellSize={10}
          alive={true}
        />
      </svg>,
    );
    const marker = screen.getByTestId("mech-marker-mech.a.01");
    expect(marker).toBeInTheDocument();
    expect(marker.getAttribute("data-chassis-class")).toBe("light");
  });

  it("is not rendered when alive is false", async () => {
    const { default: MechMarker } = await import("../views/MechMarker");
    render(
      <svg role="img" aria-label="test">
        <title>test</title>
        <MechMarker
          mechId="mech.a.01"
          chassisClass="heavy"
          heat={0}
          redlineThreshold={70}
          ruptureThreshold={100}
          pressureCurrent={0}
          pressureMaximum={90}
          hp={0}
          hpMax={100}
          x={10}
          y={10}
          cellSize={10}
          alive={false}
        />
      </svg>,
    );
    expect(screen.queryByTestId("mech-marker-mech.a.01")).not.toBeInTheDocument();
  });
});
