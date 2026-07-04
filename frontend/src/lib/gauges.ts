/**
 * Gauge fold — PRESSURE DECK (Rev 2: full mech spec readout).
 *
 * Derives the complete per-mech spec panel (identity, vitals, thermal, mode,
 * per-weapon cooldowns, tallies, status) from the SAME envelope stream the
 * river reads — no separate data source, no re-derivation of game state. Pure
 * and immutable, so the left rail is a projection, not a store.
 *
 * Field provenance (read from `types.ts` + fixtures, never guessed):
 *   - identity / vitals / cooldowns : `MATCH_STARTED` mech runtime state.
 *   - pilot identity                : `MATCH_STARTED` resolved pilot records
 *                                     (`payload.pilots[].pilot_spec_id`) when
 *                                     present, else the mech runtime state's
 *                                     own `pilot_id` (pre-provenance ledgers).
 *                                     The runtime state's `pilot_id` is always
 *                                     the LOADOUT's configured pilot and is
 *                                     stale for any seat whose pilot was
 *                                     swapped at construction time (`so play`
 *                                     human override, exemplar-fed overlay
 *                                     seats) — the resolved pilot record is
 *                                     the only field that reflects what
 *                                     actually drove the seat.
 *   - hp / armor / heat / pressure  : boiler_updated, damage_applied,
 *                                     armor_absorbed.
 *   - overload + redline ticks      : boiler_overloaded / heat_redline_exited.
 *   - mode + transition countdown   : mode_transition_started / _completed.
 *   - pilot persona / model         : llm_completion_requested / _resolved.
 *   - tallies                       : weapon_fired, damage_applied,
 *                                     pilot_decision_made.
 * There is no `display_name` on the wire, so it is composed from `mech_id`.
 */

import type { ChassisClass, MechState } from "../assets/theme";
import type { SOEventEnvelope, SOMechRuntimeState, SOResolvedPilotRecord } from "../types";
import type { Side, SideMap } from "./river";

export type MechStatus = "alive" | "pilot_killed" | "destroyed";

/**
 * The sprite damage tier for a mech, from its hp fraction + liveness:
 * dead → `destroyed`; else `nominal` > 60%, `damaged` > 30%, `critical` below.
 */
export function mechStateOf(hp: number, hpMax: number, alive: boolean): MechState {
  if (!alive) return "destroyed";
  const frac = hpMax > 0 ? hp / hpMax : 0;
  if (frac > 0.6) return "nominal";
  if (frac > 0.3) return "damaged";
  return "critical";
}

export interface GaugeState {
  readonly mechId: string;
  readonly playerId: string;
  readonly side: Side;
  // identity
  readonly displayName: string;
  readonly chassisClass: ChassisClass;
  readonly chassisId: string;
  readonly pilotId: string;
  /**
   * True when this mech is driven by an LLM pilot. Classified at MATCH_STARTED
   * from the `pilot_id` (an LLM pilot spec id carries an `llm` segment, e.g.
   * `pilot.llm.berserker`) so the label is honest from tick 0 — before the first
   * `llm_completion_requested` event folds. A `pilot_decision_made` with an
   * `llm_*` reason_code (LLM_DECISION / LLM_FALLBACK) is an equivalent, later
   * signal and also flips this on (the stream-derived fallback the spec asks for).
   */
  readonly isLlm: boolean;
  /** LLM persona (from llm_completion_requested), else null (heuristic pilot). */
  readonly persona: string | null;
  /** LLM provider/model (from llm_completion_resolved), else null. */
  readonly model: string | null;
  // thermal
  readonly heat: number;
  readonly redlineThreshold: number;
  readonly ruptureThreshold: number;
  readonly redlineConsecutiveTicks: number;
  readonly overloaded: boolean;
  readonly pressureCurrent: number;
  readonly pressureMaximum: number;
  // vitals
  readonly hp: number;
  readonly hpMax: number;
  readonly armorValue: number;
  readonly armorMax: number;
  // mode
  readonly mode: string;
  readonly transitionToMode: string | null;
  readonly transitionTicksRemaining: number;
  // weapons
  readonly weaponCooldowns: Readonly<Record<string, number>>;
  // tallies
  readonly damageDealt: number;
  readonly damageTaken: number;
  readonly shotsFired: number;
  readonly decisions: number;
  // status
  readonly status: MechStatus;
}

export type Gauges = Readonly<Record<string, GaugeState>>;

/** Compose a readable display name from a dotted mech id (`mech.a.01` → `A-01`). */
export function displayNameOf(mechId: string): string {
  const trimmed = mechId.startsWith("mech.") ? mechId.slice("mech.".length) : mechId;
  const parts = trimmed.split(".").filter((p) => p.length > 0);
  return (parts.length > 0 ? parts.join("-") : mechId).toUpperCase();
}

/** An LLM pilot spec id carries an `llm` segment (`pilot.llm.berserker`). */
function isLlmPilotId(pilotId: string): boolean {
  return pilotId.split(".").includes("llm");
}

/** A human pilot spec id carries a `human` segment (`pilot.template.human`). */
function isHumanPilotId(pilotId: string): boolean {
  return pilotId.split(".").includes("human");
}

/** Persona encoded in an LLM pilot id: the segment after `llm` (`…llm.berserker` → `berserker`). */
function personaFromPilotId(pilotId: string): string | null {
  const parts = pilotId.split(".");
  const i = parts.indexOf("llm");
  return i >= 0 && i + 1 < parts.length ? (parts[i + 1] ?? null) : null;
}

/**
 * Honest pilot descriptor for the spec panel (D4). LLM pilots read
 * `LLM · <persona> · <provider>` (e.g. `LLM · berserker · stub`); the human
 * pilot (`pilot.template.human`, archetype `human`) reads `HUMAN · <spec>`;
 * remaining heuristic pilots read `HEURISTIC · <archetype>`. Persona + provider
 * come from the `llm_completion_*` evidence events; until the first one folds
 * we fall back to the persona encoded in the pilot_id, so an LLM pilot is
 * never mislabelled `HEURISTIC` during the opening ticks (the reported bug).
 * Provider is omitted until a resolved event supplies the model. The human
 * check is pilot_id-derived only (no stream fallback needed): unlike LLM
 * persona/model, the pilot_id carries the `human` segment from tick 0 via
 * MATCH_STARTED, so there is no window where it would be mislabelled.
 */
export function pilotDescriptor(g: GaugeState): {
  kind: "LLM" | "HUMAN" | "HEURISTIC";
  label: string;
} {
  const isLlm = g.isLlm || g.persona !== null || g.model !== null;
  if (isLlm) {
    const persona = g.persona ?? personaFromPilotId(g.pilotId) ?? g.pilotId.replace(/^pilot\./, "");
    return { kind: "LLM", label: g.model !== null ? `${persona} · ${g.model}` : persona };
  }
  if (isHumanPilotId(g.pilotId)) {
    return { kind: "HUMAN", label: g.pilotId.replace(/^pilot\./, "") };
  }
  return { kind: "HEURISTIC", label: g.pilotId.replace(/^pilot\./, "") };
}

function fromRuntime(
  state: SOMechRuntimeState,
  sides: SideMap,
  resolvedPilotId: string | undefined,
): GaugeState {
  const pilotId = resolvedPilotId ?? state.pilot_id;
  return {
    mechId: state.mech_id,
    playerId: state.player_id,
    side: sides.byMech.get(state.mech_id) ?? "neutral",
    displayName: displayNameOf(state.mech_id),
    chassisClass: state.chassis_class,
    chassisId: state.chassis_id,
    pilotId,
    isLlm: isLlmPilotId(pilotId),
    persona: null,
    model: null,
    heat: state.boiler.heat_current,
    redlineThreshold: state.boiler.heat_redline_threshold,
    ruptureThreshold: state.boiler.heat_rupture_threshold,
    redlineConsecutiveTicks: state.redline_consecutive_ticks,
    overloaded: state.overloaded,
    pressureCurrent: state.boiler.pressure_current,
    pressureMaximum: state.boiler.pressure_maximum,
    hp: state.hp,
    hpMax: state.hp_max,
    armorValue: state.armor_value,
    armorMax: state.armor_max,
    mode: state.current_mode,
    transitionToMode: state.transition_to_mode,
    transitionTicksRemaining: state.transition_ticks_remaining,
    weaponCooldowns: { ...state.weapon_cooldowns },
    damageDealt: 0,
    damageTaken: 0,
    shotsFired: 0,
    decisions: 0,
    status: state.alive ? "alive" : "destroyed",
  };
}

/**
 * `pilotRecords` is `MATCH_STARTED.payload.pilots` (optional/additive, absent
 * on pre-provenance ledgers): when a mech has a resolved pilot record, its
 * `pilot_spec_id` is the authoritative pilot identity for that seat — NOT the
 * mech runtime state's own `pilot_id`, which stays the loadout's originally
 * configured pilot even when the seat's actual pilot was overridden.
 */
export function initGauges(
  mechs: readonly SOMechRuntimeState[],
  sides: SideMap,
  pilotRecords?: readonly SOResolvedPilotRecord[],
): Gauges {
  const resolvedPilotId = new Map<string, string>();
  for (const record of pilotRecords ?? []) {
    resolvedPilotId.set(record.mech_id, record.pilot_spec_id);
  }
  const out: Record<string, GaugeState> = {};
  for (const m of mechs) out[m.mech_id] = fromRuntime(m, sides, resolvedPilotId.get(m.mech_id));
  return out;
}

/** Apply one envelope to the gauge map, returning a new map (or the same). */
export function applyGaugeEvent(gauges: Gauges, env: SOEventEnvelope): Gauges {
  const patch = (mechId: string, next: Partial<GaugeState>): Gauges => {
    const cur = gauges[mechId];
    if (cur === undefined) return gauges;
    return { ...gauges, [mechId]: { ...cur, ...next } };
  };

  switch (env.event_type) {
    case "boiler_updated":
      return patch(env.subject.mech_id, {
        heat: env.payload.heat_after,
        pressureCurrent: env.payload.pressure_after,
      });
    case "armor_absorbed":
      return patch(env.payload.target_id, { armorValue: env.payload.armor_after });
    case "damage_applied": {
      // Two folds: the victim's hp + damage-taken tally, and (when known) the
      // attacker's damage-dealt tally.
      const target = gauges[env.payload.target_id];
      if (target === undefined) return gauges;
      let next: Gauges = {
        ...gauges,
        [env.payload.target_id]: {
          ...target,
          hp: env.payload.hp_after,
          damageTaken: target.damageTaken + env.payload.damage,
        },
      };
      const sourceId = env.payload.source_mech_id;
      if (sourceId !== undefined) {
        const source = next[sourceId];
        if (source !== undefined) {
          next = {
            ...next,
            [sourceId]: { ...source, damageDealt: source.damageDealt + env.payload.damage },
          };
        }
      }
      return next;
    }
    case "weapon_fired":
      return patch(env.subject.mech_id, {
        shotsFired: (gauges[env.subject.mech_id]?.shotsFired ?? 0) + 1,
      });
    case "pilot_decision_made": {
      // An `llm_*` reason_code (LLM_DECISION / LLM_FALLBACK) is a stream-derived
      // confirmation that this mech is LLM-driven — the fallback classifier for a
      // pilot_id that did not encode `llm`.
      const isLlmDecision = env.payload.reason_code.startsWith("llm_");
      const cur = gauges[env.subject.mech_id];
      return patch(env.subject.mech_id, {
        decisions: (cur?.decisions ?? 0) + 1,
        ...(isLlmDecision ? { isLlm: true } : {}),
      });
    }
    case "boiler_overloaded":
      return patch(env.subject.mech_id, {
        overloaded: true,
        redlineConsecutiveTicks: env.payload.redline_consecutive_ticks,
      });
    case "heat_redline_exited":
      return patch(env.subject.mech_id, { overloaded: false, redlineConsecutiveTicks: 0 });
    case "mode_transition_started":
      return patch(env.subject.mech_id, {
        transitionToMode: env.payload.to_mode,
        transitionTicksRemaining: env.payload.costs.transition_ticks,
      });
    case "mode_transition_completed":
      return patch(env.subject.mech_id, {
        mode: env.payload.new_mode,
        transitionToMode: null,
        transitionTicksRemaining: 0,
      });
    case "llm_completion_requested":
      return patch(env.subject.mech_id, { persona: env.payload.persona });
    case "llm_completion_resolved":
      return patch(env.subject.mech_id, { model: env.payload.model });
    case "pilot_killed":
      return patch(env.payload.mech_id, { status: "pilot_killed" });
    case "mech_destroyed":
      return patch(env.subject.mech_id, { status: "destroyed" });
    default:
      return gauges;
  }
}
