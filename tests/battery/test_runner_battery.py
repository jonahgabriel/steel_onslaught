"""Battery runner integration: real cells through the `so run` wiring (§3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from steel_onslaught.battery.cells import battery_universe, scored_cell_match_ids
from steel_onslaught.battery.runner import resolve_loadout_ref, run_battery_pass
from steel_onslaught.contracts.experiment import SOBatteryStopReason
from steel_onslaught.events.envelope import SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from tests.battery.conftest import HUNTER, IRONCLAD, PASSIVE_A, make_experiment

pytestmark = [pytest.mark.integration, pytest.mark.slow]


class TestRunBatteryPass:
    def test_full_pass_scores_every_cell(self, ledger_path: Path) -> None:
        exp = make_experiment()
        summary = run_battery_pass(exp, ledger_path=ledger_path)
        assert summary.cells_total == 4
        assert summary.cells_run == 4
        assert summary.cells_completed == 4
        assert summary.runnable_outstanding == 0
        assert summary.arm_stop_reasons == {"passive": SOBatteryStopReason.TARGET_N_REACHED}

        ledger = SQLiteLedger(ledger_path)
        scored = scored_cell_match_ids(ledger, exp)
        assert scored == {cell.match_id for cell in battery_universe(exp)}

    def test_reinvocation_runs_nothing(self, ledger_path: Path) -> None:
        exp = make_experiment()
        run_battery_pass(exp, ledger_path=ledger_path)
        again = run_battery_pass(exp, ledger_path=ledger_path)
        assert again.cells_run == 0
        assert again.cells_completed == 4

    def test_match_started_records_experiment_and_arm(self, ledger_path: Path) -> None:
        # Battery cells use the W-C fields — the payload is NOT regrown.
        exp = make_experiment(seed_battery=[1])
        run_battery_pass(exp, ledger_path=ledger_path)
        ledger = SQLiteLedger(ledger_path)
        cell = battery_universe(exp)[0]
        started = [
            event
            for event in ledger.read_all(cell.match_id)
            if event.event_type is SOEventType.MATCH_STARTED
        ]
        assert len(started) == 1
        assert started[0].payload["experiment_id"] == "test_battery"
        assert started[0].payload["arm_id"] == "passive"
        assert started[0].payload["seed"] == 1

    def test_ad_hoc_runs_omit_experiment_fields(self, ledger_path: Path) -> None:
        # Contrast case: a non-battery MATCH_STARTED keeps the pre-W-D shape.
        from steel_onslaught.match.runner import run_match

        run_match(
            red_loadout=resolve_loadout_ref(HUNTER),
            blue_loadout=resolve_loadout_ref(IRONCLAD),
            seed=3,
            max_ticks=5,
            ledger_path=ledger_path,
            leaderboard_path=ledger_path,
        )
        ledger = SQLiteLedger(ledger_path)
        (match_id,) = ledger.read_match_ids()
        started = next(
            event
            for event in ledger.read_all(match_id)
            if event.event_type is SOEventType.MATCH_STARTED
        )
        assert "experiment_id" not in started.payload
        assert "arm_id" not in started.payload

    def test_leaderboard_materialized_into_shared_ledger(self, ledger_path: Path) -> None:
        import sqlite3

        exp = make_experiment(seed_battery=[1])
        run_battery_pass(exp, ledger_path=ledger_path)
        conn = sqlite3.connect(ledger_path)
        try:
            count = conn.execute("SELECT COUNT(*) FROM leaderboard_entries").fetchone()[0]
        finally:
            conn.close()
        assert count == 2  # one row per scored cell (draws included, is_draw=1)

    def test_max_cells_partial_pass_resumes(self, ledger_path: Path) -> None:
        exp = make_experiment()
        first = run_battery_pass(exp, ledger_path=ledger_path, max_cells=1)
        assert first.cells_run == 1
        assert first.runnable_outstanding == 3
        second = run_battery_pass(exp, ledger_path=ledger_path)
        assert second.cells_run == 3
        assert second.runnable_outstanding == 0

    def test_unknown_loadout_ref_fails_fast(self, ledger_path: Path) -> None:
        exp = make_experiment(
            arms=[
                {
                    "arm_id": "broken",
                    "loadout_a_ref": "does_not_exist",
                    "loadout_b_ref": PASSIVE_A,
                }
            ]
        )
        with pytest.raises(ValueError, match="loadout ref"):
            run_battery_pass(exp, ledger_path=ledger_path)


class TestBudgetEnforcement:
    def test_llm_budget_refuses_new_cells(self, ledger_path: Path) -> None:
        # The stub-LLM loadout emits LLM_COMPLETION_REQUESTED evidence per
        # decision; a 1-call budget lets cell 1 run and refuses cell 2 (§5).
        exp = make_experiment(
            experiment_id="test_budget",
            arms=[
                {
                    "arm_id": "llm_stub",
                    "loadout_a_ref": "example_llm_berserker_light",
                    "loadout_b_ref": PASSIVE_A,
                }
            ],
            seed_battery=[1, 2],
            max_calls_per_arm=1,
            max_ticks=4,
        )
        summary = run_battery_pass(exp, ledger_path=ledger_path)
        assert summary.cells_run == 1
        assert summary.arm_stop_reasons == {"llm_stub": SOBatteryStopReason.BUDGET_EXHAUSTED}
        assert summary.runnable_outstanding == 0  # stopped arms are not runnable

        # The spent budget is durably visible on resume: still refused.
        again = run_battery_pass(exp, ledger_path=ledger_path)
        assert again.cells_run == 0
        assert again.arm_stop_reasons == {"llm_stub": SOBatteryStopReason.BUDGET_EXHAUSTED}


class TestOverlayArms:
    def test_overlay_travels_with_its_loadout_across_the_side_swap(
        self, ledger_path: Path, tmp_path: Path
    ) -> None:
        # overlay_refs[0] binds loadout_a; when the pairing rule swaps seats
        # (side b), the overlaid pilot moves to seat B WITH its loadout, and
        # MATCH_STARTED provenance records the composed spec + overlay hashes.
        import yaml  # type: ignore[import-untyped]

        overlay_path = tmp_path / "stub_overlay.yaml"
        overlay_path.write_text(
            yaml.safe_dump({"target": "pilot.llm.berserker", "parameters": {"provider": "stub"}}),
            encoding="utf-8",
        )
        exp = make_experiment(
            experiment_id="test_overlay",
            arms=[
                {
                    "arm_id": "overlaid",
                    "loadout_a_ref": "example_llm_berserker_light",
                    "loadout_b_ref": PASSIVE_A,
                    "overlay_refs": [str(overlay_path)],
                }
            ],
            seed_battery=[1],
            max_ticks=4,
        )
        summary = run_battery_pass(exp, ledger_path=ledger_path)
        assert summary.cells_run == 2

        ledger = SQLiteLedger(ledger_path)
        for cell in battery_universe(exp):
            started = next(
                event
                for event in ledger.read_all(cell.match_id)
                if event.event_type is SOEventType.MATCH_STARTED
            )
            records = started.payload["pilots"]
            assert len(records) == 2  # both seats record provenance
            (record,) = [r for r in records if r["overlays"]]
            # The overlaid seat follows the subject loadout: seat A on side a,
            # seat B on side b.
            assert record["mech_id"] == cell.subject_mech_id
            (applied,) = record["overlays"]
            assert applied["overlay_id"] == "stub_overlay"
            assert len(applied["overlay_hash"]) == 64


def test_resolve_loadout_ref_accepts_path_and_bare_name(tmp_path: Path) -> None:
    named = resolve_loadout_ref(PASSIVE_A)
    assert named.is_file()
    by_path = resolve_loadout_ref(str(named))
    assert by_path == named
    with pytest.raises(ValueError, match="loadout ref"):
        resolve_loadout_ref("nope_not_here", tmp_path)
