"""`so battery` execution core — resumable, ledger-checkpointed (design §3).

Execution reuses the ``so run`` wiring EXACTLY: ``InProcessEventBus`` with the
``SQLiteLedger`` effect subscribed BEFORE the fold, then the scoring reducer
(with the replay-validity hard gate) and the ``LeaderboardHandler`` — all
against ONE shared ledger file for the whole battery
(``SQLiteLedger.read_match_ids()`` / ``read_all_matches()`` are the
multi-match substrate). The only differences from ``so run`` are (a) the
deterministic cell match_id replaces the ulid mint, (b) ``MATCH_STARTED``
records ``experiment_id``/``arm_id`` via the fields W-C already landed, and
(c) each cell's events commit as ONE transaction at the cell boundary
(``SQLiteLedger(autocommit=False)``), so an interruption mid-cell rolls back
to zero rows and the cell is naturally re-included by the next invocation's
outstanding-set computation — zero double-run, zero silently-dropped cells.

Progress is durably recorded in the ledger itself; there is NO separate
tracking file that could drift from what actually ran.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from steel_onslaught.battery.cells import (
    ModelSOBatteryCell,
    battery_universe,
    outstanding_cells,
    scored_cell_match_ids,
)
from steel_onslaught.battery.registration import register_or_verify_experiment
from steel_onslaught.battery.stopping import arm_stop_reason
from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.contracts.arena import load_arena
from steel_onslaught.contracts.experiment import (
    ModelSOBatteryArm,
    ModelSOBatteryExperiment,
    SOBatteryStopReason,
    effective_target_n,
)
from steel_onslaught.contracts.loadout import ModelSOLoadout
from steel_onslaught.contracts.pilot import ModelSOPilotSpec
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOAppliedOverlay,
    ModelSOResolvedPilotRecord,
    overlay_content_hash,
    spec_content_hash,
)
from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry, resolve_overlay_ref
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.match.fold import MatchContractCatalog
from steel_onslaught.match.runner import (
    MatchRunner,
    _require_valid_budgets,
    load_loadout,
    pilot_from_spec,
)
from steel_onslaught.match.state import ModelSOMatchState
from steel_onslaught.pilots.schemas import PilotProtocol
from steel_onslaught.projections.leaderboard.handler import LeaderboardHandler
from steel_onslaught.reducers.scoring import ReducerScoring, verify_replay_validity

_CONTRACTS_DATA_ROOT = Path(__file__).parent.parent.parent.parent / "contracts_data"

_Echo = Callable[[str], None]


class ModelSOBatteryRunSummary(BaseModel):
    """What one `so battery` pass did, computed from ledger-verified state."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    experiment_id: str
    content_hash: str
    cells_total: int = Field(ge=0)
    cells_run: int = Field(ge=0, description="Cells this pass executed to MATCH_SCORED")
    cells_completed: int = Field(ge=0, description="Scored cells in the ledger after the pass")
    runnable_outstanding: int = Field(
        ge=0, description="Outstanding cells in arms with no stop reason (0 = battery done)"
    )
    arm_stop_reasons: dict[str, SOBatteryStopReason] = Field(default_factory=dict)


class _SeatSetup(BaseModel):
    """One arm side's resolved configuration (loadout + optional overlay)."""

    model_config = ConfigDict(frozen=True)

    loadout: ModelSOLoadout
    loadout_dir: Path
    overlay_id: str | None = None
    overlay_hash: str | None = None
    composed_spec: ModelSOPilotSpec | None = None


class _ArmSetup(BaseModel):
    model_config = ConfigDict(frozen=True)

    arm: ModelSOBatteryArm
    seat_a: _SeatSetup
    seat_b: _SeatSetup


class _ArmTally:
    """Mutable per-arm progress, initialized from the ledger (never a file)."""

    def __init__(self) -> None:
        self.achieved_n = 0
        self.decisive_n = 0
        self.subject_wins = 0
        self.llm_calls = 0


def resolve_loadout_ref(ref: str, contracts_data_dir: Path | None = None) -> Path:
    """Resolve an arm loadout ref: a YAML path, or a bare name under
    ``contracts_data/loadouts/<name>.yaml``."""
    path = Path(ref)
    if path.is_file():
        return path
    root = contracts_data_dir if contracts_data_dir is not None else _CONTRACTS_DATA_ROOT
    named = root / "loadouts" / f"{ref}.yaml"
    if named.is_file():
        return named
    raise ValueError(
        f"loadout ref {ref!r} is neither an existing YAML file nor a named loadout at {named}"
    )


def _refuse_human_pilot(spec: ModelSOPilotSpec, loadout_ref: str) -> None:
    """Refuse an arm seat whose resolved pilot kind is human (mechanical guard).

    A battery is a headless, resumable, pre-registered experiment; an
    interactive pilot inside one would block the tick loop on stdin and make
    the recorded cells human-variance, not model-variance. Human play runs
    only through `so play` — never enters batteries.
    """
    if spec.archetype == "human":
        raise ValueError(
            f"human_pilot_in_battery: loadout ref {loadout_ref!r} resolves to pilot "
            f"spec {spec.id!r} with archetype 'human'; interactive pilots never "
            f"enter batteries — run human matches via `so play`"
        )


def _prepare_seat(
    loadout_ref: str,
    overlay_ref: str | None,
    *,
    catalog: MatchContractCatalog,
    registry: PilotSpecRegistry,
    contracts_data_dir: Path | None,
) -> _SeatSetup:
    loadout_path = resolve_loadout_ref(loadout_ref, contracts_data_dir)
    loadout = load_loadout(loadout_path)
    _require_valid_budgets(loadout, catalog)
    if overlay_ref is None:
        # Resolve the seat's effective pilot spec NOW (the same resolution the
        # per-cell MatchRunner performs later) so a human-piloted arm is refused
        # at registration/prepare time, before any cell runs.
        _refuse_human_pilot(registry.resolve(loadout, base_dir=loadout_path.parent), loadout_ref)
        return _SeatSetup(loadout=loadout, loadout_dir=loadout_path.parent)
    overlay_id, overlay = resolve_overlay_ref(overlay_ref)
    composed = registry.resolve_overlay(overlay)
    _refuse_human_pilot(composed, loadout_ref)
    return _SeatSetup(
        loadout=loadout,
        loadout_dir=loadout_path.parent,
        overlay_id=overlay_id,
        overlay_hash=overlay_content_hash(overlay),
        composed_spec=composed,
    )


def _refuse_exemplar_declaring_experiment(experiment: ModelSOBatteryExperiment) -> None:
    """Stock battery execution NEVER injects exemplar packs (it has no
    injection surface), so a v2 experiment whose arms declare ``exemplar_refs``
    would run those arms CLEAN — silently voiding the pre-registered exemplar
    binding. Refuse loudly and point at the registered exemplar driver. The
    report-only projection path (which reads the ledger, not the arm refs) is
    unaffected; only live execution is gated.
    """
    declaring = [arm.arm_id for arm in experiment.arms if arm.exemplar_refs]
    if declaring:
        raise ValueError(
            f"exemplar_arms_require_driver: experiment {experiment.experiment_id!r} arms "
            f"{declaring} declare exemplar_refs, but stock `so battery` execution has no "
            f"injection surface and would run them CLEAN — voiding the pre-registered "
            f"binding. Run exemplar experiments through the registered exemplar driver "
            f"(docs/research/2026-07-04-exemplar-phase1-battery-driver.py); use "
            f"`so battery --report-only` for the projection."
        )


def _prepare_arm(
    arm: ModelSOBatteryArm,
    *,
    catalog: MatchContractCatalog,
    registry: PilotSpecRegistry,
    contracts_data_dir: Path | None,
) -> _ArmSetup:
    overlay_a = arm.overlay_refs[0] if len(arm.overlay_refs) >= 1 else None
    overlay_b = arm.overlay_refs[1] if len(arm.overlay_refs) >= 2 else None
    return _ArmSetup(
        arm=arm,
        seat_a=_prepare_seat(
            arm.loadout_a_ref,
            overlay_a,
            catalog=catalog,
            registry=registry,
            contracts_data_dir=contracts_data_dir,
        ),
        seat_b=_prepare_seat(
            arm.loadout_b_ref,
            overlay_b,
            catalog=catalog,
            registry=registry,
            contracts_data_dir=contracts_data_dir,
        ),
    )


def _overlay_pilot_bindings(
    seat_setup: _SeatSetup, mech_id: str
) -> tuple[dict[str, PilotProtocol], dict[str, ModelSOResolvedPilotRecord]]:
    """Fresh pilot instance + provenance record for an overlaid seat (per cell)."""
    if seat_setup.composed_spec is None:
        return {}, {}
    assert seat_setup.overlay_id is not None and seat_setup.overlay_hash is not None
    pilot = pilot_from_spec(seat_setup.composed_spec)
    record = ModelSOResolvedPilotRecord(
        mech_id=mech_id,
        pilot_spec_id=seat_setup.composed_spec.id,
        pilot_spec_hash=spec_content_hash(seat_setup.composed_spec),
        overlays=(
            ModelSOAppliedOverlay(
                overlay_id=seat_setup.overlay_id, overlay_hash=seat_setup.overlay_hash
            ),
        ),
    )
    return {mech_id: pilot}, {mech_id: record}


def _run_cell(
    cell: ModelSOBatteryCell,
    setup: _ArmSetup,
    *,
    experiment: ModelSOBatteryExperiment,
    ledger: SQLiteLedger,
    leaderboard: LeaderboardHandler,
    catalog: MatchContractCatalog,
    registry: PilotSpecRegistry,
    arena_ref: str,
) -> tuple[ModelSOMatchState, int]:
    """One battery cell = one `so run`-wired match, committed atomically.

    Returns ``(final_state, llm_calls_made)``. On ANY failure (including a
    missing MATCH_SCORED) the open transaction is rolled back so the ledger
    keeps zero rows for the cell and it stays outstanding.
    """
    # Side-swap pairing rule (§2, DuelEvaluator precedent): side "a" fields the
    # subject configuration in seat A; side "b" swaps the WHOLE configuration
    # (loadout + its positional overlay) across seats.
    if cell.side == "a":
        seat_a, seat_b = setup.seat_a, setup.seat_b
    else:
        seat_a, seat_b = setup.seat_b, setup.seat_a

    bus = InProcessEventBus()
    # The ledger effect subscribes BEFORE the runner's fold so every event
    # lands in the append-only record in canonical order (cli/main.py wiring).
    bus.subscribe(ledger.append)
    # Cell-transaction boundary: commit as soon as MATCH_SCORED is recorded so
    # the write lock releases before the LeaderboardHandler (own connection)
    # upserts its row. Subscribed AFTER ledger.append, BEFORE the fold.
    bus.subscribe(lambda _event: ledger.commit(), event_types=[SOEventType.MATCH_SCORED])

    llm_call_count = 0

    def _count_llm_call(_event: ModelSOEventEnvelope) -> None:
        nonlocal llm_call_count
        llm_call_count += 1

    bus.subscribe(_count_llm_call, event_types=[SOEventType.LLM_COMPLETION_REQUESTED])

    pilots_override: dict[str, PilotProtocol] = {}
    records_override: dict[str, ModelSOResolvedPilotRecord] = {}
    for seat_setup, mech_id in ((seat_a, "mech.a.01"), (seat_b, "mech.b.01")):
        pilots, records = _overlay_pilot_bindings(seat_setup, mech_id)
        pilots_override.update(pilots)
        records_override.update(records)

    runner = MatchRunner(
        match_id=cell.match_id,
        seed=cell.seed,
        loadout_a=seat_a.loadout,
        loadout_b=seat_b.loadout,
        bus=bus,
        max_ticks=experiment.max_ticks,
        catalog=catalog,
        pilot_registry=registry,
        loadout_dir_a=seat_a.loadout_dir,
        loadout_dir_b=seat_b.loadout_dir,
        arena=load_arena(arena_ref),
        pilots_override=pilots_override or None,
        pilot_records_override=records_override or None,
        experiment_id=experiment.experiment_id,
        arm_id=cell.arm_id,
        cards_enabled=setup.arm.cards_enabled,
    )

    # Scoring + leaderboard, in the exact `so run` subscriber order
    # (ledger -> fold -> scoring -> leaderboard).
    scored_events: list[ModelSOEventEnvelope] = []
    scoring = ReducerScoring(
        cell.match_id,
        runner._correlation_id,
        emit=bus.publish,
        replay_validity_check=lambda: verify_replay_validity(
            ledger, cell.match_id, runner.fold.state
        ),
    )
    bus.subscribe(scoring.handle)

    def _on_match_scored(event: ModelSOEventEnvelope) -> None:
        if event.payload.get("kind") == "steel_onslaught.match_scored":
            leaderboard.on_match_scored(event.payload)
            scored_events.append(event)

    bus.subscribe(_on_match_scored, event_types=[SOEventType.MATCH_SCORED])

    try:
        final = runner.run()
        if not scored_events:
            raise RuntimeError(
                f"battery cell {cell.match_id!r} finished without a MATCH_SCORED event; "
                "refusing to commit an unscored cell"
            )
    except BaseException:
        ledger.rollback()
        raise
    # The runner may re-state MATCH_ENDED after scoring committed; fold the
    # trailing events into the cell's transaction.
    ledger.commit()
    return final, llm_call_count


def _tallies_from_ledger(
    ledger: SQLiteLedger,
    experiment: ModelSOBatteryExperiment,
    scored: set[str],
) -> dict[str, _ArmTally]:
    """Rebuild per-arm progress purely from the shared ledger (resume path)."""
    tallies = {arm.arm_id: _ArmTally() for arm in experiment.arms}
    for cell in battery_universe(experiment):
        if cell.match_id not in scored:
            continue
        tally = tallies[cell.arm_id]
        tally.achieved_n += 1
        for event in ledger.read_all(cell.match_id):
            if event.event_type is SOEventType.LLM_COMPLETION_REQUESTED:
                tally.llm_calls += 1
            elif (
                event.event_type is SOEventType.MATCH_SCORED
                and event.payload.get("kind") == "steel_onslaught.match_scored"
            ):
                if not bool(event.payload["is_draw"]):
                    tally.decisive_n += 1
                    if str(event.payload["winner_player_id"]) == cell.subject_player_id:
                        tally.subject_wins += 1
    return tallies


def _apply_outcome(tally: _ArmTally, cell: ModelSOBatteryCell, final: ModelSOMatchState) -> None:
    tally.achieved_n += 1
    if final.winner_id is not None:
        tally.decisive_n += 1
        if final.winner_id == cell.subject_player_id:
            tally.subject_wins += 1


def run_battery_pass(
    experiment: ModelSOBatteryExperiment,
    *,
    ledger_path: Path,
    contracts_data_dir: Path | None = None,
    max_cells: int | None = None,
    echo: _Echo | None = None,
) -> ModelSOBatteryRunSummary:
    """Run every outstanding, runnable cell once; return ledger-verified state.

    Idempotent by construction: invoking again after completion runs nothing.
    ``--loop`` is exactly this function in a sleep/repeat wrapper (CLI).
    """
    say: _Echo = echo if echo is not None else (lambda _line: None)
    _refuse_exemplar_declaring_experiment(experiment)
    content_hash = register_or_verify_experiment(ledger_path, experiment)

    catalog = MatchContractCatalog.load(contracts_data_dir)
    registry = PilotSpecRegistry.load(
        contracts_data_dir / "pilots" if contracts_data_dir is not None else None
    )
    setups = {
        arm.arm_id: _prepare_arm(
            arm, catalog=catalog, registry=registry, contracts_data_dir=contracts_data_dir
        )
        for arm in experiment.arms
    }

    ledger = SQLiteLedger(ledger_path, autocommit=False)
    leaderboard = LeaderboardHandler(ledger_path)
    scored = scored_cell_match_ids(ledger, experiment)
    tallies = _tallies_from_ledger(ledger, experiment, scored)
    target_n = effective_target_n(experiment)

    stop_reasons: dict[str, SOBatteryStopReason] = {}
    cells_run = 0
    universe = battery_universe(experiment)
    for cell in universe:
        if cell.match_id in scored or cell.arm_id in stop_reasons:
            continue
        tally = tallies[cell.arm_id]
        reason = arm_stop_reason(
            achieved_n=tally.achieved_n,
            decisive_n=tally.decisive_n,
            subject_wins=tally.subject_wins,
            llm_calls=tally.llm_calls,
            target_n=target_n,
            stopping_rule=experiment.stopping_rule,
            max_calls_per_arm=experiment.max_calls_per_arm,
        )
        if reason is not None:
            stop_reasons[cell.arm_id] = reason
            say(f"arm {cell.arm_id}: stopping ({reason.value})")
            continue
        if max_cells is not None and cells_run >= max_cells:
            break
        final, cell_llm_calls = _run_cell(
            cell,
            setups[cell.arm_id],
            experiment=experiment,
            ledger=ledger,
            leaderboard=leaderboard,
            catalog=catalog,
            registry=registry,
            arena_ref=experiment.arena_ref,
        )
        scored.add(cell.match_id)
        cells_run += 1
        tally.llm_calls += cell_llm_calls
        _apply_outcome(tally, cell, final)
        outcome = "draw" if final.winner_id is None else f"winner={final.winner_id}"
        say(f"cell {cell.match_id}: scored ({outcome})")

    # Arms that ran to the end of their outstanding cells this pass: record the
    # rule-based reason if one now holds (e.g. the last cell hit target_n).
    for arm in experiment.arms:
        if arm.arm_id in stop_reasons:
            continue
        tally = tallies[arm.arm_id]
        reason = arm_stop_reason(
            achieved_n=tally.achieved_n,
            decisive_n=tally.decisive_n,
            subject_wins=tally.subject_wins,
            llm_calls=tally.llm_calls,
            target_n=target_n,
            stopping_rule=experiment.stopping_rule,
            max_calls_per_arm=experiment.max_calls_per_arm,
        )
        if reason is not None:
            stop_reasons[arm.arm_id] = reason

    remaining = outstanding_cells(experiment, scored)
    runnable = sum(1 for cell in remaining if cell.arm_id not in stop_reasons)
    return ModelSOBatteryRunSummary(
        experiment_id=experiment.experiment_id,
        content_hash=content_hash,
        cells_total=len(universe),
        cells_run=cells_run,
        cells_completed=len(scored),
        runnable_outstanding=runnable,
        arm_stop_reasons=stop_reasons,
    )


__all__ = [
    "ModelSOBatteryRunSummary",
    "resolve_loadout_ref",
    "run_battery_pass",
]
