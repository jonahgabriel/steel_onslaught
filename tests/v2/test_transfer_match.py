"""Replay independently injected transfer pilots through the public squad referee."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any

import pytest

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2 import transfer_context, transfer_match
from steel_onslaught.v2.pilots import ASTRA_MODEL, LUNA_MODEL, PilotError
from steel_onslaught.v2.squad_experiment import Requester, run_guild_trial
from steel_onslaught.v2.transfer_contract import Arm, Evaluation, Experiment, Provider

pytestmark = pytest.mark.unit

type Json = dict[str, Any]
_EMPTY_SHA = hashlib.sha256(b"").hexdigest()


def _experiment(arm: Arm, size: int = 20, *, scripted: bool = False) -> Experiment:
    return Experiment(
        version="squad-lab.v1",
        id="transfer-check",
        evaluation=Evaluation(id=f"arena-{size}", size=size),
        receiver=Provider(kind="scripted")
        if scripted
        else Provider(kind="codex", model=LUNA_MODEL),
        opponent=Provider(kind="scripted")
        if scripted
        else Provider(kind="codex", model=ASTRA_MODEL),
        repeats=2,
        arms=(arm,),
    )


def _replay(result: Json) -> None:
    state = rules.State.model_validate(result["initial"])
    for row in result["rounds"]:
        orders = {tank: rules.Order.model_validate(order) for tank, order in row["orders"].items()}
        assert set(orders) == set(state.living)
        resolved = rules.resolve_round(state, orders)
        assert resolved.model_dump(mode="json") == row
        state = resolved.state
    assert state.winner is not None
    assert (state.winner, state.reason) == (result["winner"], result["reason"])


def test_scripted_transfer_preserves_legacy_six_round_trace() -> None:
    arm = Arm(id="control")
    result = transfer_match.run_transfer_case(
        "historical-control", _experiment(arm, scripted=True), arm, "blue", 1
    )
    assert len(result["rounds"]) == 6
    assert (result["winner"], result["reason"]) == ("draw", "simultaneous_relay_target")
    public_rows = json.dumps(result["rounds"], sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(public_rows).hexdigest() == (
        "0e3e500fba15c6bdd5e0771b6da0ca51626e6f532ae612643a07c00e8bd61418"
    )
    assert result["pilots"] == {"red": "scripted", "blue": "scripted"}
    assert all(s["modelPromptCalls"] == 0 for s in result["seats"].values())
    _replay(result)


@pytest.fixture(scope="module")
def practice() -> tuple[transfer_context.Transcript, ...]:
    # A separate opening. Only a terminal, replay-verified teacher supplies facts.
    teacher = run_guild_trial(pilot="scripted", grid_size=25)
    entry = transfer_context.export_transcript(teacher, source_seat="blue", group_id="earlier-対局")
    document = json.dumps(transfer_context.make_corpus([entry])).encode()
    return transfer_context.decode_corpora([document])


def _compare_observations(result: Json, seat: rules.Team, calls: Sequence[Json]) -> None:
    rows = result["rounds"]
    planning = [c for c in calls if c["observation"]["phase"] == "planning"]
    assert len(planning) == len(rows)
    for index, (call, row) in enumerate(zip(planning, rows, strict=True)):
        observation = call["observation"]
        assert observation["state"] == (rows[index - 1]["state"] if index else result["initial"])
        assert observation["round"] == row["number"]
        expected = {
            tank: order for tank, order in row["orders"].items() if rules.team_of(tank) == seat
        }
        assert call["orders"] == expected
        assert set(observation["routes"]) == set(expected)
        assert observation["history"] == []
        assert not ({"orders", "ready", "sealedOrders", "receipts"} & observation.keys())
        prior = observation["currentMatchCompletedRounds"]
        assert len(prior) == index
        for old, published in zip(prior, rows[:index], strict=True):
            assert old["round"] == published["number"]
            assert old["scores"] == published["state"]["scores"]
            assert set(old["tanks"]) == {t for t in published["orders"] if rules.team_of(t) == seat}
            for tank, facts in old["tanks"].items():
                assert facts["end"] == published["state"]["tanks"][tank]["position"]
                assert facts["action"] == published["orders"][tank]["action"]


def test_overlapping_cases_keep_seats_and_corpus_context_independent(
    practice: tuple[transfer_context.Transcript, ...],
) -> None:
    barrier = Barrier(4, timeout=10)
    scenarios: tuple[tuple[str, rules.Team, int], ...] = (
        ("direct", "red", 20),
        ("accept", "blue", 21),
        ("decline", "blue", 22),
        ("zero", "red", 23),
    )

    def play(scenario: tuple[str, rules.Team, int]) -> None:
        name, receiver, size = scenario
        # Exercise both receiver seats, alone and alongside selected or declined history.
        strategy = "  Prefer the covered route.\nCheck the relays →  " if name != "direct" else None
        arm = Arm(
            id=name,
            corpora=("practice.json",),
            context_bytes=0 if name == "zero" else 8192,
            briefing="questions" if name in {"accept", "decline"} else "none",
            **({"strategy_prompt": strategy} if strategy is not None else {}),
        )
        experiment = _experiment(arm, size)
        calls: dict[rules.Team, list[Json]] = {"red": [], "blue": []}
        other: rules.Team = "blue" if receiver == "red" else "red"

        def requester_factory(provider: Provider) -> Requester:
            seat = receiver if provider == experiment.receiver else other

            def request(prompt: str, schema: dict[str, object]) -> str:
                obs = json.loads(prompt.splitlines()[-1])
                assert "transferContext" not in obs
                if seat == receiver and strategy is not None and obs["phase"] == "planning":
                    assert obs["strategyPrompt"] == strategy
                else:
                    assert "strategyPrompt" not in obs and "Prefer the covered route" not in prompt
                _, opening, remainder = prompt.partition("\n<prior_games>\n")
                block, closing, _ = remainder.partition("\n</prior_games>\n")
                assert bool(opening) == bool(closing)
                if opening:
                    assert "earlier-対局" in block and prompt.count(block) == 1
                    assert "historyGridSize" not in prompt.split(opening)[0]
                    assert "source seat" in prompt.split(opening)[0]
                assert obs["seat"] == seat
                assert obs["board"]["size"] == size
                assert schema["additionalProperties"] is False
                captured: Json = {"observation": obs, "block": block}
                calls[seat].append(captured)
                if obs["phase"] == "briefing":
                    assert seat == receiver and "transferContext" not in obs
                    return json.dumps({"selection": "opener" if name == "accept" else "decline"})
                if obs["round"] == 1 and seat == "red":
                    # Force four genuine, simultaneously open battles before any can finish.
                    barrier.wait()
                # The fixture moves one step on R1 only if it saw a teaching example.
                choice = int(obs["round"] == 1 and bool(block))
                answers = {}
                orders = {}
                for tank, routes in obs["routes"].items():
                    route = routes[choice]
                    x, y = route["end"]
                    answers[tank] = f"{x},{y} Hold"
                    orders[tank] = {"path": route["path"], "action": "Hold", "target": None}
                required = schema["required"]
                assert isinstance(required, list) and set(answers) == set(required)
                captured["orders"] = orders
                return json.dumps(answers)

            return request

        result = transfer_match.run_transfer_case(
            f"case-{name}",
            experiment,
            arm,
            receiver,
            2,
            sources=practice,
            requester_factory=requester_factory,
        )
        assert (result["id"], result["arm"], result["repeat"], result["evaluation"]) == (
            f"case-{name}",
            name,
            2,
            f"arena-{size}",
        )
        assert result["pilots"] == {receiver: LUNA_MODEL, other: ASTRA_MODEL}
        expected_questions = ["opener"] if name == "accept" else []
        assert result["briefing"]["selected"] == expected_questions
        assert result["briefing"]["seat"] == receiver
        context = result["context"]
        has_context = name in {"direct", "accept"}
        assert bool(context["bytes"]) == has_context
        assert context["source_ids"] == ([practice[0].source_id] if has_context else [])
        assert context["sha256"] == hashlib.sha256(context["text"].encode()).hexdigest()
        for seat in (receiver, other):
            receipt = result["seats"][seat]
            assert receipt["model"] == result["pilots"][seat]
            assert receipt["kind"] == "codex"
            assert receipt["role"] == ("receiver" if seat == receiver else "opponent")
            assert receipt["modelPromptCalls"] == len(calls[seat])
            assert receipt["contextSha256"] == (
                context["sha256"] if seat == receiver else _EMPTY_SHA
            )
            assert receipt["outcome"] == "draw"
            planning_receipts = iter(receipt["planningReceipts"])
            for call in calls[seat]:
                obs = call["observation"]
                if obs["phase"] == "planning" and seat == receiver and has_context:
                    assert call["block"] == context["text"]
                    assert len(call["block"].encode()) == context["bytes"] <= arm.context_bytes
                else:
                    assert call["block"] == ""
                if obs["phase"] == "planning":
                    measured = call["block"].encode()
                    expected_receipt = {
                        "round": obs["round"],
                        "contextBytes": len(measured),
                        "contextSha256": hashlib.sha256(measured).hexdigest(),
                    }
                    if "strategyPrompt" in obs:
                        delivered = obs["strategyPrompt"].encode()
                        expected_receipt["strategyPromptBytes"] = len(delivered)
                        expected_receipt["strategyPromptSha256"] = hashlib.sha256(
                            delivered
                        ).hexdigest()
                    assert next(planning_receipts) == expected_receipt
            assert next(planning_receipts, None) is None
            _compare_observations(result, seat, calls[seat])
        moved = {tank for tank, order in result["rounds"][0]["orders"].items() if order["path"]}
        assert moved == (
            {tank for tank in rules.TANK_IDS if rules.team_of(tank) == receiver}
            if has_context
            else set()
        )
        _replay(result)

    with ThreadPoolExecutor(max_workers=len(scenarios)) as workers:
        list(workers.map(play, scenarios))


@pytest.mark.parametrize("phase", ["briefing", "planning"])
def test_invalid_provider_selections_fail_without_substitution(
    phase: str, practice: tuple[transfer_context.Transcript, ...]
) -> None:
    arm = Arm(
        id="bad-choice",
        corpora=("practice.json",),
        context_bytes=8192,
        briefing="questions" if phase == "briefing" else "none",
    )
    seen: list[str] = []

    def invalid(prompt: str, schema: dict[str, object]) -> str:
        seen.append(json.loads(prompt.splitlines()[-1])["phase"])
        return '{"selection":"invented","extra":true}'

    with pytest.raises(PilotError, match="unavailable"):
        transfer_match.run_transfer_case(
            "bad-choice",
            _experiment(arm),
            arm,
            "red",
            1,
            sources=practice,
            requester_factory=lambda provider: invalid,
        )
    assert seen == [phase]


def test_invalid_or_overlapping_case_is_rejected_before_binding_seats(
    practice: tuple[transfer_context.Transcript, ...],
) -> None:
    arm = Arm(id="bounded", corpora=("prior.json",), context_bytes=1024)
    baseline = _experiment(arm, 25)
    no_swap = _experiment(arm).model_copy(update={"seat_swaps": False})

    def forbid(provider: Provider) -> Requester:
        pytest.fail("An invalid case reached the provider boundary.")

    with pytest.raises(ValueError, match="overlaps"):
        transfer_match.run_transfer_case(
            "different-case", baseline, arm, "red", 1, sources=practice, requester_factory=forbid
        )
    for seat, repeat in (("blue", 1), ("red", 0), ("red", 3)):
        side: rules.Team = "red" if seat == "red" else "blue"
        with pytest.raises(ValueError, match="outside"):
            transfer_match.run_transfer_case(
                "bad-case", no_swap, arm, side, repeat, sources=practice, requester_factory=forbid
            )
    with pytest.raises(ValueError, match="requires verified"):
        transfer_match.run_transfer_case(
            "no-source", baseline, arm, "red", 1, requester_factory=forbid
        )


def test_extended_transfer_evaluation_replays_through_its_final_round() -> None:
    arm = Arm(id="hold")
    config = _experiment(arm).model_dump(mode="json")
    config["evaluation"]["round_limit"] = 24
    experiment = Experiment.model_validate(config)

    def hold(prompt: str, schema: dict[str, object]) -> str:
        observation = json.loads(prompt.rsplit("\n", 1)[-1])
        assert observation["board"]["roundLimit"] == 24
        assert "after round 24" in prompt
        choices = {}
        for tank in observation["routes"]:
            x, y = observation["state"]["tanks"][tank]["position"]
            choices[tank] = f"{x},{y} Hold"
        return json.dumps(choices)

    battle = transfer_match.run_transfer_case(
        "extended", experiment, arm, "red", 1, requester_factory=lambda provider: hold
    )
    assert battle["board"]["roundLimit"] == len(battle["rounds"]) == 24
    assert battle["reason"] == "round_limit_tie"
    assert {side["modelPromptCalls"] for side in battle["seats"].values()} == {24}
    report = {
        "version": "squad-lab-case.v1",
        "case_id": battle["id"],
        "receiver_seat": "red",
        "inputs": config,
        "result": battle,
        "experiment_id": experiment.id,
        "result_sha256": hashlib.sha256(
            json.dumps(battle, separators=(",", ":"), sort_keys=True).encode()
        ).hexdigest(),
    }
    entry = transfer_context.export_transcript(report, source_seat="receiver", group_id="study")
    (source,) = transfer_context.decode_corpora(
        [json.dumps(transfer_context.make_corpus([entry])).encode()]
    )
    assert source.initial.round_limit == source.rounds[-1].number == 24
    summary = transfer_context.build_context([source], 8192, questions=("outcomes",))
    assert summary["excerpts"][0]["roundLimit"] == 24
    config["evaluation"].pop("round_limit")
    with pytest.raises(ValueError, match="frozen evaluation"):
        transfer_context.export_transcript(report, source_seat="receiver", group_id="study")
