/**
 * Hand-written TS mirror of the Python event payloads — Task 31.
 *
 * Type-mirror policy (chosen, not optional): these types are written by hand;
 * `__tests__/types_parity.test.ts` parses every Python-emitted fixture under
 * `__tests__/fixtures/` through `parseEnvelope`.  Any field added or renamed
 * in a Python event payload breaks that test until this file is updated.
 *
 * Parsers consume `unknown` and construct fresh, fully typed objects field by
 * field — no `any`, no unchecked casts.  Closed payloads reject unknown
 * fields; intent payloads (`*_intent`, `pilot_injured`) mirror Python's open
 * `dict[str, Any]` as `Record<string, JsonValue>`.
 */

export type JsonValue =
  | string
  | number
  | boolean
  | null
  | JsonValue[]
  | { [key: string]: JsonValue };

// ---------------------------------------------------------------------------
// Event type enum (mirror of steel_onslaught.events.envelope.SOEventType)
// ---------------------------------------------------------------------------

export const SO_EVENT_TYPES = [
  "match_started",
  "match_tick",
  "mech_spawned",
  "sensor_observation",
  "pilot_decision_made",
  "move_intent",
  "weapon_fire_intent",
  "mode_switch_intent",
  "vent_intent",
  "movement_resolved",
  "boiler_updated",
  "heat_redline_entered",
  "heat_redline_exited",
  "boiler_overloaded",
  "boiler_ruptured",
  "mode_transition_started",
  "mode_transition_completed",
  "weapon_fired",
  "hit_resolved",
  "armor_absorbed",
  "damage_applied",
  "pilot_injured",
  "pilot_killed",
  "mech_destroyed",
  "victory_declared",
  "match_ended",
  "match_scored",
  "llm_completion_requested",
  "llm_completion_resolved",
  "hand_dealt",
  "plan_committed",
  "register_resolved",
  "cards_discarded",
] as const;

export type SOEventType = (typeof SO_EVENT_TYPES)[number];

// ---------------------------------------------------------------------------
// Shared structures
// ---------------------------------------------------------------------------

export interface SOEventSubject {
  mech_id: string;
  player_id: string;
}

export interface SOPosition {
  x: number;
  y: number;
}

/** Mirror of steel_onslaught.contracts.boiler.ModelSOBoilerState. */
export interface SOBoilerState {
  schema_version: string;
  kind: string;
  match_id: string;
  mech_id: string;
  tick: number;
  pressure_current: number;
  pressure_maximum: number;
  regeneration_per_tick: number;
  heat_current: number;
  heat_redline_threshold: number;
  heat_rupture_threshold: number;
  heat_vent_rate: number;
  status_redline: boolean;
  status_rupture_warning: boolean;
  status_disabled: boolean;
  status_ruptured: boolean;
  modifier_heat_weapon_pressure: number;
  modifier_venting_penalty: number;
  modifier_mode_switch_heat_delta: number;
}

/** Mirror of steel_onslaught.match.state.ModelSOMechRuntimeState. */
export interface SOMechRuntimeState {
  schema_version: string;
  kind: string;
  mech_id: string;
  player_id: string;
  loadout_id: string;
  pilot_id: string;
  chassis_id: string;
  chassis_class: "light" | "medium" | "heavy";
  sensor_ids: string[];
  gizmo_ids: string[];
  base_speed: number;
  position: SOPosition;
  facing: number;
  speed: number;
  hp: number;
  hp_max: number;
  armor_value: number;
  armor_max: number;
  alive: boolean;
  pilot_alive: boolean;
  current_mode: string;
  mode_lock_until: number;
  transition_ticks_remaining: number;
  transition_to_mode: string | null;
  sensor_dropout_ticks_remaining: number;
  mode_switch_disabled_until: number;
  weapon_cooldowns: Record<string, number>;
  evasion: number;
  accuracy_penalty_next_fire: number;
  /** Movement-since-last-fire accuracy bonus flag (W-R2 follow-up) — True once
   * a MOVEMENT_RESOLVED has folded for this mech since its last WEAPON_FIRED
   * (or since spawn). */
  moved_since_last_fire: boolean;
  jamming_intensity: number;
  under_sensor_lock: boolean;
  boiler: SOBoilerState;
  redline_consecutive_ticks: number;
  overloaded: boolean;
  overloaded_consecutive_ticks: number;
}

// ---------------------------------------------------------------------------
// Per-event payloads
// ---------------------------------------------------------------------------

/** Mirror of steel_onslaught.contracts.arena.ModelSOArenaBlock. */
export interface SOArenaBlock {
  arena_id: string;
  size: number;
  spawn_a: SOPosition;
  spawn_b: SOPosition;
  obstacles: SOPosition[];
}

/** Mirror of steel_onslaught.contracts.pilot_overlay.ModelSOAppliedOverlay. */
export interface SOAppliedOverlay {
  overlay_id: string;
  /** sha256 hex of the overlay's canonical JSON. */
  overlay_hash: string;
}

/** Mirror of steel_onslaught.contracts.pilot_overlay.ModelSOAppliedExemplarPack. */
export interface SOAppliedExemplarPack {
  pack_id: string;
  /** sha256 hex of the pack's extracted content. */
  content_hash: string;
  /** Source attribution (exemplar cross-pollination Phase 0). */
  source_pilot_kind: string;
  source_model_id: string | null;
  source_persona_id: string | null;
}

/** Mirror of steel_onslaught.contracts.pilot_overlay.ModelSOResolvedPilotRecord. */
export interface SOResolvedPilotRecord {
  mech_id: string;
  pilot_spec_id: string;
  /** sha256 hex of the RESOLVED (post-composition) pilot spec's canonical JSON. */
  pilot_spec_hash: string;
  /** Applied overlays in application order; empty = base spec as-is. */
  overlays: SOAppliedOverlay[];
  /** Exemplar packs this seat's pilot consumed; `[]` for clean matches and
   * for pre-exemplar ledger rows (the field is optional on the wire). */
  exemplar_packs: SOAppliedExemplarPack[];
}

export interface MatchStartedPayload {
  seed: number;
  max_ticks: number;
  mechs: SOMechRuntimeState[];
  /** Optional/additive: absent on pre-terrain ledgers (read as open field). */
  arena?: SOArenaBlock;
  /** Optional/additive (W-C): per-seat resolved pilot-spec provenance —
   * absent on pre-provenance ledgers and for fully caller-injected pilots. */
  pilots?: SOResolvedPilotRecord[];
  /** Optional/additive (W-C/W-D): experiment identity for battery runs;
   * the emitter omits both for ad hoc matches. */
  experiment_id?: string;
  arm_id?: string;
}

export type MatchTickPayload = Record<string, never>;

export interface MechSpawnedPayload {
  position: SOPosition;
  facing: number;
}

export interface SensorObservationPayload {
  enemy_mech_id: string;
  distance_estimate: number;
  confidence: number;
  /** Cover cells between observer and target (terrain Rev 2) — the signal
   * that degraded this reading's confidence. 0 for pre-Rev2 ledger rows. */
  cover_cells: number;
  heat_estimate?: number;
  mode_estimate?: string;
}

export interface ConsideredAction {
  action: string;
  score: number;
}

export interface PilotDecisionMadePayload {
  action: string;
  action_params: Record<string, JsonValue>;
  reason_code: string;
  confidence: number;
  considered_actions: ConsideredAction[];
  rationale: string | null;
  /**
   * The card played from hand (card system Phase 1); `null` for REMAIN and for
   * non-card matches.  Always emitted by the backend `_decision_payload`, so it
   * is a first-class parsed field — not an unknown-field reject.
   */
  card_id: string | null;
}

/** Intent payloads mirror Python's open `dict[str, Any]` action params. */
export type IntentPayload = Record<string, JsonValue>;

export interface MovementResolvedPayload {
  from: SOPosition;
  to: SOPosition;
  ticks_consumed: number;
  pressure_consumed: number;
}

export interface BoilerUpdatedPayload {
  pressure_before: number;
  pressure_after: number;
  heat_before: number;
  heat_after: number;
}

export interface HeatRedlinePayload {
  heat: number;
  redline_threshold: number;
}

export interface BoilerOverloadedPayload {
  heat: number;
  redline_threshold: number;
  redline_consecutive_ticks: number;
  accuracy_penalty_next_fire: number;
  mode_switch_disabled_until: number;
}

export interface BoilerRupturedPayload {
  cause: string;
  heat: number;
  rupture_threshold: number;
  direct_damage: number;
  area_damage: number;
  area_radius_cells: number;
}

export interface ModeTransitionCosts {
  pressure: number;
  heat: number;
  transition_ticks: number;
}

export interface ModeTransitionStartedPayload {
  from_mode: string;
  to_mode: string;
  costs: ModeTransitionCosts;
  sensor_dropout_ticks: number;
  evasion_penalty: number;
}

export interface ModeTransitionCompletedPayload {
  from_mode: string;
  new_mode: string;
  mode_lock_until: number;
}

export interface WeaponFiredPayload {
  weapon_id: string;
  target_id: string;
  hit_probability: number;
  pressure_cost: number;
  heat_generated: number;
  /** Graduated accuracy penalty terrain applied to this shot (terrain Rev 2:
   * cover, not walls) — 0 on a clean lane, and 0 for pre-Rev2 ledger rows
   * (which predate the cover mechanic entirely). */
  cover_penalty: number;
  /** Movement-since-last-fire accuracy bonus (W-R2 follow-up) — 0 unless the
   * shooter moved since its own last shot, and 0 for pre-W-R2 ledger rows
   * (which predate the bonus entirely). */
  movement_bonus: number;
}

export interface HitResult {
  hit: boolean;
  damage_after_armor: number;
}

export interface HitResolvedPayload {
  attacker_id: string;
  defender_id: string;
  result: HitResult;
}

export interface ArmorAbsorbedPayload {
  target_id: string;
  absorbed_amount: number;
  armor_after: number;
}

export interface DamageAppliedPayload {
  target_id: string;
  damage: number;
  cause: string;
  hp_after: number;
  source_mech_id?: string;
  radius_cells?: number;
}

/** No Python emitter yet (design-declared); open record until one lands. */
export type PilotInjuredPayload = Record<string, JsonValue>;

export interface PilotKilledPayload {
  mech_id: string;
  survival_probability: number;
  roll: number;
  safety_gizmos_equipped: number;
}

export interface MechDestroyedPayload {
  cause: string;
  source_mech_id?: string;
}

export interface VictoryDeclaredPayload {
  winner_player_id: string;
  reason: string;
}

export interface MatchEndedPayload {
  reason: string;
  winner_id: string | null;
}

export interface SOPlayerScore {
  victory: number;
  damage_dealt: number;
  damage_efficiency: number;
  pressure_efficiency: number;
  overload_penalty: number;
  replay_validity: number;
  final_score: number;
}

export interface SOScoredWinner {
  player_id: string;
  mech_id: string;
}

/**
 * LLM effect-boundary evidence (mirror of the payload the real
 * `steel_onslaught.llm.effect.LlmCompletionEffect` publishes). Closed payloads
 * — the `kind` field is retained for backward-compat with ledger rows written
 * before these events were promoted to first-class `SOEventType` members.
 */
export interface LlmCompletionRequestedPayload {
  kind: string;
  persona: string;
  system_prompt_len: number;
  user_prompt_len: number;
  /** sha256 hex over the exact system prompt sent to the client — the
   * exemplar-carriage proof. Absent on pre-exemplar ledger rows. */
  system_prompt_sha256?: string;
  /** Exemplar packs injected into this request's system prompt; absent on
   * pre-exemplar ledger rows, `[]` for a clean request. */
  exemplar_pack_ids?: string[];
}

export interface LlmCompletionResolvedPayload {
  kind: string;
  model: string;
  finish_reason: string;
  prompt_tokens: number;
  completion_tokens: number;
  text_len: number;
}

export interface MatchScoredPayload {
  kind: string;
  match_id: string;
  winner: SOScoredWinner | null;
  scores: Record<string, SOPlayerScore>;
  winner_player_id: string;
  winner_loadout_id: string;
  winner_score: number;
  loser_player_id: string;
  loser_score: number;
  duration_ticks: number;
  scored_at: string;
  is_draw: boolean;
}

// ---------------------------------------------------------------------------
// Card-system payloads (Phase 1) — mirror of
// steel_onslaught.events.card_payloads. Deals are BY SEAT (not by pilot).
// ---------------------------------------------------------------------------

/** Mirror of ModelSOHandDealtPayload — a seat's freshly dealt hand. */
export interface HandDealtPayload {
  seat: string;
  deck_id: string;
  card_ids: string[];
  hand_size: number;
  deck_remaining: number;
  reshuffled: boolean;
}

/** One register slot in a committed plan (mirror of ModelSOPlanRegister). */
export interface PlanRegister {
  register_index: number;
  card_id: string;
}

/** Mirror of ModelSOPlanCommittedPayload — a seat's ordered register program. */
export interface PlanCommittedPayload {
  seat: string;
  registers: PlanRegister[];
  rationale: string | null;
  confidence: number;
}

/** Mirror of ModelSORegisterResolvedPayload — one register's resolution. */
export interface RegisterResolvedPayload {
  seat: string;
  register_index: number;
  /** null for an auto-REMAIN register (REMAIN is not a card). */
  card_id: string | null;
  action: string;
  outcome: string;
  priority: number;
  priority_rank: number;
  /** Set only when outcome is "auto_remain" (empty-register rule). */
  fill_reason: string | null;
}

/** Mirror of ModelSOCardsDiscardedPayload — cards leaving a seat's hand. */
export interface CardsDiscardedPayload {
  seat: string;
  card_ids: string[];
  reason: string;
}

export interface PayloadMap {
  match_started: MatchStartedPayload;
  match_tick: MatchTickPayload;
  mech_spawned: MechSpawnedPayload;
  sensor_observation: SensorObservationPayload;
  pilot_decision_made: PilotDecisionMadePayload;
  move_intent: IntentPayload;
  weapon_fire_intent: IntentPayload;
  mode_switch_intent: IntentPayload;
  vent_intent: IntentPayload;
  movement_resolved: MovementResolvedPayload;
  boiler_updated: BoilerUpdatedPayload;
  heat_redline_entered: HeatRedlinePayload;
  heat_redline_exited: HeatRedlinePayload;
  boiler_overloaded: BoilerOverloadedPayload;
  boiler_ruptured: BoilerRupturedPayload;
  mode_transition_started: ModeTransitionStartedPayload;
  mode_transition_completed: ModeTransitionCompletedPayload;
  weapon_fired: WeaponFiredPayload;
  hit_resolved: HitResolvedPayload;
  armor_absorbed: ArmorAbsorbedPayload;
  damage_applied: DamageAppliedPayload;
  pilot_injured: PilotInjuredPayload;
  pilot_killed: PilotKilledPayload;
  mech_destroyed: MechDestroyedPayload;
  victory_declared: VictoryDeclaredPayload;
  match_ended: MatchEndedPayload;
  match_scored: MatchScoredPayload;
  llm_completion_requested: LlmCompletionRequestedPayload;
  llm_completion_resolved: LlmCompletionResolvedPayload;
  hand_dealt: HandDealtPayload;
  plan_committed: PlanCommittedPayload;
  register_resolved: RegisterResolvedPayload;
  cards_discarded: CardsDiscardedPayload;
}

// ---------------------------------------------------------------------------
// Envelope (mirror of ModelSOEventEnvelope) — discriminated on event_type
// ---------------------------------------------------------------------------

/** The composed ONEX ModelEnvelope — tracing identity + causation chain. */
interface OnexEnvelope {
  message_id: string;
  correlation_id: string;
  causation_id: string | null;
  emitted_at: string;
  entity_id: string;
}

interface EnvelopeBase {
  schema_version: string;
  event_id: string;
  match_id: string;
  tick: number;
  sequence_in_tick: number;
  producer_node: string;
  subject: SOEventSubject;
  /** The ONEX canonical envelope (correlation/causation/identity). */
  envelope: OnexEnvelope;
}

export type SOEventEnvelope = {
  [K in SOEventType]: EnvelopeBase & { event_type: K; payload: PayloadMap[K] };
}[SOEventType];

export type SOEventEnvelopeOf<K extends SOEventType> = Extract<SOEventEnvelope, { event_type: K }>;

// ---------------------------------------------------------------------------
// Parsing primitives
// ---------------------------------------------------------------------------

class ParseError extends Error {}

function fail(context: string, message: string): never {
  throw new ParseError(`${context}: ${message}`);
}

function asRecord(value: unknown, context: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    fail(context, `expected an object, got ${typeof value}`);
  }
  return Object.fromEntries(Object.entries(value));
}

function rejectUnknown(
  record: Record<string, unknown>,
  allowed: readonly string[],
  context: string,
): void {
  for (const key of Object.keys(record)) {
    if (!allowed.includes(key)) {
      fail(context, `unknown field ${JSON.stringify(key)}`);
    }
  }
}

function str(record: Record<string, unknown>, key: string, context: string): string {
  const value = record[key];
  if (typeof value !== "string") {
    fail(context, `field ${JSON.stringify(key)} must be a string, got ${typeof value}`);
  }
  return value;
}

function num(record: Record<string, unknown>, key: string, context: string): number {
  const value = record[key];
  if (typeof value !== "number" || Number.isNaN(value)) {
    fail(context, `field ${JSON.stringify(key)} must be a number, got ${typeof value}`);
  }
  return value;
}

function bool(record: Record<string, unknown>, key: string, context: string): boolean {
  const value = record[key];
  if (typeof value !== "boolean") {
    fail(context, `field ${JSON.stringify(key)} must be a boolean, got ${typeof value}`);
  }
  return value;
}

function nullableStr(record: Record<string, unknown>, key: string, context: string): string | null {
  const value = record[key];
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value !== "string") {
    fail(context, `field ${JSON.stringify(key)} must be a string or null, got ${typeof value}`);
  }
  return value;
}

function optionalNum(
  record: Record<string, unknown>,
  key: string,
  context: string,
): number | undefined {
  if (!(key in record)) {
    return undefined;
  }
  return num(record, key, context);
}

function optionalBool(
  record: Record<string, unknown>,
  key: string,
  context: string,
): boolean | undefined {
  if (!(key in record)) {
    return undefined;
  }
  return bool(record, key, context);
}

function optionalStr(
  record: Record<string, unknown>,
  key: string,
  context: string,
): string | undefined {
  if (!(key in record)) {
    return undefined;
  }
  return str(record, key, context);
}

function strArray(record: Record<string, unknown>, key: string, context: string): string[] {
  const value = record[key];
  if (!Array.isArray(value)) {
    fail(context, `field ${JSON.stringify(key)} must be an array`);
  }
  return value.map((item, index) => {
    if (typeof item !== "string") {
      fail(context, `field ${JSON.stringify(key)}[${index}] must be a string`);
    }
    return item;
  });
}

function asJsonValue(value: unknown, context: string): JsonValue {
  if (
    value === null ||
    typeof value === "string" ||
    typeof value === "boolean" ||
    (typeof value === "number" && !Number.isNaN(value))
  ) {
    return value;
  }
  if (Array.isArray(value)) {
    return value.map((item, index) => asJsonValue(item, `${context}[${index}]`));
  }
  if (typeof value === "object") {
    const result: { [key: string]: JsonValue } = {};
    for (const [key, item] of Object.entries(value)) {
      result[key] = asJsonValue(item, `${context}.${key}`);
    }
    return result;
  }
  fail(context, `not a JSON value: ${typeof value}`);
}

function openRecord(value: unknown, context: string): Record<string, JsonValue> {
  const record = asRecord(value, context);
  const result: Record<string, JsonValue> = {};
  for (const [key, item] of Object.entries(record)) {
    result[key] = asJsonValue(item, `${context}.${key}`);
  }
  return result;
}

function numRecord(
  record: Record<string, unknown>,
  key: string,
  context: string,
): Record<string, number> {
  const inner = asRecord(record[key], `${context}.${key}`);
  const result: Record<string, number> = {};
  for (const [innerKey, value] of Object.entries(inner)) {
    if (typeof value !== "number" || Number.isNaN(value)) {
      fail(context, `field ${JSON.stringify(key)}.${innerKey} must be a number`);
    }
    result[innerKey] = value;
  }
  return result;
}

// ---------------------------------------------------------------------------
// Structure parsers
// ---------------------------------------------------------------------------

function parsePosition(value: unknown, context: string): SOPosition {
  const record = asRecord(value, context);
  rejectUnknown(record, ["x", "y"], context);
  return { x: num(record, "x", context), y: num(record, "y", context) };
}

function parseSubject(value: unknown, context: string): SOEventSubject {
  const record = asRecord(value, context);
  rejectUnknown(record, ["mech_id", "player_id"], context);
  return {
    mech_id: str(record, "mech_id", context),
    player_id: str(record, "player_id", context),
  };
}

function parseArenaBlock(value: unknown, context: string): SOArenaBlock {
  const record = asRecord(value, context);
  rejectUnknown(record, ["arena_id", "size", "spawn_a", "spawn_b", "obstacles"], context);
  const obstacles = record["obstacles"];
  if (!Array.isArray(obstacles)) {
    fail(context, 'field "obstacles" must be an array');
  }
  return {
    arena_id: str(record, "arena_id", context),
    size: num(record, "size", context),
    spawn_a: parsePosition(record["spawn_a"], `${context}.spawn_a`),
    spawn_b: parsePosition(record["spawn_b"], `${context}.spawn_b`),
    obstacles: obstacles.map((cell, index) =>
      parsePosition(cell, `${context}.obstacles[${index}]`),
    ),
  };
}

function parseAppliedOverlay(value: unknown, context: string): SOAppliedOverlay {
  const record = asRecord(value, context);
  rejectUnknown(record, ["overlay_id", "overlay_hash"], context);
  return {
    overlay_id: str(record, "overlay_id", context),
    overlay_hash: str(record, "overlay_hash", context),
  };
}

function parseAppliedExemplarPack(value: unknown, context: string): SOAppliedExemplarPack {
  const record = asRecord(value, context);
  rejectUnknown(
    record,
    ["pack_id", "content_hash", "source_pilot_kind", "source_model_id", "source_persona_id"],
    context,
  );
  return {
    pack_id: str(record, "pack_id", context),
    content_hash: str(record, "content_hash", context),
    source_pilot_kind: str(record, "source_pilot_kind", context),
    source_model_id: nullableStr(record, "source_model_id", context),
    source_persona_id: nullableStr(record, "source_persona_id", context),
  };
}

function parseResolvedPilotRecord(value: unknown, context: string): SOResolvedPilotRecord {
  const record = asRecord(value, context);
  rejectUnknown(
    record,
    ["mech_id", "pilot_spec_id", "pilot_spec_hash", "overlays", "exemplar_packs"],
    context,
  );
  const overlays = record["overlays"];
  if (!Array.isArray(overlays)) {
    fail(context, 'field "overlays" must be an array');
  }
  // Optional/additive on the wire: pre-exemplar ledger rows carry no
  // exemplar_packs and materialize as [].
  let exemplarPacks: SOAppliedExemplarPack[] = [];
  if (record["exemplar_packs"] !== undefined && record["exemplar_packs"] !== null) {
    const rawPacks = record["exemplar_packs"];
    if (!Array.isArray(rawPacks)) {
      fail(context, 'field "exemplar_packs" must be an array');
    }
    exemplarPacks = rawPacks.map((pack, index) =>
      parseAppliedExemplarPack(pack, `${context}.exemplar_packs[${index}]`),
    );
  }
  return {
    mech_id: str(record, "mech_id", context),
    pilot_spec_id: str(record, "pilot_spec_id", context),
    pilot_spec_hash: str(record, "pilot_spec_hash", context),
    overlays: overlays.map((overlay, index) =>
      parseAppliedOverlay(overlay, `${context}.overlays[${index}]`),
    ),
    exemplar_packs: exemplarPacks,
  };
}

const BOILER_FIELDS = [
  "schema_version",
  "kind",
  "match_id",
  "mech_id",
  "tick",
  "pressure_current",
  "pressure_maximum",
  "regeneration_per_tick",
  "heat_current",
  "heat_redline_threshold",
  "heat_rupture_threshold",
  "heat_vent_rate",
  "status_redline",
  "status_rupture_warning",
  "status_disabled",
  "status_ruptured",
  "modifier_heat_weapon_pressure",
  "modifier_venting_penalty",
  "modifier_mode_switch_heat_delta",
] as const;

function parseBoilerState(value: unknown, context: string): SOBoilerState {
  const record = asRecord(value, context);
  rejectUnknown(record, BOILER_FIELDS, context);
  return {
    schema_version: str(record, "schema_version", context),
    kind: str(record, "kind", context),
    match_id: str(record, "match_id", context),
    mech_id: str(record, "mech_id", context),
    tick: num(record, "tick", context),
    pressure_current: num(record, "pressure_current", context),
    pressure_maximum: num(record, "pressure_maximum", context),
    regeneration_per_tick: num(record, "regeneration_per_tick", context),
    heat_current: num(record, "heat_current", context),
    heat_redline_threshold: num(record, "heat_redline_threshold", context),
    heat_rupture_threshold: num(record, "heat_rupture_threshold", context),
    heat_vent_rate: num(record, "heat_vent_rate", context),
    status_redline: bool(record, "status_redline", context),
    status_rupture_warning: bool(record, "status_rupture_warning", context),
    status_disabled: bool(record, "status_disabled", context),
    status_ruptured: bool(record, "status_ruptured", context),
    modifier_heat_weapon_pressure: num(record, "modifier_heat_weapon_pressure", context),
    modifier_venting_penalty: num(record, "modifier_venting_penalty", context),
    modifier_mode_switch_heat_delta: num(record, "modifier_mode_switch_heat_delta", context),
  };
}

const MECH_FIELDS = [
  "schema_version",
  "kind",
  "mech_id",
  "player_id",
  "loadout_id",
  "pilot_id",
  "chassis_id",
  "chassis_class",
  "sensor_ids",
  "gizmo_ids",
  "base_speed",
  "position",
  "facing",
  "speed",
  "hp",
  "hp_max",
  "armor_value",
  "armor_max",
  "alive",
  "pilot_alive",
  "current_mode",
  "mode_lock_until",
  "transition_ticks_remaining",
  "transition_to_mode",
  "sensor_dropout_ticks_remaining",
  "mode_switch_disabled_until",
  "weapon_cooldowns",
  "evasion",
  "accuracy_penalty_next_fire",
  "moved_since_last_fire",
  "jamming_intensity",
  "under_sensor_lock",
  "boiler",
  "redline_consecutive_ticks",
  "overloaded",
  "overloaded_consecutive_ticks",
] as const;

function parseChassisClass(value: unknown, context: string): "light" | "medium" | "heavy" {
  if (value === "light" || value === "medium" || value === "heavy") {
    return value;
  }
  fail(context, `chassis_class must be light|medium|heavy, got ${JSON.stringify(value)}`);
}

function parseMechState(value: unknown, context: string): SOMechRuntimeState {
  const record = asRecord(value, context);
  rejectUnknown(record, MECH_FIELDS, context);
  return {
    schema_version: str(record, "schema_version", context),
    kind: str(record, "kind", context),
    mech_id: str(record, "mech_id", context),
    player_id: str(record, "player_id", context),
    loadout_id: str(record, "loadout_id", context),
    pilot_id: str(record, "pilot_id", context),
    chassis_id: str(record, "chassis_id", context),
    chassis_class: parseChassisClass(record["chassis_class"], context),
    sensor_ids: strArray(record, "sensor_ids", context),
    gizmo_ids: strArray(record, "gizmo_ids", context),
    base_speed: num(record, "base_speed", context),
    position: parsePosition(record["position"], `${context}.position`),
    facing: num(record, "facing", context),
    speed: num(record, "speed", context),
    hp: num(record, "hp", context),
    hp_max: num(record, "hp_max", context),
    armor_value: num(record, "armor_value", context),
    armor_max: num(record, "armor_max", context),
    alive: bool(record, "alive", context),
    pilot_alive: bool(record, "pilot_alive", context),
    current_mode: str(record, "current_mode", context),
    mode_lock_until: num(record, "mode_lock_until", context),
    transition_ticks_remaining: num(record, "transition_ticks_remaining", context),
    transition_to_mode: nullableStr(record, "transition_to_mode", context),
    sensor_dropout_ticks_remaining: num(record, "sensor_dropout_ticks_remaining", context),
    mode_switch_disabled_until: num(record, "mode_switch_disabled_until", context),
    weapon_cooldowns: numRecord(record, "weapon_cooldowns", context),
    evasion: num(record, "evasion", context),
    accuracy_penalty_next_fire: num(record, "accuracy_penalty_next_fire", context),
    // Optional (W-R2 follow-up): pre-existing recorded ledgers/fixtures predate
    // this field entirely — default False, same convention as cover_penalty.
    moved_since_last_fire: optionalBool(record, "moved_since_last_fire", context) ?? false,
    jamming_intensity: num(record, "jamming_intensity", context),
    under_sensor_lock: bool(record, "under_sensor_lock", context),
    boiler: parseBoilerState(record["boiler"], `${context}.boiler`),
    redline_consecutive_ticks: num(record, "redline_consecutive_ticks", context),
    overloaded: bool(record, "overloaded", context),
    overloaded_consecutive_ticks: num(record, "overloaded_consecutive_ticks", context),
  };
}

// ---------------------------------------------------------------------------
// Payload parsers (closed unless the Python side is an open dict)
// ---------------------------------------------------------------------------

type PayloadParsers = { [K in SOEventType]: (value: unknown, context: string) => PayloadMap[K] };

const PAYLOAD_PARSERS: PayloadParsers = {
  match_started: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      ["seed", "max_ticks", "mechs", "arena", "pilots", "experiment_id", "arm_id"],
      context,
    );
    const mechs = record["mechs"];
    if (!Array.isArray(mechs)) {
      fail(context, 'field "mechs" must be an array');
    }
    const payload: MatchStartedPayload = {
      seed: num(record, "seed", context),
      max_ticks: num(record, "max_ticks", context),
      mechs: mechs.map((mech, index) => parseMechState(mech, `${context}.mechs[${index}]`)),
    };
    if (record["arena"] !== undefined && record["arena"] !== null) {
      payload.arena = parseArenaBlock(record["arena"], `${context}.arena`);
    }
    if (record["pilots"] !== undefined && record["pilots"] !== null) {
      const pilots = record["pilots"];
      if (!Array.isArray(pilots)) {
        fail(context, 'field "pilots" must be an array');
      }
      payload.pilots = pilots.map((pilot, index) =>
        parseResolvedPilotRecord(pilot, `${context}.pilots[${index}]`),
      );
    }
    const experimentId = optionalStr(record, "experiment_id", context);
    if (experimentId !== undefined) {
      payload.experiment_id = experimentId;
    }
    const armId = optionalStr(record, "arm_id", context);
    if (armId !== undefined) {
      payload.arm_id = armId;
    }
    return payload;
  },
  match_tick: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(record, [], context);
    return {};
  },
  mech_spawned: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(record, ["position", "facing"], context);
    return {
      position: parsePosition(record["position"], `${context}.position`),
      facing: num(record, "facing", context),
    };
  },
  sensor_observation: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      [
        "enemy_mech_id",
        "distance_estimate",
        "confidence",
        "cover_cells",
        "heat_estimate",
        "mode_estimate",
      ],
      context,
    );
    return {
      enemy_mech_id: str(record, "enemy_mech_id", context),
      distance_estimate: num(record, "distance_estimate", context),
      confidence: num(record, "confidence", context),
      cover_cells: optionalNum(record, "cover_cells", context) ?? 0,
      heat_estimate: optionalNum(record, "heat_estimate", context),
      mode_estimate: optionalStr(record, "mode_estimate", context),
    };
  },
  pilot_decision_made: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      [
        "action",
        "action_params",
        "reason_code",
        "confidence",
        "considered_actions",
        "rationale",
        "card_id",
      ],
      context,
    );
    const considered = record["considered_actions"];
    if (!Array.isArray(considered)) {
      fail(context, 'field "considered_actions" must be an array');
    }
    return {
      action: str(record, "action", context),
      action_params: openRecord(record["action_params"], `${context}.action_params`),
      reason_code: str(record, "reason_code", context),
      confidence: num(record, "confidence", context),
      considered_actions: considered.map((item, index) => {
        const inner = asRecord(item, `${context}.considered_actions[${index}]`);
        rejectUnknown(inner, ["action", "score"], `${context}.considered_actions[${index}]`);
        return {
          action: str(inner, "action", context),
          score: num(inner, "score", context),
        };
      }),
      rationale: nullableStr(record, "rationale", context),
      card_id: nullableStr(record, "card_id", context),
    };
  },
  move_intent: (value, context) => openRecord(value, context),
  weapon_fire_intent: (value, context) => openRecord(value, context),
  mode_switch_intent: (value, context) => openRecord(value, context),
  vent_intent: (value, context) => openRecord(value, context),
  movement_resolved: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(record, ["from", "to", "ticks_consumed", "pressure_consumed"], context);
    return {
      from: parsePosition(record["from"], `${context}.from`),
      to: parsePosition(record["to"], `${context}.to`),
      ticks_consumed: num(record, "ticks_consumed", context),
      pressure_consumed: num(record, "pressure_consumed", context),
    };
  },
  boiler_updated: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      ["pressure_before", "pressure_after", "heat_before", "heat_after"],
      context,
    );
    return {
      pressure_before: num(record, "pressure_before", context),
      pressure_after: num(record, "pressure_after", context),
      heat_before: num(record, "heat_before", context),
      heat_after: num(record, "heat_after", context),
    };
  },
  heat_redline_entered: (value, context) => parseHeatRedline(value, context),
  heat_redline_exited: (value, context) => parseHeatRedline(value, context),
  boiler_overloaded: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      [
        "heat",
        "redline_threshold",
        "redline_consecutive_ticks",
        "accuracy_penalty_next_fire",
        "mode_switch_disabled_until",
      ],
      context,
    );
    return {
      heat: num(record, "heat", context),
      redline_threshold: num(record, "redline_threshold", context),
      redline_consecutive_ticks: num(record, "redline_consecutive_ticks", context),
      accuracy_penalty_next_fire: num(record, "accuracy_penalty_next_fire", context),
      mode_switch_disabled_until: num(record, "mode_switch_disabled_until", context),
    };
  },
  boiler_ruptured: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      ["cause", "heat", "rupture_threshold", "direct_damage", "area_damage", "area_radius_cells"],
      context,
    );
    return {
      cause: str(record, "cause", context),
      heat: num(record, "heat", context),
      rupture_threshold: num(record, "rupture_threshold", context),
      direct_damage: num(record, "direct_damage", context),
      area_damage: num(record, "area_damage", context),
      area_radius_cells: num(record, "area_radius_cells", context),
    };
  },
  mode_transition_started: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      ["from_mode", "to_mode", "costs", "sensor_dropout_ticks", "evasion_penalty"],
      context,
    );
    const costs = asRecord(record["costs"], `${context}.costs`);
    rejectUnknown(costs, ["pressure", "heat", "transition_ticks"], `${context}.costs`);
    return {
      from_mode: str(record, "from_mode", context),
      to_mode: str(record, "to_mode", context),
      costs: {
        pressure: num(costs, "pressure", context),
        heat: num(costs, "heat", context),
        transition_ticks: num(costs, "transition_ticks", context),
      },
      sensor_dropout_ticks: num(record, "sensor_dropout_ticks", context),
      evasion_penalty: num(record, "evasion_penalty", context),
    };
  },
  mode_transition_completed: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(record, ["from_mode", "new_mode", "mode_lock_until"], context);
    return {
      from_mode: str(record, "from_mode", context),
      new_mode: str(record, "new_mode", context),
      mode_lock_until: num(record, "mode_lock_until", context),
    };
  },
  weapon_fired: (value, context) => {
    const record = asRecord(value, context);
    // "miss_reason" is tolerated on pre-Rev2 ledger rows only (the retired
    // blocked_by_terrain auto-miss); it is not surfaced — terrain Rev 2 folds
    // cover into hit_probability via cover_penalty.
    rejectUnknown(
      record,
      [
        "weapon_id",
        "target_id",
        "hit_probability",
        "pressure_cost",
        "heat_generated",
        "cover_penalty",
        "movement_bonus",
        "miss_reason",
      ],
      context,
    );
    return {
      weapon_id: str(record, "weapon_id", context),
      target_id: str(record, "target_id", context),
      hit_probability: num(record, "hit_probability", context),
      pressure_cost: num(record, "pressure_cost", context),
      heat_generated: num(record, "heat_generated", context),
      cover_penalty: optionalNum(record, "cover_penalty", context) ?? 0,
      movement_bonus: optionalNum(record, "movement_bonus", context) ?? 0,
    };
  },
  hit_resolved: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(record, ["attacker_id", "defender_id", "result"], context);
    const result = asRecord(record["result"], `${context}.result`);
    rejectUnknown(result, ["hit", "damage_after_armor"], `${context}.result`);
    return {
      attacker_id: str(record, "attacker_id", context),
      defender_id: str(record, "defender_id", context),
      result: {
        hit: bool(result, "hit", context),
        damage_after_armor: num(result, "damage_after_armor", context),
      },
    };
  },
  armor_absorbed: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(record, ["target_id", "absorbed_amount", "armor_after"], context);
    return {
      target_id: str(record, "target_id", context),
      absorbed_amount: num(record, "absorbed_amount", context),
      armor_after: num(record, "armor_after", context),
    };
  },
  damage_applied: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      ["target_id", "damage", "cause", "hp_after", "source_mech_id", "radius_cells"],
      context,
    );
    return {
      target_id: str(record, "target_id", context),
      damage: num(record, "damage", context),
      cause: str(record, "cause", context),
      hp_after: num(record, "hp_after", context),
      source_mech_id: optionalStr(record, "source_mech_id", context),
      radius_cells: optionalNum(record, "radius_cells", context),
    };
  },
  pilot_injured: (value, context) => openRecord(value, context),
  pilot_killed: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      ["mech_id", "survival_probability", "roll", "safety_gizmos_equipped"],
      context,
    );
    return {
      mech_id: str(record, "mech_id", context),
      survival_probability: num(record, "survival_probability", context),
      roll: num(record, "roll", context),
      safety_gizmos_equipped: num(record, "safety_gizmos_equipped", context),
    };
  },
  mech_destroyed: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(record, ["cause", "source_mech_id"], context);
    return {
      cause: str(record, "cause", context),
      source_mech_id: optionalStr(record, "source_mech_id", context),
    };
  },
  victory_declared: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(record, ["winner_player_id", "reason"], context);
    return {
      winner_player_id: str(record, "winner_player_id", context),
      reason: str(record, "reason", context),
    };
  },
  match_ended: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(record, ["reason", "winner_id"], context);
    return {
      reason: str(record, "reason", context),
      winner_id: nullableStr(record, "winner_id", context),
    };
  },
  match_scored: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      [
        "kind",
        "match_id",
        "winner",
        "scores",
        "winner_player_id",
        "winner_loadout_id",
        "winner_score",
        "loser_player_id",
        "loser_score",
        "duration_ticks",
        "scored_at",
        "is_draw",
      ],
      context,
    );
    const winnerValue = record["winner"];
    let winner: SOScoredWinner | null = null;
    if (winnerValue !== null && winnerValue !== undefined) {
      const winnerRecord = asRecord(winnerValue, `${context}.winner`);
      rejectUnknown(winnerRecord, ["player_id", "mech_id"], `${context}.winner`);
      winner = {
        player_id: str(winnerRecord, "player_id", context),
        mech_id: str(winnerRecord, "mech_id", context),
      };
    }
    const scoresRecord = asRecord(record["scores"], `${context}.scores`);
    const scores: Record<string, SOPlayerScore> = {};
    for (const [playerId, scoreValue] of Object.entries(scoresRecord)) {
      const score = asRecord(scoreValue, `${context}.scores.${playerId}`);
      rejectUnknown(
        score,
        [
          "victory",
          "damage_dealt",
          "damage_efficiency",
          "pressure_efficiency",
          "overload_penalty",
          "replay_validity",
          "final_score",
        ],
        `${context}.scores.${playerId}`,
      );
      scores[playerId] = {
        victory: num(score, "victory", context),
        damage_dealt: num(score, "damage_dealt", context),
        damage_efficiency: num(score, "damage_efficiency", context),
        pressure_efficiency: num(score, "pressure_efficiency", context),
        overload_penalty: num(score, "overload_penalty", context),
        replay_validity: num(score, "replay_validity", context),
        final_score: num(score, "final_score", context),
      };
    }
    return {
      kind: str(record, "kind", context),
      match_id: str(record, "match_id", context),
      winner,
      scores,
      winner_player_id: str(record, "winner_player_id", context),
      winner_loadout_id: str(record, "winner_loadout_id", context),
      winner_score: num(record, "winner_score", context),
      loser_player_id: str(record, "loser_player_id", context),
      loser_score: num(record, "loser_score", context),
      duration_ticks: num(record, "duration_ticks", context),
      scored_at: str(record, "scored_at", context),
      is_draw: bool(record, "is_draw", context),
    };
  },
  llm_completion_requested: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      [
        "kind",
        "persona",
        "system_prompt_len",
        "user_prompt_len",
        "system_prompt_sha256",
        "exemplar_pack_ids",
      ],
      context,
    );
    const payload: LlmCompletionRequestedPayload = {
      kind: str(record, "kind", context),
      persona: str(record, "persona", context),
      system_prompt_len: num(record, "system_prompt_len", context),
      user_prompt_len: num(record, "user_prompt_len", context),
    };
    const promptSha = optionalStr(record, "system_prompt_sha256", context);
    if (promptSha !== undefined) {
      payload.system_prompt_sha256 = promptSha;
    }
    if ("exemplar_pack_ids" in record) {
      payload.exemplar_pack_ids = strArray(record, "exemplar_pack_ids", context);
    }
    return payload;
  },
  llm_completion_resolved: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      ["kind", "model", "finish_reason", "prompt_tokens", "completion_tokens", "text_len"],
      context,
    );
    return {
      kind: str(record, "kind", context),
      model: str(record, "model", context),
      finish_reason: str(record, "finish_reason", context),
      prompt_tokens: num(record, "prompt_tokens", context),
      completion_tokens: num(record, "completion_tokens", context),
      text_len: num(record, "text_len", context),
    };
  },
  hand_dealt: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      ["seat", "deck_id", "card_ids", "hand_size", "deck_remaining", "reshuffled"],
      context,
    );
    return {
      seat: str(record, "seat", context),
      deck_id: str(record, "deck_id", context),
      card_ids: strArray(record, "card_ids", context),
      hand_size: num(record, "hand_size", context),
      deck_remaining: num(record, "deck_remaining", context),
      reshuffled: bool(record, "reshuffled", context),
    };
  },
  plan_committed: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(record, ["seat", "registers", "rationale", "confidence"], context);
    const registers = record["registers"];
    if (!Array.isArray(registers)) {
      fail(context, 'field "registers" must be an array');
    }
    return {
      seat: str(record, "seat", context),
      registers: registers.map((item, index) => {
        const inner = asRecord(item, `${context}.registers[${index}]`);
        rejectUnknown(inner, ["register_index", "card_id"], `${context}.registers[${index}]`);
        return {
          register_index: num(inner, "register_index", context),
          card_id: str(inner, "card_id", context),
        };
      }),
      rationale: nullableStr(record, "rationale", context),
      confidence: num(record, "confidence", context),
    };
  },
  register_resolved: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(
      record,
      [
        "seat",
        "register_index",
        "card_id",
        "action",
        "outcome",
        "priority",
        "priority_rank",
        "fill_reason",
      ],
      context,
    );
    return {
      seat: str(record, "seat", context),
      register_index: num(record, "register_index", context),
      card_id: nullableStr(record, "card_id", context),
      action: str(record, "action", context),
      outcome: str(record, "outcome", context),
      priority: num(record, "priority", context),
      priority_rank: num(record, "priority_rank", context),
      fill_reason: nullableStr(record, "fill_reason", context),
    };
  },
  cards_discarded: (value, context) => {
    const record = asRecord(value, context);
    rejectUnknown(record, ["seat", "card_ids", "reason"], context);
    return {
      seat: str(record, "seat", context),
      card_ids: strArray(record, "card_ids", context),
      reason: str(record, "reason", context),
    };
  },
};

function parseHeatRedline(value: unknown, context: string): HeatRedlinePayload {
  const record = asRecord(value, context);
  rejectUnknown(record, ["heat", "redline_threshold"], context);
  return {
    heat: num(record, "heat", context),
    redline_threshold: num(record, "redline_threshold", context),
  };
}

// ---------------------------------------------------------------------------
// Envelope parser
// ---------------------------------------------------------------------------

const ENVELOPE_FIELDS = [
  "schema_version",
  "event_id",
  "match_id",
  "tick",
  "sequence_in_tick",
  "producer_node",
  "subject",
  "event_type",
  "payload",
  "envelope",
] as const;

function isEventType(value: string): value is SOEventType {
  return (SO_EVENT_TYPES as readonly string[]).includes(value);
}

function buildEnvelope(
  base: EnvelopeBase,
  eventType: SOEventType,
  payloadValue: unknown,
): SOEventEnvelope {
  // event_type and payload are correlated by construction: PAYLOAD_PARSERS is
  // keyed by the same event_type literal used as the discriminant.  TS cannot
  // express that correlation without 27 duplicate case arms, so it is
  // asserted once here (supertype → union member; not an `any` cast).
  const payload = PAYLOAD_PARSERS[eventType](payloadValue, `payload(${eventType})`);
  return { ...base, event_type: eventType, payload } as SOEventEnvelope;
}

/** Parse one wire envelope (a parsed-JSON value) into a typed SOEventEnvelope. */
export function parseEnvelope(raw: unknown): SOEventEnvelope {
  const context = "envelope";
  const record = asRecord(raw, context);
  rejectUnknown(record, ENVELOPE_FIELDS, context);

  const eventTypeRaw = str(record, "event_type", context);
  if (!isEventType(eventTypeRaw)) {
    fail(context, `unknown event_type ${JSON.stringify(eventTypeRaw)}`);
  }

  const eventId = str(record, "event_id", context);
  if (eventId.length !== 26) {
    fail(context, `event_id must be a 26-char ULID, got length ${eventId.length}`);
  }

  const onexRecord = asRecord(record["envelope"], `${context}.envelope`);
  const onexEnvelope: OnexEnvelope = {
    message_id: str(onexRecord, "message_id", `${context}.envelope.message_id`),
    correlation_id: str(onexRecord, "correlation_id", `${context}.envelope.correlation_id`),
    causation_id: nullableStr(onexRecord, "causation_id", `${context}.envelope.causation_id`),
    emitted_at: str(onexRecord, "emitted_at", `${context}.envelope.emitted_at`),
    entity_id: str(onexRecord, "entity_id", `${context}.envelope.entity_id`),
  };

  const base: EnvelopeBase = {
    schema_version: str(record, "schema_version", context),
    event_id: eventId,
    match_id: str(record, "match_id", context),
    tick: num(record, "tick", context),
    sequence_in_tick: num(record, "sequence_in_tick", context),
    producer_node: str(record, "producer_node", context),
    subject: parseSubject(record["subject"], `${context}.subject`),
    envelope: onexEnvelope,
  };

  return buildEnvelope(base, eventTypeRaw, record["payload"]);
}

/** Parse a raw WebSocket text frame into a typed SOEventEnvelope. */
export function parseEnvelopeFrame(frame: string): SOEventEnvelope {
  return parseEnvelope(JSON.parse(frame));
}
