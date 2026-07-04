"""Battery stats projection (design §4): files first, NO UI.

Pure compute over the recorded events — the same discipline
``learning/stats.py`` already applies to ``so run-adaptation``. Statistics are
the existing stdlib-only machinery reused AS-IS: ``wilson_interval`` for each
arm's win-rate CI, ``paired_comparison`` (via ``exact_binomial_sign_test``)
generalized from candidate-vs-parent to seed-matched arm-vs-arm. No new
statistical machinery.

Honest reporting: EVERY arm row states target_n, achieved n, the resulting CI
width, and a ``stop_reason`` together. An arm that stopped at n=4 of a
pre-registered 20 because the operator killed the process says
``operator_abort`` — a CI is never presented as if it were the pre-registered
result.

Behavioral-drift metrics (exemplar doc §6 — NEW, because win rate cannot
distinguish "got better" from "became the exemplar source"):
action-category distribution divergence (total-variation distance between
arms' ``PILOT_DECISION_MADE`` action histograms) and the engagement-range
profile (Chebyshev shooter-target distance at each subject ``WEAPON_FIRED``,
positions folded from ``MATCH_STARTED`` + ``MOVEMENT_RESOLVED``).
"""

from __future__ import annotations

import json
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

from steel_onslaught.battery.cells import (
    ModelSOBatteryCell,
    battery_universe,
    scored_cell_match_ids,
)
from steel_onslaught.battery.stopping import arm_stop_reason
from steel_onslaught.contracts.experiment import (
    ModelSOBatteryExperiment,
    SOBatteryMetric,
    SOBatteryStopReason,
    effective_target_n,
    expanded_seeds,
    experiment_content_hash,
)
from steel_onslaught.events.envelope import SOEventType
from steel_onslaught.learning.duel_evaluator import aggregate_pair
from steel_onslaught.learning.protocols import (
    ModelSOPairedComparison,
    ModelSOSeedOutcome,
    SOSeedWinner,
)
from steel_onslaught.learning.stats import paired_comparison, wilson_interval
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger

_SCORED_KIND = "steel_onslaught.match_scored"

# Seed-level ordering for the arm-vs-arm McNemar framing: a subject seed-win
# outranks a seed-draw outranks a seed-loss.
_SEED_RESULT_RANK: dict[SOSeedWinner, int] = {
    SOSeedWinner.CANDIDATE: 1,
    SOSeedWinner.DRAW: 0,
    SOSeedWinner.PARENT: -1,
}


class ModelSOEngagementRangeProfile(BaseModel):
    """Distance-at-fire profile for one arm's subject (drift metric #2)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    n_fires: int = Field(ge=0)
    mean_range: float | None = None
    median_range: float | None = None
    min_range: int | None = None
    max_range: int | None = None


class ModelSOBatteryArmReport(BaseModel):
    """One arm's honest result row: n, CI width, and stop_reason TOGETHER."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    arm_id: str
    target_n: int = Field(ge=1)
    achieved_n: int = Field(ge=0)
    decisive_n: int = Field(ge=0)
    subject_wins: int = Field(ge=0)
    subject_losses: int = Field(ge=0)
    draws: int = Field(ge=0)
    win_rate: float = Field(ge=0.0, le=1.0, description="Decisive-only; 0.5 when none")
    ci_low: float = Field(ge=0.0, le=1.0)
    ci_high: float = Field(ge=0.0, le=1.0)
    ci_half_width: float = Field(ge=0.0, le=0.5)
    stop_reason: SOBatteryStopReason
    llm_calls: int = Field(ge=0)
    max_calls_per_arm: int | None = None
    action_histogram: dict[str, int] = Field(default_factory=dict)
    engagement: ModelSOEngagementRangeProfile | None = None


class ModelSOBatteryArmComparison(BaseModel):
    """Seed-matched arm-vs-arm decisiveness (paired_comparison reused AS-IS).

    DECISIVE when the paired CI excludes even odds — the ``effect_size``
    (win_rate - 0.5) CI excluding zero, per the design's framing.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    arm_x: str
    arm_y: str
    comparison: ModelSOPairedComparison
    decisive: bool


class ModelSOActionDivergence(BaseModel):
    """Total-variation distance between two arms' action distributions."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    arm_x: str
    arm_y: str
    total_variation: float = Field(ge=0.0, le=1.0)


class ModelSOBatteryReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    experiment_id: str
    content_hash: str
    generated_at: datetime
    n_seeds: int = Field(ge=1)
    cells_total: int = Field(ge=1)
    cells_completed: int = Field(ge=0)
    pairing_rule: str
    metrics: tuple[SOBatteryMetric, ...]
    arms: tuple[ModelSOBatteryArmReport, ...]
    comparisons: tuple[ModelSOBatteryArmComparison, ...] = ()
    action_divergences: tuple[ModelSOActionDivergence, ...] = ()


class _CellScan:
    """Everything the projection needs from one scored cell's events."""

    def __init__(self) -> None:
        self.outcome: SOSeedWinner = SOSeedWinner.DRAW
        self.actions: Counter[str] = Counter()
        self.fire_ranges: list[int] = []
        self.llm_calls = 0


def _scan_cell(ledger: SQLiteLedger, cell: ModelSOBatteryCell) -> _CellScan:
    scan = _CellScan()
    positions: dict[str, tuple[int, int]] = {}
    subject = cell.subject_mech_id
    for event in ledger.read_all(cell.match_id):
        event_type = event.event_type
        if event_type is SOEventType.MATCH_STARTED:
            for mech in event.payload["mechs"]:
                position = mech["position"]
                positions[str(mech["mech_id"])] = (int(position["x"]), int(position["y"]))
        elif event_type is SOEventType.MOVEMENT_RESOLVED:
            to_cell = event.payload["to"]
            positions[event.subject.mech_id] = (int(to_cell["x"]), int(to_cell["y"]))
        elif event_type is SOEventType.PILOT_DECISION_MADE:
            if event.subject.mech_id == subject:
                scan.actions[str(event.payload["action"])] += 1
        elif event_type is SOEventType.WEAPON_FIRED:
            if event.subject.mech_id == subject and len(positions) == 2:
                (ax, ay), (bx, by) = positions.values()
                scan.fire_ranges.append(max(abs(ax - bx), abs(ay - by)))
        elif event_type is SOEventType.LLM_COMPLETION_REQUESTED:
            scan.llm_calls += 1
        elif event_type is SOEventType.MATCH_SCORED and event.payload.get("kind") == _SCORED_KIND:
            if bool(event.payload["is_draw"]):
                scan.outcome = SOSeedWinner.DRAW
            elif str(event.payload["winner_player_id"]) == cell.subject_player_id:
                scan.outcome = SOSeedWinner.CANDIDATE
            else:
                scan.outcome = SOSeedWinner.PARENT
    return scan


def _engagement_profile(fire_ranges: list[int]) -> ModelSOEngagementRangeProfile:
    if not fire_ranges:
        return ModelSOEngagementRangeProfile(n_fires=0)
    return ModelSOEngagementRangeProfile(
        n_fires=len(fire_ranges),
        mean_range=statistics.fmean(fire_ranges),
        median_range=float(statistics.median(fire_ranges)),
        min_range=min(fire_ranges),
        max_range=max(fire_ranges),
    )


def _total_variation(hist_x: Counter[str], hist_y: Counter[str]) -> float:
    """0.5 * L1 distance between the two normalized action distributions."""
    total_x = sum(hist_x.values())
    total_y = sum(hist_y.values())
    keys = set(hist_x) | set(hist_y)
    return 0.5 * sum(abs(hist_x[key] / total_x - hist_y[key] / total_y) for key in keys)


def _seed_results(
    cells: dict[str, dict[int, dict[str, SOSeedWinner]]], arm_id: str
) -> dict[int, SOSeedWinner]:
    """Fold each seed's side-swapped pair into one seed-level result.

    ``aggregate_pair`` (DuelEvaluator, Decision #2) reused as-is: a subject
    that wins BOTH sides of the seed wins the seed; loses both, loses it;
    anything mixed is a seed-draw. Seeds missing either side are skipped.
    """
    results: dict[int, SOSeedWinner] = {}
    for seed, sides in cells[arm_id].items():
        if "a" in sides and "b" in sides:
            results[seed] = aggregate_pair(sides["a"], sides["b"])
    return results


def compute_battery_report(
    experiment: ModelSOBatteryExperiment,
    ledger: SQLiteLedger,
    *,
    generated_at: datetime,
) -> ModelSOBatteryReport:
    """Project the shared ledger into the battery report (pure compute)."""
    seeds = expanded_seeds(experiment)
    universe = battery_universe(experiment)
    scored = scored_cell_match_ids(ledger, experiment)
    target_n = effective_target_n(experiment)

    scans: dict[str, list[tuple[ModelSOBatteryCell, _CellScan]]] = {
        arm.arm_id: [] for arm in experiment.arms
    }
    seed_outcomes: dict[str, dict[int, dict[str, SOSeedWinner]]] = {
        arm.arm_id: {} for arm in experiment.arms
    }
    for cell in universe:
        if cell.match_id not in scored:
            continue
        scan = _scan_cell(ledger, cell)
        scans[cell.arm_id].append((cell, scan))
        seed_outcomes[cell.arm_id].setdefault(cell.seed, {})[cell.side] = scan.outcome

    want_drift = SOBatteryMetric.ACTION_CATEGORY_DIVERGENCE in experiment.metrics
    want_engagement = SOBatteryMetric.ENGAGEMENT_RANGE_PROFILE in experiment.metrics
    want_comparisons = SOBatteryMetric.ARM_VS_ARM_DECISIVENESS in experiment.metrics

    arm_reports: list[ModelSOBatteryArmReport] = []
    histograms: dict[str, Counter[str]] = {}
    for arm in experiment.arms:
        arm_scans = scans[arm.arm_id]
        achieved_n = len(arm_scans)
        wins = sum(1 for _, scan in arm_scans if scan.outcome is SOSeedWinner.CANDIDATE)
        losses = sum(1 for _, scan in arm_scans if scan.outcome is SOSeedWinner.PARENT)
        draws = achieved_n - wins - losses
        decisive_n = wins + losses
        if decisive_n == 0:
            win_rate, ci_low, ci_high = 0.5, 0.0, 1.0
        else:
            win_rate = wins / decisive_n
            ci_low, ci_high = wilson_interval(wins, decisive_n)
        llm_calls = sum(scan.llm_calls for _, scan in arm_scans)
        stop_reason = arm_stop_reason(
            achieved_n=achieved_n,
            decisive_n=decisive_n,
            subject_wins=wins,
            llm_calls=llm_calls,
            target_n=target_n,
            stopping_rule=experiment.stopping_rule,
            max_calls_per_arm=experiment.max_calls_per_arm,
        )
        histogram: Counter[str] = Counter()
        for _, scan in arm_scans:
            histogram.update(scan.actions)
        histograms[arm.arm_id] = histogram
        fire_ranges = [r for _, scan in arm_scans for r in scan.fire_ranges]
        arm_reports.append(
            ModelSOBatteryArmReport(
                arm_id=arm.arm_id,
                target_n=target_n,
                achieved_n=achieved_n,
                decisive_n=decisive_n,
                subject_wins=wins,
                subject_losses=losses,
                draws=draws,
                win_rate=win_rate,
                ci_low=ci_low,
                ci_high=ci_high,
                ci_half_width=(ci_high - ci_low) / 2,
                # No rule stopped it and it is incomplete => someone did (§4).
                stop_reason=stop_reason
                if stop_reason is not None
                else SOBatteryStopReason.OPERATOR_ABORT,
                llm_calls=llm_calls,
                max_calls_per_arm=experiment.max_calls_per_arm,
                action_histogram=dict(sorted(histogram.items())) if want_drift else {},
                engagement=_engagement_profile(fire_ranges) if want_engagement else None,
            )
        )

    comparisons: list[ModelSOBatteryArmComparison] = []
    divergences: list[ModelSOActionDivergence] = []
    arm_ids = [arm.arm_id for arm in experiment.arms]
    for i, arm_x in enumerate(arm_ids):
        for arm_y in arm_ids[i + 1 :]:
            if want_comparisons:
                results_x = _seed_results(seed_outcomes, arm_x)
                results_y = _seed_results(seed_outcomes, arm_y)
                common = sorted(set(results_x) & set(results_y))
                outcomes = [
                    ModelSOSeedOutcome(
                        seed=seed,
                        winner=_pairwise_winner(results_x[seed], results_y[seed]),
                        candidate_overloads=0,
                        parent_overloads=0,
                    )
                    for seed in common
                ]
                comparison = paired_comparison(outcomes)
                comparisons.append(
                    ModelSOBatteryArmComparison(
                        arm_x=arm_x,
                        arm_y=arm_y,
                        comparison=comparison,
                        decisive=comparison.ci_low > 0.5 or comparison.ci_high < 0.5,
                    )
                )
            if want_drift and histograms[arm_x] and histograms[arm_y]:
                divergences.append(
                    ModelSOActionDivergence(
                        arm_x=arm_x,
                        arm_y=arm_y,
                        total_variation=_total_variation(histograms[arm_x], histograms[arm_y]),
                    )
                )

    return ModelSOBatteryReport(
        experiment_id=experiment.experiment_id,
        content_hash=experiment_content_hash(experiment),
        generated_at=generated_at,
        n_seeds=len(seeds),
        cells_total=len(universe),
        cells_completed=len(scored),
        pairing_rule=experiment.pairing_rule,
        metrics=experiment.metrics,
        arms=tuple(arm_reports),
        comparisons=tuple(comparisons),
        action_divergences=tuple(divergences),
    )


def _pairwise_winner(result_x: SOSeedWinner, result_y: SOSeedWinner) -> SOSeedWinner:
    """McNemar framing on one shared seed: which arm did better on it."""
    rank_x = _SEED_RESULT_RANK[result_x]
    rank_y = _SEED_RESULT_RANK[result_y]
    if rank_x > rank_y:
        return SOSeedWinner.CANDIDATE  # arm_x better on this seed
    if rank_y > rank_x:
        return SOSeedWinner.PARENT  # arm_y better on this seed
    return SOSeedWinner.DRAW  # concordant


def render_markdown(report: ModelSOBatteryReport) -> str:
    """The plain arm-comparison table + drift sections (files first, §6)."""
    lines: list[str] = [
        f"# Battery report: {report.experiment_id}",
        "",
        f"- generated_at: {report.generated_at.isoformat()}",
        f"- experiment content hash: `{report.content_hash}`",
        f"- pre-registered seeds: {report.n_seeds} "
        f"(pairing: {report.pairing_rule}; cells = arms x seeds x 2 sides)",
        f"- cells completed: {report.cells_completed} / {report.cells_total}",
        "",
        "## Arms (subject win rate over decisive cells, Wilson 95% CI)",
        "",
        "| arm | target_n | achieved_n | decisive_n | W-L-D | win_rate | 95% CI "
        "| CI half-width | stop_reason | llm_calls |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for arm in report.arms:
        budget = f" / {arm.max_calls_per_arm}" if arm.max_calls_per_arm is not None else ""
        lines.append(
            f"| {arm.arm_id} | {arm.target_n} | {arm.achieved_n} | {arm.decisive_n} "
            f"| {arm.subject_wins}-{arm.subject_losses}-{arm.draws} | {arm.win_rate:.3f} "
            f"| [{arm.ci_low:.3f}, {arm.ci_high:.3f}] | ±{arm.ci_half_width:.3f} "
            f"| {arm.stop_reason.value} | {arm.llm_calls}{budget} |"
        )
    if report.comparisons:
        lines += [
            "",
            "## Arm vs arm (seed-matched pairs, exact binomial sign test)",
            "",
            "| arm_x | arm_y | paired seeds | x_better | y_better | ties | p | "
            "x win rate 95% CI | decisive |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for row in report.comparisons:
            comparison = row.comparison
            lines.append(
                f"| {row.arm_x} | {row.arm_y} | {comparison.n_seeds} "
                f"| {comparison.candidate_wins} | {comparison.parent_wins} "
                f"| {comparison.draws} | {comparison.p_value:.4f} "
                f"| [{comparison.ci_low:.3f}, {comparison.ci_high:.3f}] "
                f"| {'YES' if row.decisive else 'no'} |"
            )
    if report.action_divergences:
        lines += [
            "",
            "## Action-category distribution divergence (total variation)",
            "",
            "| arm_x | arm_y | total_variation |",
            "|---|---|---|",
        ]
        for divergence in report.action_divergences:
            lines.append(
                f"| {divergence.arm_x} | {divergence.arm_y} | {divergence.total_variation:.4f} |"
            )
    engagement_rows = [(arm.arm_id, arm.engagement) for arm in report.arms if arm.engagement]
    if engagement_rows:
        lines += [
            "",
            "## Engagement-range profile (subject WEAPON_FIRED distances)",
            "",
            "| arm | n_fires | mean | median | min | max |",
            "|---|---|---|---|---|---|",
        ]
        for arm_id, profile in engagement_rows:
            assert profile is not None
            if profile.n_fires == 0:
                lines.append(f"| {arm_id} | 0 | - | - | - | - |")
            else:
                lines.append(
                    f"| {arm_id} | {profile.n_fires} | {profile.mean_range:.2f} "
                    f"| {profile.median_range:.1f} | {profile.min_range} "
                    f"| {profile.max_range} |"
                )
    lines.append("")
    return "\n".join(lines)


def write_battery_report(report: ModelSOBatteryReport, output_dir: Path) -> dict[str, Path]:
    """Write report.md + summary.yaml + summary.json (learn-experiment precedent)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    data = report.model_dump(mode="json")
    markdown_path = output_dir / "report.md"
    yaml_path = output_dir / "summary.yaml"
    json_path = output_dir / "summary.json"
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    yaml_path.write_text(
        yaml.dump(data, default_flow_style=False, sort_keys=True, allow_unicode=True),
        encoding="utf-8",
    )
    json_path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {"markdown": markdown_path, "yaml": yaml_path, "json": json_path}


__all__ = [
    "ModelSOActionDivergence",
    "ModelSOBatteryArmComparison",
    "ModelSOBatteryArmReport",
    "ModelSOBatteryReport",
    "ModelSOEngagementRangeProfile",
    "compute_battery_report",
    "render_markdown",
    "write_battery_report",
]
