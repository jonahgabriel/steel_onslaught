"""Deterministic cell identity + MATCH_SCORED-gated outstanding set (§3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from steel_onslaught.battery.cells import (
    ModelSOBatteryCell,
    battery_universe,
    outstanding_cells,
    scored_cell_match_ids,
)
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from tests.battery.conftest import (
    append_match_scored,
    append_match_started,
    make_experiment,
)

pytestmark = pytest.mark.unit


class TestCellIdentity:
    def test_match_id_is_deterministic(self) -> None:
        cell = ModelSOBatteryCell(experiment_id="exp_x", arm_id="arm_y", seed=42, side="a")
        assert cell.match_id == "match.exp_x.arm_y.42.a"

    def test_subject_seat_swaps_with_side(self) -> None:
        cell_a = ModelSOBatteryCell(experiment_id="e", arm_id="m", seed=1, side="a")
        cell_b = ModelSOBatteryCell(experiment_id="e", arm_id="m", seed=1, side="b")
        assert cell_a.subject_mech_id == "mech.a.01"
        assert cell_a.subject_player_id == "player.a"
        assert cell_b.subject_mech_id == "mech.b.01"
        assert cell_b.subject_player_id == "player.b"

    def test_side_constrained_to_a_or_b(self) -> None:
        with pytest.raises(ValueError):
            ModelSOBatteryCell(experiment_id="e", arm_id="m", seed=1, side="c")


class TestUniverse:
    def test_universe_is_arms_x_seeds_x_sides_in_order(self) -> None:
        exp = make_experiment(seed_battery=[5, 7])
        universe = battery_universe(exp)
        assert [c.match_id for c in universe] == [
            "match.test_battery.passive.5.a",
            "match.test_battery.passive.5.b",
            "match.test_battery.passive.7.a",
            "match.test_battery.passive.7.b",
        ]

    def test_universe_is_stable_across_calls(self) -> None:
        exp = make_experiment()
        assert battery_universe(exp) == battery_universe(exp)


class TestOutstanding:
    def test_scored_cells_are_excluded(self, ledger_path: Path) -> None:
        exp = make_experiment(seed_battery=[1, 2])
        universe = battery_universe(exp)
        ledger = SQLiteLedger(ledger_path)
        append_match_scored(ledger, universe[0], subject_won=None)

        scored = scored_cell_match_ids(ledger, exp)
        assert scored == {universe[0].match_id}
        remaining = outstanding_cells(exp, scored)
        assert universe[0] not in remaining
        assert len(remaining) == 3

    def test_interrupted_cell_is_reincluded(self, ledger_path: Path) -> None:
        # MATCH_STARTED with no MATCH_SCORED = interrupted, NOT complete.
        # Gating on MATCH_STARTED presence would silently drop the cell (§3).
        exp = make_experiment(seed_battery=[1, 2])
        universe = battery_universe(exp)
        ledger = SQLiteLedger(ledger_path)
        append_match_started(ledger, universe[0])

        scored = scored_cell_match_ids(ledger, exp)
        assert scored == set()
        assert universe[0] in outstanding_cells(exp, scored)

    def test_foreign_matches_in_shared_ledger_are_ignored(self, ledger_path: Path) -> None:
        # The shared ledger may hold `so run` matches too; only cells of THIS
        # experiment's pre-registered universe count.
        exp = make_experiment()
        other = ModelSOBatteryCell(experiment_id="other_exp", arm_id="arm", seed=9, side="a")
        ledger = SQLiteLedger(ledger_path)
        append_match_scored(ledger, other, subject_won=True)

        assert scored_cell_match_ids(ledger, exp) == set()
        assert len(outstanding_cells(exp, set())) == 4
