"""Receiver-relative, paired measurements from completed public squad battles."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path
from typing import Any

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.rules import _distance

type Json = dict[str, Any]
_POINTS = {"win": 1.0, "draw": 0.5, "loss": 0.0}
_COVER_COUNTS = ("advances", "wall_blocked", "in_range", "in_range_wall_blocked")


def _brawler_cover(
    states: list[rules.State], allied: list[str], enemy: list[str]
) -> dict[str, int] | None:
    """Count resolved advances when the roster identifies a single brawler/sniper pair."""
    initial = states[0]
    brawlers = [k for k in allied if initial.tanks[k].loadout == "brawler"]
    snipers = [k for k in enemy if initial.tanks[k].loadout == "sniper"]
    if len(brawlers) != 1 or len(snipers) != 1:
        return None
    brawler, sniper = brawlers[0], snipers[0]
    relay = rules.enemy_relay(initial, brawler)
    weapon = rules.weapon_for("sniper", initial.tuning)
    counts = dict.fromkeys(_COVER_COUNTS, 0)
    for before, after in pairwise(states):
        if before.tanks[brawler].hull == 0 or before.tanks[sniper].hull == 0:
            break
        start, end = before.tanks[brawler].position, after.tanks[brawler].position
        if min(_distance(end, cell) for cell in relay) >= min(
            _distance(start, cell) for cell in relay
        ):
            continue
        sniper_end = after.tanks[sniper].position
        blocked = rules.shot_blocker(initial, sniper_end, end) is not None
        in_range = weapon.reaches(_distance(sniper_end, end))
        counts["advances"] += 1
        counts["wall_blocked"] += blocked
        counts["in_range"] += in_range
        counts["in_range_wall_blocked"] += in_range and blocked
    return counts


def battle_metrics(result: Json, receiver: rules.Team) -> Json:
    """Measure resolved play. Damage counts actual hull lost, excluding overkill."""
    rounds = result["rounds"]
    initial = rules.State.model_validate(result["initial"])
    if not rounds or result.get("winner") not in ("red", "blue", "draw"):
        raise ValueError("Expected a finished public squad battle")
    states = [initial, *(rules.State.model_validate(row["state"]) for row in rounds)]
    final = states[-1]
    if result["winner"] != final.winner:
        raise ValueError("Recorded winner disagrees with final squad state")
    rival = "blue" if receiver == "red" else "red"
    outcome = "draw" if final.winner == "draw" else ("win" if final.winner == receiver else "loss")
    allied = [k for k in rules.TANK_IDS if rules.team_of(k) == receiver]
    enemy = [k for k in rules.TANK_IDS if rules.team_of(k) == rival]
    home_is_west = (receiver == "red") != initial.mirrored
    home_rounds = contested = 0
    for row in rounds:
        tanks = row["state"]["tanks"]
        # Both starting tanks must still be alive. On odd boards the center column is neutral.
        if all(
            tanks[k]["hull"] > 0
            and (
                2 * tanks[k]["position"][0] < initial.size - 1
                if home_is_west
                else 2 * tanks[k]["position"][0] > initial.size - 1
            )
            for k in allied
        ):
            home_rounds += 1
        contested += sum(
            e["kind"] == "contested" and e.get("team") == receiver for e in row["events"]
        )
    return {
        "outcome": outcome,
        "result_points": _POINTS[outcome],
        "relay_score": final.scores[receiver],
        "opponent_relay_score": final.scores[rival],
        "damage_dealt": sum(initial.tanks[k].hull - final.tanks[k].hull for k in enemy),
        "damage_taken": sum(initial.tanks[k].hull - final.tanks[k].hull for k in allied),
        "rounds": len(rounds),
        "both_allies_alive_home_rounds": home_rounds,
        "enemy_relay_contested_rounds": contested,
        "brawler_cover": _brawler_cover(states, allied, enemy),
    }


type Slot = tuple[str, int]
type Observations = dict[Slot, Json]
_MEASURES = (
    "result_points",
    "relay_score",
    "opponent_relay_score",
    "damage_dealt",
    "damage_taken",
    "rounds",
    "both_allies_alive_home_rounds",
    "enemy_relay_contested_rounds",
)


def _context_evidence(result: Json, seat: str) -> Json:
    context = result["context"]
    role = result["seats"][seat]
    received = role["kind"] != "scripted" and role["contextSha256"] == context["sha256"]
    # Hash the entire public fact, including its question tag when present. Distinct
    # orders, results, or selected public fields must retain their own identity.
    delivered = {
        hashlib.sha256(_key(fact).encode()).hexdigest(): {
            "source": fact["source"],
            "fact": fact["fact"],
            "round": fact.get("round"),
            "question": fact.get("question"),
        }
        for fact in context["excerpts"]
        if received and context["bytes"] > 0
    }
    return {
        "delivered_excerpt_ids": delivered,
        "prepared_bytes": context["bytes"],
        "delivered_bytes": context["bytes"] if received else 0,
        "selected_questions": result["briefing"]["selected"],
        "delivered_sources": context["source_ids"] if received else [],
        "delivered_fact_types": sorted({fact["fact"] for fact in context["excerpts"]})
        if received
        else [],
        "delivered_teacher_models": sorted({fact["pilot"] for fact in context["excerpts"]})
        if received
        else [],
    }


def _exposure(observations: Observations) -> Json:
    recorded = [row for _, row in sorted(observations.items()) if "context" in row]
    by_field: Json = {}
    for field in (
        "selected_questions",
        "delivered_sources",
        "delivered_teacher_models",
        "delivered_fact_types",
        "delivered_excerpt_ids",
    ):
        associations: dict[str, Counter[str]] = defaultdict(Counter)
        for row in recorded:
            for item in set(row["context"][field]):
                associations[item][row["metrics"]["outcome"]] += 1
        by_field[field] = {
            item: {outcome: counts[outcome] for outcome in _POINTS}
            for item, counts in sorted(associations.items())
        }
    return {
        "games_with_context_record": len(recorded),
        "games_receiving_nonempty_context": sum(
            row["context"]["delivered_bytes"] > 0 for row in recorded
        ),
        "prepared_bytes_per_game": [row["context"]["prepared_bytes"] for row in recorded],
        "delivered_bytes_per_game": [row["context"]["delivered_bytes"] for row in recorded],
        "descriptive_outcomes_by_presence": by_field,
    }


def _summary(observations: Observations) -> Json:
    statuses = Counter(row["status"] for row in observations.values())
    complete = [row["metrics"] for row in observations.values() if "metrics" in row]
    outcomes = Counter(row["outcome"] for row in complete)
    cover = [row["brawler_cover"] for row in complete if row["brawler_cover"] is not None]
    return {
        "expected": len(observations),
        "status_counts": dict(sorted(statuses.items())),
        "context": _exposure(observations),
        "completed": len(complete),
        "wins": outcomes["win"],
        "draws": outcomes["draw"],
        "losses": outcomes["loss"],
        "brawler_cover": {
            "measured_games": len(cover),
            **{key: sum(game[key] for game in cover) for key in _COVER_COUNTS},
        },
        "means": {
            key: sum(row[key] for row in complete) / len(complete) if complete else None
            for key in _MEASURES
        },
    }


def _paired(treatment: Observations, control: Observations) -> Json:
    """Pair before computing means. A missing control never contributes an outcome."""
    transitions: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    missing: Counter[str] = Counter()
    pairs = []
    for seat, repeat in sorted(treatment):
        right = treatment[(seat, repeat)]
        left = control.get((seat, repeat))
        if "metrics" not in right or left is None or "metrics" not in left:
            left_status = left["status"] if left is not None else "absent"
            missing[f"{left_status}_control/{right['status']}_treatment"] += 1
            continue
        a, b = left["metrics"], right["metrics"]
        flip = f"{a['outcome']}_to_{b['outcome']}"
        transitions[flip] += 1
        delta = {k: b[k] - a[k] for k in _MEASURES}
        totals.update(delta)
        pairs.append(
            {
                "seat": seat,
                "repeat": repeat,
                "control_case": left["case_id"],
                "treatment_case": right["case_id"],
                "transition": flip,
                "delta": delta,
            }
        )
    n = len(pairs)
    return {
        "expected_treatments": len(treatment),
        "complete_pairs": n,
        "unpaired": dict(sorted(missing.items())),
        "transitions": dict(sorted(transitions.items())),
        "mean_treatment_minus_control": {k: totals[k] / n if n else None for k in _MEASURES},
        "pairs": pairs,
    }


def _key(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _is_control(variant: Json) -> bool:
    return (
        variant["briefing"] == "none"
        and variant["context_bytes"] == 0
        and not variant["corpora"]
        and not variant.get("strategy_prompt")
    )


def analyze_transfer(report_path: Path) -> Json:
    """Read the runner's report and pair each arm against an unambiguous no-context control."""
    report = json.loads(report_path.read_bytes())
    if report["version"] != "squad-lab-report.v1":
        raise ValueError("Expected a squad-lab-report.v1 manifest")
    groups: dict[str, dict[str, Observations]] = defaultdict(dict)
    ids: set[str] = set()
    excerpt_lookup: Json = {}
    base = report_path.resolve().parent
    for row in report["cases"]:
        case_id = row["case_id"]
        seat = row["receiver_seat"]
        repeat = row["repeat"]
        if seat not in ("red", "blue") or type(repeat) is not int or repeat < 1:
            raise ValueError("Invalid receiver seat or repeat")
        if case_id in ids:
            raise ValueError(f"Duplicate case ID {case_id}")
        ids.add(case_id)
        inputs = row["inputs"]
        # Freeze every non-treatment dimension. Newly added rules/profile fields must
        # stay identical before a pair is counted.
        stratum = {k: v for k, v in inputs.items() if k not in ("variant", "corpus_sha256")}
        stratum["experiment_id"] = row["experiment_id"]
        arm = {
            "id": row["arm"],
            "variant": inputs["variant"],
            "corpus_sha256": inputs["corpus_sha256"],
        }
        slots = groups[_key(stratum)].setdefault(_key(arm), {})
        slot = (seat, repeat)
        if slot in slots:
            raise ValueError(f"Duplicate seat/repeat in arm {row['arm']}")
        status = row["status"]
        entry = {"case_id": case_id, "status": status}
        if status == "complete":
            path = (base / row["file"]).resolve()
            if not path.is_relative_to(base):
                raise ValueError("Case artifact must be inside the study directory")
            case = json.loads(path.read_bytes())
            if case["version"] != "squad-lab-case.v1" or any(
                case[field] != row[field]
                for field in (
                    "case_id",
                    "experiment_id",
                    "arm",
                    "receiver_seat",
                    "repeat",
                    "inputs",
                )
            ):
                raise ValueError(f"Case identity or inputs mismatch for {case_id}")
            digest = hashlib.sha256(_key(case["result"]).encode()).hexdigest()
            if digest != case["result_sha256"]:
                raise ValueError(f"Result checksum mismatch for {case_id}")
            entry["metrics"] = battle_metrics(case["result"], seat)
            if "context" in case["result"]:
                entry["context"] = _context_evidence(case["result"], seat)
                excerpt_lookup.update(entry["context"]["delivered_excerpt_ids"])
        elif status not in ("pending", "failed"):
            raise ValueError(f"Unknown study case status {status}")
        slots[slot] = entry

    strata = []
    for key, arms in sorted(groups.items()):
        controls = [k for k in arms if _is_control(json.loads(k)["variant"])]
        summaries = []
        for arm_key, observations in sorted(arms.items()):
            arm_info = json.loads(arm_key)
            summary = {**arm_info, **_summary(observations)}
            if arm_key not in controls:
                if len(controls) == 1:
                    summary["versus_control"] = _paired(observations, arms[controls[0]])
                    summary["versus_control"]["control_arm"] = json.loads(controls[0])["id"]
                else:
                    summary["comparison_unavailable"] = (
                        "missing_control" if not controls else "ambiguous_controls"
                    )
            summaries.append(summary)
        strata.append({"matching_inputs": json.loads(key), "arms": summaries})
    return {
        "version": "squad-transfer-analysis.v1",
        "expected": len(ids),
        "excerpt_lookup": dict(sorted(excerpt_lookup.items())),
        "strata": strata,
    }
