"""Controlled comparisons preserve failed cases and reject mismatched game artifacts."""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.transfer_analysis import analyze_transfer, battle_metrics

pytestmark = pytest.mark.unit


def _battle(winner: str) -> dict[str, Any]:
    state = rules.initial_state()
    raw = state.model_dump(mode="json")
    raw["number"] = rules.ROUND_LIMIT
    if winner != "draw":
        raw["scores"][winner] = 1
    raw["tanks"]["blue-1"]["position"] = (5, 7)
    raw["tanks"]["blue-1"]["hull"] = 1
    state = rules.State.model_validate(raw)
    orders = {k: rules.Order(action="Hold", path=()) for k in state.living}
    orders["red-1"] = rules.Order(action="Attack", path=(), target="blue-1")
    if winner == "draw":
        # No hull tiebreak when the round limit decides this fixture.
        orders["red-1"] = rules.Order(action="Hold", path=())
        raw["tanks"]["blue-1"]["hull"] = rules.MAX_HULL
        state = rules.State.model_validate(raw)
    row = rules.resolve_round(state, orders)
    assert row.winner == winner
    return {
        "initial": state.model_dump(mode="json"),
        "rounds": [row.model_dump(mode="json")],
        "winner": row.winner,
    }


def test_realized_damage_and_home_counts_are_receiver_relative() -> None:
    battle = _battle("red")
    red = battle_metrics(battle, "red")
    blue = battle_metrics(battle, "blue")
    assert (red["outcome"], blue["outcome"]) == ("win", "loss")
    assert red["damage_dealt"] == blue["damage_taken"] == 1
    assert red["both_allies_alive_home_rounds"] == 1
    assert blue["both_allies_alive_home_rounds"] == 0


@pytest.mark.parametrize(
    ("sniper_start", "sniper_path", "blocked", "in_range"),
    [
        ((7, 11), ((8, 11),), 1, 1),  # Sniper moves behind the corner of a wall.
        ((7, 11), (), 0, 1),
        ((14, 10), (), 1, 0),
    ],
)
def test_cover_uses_actual_positions_and_tracks_range_separately(
    sniper_start: rules.Cell, sniper_path: rules.Route, blocked: int, in_range: int
) -> None:
    raw = rules.initial_state().model_dump(mode="json")
    raw["number"] = rules.ROUND_LIMIT
    raw["tanks"]["red-1"]["position"] = (5, 7)
    raw["tanks"]["blue-2"]["position"] = sniper_start
    state = rules.State.model_validate(raw)
    orders = {k: rules.Order(action="Hold", path=()) for k in state.living}
    orders["red-1"] = rules.Order(action="Hold", path=((6, 7),))
    orders["blue-2"] = rules.Order(action="Hold", path=sniper_path)
    end = rules.resolve_round(state, orders)
    battle = {"initial": raw, "rounds": [end.model_dump(mode="json")], "winner": end.winner}
    assert battle_metrics(battle, "red")["brawler_cover"] == {
        "advances": 1,
        "wall_blocked": blocked,
        "in_range": in_range,
        "in_range_wall_blocked": in_range * blocked,
    }
    assert battle_metrics(battle, "blue")["brawler_cover"]["advances"] == 0


def test_cover_reports_unmeasured_for_ambiguous_roster() -> None:
    battle = _battle("draw")
    for state in (battle["initial"], battle["rounds"][0]["state"]):
        state["tanks"]["blue-1"]["loadout"] = "sniper"
    assert battle_metrics(battle, "red")["brawler_cover"] is None
    assert battle_metrics(battle, "blue")["brawler_cover"] is None


def test_pairing_counts_only_matching_finished_slots(tmp_path: Path) -> None:
    report: dict[str, Any] = {"version": "squad-lab-report.v1", "cases": []}

    def add(arm: str, seat: str, repeat: int, status: str, winner: str, model: str) -> None:
        case_id = f"{model}-{arm}-{seat}-{repeat}"
        corpus = [] if arm == "empty" else ["teacher"]
        row = {
            "case_id": case_id,
            "experiment_id": "matched",
            "arm": arm,
            "receiver_seat": seat,
            "repeat": repeat,
            "inputs": {
                "manifest_sha256": "pinned",
                "rules_sha256": "frozen",
                "receiver": {"model": model},
                "opponent": {"model": "fixed"},
                "evaluation": {"size": 20},
                "variant": {
                    "context_bytes": 64 if corpus else 0,
                    "briefing": "fixed" if corpus else "none",
                    "corpora": corpus,
                },
                "corpus_sha256": corpus,
            },
        }
        file = case_id + ".json"
        report["cases"].append({**row, "file": file, "status": status})
        if status == "complete":
            battle = _battle(winner)
            payload = json.dumps(battle, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
            (tmp_path / file).write_text(
                json.dumps(
                    {
                        **row,
                        "version": "squad-lab-case.v1",
                        "result": battle,
                        "result_sha256": hashlib.sha256(payload.encode()).hexdigest(),
                    }
                )
            )

    add("empty", "red", 1, "complete", "blue", "A")
    add("example", "red", 1, "complete", "draw", "A")
    add("empty", "blue", 1, "failed", "", "A")
    add("example", "blue", 1, "complete", "blue", "A")
    add("example", "blue", 2, "pending", "", "A")
    add("example", "red", 1, "complete", "red", "B")
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report))
    analysis = analyze_transfer(path)
    assert analysis["expected"] == 6
    a, b = analysis["strata"]
    example = next(arm for arm in a["arms"] if arm["id"] == "example")
    assert example["wins"] == example["draws"] == 1
    assert example["completed"] == 2 and example["expected"] == 3
    assert example["brawler_cover"] == {
        "measured_games": 2,
        "advances": 0,
        "wall_blocked": 0,
        "in_range": 0,
        "in_range_wall_blocked": 0,
    }
    comparison = example["versus_control"]
    assert comparison["complete_pairs"] == 1
    assert comparison["transitions"] == {"loss_to_draw": 1}
    assert comparison["mean_treatment_minus_control"]["result_points"] == 0.5
    assert comparison["unpaired"] == {
        "failed_control/complete_treatment": 1,
        "absent_control/pending_treatment": 1,
    }
    assert b["arms"][0]["comparison_unavailable"] == "missing_control"
    case_path = tmp_path / "A-empty-red-1.json"
    case = json.loads(case_path.read_text())
    case["result"]["winner"] = "red"
    case_path.write_text(json.dumps(case))
    with pytest.raises(ValueError, match="checksum mismatch"):
        analyze_transfer(path)


def test_corpus_bytes_prepared_for_scripted_seat_never_count_as_exposure() -> None:
    from steel_onslaught.v2.transfer_analysis import _context_evidence

    result: dict[str, Any] = {
        "context": {
            "bytes": 48,
            "sha256": "digest",
            "source_ids": ["example-1"],
            "excerpts": [{"pilot": "Astra", "source": "example-1", "fact": "result"}],
        },
        "seats": {"red": {"kind": "scripted", "contextSha256": "empty"}},
        "briefing": {"selected": ["outcomes"]},
    }
    scripted = _context_evidence(result, "red")
    assert scripted["prepared_bytes"] == 48 and scripted["delivered_bytes"] == 0
    assert not scripted["delivered_sources"]
    result["seats"]["red"] = {"kind": "codex", "contextSha256": "digest"}
    model = _context_evidence(result, "red")
    assert model["delivered_teacher_models"] == ["Astra"] and model["delivered_bytes"] == 48


def test_each_exact_public_excerpt_counts_once_per_exposed_game() -> None:
    from steel_onslaught.v2.transfer_analysis import _context_evidence, _exposure

    fact = {"pilot": "Astra", "source": "case-1", "fact": "orders", "round": 2, "move": "hold"}
    reordered = dict(reversed(fact.items()))
    alternate = {**fact, "move": "advance"}
    result: dict[str, Any] = {
        "context": {
            "bytes": 256,
            "sha256": "transmitted",
            "source_ids": ["case-1"],
            "excerpts": [fact, reordered, alternate],
        },
        "seats": {"red": {"kind": "codex", "contextSha256": "transmitted"}},
        "briefing": {"selected": []},
    }
    complete = _context_evidence(result, "red")
    expected = hashlib.sha256(
        json.dumps(fact, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert len(complete["delivered_excerpt_ids"]) == 2
    assert complete["delivered_excerpt_ids"][expected] == {
        "source": "case-1",
        "fact": "orders",
        "round": 2,
        "question": None,
    }
    result["context"]["excerpts"] = [reordered]
    single = _context_evidence(result, "red")
    result["seats"]["red"]["kind"] = "scripted"
    scripted = _context_evidence(result, "red")
    summary = _exposure(
        {
            ("red", 1): {"context": complete, "metrics": {"outcome": "win"}},
            ("blue", 1): {"context": single, "metrics": {"outcome": "draw"}},
            ("red", 2): {"context": scripted, "metrics": {"outcome": "loss"}},
        }
    )
    associations = summary["descriptive_outcomes_by_presence"]["delivered_excerpt_ids"]
    assert associations[expected] == {"win": 1, "draw": 1, "loss": 0}
    (other,) = set(associations) - {expected}
    assert associations[other] == {"win": 1, "draw": 0, "loss": 0}
