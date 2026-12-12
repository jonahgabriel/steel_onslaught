"""Ground transfer context in resolved games and exclude held-out openings and decisions."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any

import pytest

from steel_onslaught.v2 import squad_experiment
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2 import transfer_context as transfer

pytestmark = pytest.mark.unit


def _terminal_battle(match_id: str, *, size: int = 20) -> dict[str, Any]:
    """A red relay win with different public orders for the red and blue Brawlers."""
    raw = rules.initial_state(size=size).model_dump(mode="json")
    relay = min(rules.enemy_relay(rules.State.model_validate(raw), "red-1"))
    raw["tanks"]["red-1"]["position"] = [relay[0] - 1, relay[1]]
    raw["tanks"]["blue-1"]["position"] = [relay[0], relay[1] - 1]
    raw["scores"]["red"] = rules.SCORE_TARGET - 1
    state = rules.State.model_validate(raw)
    orders = {tank: rules.Order(path=(), action="Hold") for tank in state.living}
    orders["red-1"] = rules.Order(path=(relay,), action="Hold")
    orders["blue-1"] = rules.Order(path=(), action="Attack", target="red-1")
    turn = rules.resolve_round(state, orders)
    assert turn.state.winner == "red" and turn.state.tanks["red-1"].hull == 3
    return {
        "id": match_id,
        "gridSize": size,
        "mirrored": False,
        "loadouts": {unit: tank.loadout for unit, tank in state.tanks.items()},
        "initial": state.model_dump(mode="json"),
        "rounds": [turn.model_dump(mode="json")],
        "winner": turn.state.winner,
        "reason": turn.state.reason,
    }


def _experiment_report(match_id: str = "source-1", size: int = 20) -> dict[str, Any]:
    battle = _terminal_battle(match_id, size=size)
    return {
        "version": "squad-experiment.v2",
        "rulesVersion": rules.RULES_VERSION,
        "status": "complete",
        "pilot": "luna",
        "model": "gpt-6-luna",
        "gridSize": size,
        "requestedSeats": ["red"],
        "requestedConditions": ["baseline"],
        "trials": [{**battle, "seat": "red", "condition": "baseline", "outcome": "win"}],
    }


def _export(
    match_id: str = "source-1", *, size: int = 20, group: str = "practice-甲"
) -> dict[str, Any]:
    return transfer.export_transcript(
        _experiment_report(match_id, size), source_seat="red", group_id=group, trial_id=match_id
    )


def _corpus_bytes(*entries: dict[str, Any]) -> bytes:
    return json.dumps(transfer.make_corpus(entries), ensure_ascii=False).encode("utf-8")


@pytest.mark.parametrize("tamper", ["shot", "position", "score", "winner", "outcome", "reason"])
def test_export_rejects_report_that_disagrees_with_the_referee(tamper: str) -> None:
    report = _experiment_report()
    trial = report["trials"][0]
    turn = trial["rounds"][0]
    if tamper == "shot":
        shot = next(event for event in turn["events"] if event["kind"] == "shot")
        shot["amount"] = 0
    elif tamper == "position":
        turn["state"]["tanks"]["red-1"]["position"] = trial["initial"]["tanks"]["red-1"]["position"]
    elif tamper == "score":
        turn["state"]["scores"]["red"] = 2
    elif tamper == "winner":
        trial["winner"] = "blue"
    elif tamper == "outcome":
        trial["outcome"] = "loss"
    else:
        trial["reason"] = "elimination"
    with pytest.raises(ValueError):
        transfer.export_transcript(
            report, source_seat="red", group_id="practice", trial_id=trial["id"]
        )


def test_import_rejects_held_out_case_group_and_opening_even_under_another_name() -> None:
    entry = _export()
    document = _corpus_bytes(entry)
    (source,) = transfer.decode_corpora([document])
    for exclusions in (
        {"heldout_case_ids": (source.case_id,)},
        {"heldout_group_ids": (source.group_id,)},
        {"heldout_initials": (source.initial_sha256,)},
        {"heldout_initials": (entry["initial"],)},
        {"heldout_initials": (rules.State.model_validate(entry["initial"]),)},
    ):
        with pytest.raises(ValueError):
            transfer.decode_corpora([document], **exclusions)
    renamed = _export("different-name", group="different-group")
    with pytest.raises(ValueError):
        transfer.decode_corpora([_corpus_bytes(renamed)], heldout_initials=(source.initial_sha256,))


def test_import_rejects_duplicates_inside_and_across_corpora() -> None:
    entry = _export()
    document = _corpus_bytes(entry)
    duplicated = json.loads(document)
    duplicated["sources"].append(deepcopy(duplicated["sources"][0]))
    with pytest.raises(ValueError):
        transfer.decode_corpora([json.dumps(duplicated).encode()])
    with pytest.raises(ValueError):
        transfer.decode_corpora([document, document])


def test_zero_budget_and_utf8_byte_boundaries_on_actual_context() -> None:
    sources = transfer.decode_corpora([_corpus_bytes(_export())])
    full = transfer.build_context(sources, 8192)
    assert full["source_ids"] == [sources[0].source_id]
    assert full["text"] and full["bytes"] == len(full["text"].encode("utf-8"))
    assert full["sha256"] == hashlib.sha256(full["text"].encode("utf-8")).hexdigest()
    first = full["text"].splitlines()[0]
    assert "甲" in first and len(first) < len(first.encode("utf-8"))
    assert not transfer.build_context(sources, len(first))["excerpts"]
    assert transfer.build_context(sources, len(first.encode("utf-8")))["text"] == first
    zero = transfer.build_context(sources, 0)
    assert zero["text"] == "" and zero["bytes"] == 0 and not zero["source_ids"]
    for budget in (1, full["bytes"] - 1, full["bytes"]):
        clipped = transfer.build_context(sources, budget)
        assert clipped["bytes"] == len(clipped["text"].encode("utf-8")) <= budget
        assert clipped["sha256"] == hashlib.sha256(clipped["text"].encode("utf-8")).hexdigest()


def test_context_selection_is_deterministic_in_manifest_order() -> None:
    first = _export("first", group="earlier")
    second = _export("second", size=40, group="later")
    sources = transfer.decode_corpora([_corpus_bytes(first, second)])
    unlimited = transfer.build_context(sources, 8192)
    assert set(unlimited["source_ids"]) == {source.source_id for source in sources}
    assert unlimited["source_ids"] == [first["source_id"], second["source_id"]]
    assert [
        (item["fact"], item["size"], item["mirrored"]) for item in unlimited["excerpts"][:4]
    ] == [
        ("result", 20, False),
        ("result", 40, False),
        ("orders", 20, False),
        ("orders", 40, False),
    ]
    tiny = transfer.build_context(sources, 1, questions=("outcomes",))
    assert tiny["questions"] == ["outcomes"] and tiny["answered_questions"] == []
    assert tiny["text"] == "" and tiny["bytes"] == 0
    line = unlimited["text"].splitlines()[0]
    budget = len(line.encode("utf-8"))
    for _ in range(2):
        item = transfer.build_context(
            transfer.decode_corpora([_corpus_bytes(first, second)]), budget
        )
        assert item["text"] == line
        assert item["source_ids"] == [first["source_id"]]


def test_scripted_guild_report_preserves_both_seats_controller() -> None:
    report = squad_experiment.run_guild_trial(pilot="scripted")
    for seat in ("red", "blue"):
        entry = transfer.export_transcript(report, source_seat=seat, group_id="offline-control")
        (source,) = transfer.decode_corpora([_corpus_bytes(entry)])
        assert source.pilot == report["pilots"][seat] == "scripted"
        assert source.seat == seat


@pytest.mark.parametrize(
    "questions", [("invented-answer",), ("opener", "opener"), ("opener", "scoring", "combat")]
)
def test_query_catalog_rejects_unknown_or_excess_questions(questions: tuple[str, ...]) -> None:
    sources = transfer.decode_corpora([_corpus_bytes(_export())])
    with pytest.raises(ValueError):
        transfer.build_context(sources, 8192, questions=questions)


def test_source_controller_comes_from_the_piloted_experiment_seat() -> None:
    report = _experiment_report()
    red = transfer.export_transcript(
        report, source_seat="red", group_id="training", trial_id="source-1"
    )
    assert (red["seat"], red["pilot"]) == ("red", "gpt-6-luna")
    blue = transfer.export_transcript(
        report, source_seat="blue", group_id="training", trial_id="source-1"
    )
    assert (blue["seat"], blue["pilot"]) == ("blue", "scripted")
    assert blue["provider_kind"] == "scripted" != red["provider_kind"]


def test_briefing_answers_match_the_orders_referee_events_and_terminal_outcome() -> None:
    report = _experiment_report()
    trial = report["trials"][0]
    turn = trial["rounds"][0]
    cases: tuple[tuple[rules.Team, rules.Team, str], ...] = (
        ("red", "blue", "win"),
        ("blue", "red", "loss"),
    )
    for seat, opponent, outcome in cases:
        entry = transfer.export_transcript(report, source_seat=seat, group_id="practice")
        sources = transfer.decode_corpora([_corpus_bytes(entry)])
        history = transfer.build_context(sources, 8192, questions=("opener", "outcomes"))
        assert history["questions"] == ["opener", "outcomes"]
        assert [json.loads(line) for line in history["text"].splitlines()] == history["excerpts"]
        opener, end = history["excerpts"]
        assert (opener["question"], opener["round"], opener["seat"]) == ("opener", 1, seat)
        for key, side in (("chosen", seat), ("witnessed", opponent)):
            assert opener[key] == {
                unit: {k: v for k, v in order.items() if v is not None}
                for unit, order in turn["orders"].items()
                if rules.team_of(unit) == side
            }
        assert (end["question"], end["winner"], end["outcome"], end["points"], end["reason"]) == (
            "outcomes",
            "red",
            outcome,
            {"red": 3, "blue": 0},
            "enemy_relay",
        )
        answers = transfer.build_context(sources, 8192, questions=("combat", "scoring"))
        combat, scoring = answers["excerpts"]
        for answer, question, kinds in (
            (combat, "combat", {"shot", "destroyed"}),
            (scoring, "scoring", {"score", "contested"}),
        ):
            assert (answer["question"], answer["round"]) == (question, 1)
            assert answer["events"] == [
                {k: v for k, v in event.items() if v is not None}
                for event in turn["events"]
                if event["kind"] in kinds
            ]


def test_semantically_duplicate_replays_under_new_case_and_group_names_are_rejected() -> None:
    first = _export("original", group="one")
    alias = _export("other-id", group="two")
    assert first["source_id"] != alias["source_id"]
    with pytest.raises(ValueError, match="Duplicate"):
        transfer.decode_corpora([_corpus_bytes(first), _corpus_bytes(alias)])


def _case_report() -> dict[str, Any]:
    battle = squad_experiment.scripted_grid_battle(20)
    battle["evaluation"] = "original-evaluation"
    assert battle["winner"] == "draw"
    pilots = {"red": "scripted", "blue": "test-local-model"}
    battle["pilots"] = pilots
    battle["seats"] = {
        "red": {"role": "opponent", "kind": "scripted", "model": pilots["red"], "outcome": "draw"},
        "blue": {"role": "receiver", "kind": "local", "model": pilots["blue"], "outcome": "draw"},
    }
    return {
        "version": "squad-lab-case.v1",
        "status": "complete",
        "case_id": battle["id"],
        "experiment_id": "original-experiment",
        "receiver_seat": "blue",
        "inputs": {
            "opponent": {"kind": "scripted"},
            "receiver": {
                "kind": "local",
                "model": pilots["blue"],
                "endpoint_env": "SQUAD_TEST_ENDPOINT",
            },
            "evaluation": {"id": "original-evaluation"},
        },
        "result_sha256": hashlib.sha256(
            json.dumps(battle, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest(),
        "result": battle,
    }


def test_receiver_provenance_and_inherited_groups_survive_renaming() -> None:
    report = _case_report()
    entry = transfer.export_transcript(report, source_seat="receiver", group_id="renamed")
    assert (entry["pilot"], entry["seat"], entry["provider_kind"]) == (
        "test-local-model",
        "blue",
        "local",
    )
    document = _corpus_bytes(entry)
    for protected_group in ("original-experiment", "original-evaluation", "renamed"):
        with pytest.raises(ValueError, match="Held-out"):
            transfer.decode_corpora([document], heldout_group_ids=[protected_group])
    report["inputs"]["receiver"]["model"] = "different-model"
    with pytest.raises(ValueError, match="pilot"):
        transfer.export_transcript(report, source_seat="receiver", group_id="renamed")


@pytest.mark.parametrize("seat", ["blue", "red"])
def test_lab_outcomes_are_validated_for_both_seats(seat: str) -> None:
    report = _case_report()
    battle = report["result"]
    battle["seats"][seat]["outcome"] = "loss"
    report["result_sha256"] = hashlib.sha256(
        json.dumps(battle, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    with pytest.raises(ValueError, match="outcome"):
        transfer.export_transcript(report, source_seat="receiver", group_id="practice")


def test_question_reports_no_combat_when_neither_team_fired() -> None:
    report = _experiment_report()
    battle = report["trials"][0]
    original = battle["rounds"][0]
    orders = {key: rules.Order.model_validate(value) for key, value in original["orders"].items()}
    orders["blue-1"] = rules.Order(path=(), action="Hold")
    turn = rules.resolve_round(rules.State.model_validate(battle["initial"]), orders)
    battle["rounds"] = [turn.model_dump(mode="json")]
    entry = transfer.export_transcript(report, source_seat="receiver", group_id="practice")
    (answer,) = transfer.build_context(
        transfer.decode_corpora([_corpus_bytes(entry)]), 8192, questions=("combat",)
    )["excerpts"]
    assert (answer["question"], answer["scope"], answer["events"]) == ("combat", "entire match", [])
