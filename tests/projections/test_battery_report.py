"""Battery stats projection (§4): honest n/CI/stop_reason, drift metrics."""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from steel_onslaught.battery.cells import battery_universe
from steel_onslaught.battery.runner import run_battery_pass
from steel_onslaught.contracts.experiment import SOBatteryStopReason
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.projections.battery.report import (
    ModelSOBatteryReport,
    _total_variation,
    compute_battery_report,
    render_markdown,
    write_battery_report,
)
from tests.battery.conftest import (
    HUNTER,
    IRONCLAD,
    append_match_scored,
    make_experiment,
)

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 7, 3, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def ledger_path(tmp_path: Path) -> Path:
    return tmp_path / "battery-ledger.sqlite3"


_TWO_ARM_KWARGS: dict[str, object] = {
    "arms": [
        {"arm_id": "arm_x", "loadout_a_ref": HUNTER, "loadout_b_ref": IRONCLAD},
        {"arm_id": "arm_y", "loadout_a_ref": HUNTER, "loadout_b_ref": IRONCLAD},
    ],
    "seed_battery": [1, 2, 3],
    "metrics": ["win_rate_ci", "arm_vs_arm_decisiveness"],
}


class TestArmRows:
    def test_report_states_n_ci_and_stop_reason_together(self, ledger_path: Path) -> None:
        exp = make_experiment(**_TWO_ARM_KWARGS)
        ledger = SQLiteLedger(ledger_path)
        cells = battery_universe(exp)
        # arm_x: subject wins all 6 cells; arm_y: untouched (0 completed).
        for cell in cells:
            if cell.arm_id == "arm_x":
                append_match_scored(ledger, cell, subject_won=True)

        report = compute_battery_report(exp, ledger, generated_at=_NOW)
        by_arm = {arm.arm_id: arm for arm in report.arms}

        arm_x = by_arm["arm_x"]
        assert (arm_x.target_n, arm_x.achieved_n, arm_x.decisive_n) == (6, 6, 6)
        assert arm_x.subject_wins == 6 and arm_x.win_rate == 1.0
        assert 0.0 < arm_x.ci_low < 1.0 and arm_x.ci_high == pytest.approx(1.0)
        assert arm_x.ci_half_width == pytest.approx((arm_x.ci_high - arm_x.ci_low) / 2)
        assert arm_x.stop_reason is SOBatteryStopReason.TARGET_N_REACHED

        arm_y = by_arm["arm_y"]
        assert (arm_y.achieved_n, arm_y.decisive_n) == (0, 0)
        assert (arm_y.win_rate, arm_y.ci_low, arm_y.ci_high) == (0.5, 0.0, 1.0)
        # Incomplete with no rule-based reason = somebody stopped it (§4).
        assert arm_y.stop_reason is SOBatteryStopReason.OPERATOR_ABORT

    def test_draws_are_non_decisive(self, ledger_path: Path) -> None:
        exp = make_experiment(seed_battery=[1, 2])
        ledger = SQLiteLedger(ledger_path)
        for cell in battery_universe(exp):
            append_match_scored(ledger, cell, subject_won=None)
        report = compute_battery_report(exp, ledger, generated_at=_NOW)
        (arm,) = report.arms
        assert (arm.achieved_n, arm.decisive_n, arm.draws) == (4, 0, 4)
        assert (arm.win_rate, arm.ci_low, arm.ci_high) == (0.5, 0.0, 1.0)


class TestArmVsArm:
    def test_seed_matched_decisive_comparison(self, ledger_path: Path) -> None:
        exp = make_experiment(**_TWO_ARM_KWARGS)
        ledger = SQLiteLedger(ledger_path)
        # arm_x wins both sides of every seed; arm_y loses both sides.
        for cell in battery_universe(exp):
            append_match_scored(ledger, cell, subject_won=cell.arm_id == "arm_x")

        report = compute_battery_report(exp, ledger, generated_at=_NOW)
        (row,) = report.comparisons
        assert (row.arm_x, row.arm_y) == ("arm_x", "arm_y")
        assert row.comparison.n_seeds == 3
        assert row.comparison.candidate_wins == 3  # arm_x better on every seed
        assert row.comparison.parent_wins == 0
        # 3 discordant seeds: CI [~0.44, 1.0] still spans 0.5 — NOT decisive.
        assert row.decisive is False

    def test_mixed_sides_fold_to_seed_draws(self, ledger_path: Path) -> None:
        # A subject that wins side a and loses side b of a seed did NOT win
        # the seed (aggregate_pair, Decision #2) — arms become comparable ties.
        exp = make_experiment(**_TWO_ARM_KWARGS)
        ledger = SQLiteLedger(ledger_path)
        for cell in battery_universe(exp):
            append_match_scored(ledger, cell, subject_won=cell.side == "a")
        report = compute_battery_report(exp, ledger, generated_at=_NOW)
        (row,) = report.comparisons
        assert row.comparison.draws == 3
        assert row.comparison.candidate_wins == 0

    def test_partial_seeds_are_skipped_not_fabricated(self, ledger_path: Path) -> None:
        exp = make_experiment(**_TWO_ARM_KWARGS)
        ledger = SQLiteLedger(ledger_path)
        for cell in battery_universe(exp):
            if cell.arm_id == "arm_x" or cell.seed != 3:  # arm_y missing seed 3
                append_match_scored(ledger, cell, subject_won=True)
        report = compute_battery_report(exp, ledger, generated_at=_NOW)
        (row,) = report.comparisons
        assert row.comparison.n_seeds == 2


class TestDriftMetrics:
    def test_total_variation_bounds(self) -> None:
        same = Counter({"move": 5, "fire_weapon": 5})
        assert _total_variation(same, same) == 0.0
        disjoint_a = Counter({"move": 10})
        disjoint_b = Counter({"vent": 10})
        assert _total_variation(disjoint_a, disjoint_b) == 1.0
        half = _total_variation(Counter({"move": 1, "vent": 1}), Counter({"move": 1}))
        assert half == pytest.approx(0.5)

    def test_live_battery_produces_histogram_and_engagement(self, ledger_path: Path) -> None:
        # Real cells (decisive-capable loadouts) so PILOT_DECISION_MADE and
        # WEAPON_FIRED events exist to project.
        exp = make_experiment(
            arms=[{"arm_id": "hunter", "loadout_a_ref": HUNTER, "loadout_b_ref": IRONCLAD}],
            seed_battery=[1],
            metrics=[
                "win_rate_ci",
                "action_category_divergence",
                "engagement_range_profile",
            ],
            max_ticks=30,
        )
        run_battery_pass(exp, ledger_path=ledger_path)
        report = compute_battery_report(exp, SQLiteLedger(ledger_path), generated_at=_NOW)
        (arm,) = report.arms
        assert sum(arm.action_histogram.values()) > 0
        assert arm.engagement is not None
        if arm.engagement.n_fires:
            assert arm.engagement.min_range is not None
            assert arm.engagement.min_range >= 1

    def test_unrequested_metrics_are_omitted(self, ledger_path: Path) -> None:
        exp = make_experiment(seed_battery=[1], metrics=["win_rate_ci"])
        run_battery_pass(exp, ledger_path=ledger_path)
        report = compute_battery_report(exp, SQLiteLedger(ledger_path), generated_at=_NOW)
        (arm,) = report.arms
        assert arm.action_histogram == {}
        assert arm.engagement is None
        assert report.comparisons == ()
        assert report.action_divergences == ()


class TestRendering:
    def _report(self, ledger_path: Path) -> ModelSOBatteryReport:
        exp = make_experiment(seed_battery=[1, 2])
        ledger = SQLiteLedger(ledger_path)
        for cell in battery_universe(exp)[:2]:
            append_match_scored(ledger, cell, subject_won=True)
        return compute_battery_report(exp, ledger, generated_at=_NOW)

    def test_markdown_states_the_honesty_quad(self, ledger_path: Path) -> None:
        report = self._report(ledger_path)
        markdown = render_markdown(report)
        header = next(line for line in markdown.splitlines() if "| arm |" in line)
        for column in ("target_n", "achieved_n", "CI half-width", "stop_reason"):
            assert column in header
        assert "operator_abort" in markdown  # 2 of 4 cells => incomplete

    def test_write_battery_report_emits_all_three_files(
        self, ledger_path: Path, tmp_path: Path
    ) -> None:
        report = self._report(ledger_path)
        out = tmp_path / "out"
        paths = write_battery_report(report, out)
        assert set(paths) == {"markdown", "yaml", "json"}
        yaml_data = yaml.safe_load(paths["yaml"].read_text(encoding="utf-8"))
        json_data = json.loads(paths["json"].read_text(encoding="utf-8"))
        assert yaml_data == json_data
        assert yaml_data["experiment_id"] == "test_battery"
        (arm_row,) = yaml_data["arms"]
        for key in ("target_n", "achieved_n", "ci_half_width", "stop_reason"):
            assert key in arm_row
