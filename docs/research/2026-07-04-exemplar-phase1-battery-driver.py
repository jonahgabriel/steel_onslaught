"""Phase-1 exemplar ABLATION paired-battery driver (action-only vs rationale-only).

WHY THIS FILE EXISTS. Phase 0's driver
(``docs/research/2026-07-03-exemplar-battery-driver.py``) carried its arm->pack
binding in a hardcoded ``EXEMPLAR_BINDINGS`` table because the schema_version-1
``ModelSOBatteryExperiment`` had NO exemplar surface (growing the v1 hashed
surface would have invalidated every registered Phase-0 hash). Phase 1 folds the
binding into FIRST-CLASS per-arm ``exemplar_refs`` under an explicitly NEW
schema version (v2), added to the hashed surface only at ``schema_version >= 2``
so every v1 hash still validates byte-identically
(``contracts/experiment.py::experiment_content_hash`` is version-gated).

Consequently this driver has NO binding table: the arm->pack binding IS the
pre-registered v2 contract. It reads ``arm.exemplar_refs`` directly, threads the
resolved packs into the SUBJECT seat exactly the way the CLI ``--exemplar-a/-b``
path does (pilot built WITH the packs, provenance record supplied,
``exemplar_packs_override`` set), and hard-audits every cell post-commit that the
ledger recorded EXACTLY the contract-declared packs on the subject seat and
nothing elsewhere. Everything else reuses the stock W-D machinery VERBATIM
(pre-registration guard, deterministic cell ids, MATCH_SCORED-gated resume,
atomic per-cell transactions, shared stop rules, the exact ``so run`` bus
wiring) — identical to the Phase-0 driver.

HONESTY NOTES.
- Stock ``so battery`` execution now REFUSES an exemplar-declaring experiment
  loudly (``battery/runner.py::_refuse_exemplar_declaring_experiment``) — it has
  no injection surface and would run the fed arms clean. Execution goes through
  THIS driver; ``so battery --report-only`` remains the projection path.
- Every cell's MATCH_STARTED records the applied pack ids + content hashes +
  source attribution on the subject seat, so the binding is auditable from the
  ledger alone. ``--verify-provenance`` re-audits every scored cell against the
  contract's first-class refs and the committed pack registry.

Run from the repo root:

    uv run python docs/research/2026-07-04-exemplar-phase1-battery-driver.py \
        exemplar_ablation_glm_to_qwen35_v1 --ledger-path <shared-ledger.sqlite3> [--loop]

    uv run python docs/research/2026-07-04-exemplar-phase1-battery-driver.py \
        exemplar_ablation_glm_to_qwen35_v1 --ledger-path <shared-ledger.sqlite3> \
        --verify-provenance
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from steel_onslaught.battery.cells import (
    ModelSOBatteryCell,
    battery_universe,
    outstanding_cells,
    scored_cell_match_ids,
)
from steel_onslaught.battery.registration import register_or_verify_experiment
from steel_onslaught.battery.runner import (
    ModelSOBatteryRunSummary,
    _ArmSetup,
    _prepare_arm,
    _tallies_from_ledger,
)
from steel_onslaught.battery.stopping import arm_stop_reason
from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.contracts.arena import load_arena
from steel_onslaught.contracts.exemplar import (
    ExemplarPackRegistry,
    ModelSOExemplarPack,
    resolve_exemplar_ref,
    verify_exemplar_provenance,
)
from steel_onslaught.contracts.experiment import (
    DEFAULT_EXPERIMENTS_DIR,
    ModelSOBatteryExperiment,
    SOBatteryStopReason,
    effective_target_n,
    load_experiment,
)
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOAppliedOverlay,
    ModelSOResolvedPilotRecord,
    spec_content_hash,
)
from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.match.fold import MatchContractCatalog
from steel_onslaught.match.runner import MatchRunner, pilot_from_spec
from steel_onslaught.match.state import ModelSOMatchState
from steel_onslaught.pilots.schemas import PilotProtocol
from steel_onslaught.projections.leaderboard.handler import LeaderboardHandler
from steel_onslaught.reducers.scoring import ReducerScoring, verify_replay_validity


def _echo(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def _resolve_experiment_ref(ref: str) -> ModelSOBatteryExperiment:
    path = Path(ref)
    if not path.is_file():
        named = DEFAULT_EXPERIMENTS_DIR / f"{ref}.yaml"
        if not named.is_file():
            raise SystemExit(f"experiment ref {ref!r} not found (tried {named})")
        path = named
    return load_experiment(path)


def _packs_by_arm(
    experiment: ModelSOBatteryExperiment,
) -> dict[str, tuple[ModelSOExemplarPack, ...]]:
    """Resolve each arm's FIRST-CLASS ``exemplar_refs`` (v2 surface).

    No side table: the binding is the pre-registered contract. Refuses a
    schema-version-1 experiment (its exemplar surface would be a driver table,
    not first-class — use the Phase-0 driver for those).
    """
    if experiment.schema_version < 2:
        raise SystemExit(
            f"experiment {experiment.experiment_id!r} is schema_version "
            f"{experiment.schema_version}; the Phase-1 driver needs first-class "
            f"exemplar_refs (schema_version >= 2). Use the Phase-0 driver for "
            f"table-bound experiments."
        )
    return {
        arm.arm_id: tuple(resolve_exemplar_ref(ref) for ref in arm.exemplar_refs)
        for arm in experiment.arms
    }


def _recorded_seat_packs(ledger: SQLiteLedger, match_id: str) -> dict[str, list[dict[str, object]]]:
    """mech_id -> recorded exemplar_packs rows from the cell's MATCH_STARTED."""
    for event in ledger.read_all(match_id):
        if event.event_type is SOEventType.MATCH_STARTED:
            pilots = event.payload.get("pilots", [])
            return {
                str(record["mech_id"]): list(record.get("exemplar_packs", []))
                for record in pilots
                if isinstance(record, dict)
            }
    raise RuntimeError(f"no MATCH_STARTED recorded for {match_id!r}")


def _audit_cell_provenance(
    ledger: SQLiteLedger,
    cell: ModelSOBatteryCell,
    subject_packs: tuple[ModelSOExemplarPack, ...],
) -> None:
    """Post-commit hard check: the ledger recorded EXACTLY the contract-declared
    packs on the subject seat and nothing anywhere else. Fails loudly."""
    recorded = _recorded_seat_packs(ledger, cell.match_id)
    expected = [
        {"pack_id": pack.pack_id, "content_hash": pack.content_hash} for pack in subject_packs
    ]
    for mech_id, rows in recorded.items():
        got = [{"pack_id": r["pack_id"], "content_hash": r["content_hash"]} for r in rows]
        want = expected if mech_id == cell.subject_mech_id else []
        if got != want:
            raise RuntimeError(
                f"provenance_audit_failed: cell {cell.match_id!r} seat {mech_id!r} "
                f"recorded packs {got} but the contract binding requires {want}"
            )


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
    subject_packs: tuple[ModelSOExemplarPack, ...],
) -> tuple[ModelSOMatchState, int]:
    """Stock ``battery.runner._run_cell`` + exemplar threading for the subject
    seat (the CLI ``--exemplar-a/-b`` recipe: pilot built WITH the packs,
    provenance record supplied, ``exemplar_packs_override`` set; the runner
    cross-checks carriage vs record and records pack ids + hashes on
    MATCH_STARTED). Byte-for-byte the Phase-0 driver's cell body."""
    if cell.side == "a":
        seat_a, seat_b = setup.seat_a, setup.seat_b
    else:
        seat_a, seat_b = setup.seat_b, setup.seat_a

    bus = InProcessEventBus()
    bus.subscribe(ledger.append)
    bus.subscribe(lambda _event: ledger.commit(), event_types=[SOEventType.MATCH_SCORED])

    llm_call_count = 0

    def _count_llm_call(_event: ModelSOEventEnvelope) -> None:
        nonlocal llm_call_count
        llm_call_count += 1

    bus.subscribe(_count_llm_call, event_types=[SOEventType.LLM_COMPLETION_REQUESTED])

    pilots_override: dict[str, PilotProtocol] = {}
    records_override: dict[str, ModelSOResolvedPilotRecord] = {}
    exemplar_override: dict[str, tuple[ModelSOExemplarPack, ...]] = {}
    for seat_setup, mech_id in ((seat_a, "mech.a.01"), (seat_b, "mech.b.01")):
        seat_packs = subject_packs if mech_id == cell.subject_mech_id else ()
        if seat_setup.composed_spec is None:
            if seat_packs:
                raise RuntimeError(
                    f"exemplar_seat_not_overlay_bound: cell {cell.match_id!r} binds packs "
                    f"to seat {mech_id!r} but the arm gives that seat no overlay — only a "
                    f"spec-resolved LLM seat can carry AND record the injection"
                )
            continue
        assert seat_setup.overlay_id is not None and seat_setup.overlay_hash is not None
        pilots_override[mech_id] = pilot_from_spec(
            seat_setup.composed_spec, exemplar_packs=seat_packs
        )
        records_override[mech_id] = ModelSOResolvedPilotRecord(
            mech_id=mech_id,
            pilot_spec_id=seat_setup.composed_spec.id,
            pilot_spec_hash=spec_content_hash(seat_setup.composed_spec),
            overlays=(
                ModelSOAppliedOverlay(
                    overlay_id=seat_setup.overlay_id, overlay_hash=seat_setup.overlay_hash
                ),
            ),
        )
        if seat_packs:
            exemplar_override[mech_id] = seat_packs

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
        exemplar_packs_override=exemplar_override or None,
        experiment_id=experiment.experiment_id,
        arm_id=cell.arm_id,
        cards_enabled=setup.arm.cards_enabled,
    )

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
    ledger.commit()
    _audit_cell_provenance(ledger, cell, subject_packs)
    return final, llm_call_count


def run_exemplar_battery_pass(
    experiment: ModelSOBatteryExperiment,
    *,
    ledger_path: Path,
    max_cells: int | None = None,
) -> ModelSOBatteryRunSummary:
    """Stock ``run_battery_pass`` with the contract's first-class pack refs
    threaded into each cell. Identical resume/stop semantics."""
    packs_by_arm = _packs_by_arm(experiment)
    content_hash = register_or_verify_experiment(ledger_path, experiment)

    catalog = MatchContractCatalog.load(None)
    registry = PilotSpecRegistry.load(None)
    setups = {
        arm.arm_id: _prepare_arm(arm, catalog=catalog, registry=registry, contracts_data_dir=None)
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
            _echo(f"arm {cell.arm_id}: stopping ({reason.value})")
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
            subject_packs=packs_by_arm[cell.arm_id],
        )
        scored.add(cell.match_id)
        cells_run += 1
        tally.llm_calls += cell_llm_calls
        tally.achieved_n += 1
        if final.winner_id is not None:
            tally.decisive_n += 1
            if final.winner_id == cell.subject_player_id:
                tally.subject_wins += 1
        outcome = "draw" if final.winner_id is None else f"winner={final.winner_id}"
        _echo(f"cell {cell.match_id}: scored ({outcome}, llm_calls={cell_llm_calls})")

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


def verify_provenance(experiment: ModelSOBatteryExperiment, ledger_path: Path) -> int:
    """Re-audit EVERY scored cell: recorded packs == the contract's first-class
    refs, and every recorded pack re-verifies against the committed registry
    (``verify_exemplar_provenance``). Returns the number of audited cells."""
    packs_by_arm = _packs_by_arm(experiment)
    registry = ExemplarPackRegistry.load()
    ledger = SQLiteLedger(ledger_path)
    scored = scored_cell_match_ids(ledger, experiment)
    audited = 0
    for cell in battery_universe(experiment):
        if cell.match_id not in scored:
            continue
        _audit_cell_provenance(ledger, cell, packs_by_arm[cell.arm_id])
        for event in ledger.read_all(cell.match_id):
            if event.event_type is not SOEventType.MATCH_STARTED:
                continue
            for record in event.payload.get("pilots", []):
                verify_exemplar_provenance(
                    ModelSOResolvedPilotRecord.model_validate(record),
                    packs=registry.as_dict(),
                )
        audited += 1
    _echo(
        f"provenance audit: {audited}/{len(battery_universe(experiment))} scored cells "
        f"verified against the contract's first-class exemplar_refs + committed registry"
    )
    return audited


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment_ref")
    parser.add_argument("--ledger-path", type=Path, required=True)
    parser.add_argument("--max-cells", type=int, default=None)
    parser.add_argument("--loop", action="store_true")
    parser.add_argument("--sleep-seconds", type=float, default=5.0)
    parser.add_argument("--verify-provenance", action="store_true")
    args = parser.parse_args()

    experiment = _resolve_experiment_ref(args.experiment_ref)
    args.ledger_path.parent.mkdir(parents=True, exist_ok=True)

    if args.verify_provenance:
        verify_provenance(experiment, args.ledger_path)
        return

    while True:
        summary = run_exemplar_battery_pass(
            experiment, ledger_path=args.ledger_path, max_cells=args.max_cells
        )
        _echo(
            f"pass complete: ran {summary.cells_run} cells "
            f"({summary.cells_completed}/{summary.cells_total} scored, "
            f"{summary.runnable_outstanding} runnable outstanding, "
            f"stop_reasons={ {k: v.value for k, v in summary.arm_stop_reasons.items()} })"
        )
        if not args.loop or summary.runnable_outstanding == 0:
            break
        time.sleep(args.sleep_seconds)


if __name__ == "__main__":
    main()
