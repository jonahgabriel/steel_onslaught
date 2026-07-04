"""Per-arm stop decision (§4/§5): one pure function, shared runner + report."""

from __future__ import annotations

import pytest

from steel_onslaught.battery.stopping import arm_stop_reason
from steel_onslaught.contracts.experiment import (
    ModelSOBatteryStoppingRule,
    SOBatteryStopReason,
)

pytestmark = pytest.mark.unit


def _reason(**overrides: object) -> SOBatteryStopReason | None:
    base: dict[str, object] = {
        "achieved_n": 0,
        "decisive_n": 0,
        "subject_wins": 0,
        "llm_calls": 0,
        "target_n": 10,
        "stopping_rule": None,
        "max_calls_per_arm": None,
    }
    base.update(overrides)
    return arm_stop_reason(**base)  # type: ignore[arg-type]


def test_keeps_running_by_default() -> None:
    assert _reason() is None


def test_target_n_reached() -> None:
    assert _reason(achieved_n=10) is SOBatteryStopReason.TARGET_N_REACHED


def test_stopping_rule_needs_min_decisive_n() -> None:
    rule = ModelSOBatteryStoppingRule(min_decisive_n=50, max_ci_half_width=0.49)
    assert _reason(decisive_n=10, subject_wins=5, stopping_rule=rule) is None


def test_stopping_rule_met_on_tight_ci() -> None:
    # n=400 at p=0.5: Wilson half-width ~0.049 <= 0.05.
    rule = ModelSOBatteryStoppingRule(min_decisive_n=100, max_ci_half_width=0.05)
    result = _reason(
        achieved_n=400, decisive_n=400, subject_wins=200, target_n=1000, stopping_rule=rule
    )
    assert result is SOBatteryStopReason.STOPPING_RULE_MET


def test_wide_ci_keeps_running() -> None:
    rule = ModelSOBatteryStoppingRule(min_decisive_n=10, max_ci_half_width=0.05)
    assert (
        _reason(achieved_n=20, decisive_n=20, subject_wins=10, target_n=100, stopping_rule=rule)
        is None
    )


def test_budget_exhausted() -> None:
    assert (
        _reason(achieved_n=3, llm_calls=100, max_calls_per_arm=100)
        is SOBatteryStopReason.BUDGET_EXHAUSTED
    )


def test_target_n_beats_budget() -> None:
    assert (
        _reason(achieved_n=10, llm_calls=500, max_calls_per_arm=100)
        is SOBatteryStopReason.TARGET_N_REACHED
    )


def test_operator_abort_is_never_produced_here() -> None:
    # operator_abort is the REPORT's label for "incomplete with no rule-based
    # reason"; the runner-side decision function cannot know about it.
    assert all(
        _reason(achieved_n=n) in (None, SOBatteryStopReason.TARGET_N_REACHED) for n in range(0, 12)
    )
