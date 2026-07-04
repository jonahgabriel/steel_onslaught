"""Per-arm stop decision, shared by the runner and the stats projection (§4).

The SAME pure function decides both (a) when the runner refuses to launch new
cells for an arm and (b) which ``stop_reason`` the report states, so the two
can never disagree. ``operator_abort`` is deliberately NOT produced here: it
is the report-side label for "no rule stopped this arm, yet it is incomplete"
— i.e., somebody stopped the process (see ``projections/battery/report.py``).
"""

from __future__ import annotations

from steel_onslaught.contracts.experiment import (
    ModelSOBatteryStoppingRule,
    SOBatteryStopReason,
)
from steel_onslaught.learning.stats import wilson_interval


def arm_stop_reason(
    *,
    achieved_n: int,
    decisive_n: int,
    subject_wins: int,
    llm_calls: int,
    target_n: int,
    stopping_rule: ModelSOBatteryStoppingRule | None,
    max_calls_per_arm: int | None,
) -> SOBatteryStopReason | None:
    """Why this arm should stop launching cells, or None to keep running.

    Precedence: target_n (the pre-registered completion) beats the
    precision-based stopping rule, which beats budget exhaustion — an arm that
    finished its battery reports target_n_reached even if the budget also ran
    out on the last cell.
    """
    if achieved_n >= target_n:
        return SOBatteryStopReason.TARGET_N_REACHED
    if stopping_rule is not None and decisive_n >= stopping_rule.min_decisive_n:
        ci_low, ci_high = wilson_interval(subject_wins, decisive_n)
        if (ci_high - ci_low) / 2 <= stopping_rule.max_ci_half_width:
            return SOBatteryStopReason.STOPPING_RULE_MET
    if max_calls_per_arm is not None and llm_calls >= max_calls_per_arm:
        return SOBatteryStopReason.BUDGET_EXHAUSTED
    return None


__all__ = ["arm_stop_reason"]
