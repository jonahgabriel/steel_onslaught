"""Synchronous tick-loop match runner — Tasks 28 + 34.

Composes the full reducer stack into a deterministic synchronous match loop
driven over an ``EventBus``:

  - canonical state evolution lives in ``MatchStateFold`` (match/fold.py),
    subscribed to the bus — the same fold the replay engine uses, which is
    what guarantees ``replay == live`` (R9);
  - per tick the runner publishes ``MATCH_TICK`` (the fold applies boiler
    regen, countdowns, mode-transition completion, and the failure cascade),
    then emits deterministic ``SENSOR_OBSERVATION``s (Task 20), invokes the
    pilots (Task 21), and resolves the resulting intent events:
      MOVE_INTENT        -> MOVEMENT_RESOLVED            (Task 19 fold)
      WEAPON_FIRE_INTENT -> WEAPON_FIRED / HIT_RESOLVED /
                            ARMOR_ABSORBED / DAMAGE_APPLIED /
                            MECH_DESTROYED               (Tasks 24 + 25)
      MODE_SWITCH_INTENT -> MODE_TRANSITION_STARTED      (Task 23)
      VENT_INTENT        -> no-op (ambient venting only in MVP scope)

All stochastic behaviour flows through ``MatchRng`` sub-seeds, so the full
event stream is a pure function of ``(seed, loadouts, max_ticks, geometry)``.

``run_match`` (Task 34) is the Proof-of-Life entrypoint: it wires the ledger,
the scoring reducer (with the replay-validity hard gate), and the leaderboard
handler around a ``MatchRunner`` and drives one duel to termination.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml  # type: ignore[import-untyped]

from steel_onslaught.bus.protocol import EventBus
from steel_onslaught.cards.dealer import DealerCompute, ModelSODeckState
from steel_onslaught.cards.play import resolve_card_to_action
from steel_onslaught.cards.program import program_for_seat
from steel_onslaught.cards.registers import (
    ModelSORoundResolution,
    ModelSOSeatResolutionContext,
    free_register_indices,
    resolve_round,
    verify_register_replay_over_rounds,
)
from steel_onslaught.cards.registry import CardRegistry, DeckRegistry
from steel_onslaught.cards.rounds import (
    build_plan_committed_event,
    build_register_resolved_event,
    is_plan_phase,
    register_index_for_tick,
    seat_initiative,
)
from steel_onslaught.contracts.arena import ModelSOArena, ModelSOArenaBlock
from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.contracts.budget import ModelSOModuleBudget, validate_loadout_budgets
from steel_onslaught.contracts.deck import ModelSODeck
from steel_onslaught.contracts.exemplar import (
    ModelSOExemplarPack,
    applied_exemplar_record,
)
from steel_onslaught.contracts.gizmo import ModelSOGizmoConstraints
from steel_onslaught.contracts.loadout import ModelSOLoadout
from steel_onslaught.contracts.pilot import ModelSOPilotSpec
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOResolvedPilotRecord,
    spec_content_hash,
)
from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry
from steel_onslaught.events.card_payloads import (
    ModelSOCardsDiscardedPayload,
    ModelSOHandDealtPayload,
    ModelSOPlanCommittedPayload,
    ModelSORegisterResolvedPayload,
)
from steel_onslaught.events.envelope import (
    ModelSOEventEnvelope,
    ModelSOEventSubject,
    SOEventType,
    caused_by,
    make_event,
)
from steel_onslaught.match.fold import MatchContractCatalog, MatchStateFold
from steel_onslaught.match.geometry import chebyshev_line, cover_cells_for_attack
from steel_onslaught.match.initiative import order_by_initiative
from steel_onslaught.match.rng import MatchRng
from steel_onslaught.match.state import (
    ModelSOMatchState,
    ModelSOMechRuntimeState,
    SOMatchEndReason,
    SOMatchStatus,
)
from steel_onslaught.pilots.aggressive import AggressivePilot
from steel_onslaught.pilots.defensive import DefensivePilot
from steel_onslaught.pilots.predictive import PredictivePilot
from steel_onslaught.pilots.schemas import ModelSOPosition, PilotProtocol, SOPilotAction
from steel_onslaught.reducers.damage import (
    compute_armor_reduction,
    compute_effective_damage_after_vulnerability,
)
from steel_onslaught.reducers.errors import ReducerError
from steel_onslaught.reducers.mode import (
    build_mode_transition_started_event,
    validate_mode_switch,
)
from steel_onslaught.reducers.movement import (
    CLAMBER_COST_PER_COVER_CELL,
    chebyshev,
    effective_speed,
)
from steel_onslaught.reducers.pilot_tick import ReducerPilotTick, build_observation
from steel_onslaught.reducers.sensors import ReducerSensors
from steel_onslaught.reducers.weapons import (
    MOVEMENT_SINCE_FIRE_BONUS,
    ModelSOWeaponFiredPayload,
    interpolate_accuracy,
    resolve_cover_penalty,
    resolve_hit_probability,
    roll_hit,
    validate_weapon_fire_intent,
)

_PRODUCER_NODE = "node.match.runner"

# Match-scoped events have no single mech/player subject.
_MATCH_SUBJECT = ModelSOEventSubject(mech_id="*", player_id="*")

# Arena: square grid of this many cells per side (positions 0..size-1).
ARENA_SIZE_CELLS = 40

# Default spawn geometry for the minimal two-mech duel (Task 28 tests).
# 10 Chebyshev cells apart so short-range sensors (range 15) acquire from tick 1.
_SPAWN_A = ModelSOPosition(x=0, y=0)
_SPAWN_B = ModelSOPosition(x=10, y=10)
_FACING_A = 45
_FACING_B = 225

# Combat stats: hull/armor come from the chassis contract (base_hp /
# base_armor on ModelSOChassisConstraints), so chassis class drives durability.
_INITIAL_MODE = "recon"

# All mode names a module may be active in (budget normalization).
_ALL_MODES = ("recon", "assault", "evasion")

_INTENT_EVENT_TYPES = [
    SOEventType.MOVE_INTENT,
    SOEventType.WEAPON_FIRE_INTENT,
    SOEventType.MODE_SWITCH_INTENT,
    SOEventType.VENT_INTENT,
]

# Register mode (Phase 2): a resolved register's pilot action -> the intent event
# it emits. REMAIN / ACTIVATE_MODULE / EMERGENCY_SHUTDOWN produce no intent (they
# are absent), matching the Phase-1 per-tick translation (pilot_tick._intent_for).
_CARD_ACTION_TO_INTENT: dict[SOPilotAction, SOEventType] = {
    SOPilotAction.MOVE: SOEventType.MOVE_INTENT,
    SOPilotAction.DISENGAGE: SOEventType.MOVE_INTENT,
    SOPilotAction.FIRE_WEAPON: SOEventType.WEAPON_FIRE_INTENT,
    SOPilotAction.SWITCH_MODE: SOEventType.MODE_SWITCH_INTENT,
    SOPilotAction.VENT: SOEventType.VENT_INTENT,
}


def load_loadout(path: Path) -> ModelSOLoadout:
    """Load and validate one loadout contract YAML."""
    return ModelSOLoadout.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def pilot_from_spec(
    spec: ModelSOPilotSpec,
    *,
    exemplar_packs: tuple[ModelSOExemplarPack, ...] = (),
) -> PilotProtocol:
    """Construct the archetype implementation a resolved pilot spec drives.

    ``exemplar_packs`` (exemplar cross-pollination Phase 0) is only meaningful
    for the ``llm`` archetype — a heuristic pilot has no prompt to inject into,
    so binding packs to one fails loudly rather than silently recording
    exemplar provenance that nothing consumed.
    """
    match spec.archetype:
        case "llm":
            return _llm_pilot_from_spec(spec, exemplar_packs=exemplar_packs)
        case "human":
            # Interactive pilots are injected by `so play` (pilots_override),
            # never constructed from loadout/battery spec resolution: a spec-
            # resolved HumanPilot would silently block the tick loop on stdin
            # with no prompt surface wired (and a battery would hang headless).
            raise ValueError(
                f"human_pilot_not_spec_constructible: spec {spec.id!r} has archetype "
                f"'human'; interactive pilots run only through `so play`, which "
                f"injects the pilot and its provenance record explicitly"
            )
        case _ if exemplar_packs:
            raise ValueError(
                f"exemplar_packs_on_non_llm_pilot: spec {spec.id!r} has archetype "
                f"{spec.archetype!r}, which has no prompt to inject exemplar packs "
                f"into — exemplar injection is an LLM-pilot config surface"
            )
        case "aggressive":
            return AggressivePilot(spec=spec)
        case "defensive":
            return DefensivePilot(spec=spec)
        case "predictive":
            return PredictivePilot(spec=spec)
        case _:
            # archetype is a Literal, so this is only reachable via a spec that
            # bypassed validation — fail loudly rather than yielding a mech that
            # silently never acts (ReducerPilotTick skips None pilot entries).
            raise ValueError(f"unknown pilot archetype {spec.archetype!r} (spec id: {spec.id!r})")


def _llm_pilot_from_spec(
    spec: ModelSOPilotSpec,
    *,
    exemplar_packs: tuple[ModelSOExemplarPack, ...] = (),
) -> PilotProtocol:
    """Build an LLMPilot from a spec with archetype='llm'.

    Resolves the persona + provider from the spec's categorical params, then
    constructs the appropriate client (stub for offline, openai-compat for real).
    """
    from steel_onslaught.contracts.pilot import ModelSOLlmPilotParams
    from steel_onslaught.llm.pilot import LLMPilot
    from steel_onslaught.llm.schemas import ProtocolLlmClient

    assert isinstance(spec.parameters, ModelSOLlmPilotParams)
    params = spec.parameters
    client: ProtocolLlmClient
    if params.provider == "stub":
        from steel_onslaught.llm.stub import StubLlmClient

        client = StubLlmClient()
    else:
        from steel_onslaught.llm.client_http import client_for_provider

        client = client_for_provider(params.provider)
    return LLMPilot.from_persona_id(
        client=client, persona_id=params.persona, exemplar_packs=exemplar_packs
    )


def _clamp(value: int, magnitude: int) -> int:
    return max(-magnitude, min(magnitude, value))


class MatchRunner:
    """Synchronous tick-loop driver for one two-mech match."""

    def __init__(
        self,
        *,
        match_id: str,
        seed: int,
        loadout_a: ModelSOLoadout,
        loadout_b: ModelSOLoadout,
        bus: EventBus,
        max_ticks: int = 200,
        contracts_data_dir: Path | None = None,
        catalog: MatchContractCatalog | None = None,
        pilot_registry: PilotSpecRegistry | None = None,
        loadout_dir_a: Path | None = None,
        loadout_dir_b: Path | None = None,
        side_a: str = "a",
        side_b: str = "b",
        spawn_a: ModelSOPosition = _SPAWN_A,
        spawn_b: ModelSOPosition = _SPAWN_B,
        facing_a: int = _FACING_A,
        facing_b: int = _FACING_B,
        arena_size: int = ARENA_SIZE_CELLS,
        arena: ModelSOArena | None = None,
        pilots_override: dict[str, PilotProtocol] | None = None,
        pilot_records_override: dict[str, ModelSOResolvedPilotRecord] | None = None,
        exemplar_packs_override: dict[str, tuple[ModelSOExemplarPack, ...]] | None = None,
        experiment_id: str | None = None,
        arm_id: str | None = None,
        cards_enabled: bool = False,
        registers_enabled: bool = False,
        round_length: int = 5,
        card_registry: CardRegistry | None = None,
        deck_registry: DeckRegistry | None = None,
    ) -> None:
        self._match_id = match_id
        # ONEX workflow correlation id — generated once per match, shared across
        # every event the runner emits (the causation-chain root identity).
        self._correlation_id = uuid4()
        self._seed = seed
        self._rng = MatchRng(match_seed=seed)
        self._loadout_a = loadout_a
        self._loadout_b = loadout_b
        self._bus = bus
        self._max_ticks = max_ticks
        self._side_a = side_a
        self._side_b = side_b
        self._facing_a = facing_a
        self._facing_b = facing_b
        # Arena terrain. An explicit arena is the source of truth for spawns,
        # size, and obstacles; without one we synthesize an open-field block
        # from the spawn/size params (back-compat: no obstacles).
        if arena is not None:
            self._spawn_a = arena.spawn_a
            self._spawn_b = arena.spawn_b
            self._arena_size = arena.size
            self._obstacles = arena.obstacle_cells
            self._arena_block = arena.to_block()
        else:
            self._spawn_a = spawn_a
            self._spawn_b = spawn_b
            self._arena_size = arena_size
            self._obstacles = frozenset()
            self._arena_block = ModelSOArenaBlock(
                arena_id="open_field",
                size=arena_size,
                spawn_a=spawn_a,
                spawn_b=spawn_b,
            )
        self._catalog = (
            catalog if catalog is not None else MatchContractCatalog.load(contracts_data_dir)
        )
        self._pilot_registry = (
            pilot_registry
            if pilot_registry is not None
            else PilotSpecRegistry.load(
                contracts_data_dir / "pilots" if contracts_data_dir is not None else None
            )
        )
        self._loadout_dir_a = loadout_dir_a
        self._loadout_dir_b = loadout_dir_b
        # Optional pilot override (e.g. LLM pilots), keyed by mech_id — the
        # clean injection point for non-spec pilots (LLM, experimental). May be
        # PARTIAL: seats absent from the map still resolve from their loadout
        # spec. Callers that inject a spec-derived pilot (the CLI overlay path)
        # supply that seat's provenance via pilot_records_override; seats with
        # no record simply record no provenance (never a fabricated hash).
        self._pilots_override = pilots_override
        self._pilot_records_override = pilot_records_override
        # Exemplar packs per seat (exemplar cross-pollination Phase 0), keyed by
        # mech_id — EXPERIMENT CONFIG, never code: the caller (CLI --exemplar-a/-b,
        # a future battery arm) names pack ids; the runner injects them into the
        # seat's LLM pilot and records their ids + content hashes on the seat's
        # MATCH_STARTED provenance record (replay honesty, design §4.1).
        self._exemplar_packs_override = exemplar_packs_override
        # Optional experiment identity (W-D battery runs) recorded verbatim on
        # MATCH_STARTED; omitted from the payload entirely when unset.
        self._experiment_id = experiment_id
        self._arm_id = arm_id

        # Card system (Phase 1). Opt-in per match: when disabled (the default),
        # no hands are dealt, observations carry an empty hand, and pilots behave
        # exactly as before — so every non-card match (and the proof-of-life
        # suite) is byte-identical. When enabled, the runner drives DealerCompute
        # (pure) and PUBLISHES the HAND_DEALT / CARDS_DISCARDED evidence; the
        # fold folds hands into match state and the pilots become hand-constrained.
        self._cards_enabled = cards_enabled
        # Card system (Phase 2 — programmed registers). A distinct mode: instead
        # of the per-tick decide() loop, the runner drives ROUNDS — every
        # ``round_length`` ticks a plan phase deals a hand, each seat programs its
        # registers (PLAN_COMMITTED), and the execution ticks resolve register k
        # for all seats simultaneously in priority order (REGISTER_RESOLVED).
        # register_count is contract data (deck); round_length is the round
        # cadence (design's canonical R=5, the round STRUCTURE, not a deck field).
        self._registers_enabled = registers_enabled
        if round_length < 1:
            raise ValueError(f"round_length must be >= 1, got {round_length}")
        self._round_length = round_length
        # Both card modes share the deck machinery (dealer + registries).
        if cards_enabled or registers_enabled:
            cards_dir = contracts_data_dir / "cards" if contracts_data_dir is not None else None
            decks_dir = contracts_data_dir / "decks" if contracts_data_dir is not None else None
            self._card_registry: CardRegistry | None = (
                card_registry if card_registry is not None else CardRegistry.load(cards_dir)
            )
            self._deck_registry: DeckRegistry | None = (
                deck_registry if deck_registry is not None else DeckRegistry.load(decks_dir)
            )
            self._deck_registry.validate_against_cards(self._card_registry)
            self._dealer = DealerCompute()
        else:
            self._card_registry = None
            self._deck_registry = None
        # Per-seat card working state (keyed by mech_id): the resolved deck, the
        # side label used for the deal-by-seat RNG, and the live draw/discard
        # piles. The hand itself lives in folded match state (HAND_DEALT), not
        # here — this holds only the piles the ledger events do not carry.
        self._deck_of: dict[str, ModelSODeck] = {}
        self._seat_of: dict[str, str] = {}
        self._mech_of_seat: dict[str, str] = {}
        self._deck_states: dict[str, ModelSODeckState] = {}
        # Register mode (Phase 2) per-seat round state, keyed by mech_id:
        #   _previous_plan   — last round's committed plan (heat-lock repeat-last source)
        #   _redline_streak  — consecutive plan phases the seat opened at redline
        #                      (drives lock_depth; reset the moment heat clears)
        # ``resolved_rounds`` captures every round's reducer contexts + emitted
        # REGISTER_RESOLVED so a real match can be replay-verified at the register
        # layer (verify_register_replay_over_rounds) — the runtime honesty gate.
        self._previous_plan: dict[str, ModelSOPlanCommittedPayload] = {}
        self._redline_streak: dict[str, int] = {}
        self.resolved_rounds: list[ModelSORoundResolution] = []

        # Canonical state fold — the same fold the replay engine uses.
        # Subscribed at construction time so callers can order later
        # subscribers (scoring, leaderboard) AFTER the fold.
        self.fold = MatchStateFold(match_id, self._correlation_id, bus=bus, catalog=self._catalog)
        bus.subscribe(self.fold.handle)

        # Per-tick buffers + MATCH_ENDED bookkeeping.
        self._sensor_buffer: list[ModelSOEventEnvelope] = []
        bus.subscribe(self._sensor_buffer.append, event_types=[SOEventType.SENSOR_OBSERVATION])
        self._intent_buffer: list[ModelSOEventEnvelope] = []
        bus.subscribe(self._intent_buffer.append, event_types=_INTENT_EVENT_TYPES)
        self._match_ended_events: list[ModelSOEventEnvelope] = []
        bus.subscribe(self._match_ended_events.append, event_types=[SOEventType.MATCH_ENDED])

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def run(self) -> ModelSOMatchState:
        """Drive the match to termination; return the final match state."""
        mech_a = self._build_mech(
            self._loadout_a,
            mech_id=f"mech.{self._side_a}.01",
            player_id=f"player.{self._side_a}",
            position=self._spawn_a,
            facing=self._facing_a,
        )
        mech_b = self._build_mech(
            self._loadout_b,
            mech_id=f"mech.{self._side_b}.01",
            player_id=f"player.{self._side_b}",
            position=self._spawn_b,
            facing=self._facing_b,
        )
        mechs = (mech_a, mech_b)
        # Per-seat pilot resolution with PARTIAL override support: an overridden
        # seat takes the injected pilot (plus its caller-supplied provenance
        # record, if any); every other seat resolves from its loadout spec and
        # records runner-computed provenance (resolved spec content hash) so
        # MATCH_STARTED pins the exact contract each seat ran (§5 of the
        # frontier-provider-matrix design).
        pilots: dict[str, PilotProtocol] = {}
        pilot_records: list[ModelSOResolvedPilotRecord] = []
        overrides = self._pilots_override if self._pilots_override is not None else {}
        records_override = (
            self._pilot_records_override if self._pilot_records_override is not None else {}
        )
        exemplar_override = (
            self._exemplar_packs_override if self._exemplar_packs_override is not None else {}
        )
        known_mech_ids = {mech_a.mech_id, mech_b.mech_id}
        unknown_exemplar_seats = sorted(set(exemplar_override) - known_mech_ids)
        if unknown_exemplar_seats:
            raise ValueError(
                f"unknown_exemplar_seat: exemplar_packs_override names mech_ids "
                f"{unknown_exemplar_seats} but this match's seats are "
                f"{sorted(known_mech_ids)} — a typo here would silently drop the "
                f"exemplar injection"
            )

        # Deferred import (mirrors the bind_bus site below): the LLM stack is
        # only needed when a seat is LLM-bound.
        from steel_onslaught.llm.pilot import LLMPilot

        for mech, loadout, loadout_dir in (
            (mech_a, self._loadout_a, self._loadout_dir_a),
            (mech_b, self._loadout_b, self._loadout_dir_b),
        ):
            seat_packs = exemplar_override.get(mech.mech_id, ())
            applied_packs = tuple(applied_exemplar_record(pack) for pack in seat_packs)
            injected = overrides.get(mech.mech_id)
            if injected is not None:
                pilots[mech.mech_id] = injected
                injected_record = records_override.get(mech.mech_id)
                if seat_packs:
                    # Replay honesty: exemplar packs must be RECORDED (on the
                    # seat's provenance record) and CARRIED (bound into the
                    # injected LLM pilot's prompt) — both, or the match refuses
                    # to start. Never record packs nothing consumed, never
                    # inject packs the ledger would not record.
                    if not isinstance(injected, LLMPilot):
                        raise ValueError(
                            f"exemplar_packs_on_non_llm_pilot: seat {mech.mech_id!r} "
                            f"has exemplar packs but its injected pilot "
                            f"({type(injected).__name__}) has no prompt to carry them"
                        )
                    expected_ids = tuple(pack.pack_id for pack in seat_packs)
                    if injected.exemplar_pack_ids != expected_ids:
                        raise ValueError(
                            f"exemplar_binding_mismatch: seat {mech.mech_id!r} override "
                            f"declares packs {list(expected_ids)} but the injected "
                            f"pilot carries {list(injected.exemplar_pack_ids)} — "
                            f"construct the pilot with the same packs named in "
                            f"exemplar_packs_override"
                        )
                    if injected_record is None:
                        raise ValueError(
                            f"exemplar_packs_unrecordable: seat {mech.mech_id!r} has "
                            f"exemplar packs but no pilot_records_override entry — "
                            f"without a resolved pilot record MATCH_STARTED cannot "
                            f"record the pack provenance (replay honesty)"
                        )
                    injected_record = injected_record.model_copy(
                        update={"exemplar_packs": applied_packs}
                    )
                if injected_record is not None:
                    pilot_records.append(injected_record)
                continue
            spec = self._pilot_registry.resolve(loadout, base_dir=loadout_dir)
            pilots[mech.mech_id] = pilot_from_spec(spec, exemplar_packs=seat_packs)
            pilot_records.append(
                ModelSOResolvedPilotRecord(
                    mech_id=mech.mech_id,
                    pilot_spec_id=spec.id,
                    pilot_spec_hash=spec_content_hash(spec),
                    overlays=(),
                    exemplar_packs=applied_packs,
                )
            )

        # Wire every LLM pilot's calls to the match bus so LLM_COMPLETION_REQUESTED
        # / _RESOLVED evidence is published into the ledger (D5). Covers both the
        # spec-resolved and the caller-injected (pilots_override) construction
        # paths — a bare LLMPilot publishes nothing until bound.

        for pilot in pilots.values():
            if isinstance(pilot, LLMPilot):
                pilot.bind_bus(
                    emit=self._bus.publish,
                    match_id=self._match_id,
                    correlation_id=self._correlation_id,
                )

        started_payload: dict[str, Any] = {
            "seed": self._seed,
            "max_ticks": self._max_ticks,
            "mechs": [mech.model_dump(mode="json") for mech in mechs],
            "arena": self._arena_block.model_dump(mode="json"),
        }
        # Optional provenance/experiment fields are OMITTED (not null) when
        # absent, so non-provenance payloads keep the pre-W-C byte shape and
        # pre-W-C ledgers keep folding (the payload model defaults them).
        if pilot_records:
            started_payload["pilots"] = [record.model_dump(mode="json") for record in pilot_records]
        if self._experiment_id is not None:
            started_payload["experiment_id"] = self._experiment_id
        if self._arm_id is not None:
            started_payload["arm_id"] = self._arm_id
        self._bus.publish(
            self._make_match_event(SOEventType.MATCH_STARTED, tick=0, payload=started_payload)
        )

        # Card system (Phase 2 — programmed registers): a distinct round-based
        # loop. Dispatched here so it shares the exact setup (mechs, pilots, LLM
        # bus binding, MATCH_STARTED provenance) with every other match.
        if self._registers_enabled:
            return self._run_register_rounds(mech_a, mech_b, pilots)

        # Card system (Phase 1): deal each seat its opening hand at spawn, BY
        # SEAT (side-swap symmetry). Emitted AFTER MATCH_STARTED so the fold has
        # the roster, and BEFORE the first tick so the pilot's first observation
        # already carries its hand.
        if self._cards_enabled:
            self._deal_opening_hands(mech_a, mech_b)

        while self.fold.state.status is SOMatchStatus.RUNNING:
            next_tick = self.fold.state.tick + 1
            self._sensor_buffer.clear()
            self._intent_buffer.clear()

            tick_event = self._make_match_event(SOEventType.MATCH_TICK, tick=next_tick, payload={})
            self._bus.publish(tick_event)
            if self.fold.state.status is not SOMatchStatus.RUNNING:
                break  # terminal tick (max_ticks bound or failure-cascade kill)

            ReducerSensors(
                self._match_id,
                self.fold.state,
                self._catalog.sensors,
                emit=self._bus.publish,
                correlation_id=self._correlation_id,
                obstacles=self._obstacles,
            ).apply(tick_event)

            pilot_tick = ReducerPilotTick(
                self._match_id,
                self.fold.state,
                pilots,
                sensor_events=list(self._sensor_buffer),
                emit=self._bus.publish,
                weapon_specs=self._catalog.weapons,
                correlation_id=self._correlation_id,
                obstacles=self._obstacles,
                arena_size=self._arena_size,
                card_registry=self._card_registry,
            )
            pilot_tick.apply(tick_event)
            # Card system (Phase 1): each pilot that played a card discards it and
            # draws a seeded refill; the resulting HAND_DEALT feeds the next tick's
            # observation. Done before intent resolution — it does not touch the
            # already-emitted intents this tick resolves.
            if self._cards_enabled:
                self._process_card_plays(pilot_tick.card_plays, next_tick)

            # Resolve intents in initiative order. Initiative is a real combat
            # mechanic (match/initiative.py): lighter chassis and well-managed
            # boilers act first; overloaded/redline boilers act late. This
            # replaces a fixed insertion order, which gave a systematic
            # first-actor disadvantage in same-tick kill exchanges and broke
            # the side-swap symmetry the learning loop relies on. Ties break
            # by a seeded RNG sub-seed so equal-initiative mechs don't get a
            # fixed ordering across the match.
            ordered_mechs = order_by_initiative(
                list(self.fold.state.living_mechs()), rng=self._rng, tick=next_tick
            )
            initiative_order = {mech.mech_id: i for i, mech in enumerate(ordered_mechs)}
            intents = sorted(
                self._intent_buffer, key=lambda e: initiative_order.get(e.subject.mech_id, 0)
            )
            for intent in intents:
                if self.fold.state.status is not SOMatchStatus.RUNNING:
                    break  # an earlier resolution ended the match
                self._resolve_intent(intent)

        # Decisive endings terminate via VICTORY_DECLARED; the plan requires a
        # final MATCH_ENDED re-statement as well (the lifecycle reducer emits
        # it itself only on the max_ticks draw path).
        final = self.fold.state
        if not self._match_ended_events and final.end_reason is not None:
            self._bus.publish(
                self._make_match_event(
                    SOEventType.MATCH_ENDED,
                    tick=final.tick,
                    payload={"reason": final.end_reason.value, "winner_id": final.winner_id},
                )
            )
        return self.fold.state

    # ------------------------------------------------------------------
    # Intent resolution (live-only; canonical truth is the emitted events)
    # ------------------------------------------------------------------

    def _resolve_intent(self, intent: ModelSOEventEnvelope) -> None:
        state = self.fold.state
        mech = state.mech_states.get(intent.subject.mech_id)
        if mech is None or not mech.alive or not mech.pilot_alive:
            return  # the mech died earlier this tick — its intent is void
        match intent.event_type:
            case SOEventType.MOVE_INTENT:
                self._resolve_move(intent, state, mech)
            case SOEventType.WEAPON_FIRE_INTENT:
                self._resolve_weapon_fire(intent, state, mech)
            case SOEventType.MODE_SWITCH_INTENT:
                self._resolve_mode_switch(intent, state, mech)
            case _:
                pass  # VENT_INTENT: ambient venting only (boiler vents per tick)

    def _living_opponent(
        self, state: ModelSOMatchState, mech: ModelSOMechRuntimeState
    ) -> ModelSOMechRuntimeState | None:
        for other in state.living_mechs():
            if other.player_id != mech.player_id:
                return other
        return None

    def _resolve_move(
        self,
        intent: ModelSOEventEnvelope,
        state: ModelSOMatchState,
        mech: ModelSOMechRuntimeState,
    ) -> None:
        direction = str(intent.payload.get("direction", ""))
        if direction not in {"toward_enemy", "defensive"}:
            # A MOVE_INTENT always originates from a pilot's MOVE/DISENGAGE
            # decision, which must name a recognized direction. Failing loud
            # here (rather than silently holding position) surfaces pilot
            # contract violations — the same discipline as the scoring gate.
            raise ReducerError(
                f"MOVE_INTENT for mech {mech.mech_id!r} at tick {state.tick} carries "
                f"unknown/missing direction {direction!r}; expected 'toward_enemy' or 'defensive'"
            )
        enemy = self._living_opponent(state, mech)
        if enemy is None:
            return

        budget = min(effective_speed(mech), mech.boiler.pressure_current)
        if budget <= 0:
            return

        from_pos = mech.position
        if direction == "toward_enemy":
            distance = chebyshev(from_pos, enemy.position)
            step = min(budget, max(0, distance - 1))  # never enter the enemy's cell
            dx = _clamp(enemy.position.x - from_pos.x, step)
            dy = _clamp(enemy.position.y - from_pos.y, step)
        else:  # defensive: open distance from the enemy
            step = budget
            dx = _clamp(from_pos.x - enemy.position.x, step)
            dy = _clamp(from_pos.y - enemy.position.y, step)

        intended = ModelSOPosition(
            x=min(max(from_pos.x + dx, 0), self._arena_size - 1),
            y=min(max(from_pos.y + dy, 0), self._arena_size - 1),
        )
        # Walk the Chebyshev path toward the intended cell within the budget.
        # Cover cells are ENTERABLE at the clamber surcharge (terrain Rev 2) —
        # no sidestep routing, no hard stop: a mech that wants through cover
        # commits to going through it at a cost. With no obstacles every cell
        # costs 1, so the walk reaches ``intended`` unchanged (open-field
        # parity with the pre-terrain runner).
        to_pos, cost = self._walk_within_budget(from_pos, intended, budget)
        if chebyshev(from_pos, to_pos) == 0:
            # Pinned against the arena edge, already adjacent, or this tick's
            # budget cannot afford the clamber into the cover cell dead ahead
            # (pressure regen makes the same step affordable on a later tick).
            return

        self._bus.publish(
            self._make_subject_event(
                SOEventType.MOVEMENT_RESOLVED,
                tick=state.tick,
                mech=mech,
                payload={
                    "from": {"x": from_pos.x, "y": from_pos.y},
                    "to": {"x": to_pos.x, "y": to_pos.y},
                    "ticks_consumed": 1,
                    "pressure_consumed": cost,
                },
                caused_by_intent=intent,
            )
        )

    def _walk_within_budget(
        self, from_pos: ModelSOPosition, intended: ModelSOPosition, budget: int
    ) -> tuple[ModelSOPosition, int]:
        """Longest affordable prefix of the Chebyshev path to *intended*.

        Each step costs 1 movement point, +``CLAMBER_COST_PER_COVER_CELL`` when
        the entered cell is cover. Stops before the first step that would
        exceed *budget* (which already folds speed AND pressure). Returns the
        final cell and the accumulated cost — exactly what the movement
        reducer's ``pressure_cost_mismatch``/``speed_exceeded`` invariants
        recompute from the ledger.
        """
        last = from_pos
        cost = 0
        for cx, cy in chebyshev_line(from_pos.x, from_pos.y, intended.x, intended.y):
            step_cost = 1
            if (cx, cy) in self._obstacles:
                step_cost += CLAMBER_COST_PER_COVER_CELL
            if cost + step_cost > budget:
                break
            cost += step_cost
            last = ModelSOPosition(x=cx, y=cy)
        return last, cost

    def _resolve_weapon_fire(
        self,
        intent: ModelSOEventEnvelope,
        state: ModelSOMatchState,
        mech: ModelSOMechRuntimeState,
    ) -> None:
        weapon_id = str(intent.payload.get("weapon_id", ""))
        spec = self._catalog.weapons.get(weapon_id)
        if spec is None:
            return

        target_param = intent.payload.get("target_mech_id")
        target = (
            state.mech_states.get(str(target_param))
            if target_param is not None
            else self._living_opponent(state, mech)
        )
        if target is None:
            return

        distance = chebyshev(mech.position, target.position)
        try:
            validate_weapon_fire_intent(
                weapon_id=weapon_id,
                pressure_cost=spec.pressure_cost,
                current_pressure=mech.boiler.pressure_current,
                weapon_cooldown=mech.weapon_cooldowns.get(weapon_id, 0),
                distance=distance,
                weapon_range=spec.range,
                target_alive=target.alive and target.pilot_alive,
            )
        except ReducerError:
            return  # rejected: PILOT_DECISION_MADE already records the attempt

        # Graduated cover (terrain Rev 2): cover cells between shooter and
        # target — plus the target's own cell when it stands IN cover —
        # degrade the shot, folded into the normal probability roll exactly
        # like the range and lock-confidence penalties. The retired pre-Rev2
        # behavior (BLOCKED_BY_TERRAIN 0.0-probability auto-miss) is gone:
        # there is one resolution path for every shot.
        cover_cells = cover_cells_for_attack(mech.position, target.position, self._obstacles)
        cover_penalty = resolve_cover_penalty(cover_cells)

        curve = [(point.range, point.hit_probability) for point in spec.accuracy_curve]
        base_accuracy = interpolate_accuracy(curve, distance)
        lock_confidence = max(
            (
                float(observation.payload["confidence"])
                for observation in self._sensor_buffer
                if observation.subject.mech_id == mech.mech_id
                and str(observation.payload.get("enemy_mech_id")) == target.mech_id
            ),
            default=0.0,
        )
        # Movement-since-last-fire accuracy bonus (W-R2 follow-up): rewards a
        # shooter that repositioned since its own last shot over one that
        # stood still and traded point-blank shots every tick — the lever the
        # W-R rebalance flagged but could not land (needed this call site,
        # which was mid-flight from the parallel card-register lane).
        movement_bonus = MOVEMENT_SINCE_FIRE_BONUS if mech.moved_since_last_fire else 0.0
        hit_probability = resolve_hit_probability(
            base_accuracy,
            lock_confidence,
            target.evasion,
            mech.accuracy_penalty_next_fire,
            cover_penalty,
            movement_bonus,
        )
        hit = roll_hit(
            rng=self._rng,
            tick=state.tick,
            mech_id=mech.mech_id,
            hit_probability=hit_probability,
        )

        self._publish_weapon_fired(
            intent=intent,
            state=state,
            mech=mech,
            payload=ModelSOWeaponFiredPayload(
                weapon_id=weapon_id,
                target_id=target.mech_id,
                hit_probability=hit_probability,
                pressure_cost=spec.pressure_cost,
                heat_generated=spec.heat_generated,
                cover_penalty=cover_penalty,
                movement_bonus=movement_bonus,
            ),
        )
        if not hit:
            return

        # --- Damage chain (Task 25) ---------------------------------------
        damage_type = spec.damage_type
        effectiveness = spec.target_class_effectiveness.get(target.chassis_class, 1.0)
        damage_raw = int(spec.damage * effectiveness)
        armor_reduction = compute_armor_reduction(
            damage_raw=damage_raw,
            armor_value=target.armor_value,
            weapon_damage_type=damage_type,
        )
        absorbed = armor_reduction.absorbed
        vulnerability = self._catalog.chassis[target.chassis_id].penalties.heat_weapon_vulnerability
        effective = compute_effective_damage_after_vulnerability(
            damage_after_armor=damage_raw - absorbed,
            weapon_damage_type=damage_type,
            heat_weapon_vulnerability=vulnerability,
        )

        self._bus.publish(
            self._make_subject_event(
                SOEventType.HIT_RESOLVED,
                tick=state.tick,
                mech=mech,
                payload={
                    "attacker_id": mech.mech_id,
                    "defender_id": target.mech_id,
                    "result": {"hit": True, "damage_after_armor": effective},
                },
            )
        )
        self._bus.publish(
            self._make_subject_event(
                SOEventType.ARMOR_ABSORBED,
                tick=state.tick,
                mech=target,
                payload={
                    "target_id": target.mech_id,
                    "absorbed_amount": absorbed,
                    # Post-hit armor value; the fold degrades armor_value to this.
                    "armor_after": armor_reduction.armor_after,
                },
            )
        )
        # Re-read the target post-WEAPON_FIRED fold (its hp is unchanged by the
        # firing, but the fold is the single source of truth).
        target_now = self.fold.state.mech_states[target.mech_id]
        hp_after = max(0, target_now.hp - effective)
        self._bus.publish(
            self._make_subject_event(
                SOEventType.DAMAGE_APPLIED,
                tick=state.tick,
                mech=target,
                payload={
                    "target_id": target.mech_id,
                    "damage": effective,
                    "cause": "weapon_hit",
                    "hp_after": hp_after,
                    "source_mech_id": mech.mech_id,
                },
            )
        )
        if hp_after == 0:
            self._bus.publish(
                self._make_subject_event(
                    SOEventType.MECH_DESTROYED,
                    tick=state.tick,
                    mech=target,
                    payload={"cause": "weapon_damage", "source_mech_id": mech.mech_id},
                )
            )

    def _publish_weapon_fired(
        self,
        *,
        intent: ModelSOEventEnvelope,
        state: ModelSOMatchState,
        mech: ModelSOMechRuntimeState,
        payload: ModelSOWeaponFiredPayload,
    ) -> None:
        """Emit WEAPON_FIRED from the typed payload (single construction site)."""
        self._bus.publish(
            self._make_subject_event(
                SOEventType.WEAPON_FIRED,
                tick=state.tick,
                mech=mech,
                payload=payload.model_dump(mode="json"),
                caused_by_intent=intent,
            )
        )

    def _resolve_mode_switch(
        self,
        intent: ModelSOEventEnvelope,
        state: ModelSOMatchState,
        mech: ModelSOMechRuntimeState,
    ) -> None:
        to_mode = str(intent.payload.get("target_mode", ""))
        if mech.transition_ticks_remaining > 0:
            return  # already mid-transition
        transition = self._catalog.transitions.get((mech.current_mode, to_mode))
        if transition is None:
            return  # unknown directed pair
        if not validate_mode_switch(mech, transition, mech.current_mode, state.tick):
            return  # silent drop — PILOT_DECISION_MADE records the attempt
        self._bus.publish(
            build_mode_transition_started_event(
                match_id=self._match_id,
                correlation_id=self._correlation_id,
                causation_id=intent.envelope.message_id,
                tick=state.tick,
                mech=mech,
                transition=transition,
            )
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _build_mech(
        self,
        loadout: ModelSOLoadout,
        *,
        mech_id: str,
        player_id: str,
        position: ModelSOPosition,
        facing: int,
    ) -> ModelSOMechRuntimeState:
        chassis = self._catalog.chassis[loadout.chassis_id]
        boiler_spec = self._catalog.boilers[loadout.boiler_id]
        boiler = ModelSOBoilerState(
            match_id=self._match_id,
            mech_id=mech_id,
            tick=0,
            # Start at half pressure: regeneration is observable from tick 1.
            pressure_current=boiler_spec.pressure_capacity // 2,
            pressure_maximum=boiler_spec.pressure_capacity,
            regeneration_per_tick=boiler_spec.regen_per_tick,
            heat_current=0,
            heat_redline_threshold=boiler_spec.redline_threshold,
            heat_rupture_threshold=boiler_spec.rupture_threshold,
            heat_vent_rate=boiler_spec.vent_rate,
            status_redline=False,
            status_rupture_warning=False,
            status_disabled=False,
            status_ruptured=False,
            modifier_heat_weapon_pressure=1.0,
            modifier_venting_penalty=0.0,
            modifier_mode_switch_heat_delta=0,
        )
        return ModelSOMechRuntimeState(
            mech_id=mech_id,
            player_id=player_id,
            loadout_id=loadout.id,
            pilot_id=loadout.pilot_id,
            chassis_id=chassis.id,
            chassis_class=chassis.chassis_class,
            sensor_ids=tuple(loadout.modules.sensors),
            gizmo_ids=tuple(loadout.modules.gizmos),
            base_speed=chassis.constraints.base_speed,
            position=position,
            facing=facing,
            speed=chassis.constraints.base_speed,
            hp=chassis.constraints.base_hp,
            hp_max=chassis.constraints.base_hp,
            armor_value=chassis.constraints.base_armor,
            armor_max=chassis.constraints.base_armor,
            current_mode=_INITIAL_MODE,
            weapon_cooldowns={weapon_id: 0 for weapon_id in loadout.modules.weapons},
            boiler=boiler,
        )

    def _make_match_event(
        self, event_type: SOEventType, *, tick: int, payload: dict[str, Any]
    ) -> ModelSOEventEnvelope:
        return make_event(
            match_id=self._match_id,
            tick=tick,
            sequence_in_tick=0,  # bus re-stamps
            event_type=event_type,
            producer_node=_PRODUCER_NODE,
            subject=_MATCH_SUBJECT,
            payload=payload,
            # Match-scoped correlation id, shared across all events of this match
            # (the ONEX workflow identity). Root events (MATCH_STARTED) carry no
            # causation_id; subsequent events chain off it where applicable.
            correlation_id=self._correlation_id,
        )

    def _make_subject_event(
        self,
        event_type: SOEventType,
        *,
        tick: int,
        mech: ModelSOMechRuntimeState,
        payload: dict[str, Any],
        caused_by_intent: ModelSOEventEnvelope | None = None,
    ) -> ModelSOEventEnvelope:
        """Build a mech-scoped event; optionally chains causation off an intent.

        When *caused_by_intent* is set (a resolved event produced from a pilot
        intent), the new event's causation_id links to that intent's
        message_id — the ONEX causation chain that lets a downstream consumer
        trace WEAPON_FIRED back to the WEAPON_FIRE_INTENT that triggered it.
        """
        if caused_by_intent is not None:
            return caused_by(  # the ONEX child-envelope factory
                caused_by_intent,
                match_id=self._match_id,
                tick=tick,
                sequence_in_tick=0,  # bus re-stamps
                event_type=event_type,
                producer_node=_PRODUCER_NODE,
                subject=ModelSOEventSubject(mech_id=mech.mech_id, player_id=mech.player_id),
                payload=payload,
            )
        return make_event(
            match_id=self._match_id,
            tick=tick,
            sequence_in_tick=0,  # bus re-stamps
            event_type=event_type,
            producer_node=_PRODUCER_NODE,
            subject=ModelSOEventSubject(mech_id=mech.mech_id, player_id=mech.player_id),
            payload=payload,
            correlation_id=self._correlation_id,
        )

    # ------------------------------------------------------------------
    # Card dealing (Phase 1) — the runner publishes; DealerCompute is pure
    # ------------------------------------------------------------------

    def _deal_opening_hands(
        self, mech_a: ModelSOMechRuntimeState, mech_b: ModelSOMechRuntimeState
    ) -> None:
        """Resolve each seat's deck and deal + publish its opening hand (tick 0).

        Deals are keyed BY SEAT (the side label), not by pilot, so the
        evaluator's side-swap batteries stay symmetric. ``DealerCompute`` is
        pure (seeded); this method is the effect boundary that publishes the
        HAND_DEALT evidence.
        """
        assert self._deck_registry is not None  # cards_enabled invariant
        for mech, loadout, seat in (
            (mech_a, self._loadout_a, self._side_a),
            (mech_b, self._loadout_b, self._side_b),
        ):
            deck = self._deck_registry.resolve(loadout)
            self._deck_of[mech.mech_id] = deck
            self._seat_of[mech.mech_id] = seat
            result = self._dealer.spawn_deal_for_seat(deck=deck, match_rng=self._rng, seat=seat)
            self._deck_states[mech.mech_id] = result.state
            self._publish_card_event(
                SOEventType.HAND_DEALT,
                tick=self.fold.state.tick,
                mech_id=mech.mech_id,
                player_id=mech.player_id,
                payload=ModelSOHandDealtPayload(
                    seat=seat,
                    deck_id=deck.id,
                    card_ids=result.hand,
                    hand_size=deck.hand_size,
                    deck_remaining=len(result.state.draw_pile),
                    reshuffled=result.reshuffled,
                ).model_dump(mode="json"),
            )

    def _process_card_plays(self, plays: list[tuple[str, str, str]], tick: int) -> None:
        """Discard each played card and draw a seeded refill (per-tick lifecycle).

        For every ``(mech_id, player_id, card_id)`` the pilot played this tick:
        publish CARDS_DISCARDED for the played card, move it to the discard pile,
        draw one seeded replacement via ``DealerCompute`` (which reshuffles the
        discard pile back in when the draw pile empties), and publish the new
        full hand as HAND_DEALT. REMAIN plays no card, so a held seat keeps its
        hand untouched — |hand| stays at the deck's ``hand_size``.
        """
        for mech_id, player_id, card_id in plays:
            seat = self._seat_of[mech_id]
            deck = self._deck_of[mech_id]
            old_hand = self.fold.state.hands.get(mech_id, ())

            self._publish_card_event(
                SOEventType.CARDS_DISCARDED,
                tick=tick,
                mech_id=mech_id,
                player_id=player_id,
                payload=ModelSOCardsDiscardedPayload(
                    seat=seat, card_ids=(card_id,), reason="played"
                ).model_dump(mode="json"),
            )

            state = self._deck_states[mech_id]
            state_with_discard = ModelSODeckState(
                draw_pile=state.draw_pile, discard_pile=(*state.discard_pile, card_id)
            )
            result = self._dealer.deal_hand_for_seat(
                deck=deck,
                state=state_with_discard,
                match_rng=self._rng,
                tick=tick,
                seat=seat,
                count=1,
            )
            self._deck_states[mech_id] = result.state
            new_hand = _remove_first(old_hand, card_id) + result.hand

            self._publish_card_event(
                SOEventType.HAND_DEALT,
                tick=tick,
                mech_id=mech_id,
                player_id=player_id,
                payload=ModelSOHandDealtPayload(
                    seat=seat,
                    deck_id=deck.id,
                    card_ids=new_hand,
                    hand_size=deck.hand_size,
                    deck_remaining=len(result.state.draw_pile),
                    reshuffled=result.reshuffled,
                ).model_dump(mode="json"),
            )

    def _publish_card_event(
        self,
        event_type: SOEventType,
        *,
        tick: int,
        mech_id: str,
        player_id: str,
        payload: dict[str, Any],
    ) -> None:
        """Publish a mech-subject card event (HAND_DEALT / CARDS_DISCARDED)."""
        self._bus.publish(
            make_event(
                match_id=self._match_id,
                tick=tick,
                sequence_in_tick=0,  # bus re-stamps
                event_type=event_type,
                producer_node=_PRODUCER_NODE,
                subject=ModelSOEventSubject(mech_id=mech_id, player_id=player_id),
                payload=payload,
                correlation_id=self._correlation_id,
            )
        )

    # ------------------------------------------------------------------
    # Register mode (Phase 2) — round-based plan phase + priority execution
    # ------------------------------------------------------------------

    def _run_register_rounds(
        self,
        mech_a: ModelSOMechRuntimeState,
        mech_b: ModelSOMechRuntimeState,
        pilots: dict[str, PilotProtocol],
    ) -> ModelSOMatchState:
        """Drive a Phase-2 register match: plan phases + priority-ordered execution.

        Round structure (design, Phase 2): every ``round_length`` ticks a PLAN
        PHASE deals a fresh hand and each living seat programs its FREE registers
        (``PLAN_COMMITTED``). The following execution ticks resolve register ``k``
        for ALL seats simultaneously in priority order (``REGISTER_RESOLVED``),
        translating each resolved card into the same intent path a Phase-1
        decision takes. ``register_count`` is contract data (the deck);
        ``self._round_length`` is the round cadence (design's canonical R).

        The scheduling helpers (:func:`is_plan_phase`, :func:`register_index_for_tick`)
        drive the loop directly, so a plan commits at each round boundary and its
        register 0 resolves on the very next tick.
        """
        assert self._card_registry is not None and self._deck_registry is not None
        cards = self._card_registry
        # Resolve each seat's deck + open its draw pile (deals are BY SEAT).
        for mech, loadout, seat in (
            (mech_a, self._loadout_a, self._side_a),
            (mech_b, self._loadout_b, self._side_b),
        ):
            deck = self._deck_registry.resolve(loadout)
            if deck.register_count > deck.hand_size:
                raise ValueError(
                    f"deck {deck.id!r} register_count ({deck.register_count}) exceeds hand_size "
                    f"({deck.hand_size}); a Phase-2 deck must deal at least as many cards as it "
                    "programs so every free register gets a card"
                )
            self._deck_of[mech.mech_id] = deck
            self._seat_of[mech.mech_id] = seat
            self._mech_of_seat[seat] = mech.mech_id
            self._deck_states[mech.mech_id] = self._dealer.open_deck_for_seat(
                deck=deck, match_rng=self._rng, tick=0, seat=seat
            )
            self._redline_streak[mech.mech_id] = 0

        round_index = 0
        # This round's resolution, regenerated at each plan phase:
        # register index -> the priority-ordered REGISTER_RESOLVED payloads.
        current: dict[int, tuple[ModelSORegisterResolvedPayload, ...]] = {}
        while self.fold.state.status is SOMatchStatus.RUNNING:
            tick = self.fold.state.tick
            if is_plan_phase(tick, self._round_length):
                current = self._plan_round(round_index, tick, pilots, cards)
                round_index += 1

            next_tick = tick + 1
            self._sensor_buffer.clear()
            self._intent_buffer.clear()
            tick_event = self._make_match_event(SOEventType.MATCH_TICK, tick=next_tick, payload={})
            self._bus.publish(tick_event)
            if self.fold.state.status is not SOMatchStatus.RUNNING:
                break  # terminal tick (max_ticks bound or failure-cascade kill)
            ReducerSensors(
                self._match_id,
                self.fold.state,
                self._catalog.sensors,
                emit=self._bus.publish,
                correlation_id=self._correlation_id,
                obstacles=self._obstacles,
            ).apply(tick_event)
            index = register_index_for_tick(tick, self._round_length)
            self._execute_register(index, current.get(index, ()))

        final = self.fold.state
        if not self._match_ended_events and final.end_reason is not None:
            self._bus.publish(
                self._make_match_event(
                    SOEventType.MATCH_ENDED,
                    tick=final.tick,
                    payload={"reason": final.end_reason.value, "winner_id": final.winner_id},
                )
            )
        return self.fold.state

    def _plan_round(
        self,
        round_index: int,
        tick: int,
        pilots: dict[str, PilotProtocol],
        cards: CardRegistry,
    ) -> dict[int, tuple[ModelSORegisterResolvedPayload, ...]]:
        """Run one plan phase: deal, program, emit PLAN_COMMITTED, resolve the round.

        Returns the round's resolution bucketed by register index (each bucket in
        priority order). Also captures the reducer contexts + resolution into
        ``self.resolved_rounds`` so the whole match can be replay-verified at the
        register layer (:func:`verify_register_replay_over_rounds`).
        """
        # Stable seat order (by mech_id) so context construction is deterministic.
        living = sorted(self.fold.state.living_mechs(), key=lambda m: m.mech_id)
        # 1. Deal a fresh hand to every living seat (discarding the prior hand).
        for mech in living:
            self._deal_register_hand(mech, tick, round_index)
        # 2. Program each seat's free registers over its freshly dealt hand.
        contexts: list[ModelSOSeatResolutionContext] = []
        for mech in living:
            seat = self._seat_of[mech.mech_id]
            deck = self._deck_of[mech.mech_id]
            hand = tuple(cards.require(cid) for cid in self.fold.state.hands.get(mech.mech_id, ()))
            observation = build_observation(
                mech,
                self.fold.state,
                list(self._sensor_buffer),
                self._catalog.weapons,
                self._obstacles,
                self._arena_size,
                hand,
            )
            # Heat-lock: sustained redline locks the LAST registers (floor of one
            # free). The streak advances every plan phase the seat opens hot and
            # resets the moment heat clears — a deterministic, replay-derivable
            # lock_depth.
            streak = self._redline_streak.get(mech.mech_id, 0)
            streak = streak + 1 if mech.boiler.status_redline else 0
            self._redline_streak[mech.mech_id] = streak
            register_count = deck.register_count
            free_indices = free_register_indices(register_count, streak)
            plan = program_for_seat(
                pilots[mech.mech_id], observation, seat=seat, free_indices=free_indices
            )
            self._bus.publish(
                build_plan_committed_event(
                    match_id=self._match_id,
                    correlation_id=self._correlation_id,
                    tick=tick,
                    mech_id=mech.mech_id,
                    player_id=mech.player_id,
                    payload=plan,
                )
            )
            contexts.append(
                ModelSOSeatResolutionContext(
                    seat=seat,
                    register_count=register_count,
                    initiative=seat_initiative(self._catalog.chassis[mech.chassis_id], mech.boiler),
                    lock_depth=streak,
                    plan=plan,
                    previous_plan=self._previous_plan.get(mech.mech_id),
                )
            )
            self._previous_plan[mech.mech_id] = plan
        # 3. Resolve the whole round (pure reducer) + capture for replay honesty.
        contexts_t = tuple(contexts)
        resolved = resolve_round(contexts_t, self._round_length, cards)
        self.resolved_rounds.append(
            ModelSORoundResolution(
                round_index=round_index,
                round_length=self._round_length,
                contexts=contexts_t,
                resolved=resolved,
            )
        )
        # 4. Bucket by register index (each bucket already in priority order).
        return {
            index: tuple(r for r in resolved if r.register_index == index)
            for index in range(self._round_length)
        }

    def _deal_register_hand(
        self, mech: ModelSOMechRuntimeState, tick: int, round_index: int
    ) -> None:
        """Deal a fresh register-round hand for one seat (discard prior hand first).

        Round 0 draws from the freshly opened deck; later rounds discard the
        seat's previous hand (``CARDS_DISCARDED`` reason ``end_of_round``) into the
        discard pile, then draw ``deck.hand_size`` — the seeded dealer reshuffles
        the discard back in when the draw pile empties.
        """
        seat = self._seat_of[mech.mech_id]
        deck = self._deck_of[mech.mech_id]
        state = self._deck_states[mech.mech_id]
        if round_index > 0:
            prev_hand = self.fold.state.hands.get(mech.mech_id, ())
            if prev_hand:
                self._publish_card_event(
                    SOEventType.CARDS_DISCARDED,
                    tick=tick,
                    mech_id=mech.mech_id,
                    player_id=mech.player_id,
                    payload=ModelSOCardsDiscardedPayload(
                        seat=seat, card_ids=prev_hand, reason="end_of_round"
                    ).model_dump(mode="json"),
                )
                state = ModelSODeckState(
                    draw_pile=state.draw_pile, discard_pile=(*state.discard_pile, *prev_hand)
                )
        result = self._dealer.deal_hand_for_seat(
            deck=deck,
            state=state,
            match_rng=self._rng,
            tick=tick,
            seat=seat,
            count=deck.hand_size,
        )
        self._deck_states[mech.mech_id] = result.state
        self._publish_card_event(
            SOEventType.HAND_DEALT,
            tick=tick,
            mech_id=mech.mech_id,
            player_id=mech.player_id,
            payload=ModelSOHandDealtPayload(
                seat=seat,
                deck_id=deck.id,
                card_ids=result.hand,
                hand_size=deck.hand_size,
                deck_remaining=len(result.state.draw_pile),
                reshuffled=result.reshuffled,
            ).model_dump(mode="json"),
        )

    def _execute_register(
        self,
        index: int,
        resolved_for_index: tuple[ModelSORegisterResolvedPayload, ...],
    ) -> None:
        """Emit + apply one register's resolution for all seats, in priority order.

        ``resolved_for_index`` is already priority-ordered (the reducer's
        ``priority_rank``), so iterating it and resolving each intent in turn IS
        the simultaneous-resolution order. A seat whose mech died earlier this
        round does not fire (its programmed register is void). ``REGISTER_RESOLVED``
        carries ``priority_rank`` as its ``sequence_in_tick`` so the ledger keeps
        the priority order under the canonical ``(tick, sequence_in_tick)``
        authority.
        """
        assert self._card_registry is not None  # register-mode invariant
        for payload in resolved_for_index:
            mech_id = self._mech_of_seat.get(payload.seat)
            if mech_id is None:
                continue
            state = self.fold.state
            if state.status is not SOMatchStatus.RUNNING:
                return  # an earlier register this tick ended the match
            mech = state.mech_states.get(mech_id)
            if mech is None or not mech.alive or not mech.pilot_alive:
                continue  # a destroyed mech's programmed register does not fire
            resolved_event = build_register_resolved_event(
                match_id=self._match_id,
                correlation_id=self._correlation_id,
                tick=state.tick,
                mech_id=mech_id,
                player_id=mech.player_id,
                payload=payload,
                sequence_in_tick=payload.priority_rank,
            )
            self._bus.publish(resolved_event)
            # AUTO_REMAIN / heat-locked-with-no-history: no card, nothing fires.
            if payload.card_id is None:
                continue
            card = self._card_registry.require(payload.card_id)
            observation = build_observation(
                mech,
                state,
                list(self._sensor_buffer),
                self._catalog.weapons,
                self._obstacles,
                self._arena_size,
            )
            action, params = resolve_card_to_action(card, observation)
            intent_type = _CARD_ACTION_TO_INTENT.get(action)
            if intent_type is None:
                continue  # REMAIN-like: no intent event
            intent = caused_by(
                resolved_event,
                match_id=self._match_id,
                tick=state.tick,
                sequence_in_tick=0,  # bus re-stamps
                event_type=intent_type,
                producer_node=_PRODUCER_NODE,
                subject=ModelSOEventSubject(mech_id=mech_id, player_id=mech.player_id),
                payload=params,
            )
            self._bus.publish(intent)
            self._resolve_intent(intent)


def _remove_first(cards: tuple[str, ...], target: str) -> tuple[str, ...]:
    """Return *cards* with the first occurrence of *target* removed."""
    out: list[str] = []
    removed = False
    for card in cards:
        if not removed and card == target:
            removed = True
            continue
        out.append(card)
    return tuple(out)


# ---------------------------------------------------------------------------
# Budget validation (Task 34 entrypoint step: "validate budgets")
# ---------------------------------------------------------------------------


def _module_budgets(
    loadout: ModelSOLoadout, catalog: MatchContractCatalog
) -> list[ModelSOModuleBudget]:
    """Normalize fielded modules into budget entries (design §15.3 axes).

    Normalization conventions (documented, per module category):
      - weapons: 1 slot; no steady-state pressure draw (firing costs are
        event-based); ``heat_generated`` as the per-activation heat proxy;
        active in assault.  Weapon contracts carry no mass field, so the mass
        axis covers gizmos only at MVP.
      - sensors: 1 slot; steady-state ``pressure_draw_per_tick`` /
        ``heat_per_tick`` / ``signature_impact``; active in every mode.
      - gizmos: contract-declared mass + slots; active in every mode.
    """
    if loadout.modules.cooling or loadout.modules.armor:
        raise ValueError(
            f"loadout {loadout.id!r} fields cooling/armor modules, but no cooling/armor "
            "module contracts exist in contracts_data/ yet"
        )
    entries: list[ModelSOModuleBudget] = []
    for weapon_id in loadout.modules.weapons:
        weapon = catalog.weapons[weapon_id]
        entries.append(
            ModelSOModuleBudget(
                module_id=weapon_id,
                mass=0,
                slots=1,
                pressure_draw=0.0,
                heat_output=float(weapon.heat_generated),
                signature_impact=0.0,
                active_modes=("assault",),
            )
        )
    for sensor_id in loadout.modules.sensors:
        sensor = catalog.sensors[sensor_id]
        entries.append(
            ModelSOModuleBudget(
                module_id=sensor_id,
                mass=0,
                slots=1,
                pressure_draw=sensor.pressure_draw_per_tick,
                heat_output=sensor.heat_per_tick,
                signature_impact=sensor.signature_impact,
                active_modes=_ALL_MODES,
            )
        )
    for gizmo_id in loadout.modules.gizmos:
        gizmo = catalog.gizmos[gizmo_id]
        # ModelSOGizmoSpec keeps constraints as a free-form dict; re-validate
        # through the typed constraints model for mass/slots access.
        constraints = ModelSOGizmoConstraints.model_validate(gizmo.constraints)
        entries.append(
            ModelSOModuleBudget(
                module_id=gizmo_id,
                mass=constraints.mass,
                slots=constraints.slots,
                pressure_draw=0.0,
                heat_output=0.0,
                signature_impact=0.0,
                active_modes=_ALL_MODES,
            )
        )
    return entries


def _require_valid_budgets(loadout: ModelSOLoadout, catalog: MatchContractCatalog) -> None:
    """Raise ``ValueError`` listing every violated budget axis (fail fast)."""
    violations = validate_loadout_budgets(
        loadout,
        catalog.chassis[loadout.chassis_id],
        catalog.boilers[loadout.boiler_id],
        _module_budgets(loadout, catalog),
    )
    if violations:
        details = ", ".join(
            f"{violation.kind.value} used={violation.used} max={violation.max}"
            for violation in violations
        )
        raise ValueError(f"loadout {loadout.id!r} violates budgets: {details}")


# ---------------------------------------------------------------------------
# Proof-of-Life entrypoint (Task 34)
# ---------------------------------------------------------------------------


def run_match(
    *,
    red_loadout: str | Path,
    blue_loadout: str | Path,
    seed: int,
    max_ticks: int,
    ledger_path: Path,
    leaderboard_path: Path,
    contracts_data_dir: Path | None = None,
    arena: ModelSOArena | None = None,
    cards_enabled: bool = False,
    registers_enabled: bool = False,
    round_length: int = 5,
) -> ModelSOMatchState:
    """Wire the full Task 1-33 stack and drive one red-vs-blue duel to its end.

    Delegates the composition to ``assemble_match_live()`` (the ONEX-style
    wiring function) and drives the runner to termination. The subscriber
    order (ledger → fold → scoring → leaderboard) is fixed there.

    Hard gates (plan Task 29/34): a match whose ledger does not replay to the
    live state must never be reported as healthy; a draw must not record a winner.
    """
    from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry
    from steel_onslaught.match.composition import assemble_match_live

    catalog = MatchContractCatalog.load(contracts_data_dir)
    pilot_registry = PilotSpecRegistry.load(
        contracts_data_dir / "pilots" if contracts_data_dir is not None else None
    )
    red_path = Path(red_loadout)
    blue_path = Path(blue_loadout)
    red = load_loadout(red_path)
    blue = load_loadout(blue_path)
    _require_valid_budgets(red, catalog)
    _require_valid_budgets(blue, catalog)

    stack = assemble_match_live(
        red=red,
        blue=blue,
        red_loadout_dir=red_path.parent,
        blue_loadout_dir=blue_path.parent,
        seed=seed,
        max_ticks=max_ticks,
        ledger_path=ledger_path,
        leaderboard_path=leaderboard_path,
        catalog=catalog,
        pilot_registry=pilot_registry,
        arena=arena,
        cards_enabled=cards_enabled,
        registers_enabled=registers_enabled,
        round_length=round_length,
    )
    final = stack.runner.run()

    if final.status is not SOMatchStatus.ENDED:
        raise RuntimeError(f"match {stack.match_id!r} did not terminate: {final.status.value}")
    if final.end_reason is SOMatchEndReason.DRAW_MAX_TICKS and final.winner_id is not None:
        raise RuntimeError("draw recorded a winner — lifecycle invariant violated")
    # Register-layer replay-honesty hard gate (Phase 2): re-run the pure reducer
    # over every round's recorded contexts and prove it reproduces the emitted
    # REGISTER_RESOLVED sequence byte-for-byte. The analogue of the match-state
    # replay-validity gate, on a REAL match's plans — a card contract edited under
    # a recorded match fails this LOUDLY.
    if registers_enabled and stack.runner._card_registry is not None:
        verify_register_replay_over_rounds(
            tuple(stack.runner.resolved_rounds), stack.runner._card_registry
        )
    return final
