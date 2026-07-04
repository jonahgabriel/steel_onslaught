"""Match-quality projection over battery / run ledgers (mechanic-measurement §2b).

Supplements the `so battery` stats projection (win-rate CIs, decisiveness,
drift) with the MECHANIC-quality metrics the mechanic-measurement design
defines for symmetric-rule questions: match-length distribution, activity
(movement / fire per match), and action-category Shannon entropy — plus
seed-and-side-matched paired sign tests between two arms.

Pure compute over recorded events — no new match execution, no state of its
own. Statistics reuse ``learning/stats.py`` (``wilson_interval``,
``exact_binomial_sign_test``) as-is; the only added machinery is the
textbook distribution-free ORDER-STATISTIC 95% CI for a median (sign-test
inversion via the exact binomial CDF), because a median claim without a CI
width is unreportable per the battery-statsig design §4.

Two cell sources, unified into one per-cell metric row:

- ``--experiment <ref> --ledger <path>``: a battery ledger — cells are the
  experiment contract's pre-registered universe, completion gated on
  MATCH_SCORED (same rule as the runner).
- ``--control-dir <dir> --control-arm-id <arm>``: a directory of one-match
  ``so run`` ledgers named ``cell.<arm_id>.<seed>.<side>.sqlite3`` (the
  pinned-checkout control-arm convention from the terrain rev-2 intent
  prereg). The subject sits in seat A on side ``a`` and seat B on side ``b``,
  exactly like a battery cell.

Usage:
    uv run python scripts/battery_quality_metrics.py \
        --experiment terrain_rev2_intent_v1 --ledger <battery.sqlite3> \
        --control-dir <dir> --control-arm-id rev1_foundry \
        --pair rev2_foundry:rev1_foundry --out-json <summary.json>
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
from collections import Counter
from pathlib import Path

from steel_onslaught.battery.cells import battery_universe, scored_cell_match_ids
from steel_onslaught.contracts.experiment import (
    DEFAULT_EXPERIMENTS_DIR,
    load_experiment,
)
from steel_onslaught.events.envelope import SOEventType
from steel_onslaught.learning.stats import exact_binomial_sign_test, wilson_interval
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger

_SCORED_KIND = "steel_onslaught.match_scored"
_CONTROL_CELL_RE = re.compile(
    r"^cell\.(?P<arm>[a-z0-9_-]+)\.(?P<seed>\d+)\.(?P<side>[ab])\.sqlite3$"
)


class CellMetrics:
    """Everything the quality projection needs from one scored cell."""

    def __init__(self, arm_id: str, seed: int, side: str) -> None:
        self.arm_id = arm_id
        self.seed = seed
        self.side = side
        self.ticks: int = 0
        self.outcome: str = "draw"  # win | loss | draw, for the subject
        self.movement_total: int = 0
        self.movement_subject: int = 0
        self.fires_total: int = 0
        self.fires_subject: int = 0
        self.fires_opponent: int = 0
        self.actions_total: Counter[str] = Counter()
        self.actions_subject: Counter[str] = Counter()

    @property
    def subject_mech_id(self) -> str:
        return f"mech.{self.side}.01"

    @property
    def subject_player_id(self) -> str:
        return f"player.{self.side}"


def scan_match(ledger: SQLiteLedger, match_id: str, cell: CellMetrics) -> CellMetrics:
    """Fold one recorded match's events into the cell's metric row."""
    subject = cell.subject_mech_id
    for event in ledger.read_all(match_id):
        event_type = event.event_type
        if event_type is SOEventType.MOVEMENT_RESOLVED:
            cell.movement_total += 1
            if event.subject.mech_id == subject:
                cell.movement_subject += 1
        elif event_type is SOEventType.WEAPON_FIRED:
            cell.fires_total += 1
            if event.subject.mech_id == subject:
                cell.fires_subject += 1
            else:
                cell.fires_opponent += 1
        elif event_type is SOEventType.PILOT_DECISION_MADE:
            action = str(event.payload["action"])
            cell.actions_total[action] += 1
            if event.subject.mech_id == subject:
                cell.actions_subject[action] += 1
        elif event_type is SOEventType.MATCH_SCORED and event.payload.get("kind") == _SCORED_KIND:
            cell.ticks = int(event.payload["duration_ticks"])
            if bool(event.payload["is_draw"]):
                cell.outcome = "draw"
            elif str(event.payload["winner_player_id"]) == cell.subject_player_id:
                cell.outcome = "win"
            else:
                cell.outcome = "loss"
    return cell


def battery_cells(experiment_ref: str, ledger_path: Path) -> list[CellMetrics]:
    """Scored cells of a battery ledger, in pre-registered universe order."""
    path = Path(experiment_ref)
    if not path.is_file():
        path = DEFAULT_EXPERIMENTS_DIR / f"{experiment_ref}.yaml"
    experiment = load_experiment(path)
    ledger = SQLiteLedger(ledger_path)
    scored = scored_cell_match_ids(ledger, experiment)
    rows: list[CellMetrics] = []
    for cell in battery_universe(experiment):
        if cell.match_id not in scored:
            continue
        row = CellMetrics(cell.arm_id, cell.seed, cell.side)
        rows.append(scan_match(ledger, cell.match_id, row))
    return rows


def control_dir_cells(control_dir: Path, control_arm_id: str) -> list[CellMetrics]:
    """One-match `so run` ledgers as cells (pinned-checkout control arm)."""
    rows: list[CellMetrics] = []
    for ledger_file in sorted(control_dir.glob("cell.*.sqlite3")):
        matched = _CONTROL_CELL_RE.match(ledger_file.name)
        if matched is None or matched.group("arm") != control_arm_id:
            continue
        ledger = SQLiteLedger(ledger_file)
        match_ids = ledger.read_match_ids(event_type=SOEventType.MATCH_SCORED)
        if len(match_ids) != 1:
            raise ValueError(
                f"control cell ledger {ledger_file.name} holds {len(match_ids)} scored "
                "matches; expected exactly 1"
            )
        row = CellMetrics(control_arm_id, int(matched.group("seed")), matched.group("side"))
        rows.append(scan_match(ledger, match_ids[0], row))
    return rows


def median_ci_ranks(n: int, confidence: float = 0.95) -> tuple[int, int]:
    """Distribution-free CI ranks for the median (1-indexed, inclusive).

    Sign-test inversion: the largest L with P(Binomial(n, 1/2) < L) <= alpha/2
    gives [x_(L), x_(n+1-L)] with coverage >= confidence. Exact stdlib
    binomial CDF via math.comb — no scipy.
    """
    if n < 1:
        raise ValueError("median CI needs n >= 1")
    alpha = 1.0 - confidence
    denom = 1 << n
    cumulative = 0
    lower_rank = 1
    for k in range(n + 1):
        # P(X < k) before adding C(n, k)
        if cumulative / denom <= alpha / 2:
            lower_rank = k  # P(X < k) <= alpha/2 holds for L = k
        else:
            break
        cumulative += math.comb(n, k)
    lower_rank = max(lower_rank, 1)
    return lower_rank, n + 1 - lower_rank


def median_with_ci(values: list[int]) -> dict[str, float]:
    ordered = sorted(values)
    n = len(ordered)
    lo_rank, hi_rank = median_ci_ranks(n)
    quartiles = statistics.quantiles(ordered, n=4, method="inclusive") if n >= 2 else []
    return {
        "n": n,
        "median": float(statistics.median(ordered)),
        "ci95_low": float(ordered[lo_rank - 1]),
        "ci95_high": float(ordered[hi_rank - 1]),
        "iqr_low": float(quartiles[0]) if quartiles else float(ordered[0]),
        "iqr_high": float(quartiles[2]) if quartiles else float(ordered[-1]),
        "mean": statistics.fmean(ordered),
        "min": float(ordered[0]),
        "max": float(ordered[-1]),
    }


def shannon_entropy_bits(histogram: Counter[str]) -> float:
    total = sum(histogram.values())
    if total == 0:
        return 0.0
    return -sum(
        (count / total) * math.log2(count / total) for count in histogram.values() if count > 0
    )


def arm_summary(rows: list[CellMetrics]) -> dict[str, object]:
    wins = sum(1 for r in rows if r.outcome == "win")
    losses = sum(1 for r in rows if r.outcome == "loss")
    draws = sum(1 for r in rows if r.outcome == "draw")
    decisive_n = wins + losses
    win_ci = wilson_interval(wins, decisive_n)
    draw_ci = wilson_interval(draws, len(rows))
    actions_total: Counter[str] = Counter()
    actions_subject: Counter[str] = Counter()
    for r in rows:
        actions_total.update(r.actions_total)
        actions_subject.update(r.actions_subject)
    return {
        "n_cells": len(rows),
        "subject_wins": wins,
        "subject_losses": losses,
        "draws": draws,
        "decisive_n": decisive_n,
        "subject_win_rate_decisive": (wins / decisive_n) if decisive_n else None,
        "win_rate_wilson95": [win_ci[0], win_ci[1]],
        "draw_rate": draws / len(rows) if rows else None,
        "draw_rate_wilson95": [draw_ci[0], draw_ci[1]],
        "ticks": median_with_ci([r.ticks for r in rows]),
        "movement_per_match": median_with_ci([r.movement_total for r in rows]),
        "movement_subject_per_match": median_with_ci([r.movement_subject for r in rows]),
        "fires_per_match": median_with_ci([r.fires_total for r in rows]),
        "fires_subject_per_match": median_with_ci([r.fires_subject for r in rows]),
        "min_per_mech_fires_any_match": min(
            (min(r.fires_subject, r.fires_opponent) for r in rows), default=None
        ),
        "action_histogram_total": dict(sorted(actions_total.items())),
        "action_entropy_bits_total": shannon_entropy_bits(actions_total),
        "action_histogram_subject": dict(sorted(actions_subject.items())),
        "action_entropy_bits_subject": shannon_entropy_bits(actions_subject),
    }


def paired_sign_tests(rows_x: list[CellMetrics], rows_y: list[CellMetrics]) -> dict[str, object]:
    """Seed-and-side-matched paired sign tests, x vs y, per quality metric."""
    index_y = {(r.seed, r.side): r for r in rows_y}
    pairs = [(r, index_y[(r.seed, r.side)]) for r in rows_x if (r.seed, r.side) in index_y]
    result: dict[str, object] = {"n_pairs": len(pairs)}
    for metric in ("ticks", "movement_total", "fires_total"):
        up = sum(1 for x, y in pairs if getattr(x, metric) > getattr(y, metric))
        down = sum(1 for x, y in pairs if getattr(x, metric) < getattr(y, metric))
        ties = len(pairs) - up - down
        result[metric] = {
            "x_greater": up,
            "y_greater": down,
            "ties": ties,
            "p_two_sided": exact_binomial_sign_test(up, down),
        }
    rank = {"win": 1, "draw": 0, "loss": -1}
    up = sum(1 for x, y in pairs if rank[x.outcome] > rank[y.outcome])
    down = sum(1 for x, y in pairs if rank[x.outcome] < rank[y.outcome])
    result["subject_outcome"] = {
        "x_better": up,
        "y_better": down,
        "ties": len(pairs) - up - down,
        "p_two_sided": exact_binomial_sign_test(up, down),
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", help="Experiment ref (YAML path or registered id)")
    parser.add_argument("--ledger", type=Path, help="Battery ledger for --experiment")
    parser.add_argument("--control-dir", type=Path, help="Directory of cell.*.sqlite3 run ledgers")
    parser.add_argument("--control-arm-id", help="Arm id of the control-dir cells")
    parser.add_argument(
        "--pair",
        action="append",
        default=[],
        metavar="ARM_X:ARM_Y",
        help="Paired sign tests between two arms (repeatable)",
    )
    parser.add_argument("--out-json", type=Path, help="Write the machine summary here")
    args = parser.parse_args()

    rows: list[CellMetrics] = []
    if args.experiment:
        if not args.ledger:
            parser.error("--experiment requires --ledger")
        rows.extend(battery_cells(args.experiment, args.ledger))
    if args.control_dir:
        if not args.control_arm_id:
            parser.error("--control-dir requires --control-arm-id")
        rows.extend(control_dir_cells(args.control_dir, args.control_arm_id))
    if not rows:
        parser.error("no scored cells found — nothing to project")

    by_arm: dict[str, list[CellMetrics]] = {}
    for row in rows:
        by_arm.setdefault(row.arm_id, []).append(row)

    summary: dict[str, object] = {
        "arms": {arm_id: arm_summary(arm_rows) for arm_id, arm_rows in sorted(by_arm.items())},
        "paired": {},
    }
    paired: dict[str, object] = {}
    for pair_spec in args.pair:
        arm_x, _, arm_y = pair_spec.partition(":")
        if arm_x not in by_arm or arm_y not in by_arm:
            parser.error(f"--pair {pair_spec}: unknown arm (have {sorted(by_arm)})")
        paired[f"{arm_x}_vs_{arm_y}"] = paired_sign_tests(by_arm[arm_x], by_arm[arm_y])
    summary["paired"] = paired

    text = json.dumps(summary, indent=2, sort_keys=True)
    print(text)
    if args.out_json:
        args.out_json.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
