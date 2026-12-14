"""Independent commands enter the production bus and join at a recorded round outcome."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from importlib.resources import files
from itertools import permutations
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]
from omnibase_core.enums.enum_workflow_result import EnumWorkflowResult
from omnibase_core.event_bus.event_bus_inmemory import EventBusInmemory
from omnibase_core.models.event_bus.model_event_headers import ModelEventHeaders
from omnibase_core.runtime.runtime_local import RuntimeLocal
from pydantic import ValidationError

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow import OrderCommand, SquadWorkflow
from steel_onslaught.v2.squad_workflow.models import Submission

pytestmark = pytest.mark.integration

_COMMAND = "onex.cmd.steel-onslaught.squad-order.v1"
_ADMISSION = "onex.evt.steel-onslaught.squad-admission.v1"
_BATCH = "onex.evt.steel-onslaught.squad-batch.v1"
_MATCH = "match.yard"
_TANKS = ("red-1", "red-2", "blue-1", "blue-2")
_HOLD = rules.Order(path=(), action="Hold")


def _commands(
    workflow: SquadWorkflow, orders: dict[str, rules.Order] | None = None
) -> dict[str, OrderCommand]:
    view = workflow.view()
    return {
        tank: OrderCommand(
            match_id=_MATCH,
            round=view["round"],
            observation_id=view["observation_id"],
            tank_id=tank,
            command_id=f"order.{view['round']}.{tank}",
            order=(orders or {}).get(tank, _HOLD),
        )
        for tank in _TANKS
    }


def _new() -> SquadWorkflow:
    return SquadWorkflow.create(_MATCH, rules.initial_state())


def test_arrival_order_changes_neither_resolution_nor_public_state() -> None:
    baseline = None
    for arrival in permutations(_TANKS):
        workflow = _new()
        commands = _commands(workflow)
        for count, tank in enumerate(arrival, start=1):
            result = workflow.submit(commands[tank])
            assert result.status == "accepted"
            assert result.resolved is (count == len(arrival))
            if count < len(arrival):
                pending = workflow.view()
                assert pending["round"] == 1
                assert pending["rounds"] == []
                assert pending["ready"] == {seat: seat in arrival[:count] for seat in _TANKS}
        view = workflow.view()
        assert view["round"] == 2
        assert len(view["rounds"]) == 1
        recorded = view["current"], view["rounds"]
        if baseline is None:
            baseline = recorded
        else:
            assert recorded == baseline


def test_restore_missing_fourth_order_then_redeliver_all_four() -> None:
    workflow = _new()
    commands = _commands(workflow)
    arrival = ("blue-2", "red-1", "blue-1", "red-2")
    original = {}
    for tank in arrival[:-1]:
        original[tank] = workflow.submit(commands[tank])
        assert original[tank].status == "accepted"
    paused = workflow.view()
    assert paused["ready"] == {tank: tank != "red-2" for tank in _TANKS}
    assert paused["rounds"] == []
    assert "command_id" not in json.dumps(paused)
    assert all(commands[tank].command_id not in json.dumps(paused) for tank in arrival)
    resumed = SquadWorkflow.restore(workflow.dump_journal())
    assert resumed.view() == paused

    for tank in arrival[:-1]:
        repeated = resumed.submit(commands[tank])
        assert repeated.status == "duplicate"
        assert repeated.receipt_id == original[tank].receipt_id
        assert repeated.resolved is original[tank].resolved
    assert resumed.view() == paused
    original[arrival[-1]] = resumed.submit(commands[arrival[-1]])
    assert original[arrival[-1]].resolved
    completed = resumed.view()
    assert completed["round"] == 2 and len(completed["rounds"]) == 1

    replay = SquadWorkflow.restore(resumed.dump_journal())
    assert replay.view() == completed
    for tank in reversed(arrival):
        repeated = replay.submit(commands[tank])
        assert repeated.status == "duplicate"
        assert repeated.receipt_id == original[tank].receipt_id
        assert repeated.resolved is original[tank].resolved
    assert replay.view() == completed


def test_conflicts_and_late_orders_preserve_the_only_round() -> None:
    workflow = _new()
    commands = _commands(workflow)
    command = commands["blue-2"]
    committed = workflow.submit(command)
    assert committed.status == "accepted"
    locked = workflow.dump_journal()

    changed_body = command.model_copy(update={"order": rules.Order(path=((15, 8),), action="Hold")})
    conflict = workflow.submit(changed_body)
    assert (conflict.status, conflict.reason) == ("rejected", "command_conflict")
    other_id = command.model_copy(update={"command_id": "second-blue-2"})
    second_lock = workflow.submit(other_id)
    assert (second_lock.status, second_lock.reason) == ("rejected", "seat_locked")
    assert workflow.dump_journal() == locked

    for tank in ("blue-1", "red-2", "red-1"):
        assert workflow.submit(commands[tank]).status == "accepted"
    complete = workflow.view()
    assert complete["round"] == 2
    late = workflow.submit(command.model_copy(update={"command_id": "late-blue-2"}))
    assert (late.status, late.reason) == ("rejected", "stale_round")
    assert workflow.view() == complete
    assert len(complete["rounds"]) == 1


@pytest.mark.parametrize(
    "case",
    json.loads(Path(__file__).with_name("admission_errors.json").read_text()),
    ids=lambda case: case["case_name"],
)
def test_rejection_appends_no_facts_and_leaves_the_actor_free(case: dict[str, Any]) -> None:
    workflow = _new()
    command = _commands(workflow)["red-2"]
    original = workflow.dump_journal()
    invalid = OrderCommand.model_validate({**command.model_dump(mode="json"), **case["patch"]})
    rejected = workflow.submit(invalid)
    assert (rejected.status, rejected.reason) == ("rejected", case["reason"])
    assert rejected.receipt_id is None
    assert workflow.dump_journal() == original
    assert workflow.submit(command).status == "accepted"


@pytest.fixture
def publications(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bytes]]:
    frames: list[tuple[str, bytes]] = []
    publish = EventBusInmemory.publish

    async def record_publish(
        bus: EventBusInmemory,
        topic: str,
        key: bytes | None,
        value: bytes,
        headers: ModelEventHeaders | None = None,
    ) -> None:
        frames.append((topic, value))
        await publish(bus, topic, key, value, headers)

    # Observe the concrete bus while leaving its delivery and both registered handlers intact.
    monkeypatch.setattr(EventBusInmemory, "publish", record_publish)
    return frames


def test_freight_exchange_golden_chain_matches_gameplay_and_causal_history(
    publications: list[tuple[str, bytes]],
) -> None:
    case = json.loads(Path(__file__).with_name("freight_exchange.json").read_text())
    workflow = _new()
    arrival = ("blue-1", "red-2", "blue-2", "red-1")
    for number, scenario in enumerate(case["rounds"], 1):
        orders = {tank: rules.Order.model_validate(raw) for tank, raw in scenario["orders"].items()}
        commands = _commands(workflow, orders)
        receipts = set()
        for tank in arrival:
            before = len(publications)
            result = workflow.submit(commands[tank])
            assert result.status == "accepted"
            assert result.receipt_id
            receipts.add(result.receipt_id)
            emitted = publications[before:]
            assert [topic for topic, _ in emitted] == [_COMMAND, _ADMISSION, _BATCH]
            assert json.loads(emitted[0][1])["command"]["command_id"] == commands[tank].command_id
            assert json.loads(emitted[-1][1])["receipt"]["receipt_id"] == result.receipt_id
        current = workflow.view()
        resolved = rules.Round.model_validate(current["rounds"][-1])
        assert resolved.number == number
        assert resolved.state.scores == {"red": scenario["red_points"], "blue": 0}
        assert all(tank.hull == 6 for tank in resolved.state.tanks.values())
        expected = [rules.Event.model_validate(event) for event in scenario["expected_events"]]
        assert Counter(event for event in resolved.events if event.kind != "move") == Counter(
            expected
        )
        if number == 2:
            assert resolved.paths["blue-1"] == ((14, 12), (15, 12), (15, 11))
        records = json.loads(workflow.dump_journal())["records"][-5:]
        assert {fact["event_id"] for fact in records[:-1]} == receipts
        for fact in records[:-1]:
            assert fact["kind"] == "order_locked"
            assert fact["caused_by"] == [fact["payload"]["command_id"]]
        assert records[-1]["kind"] == "round_resolved"
        assert set(records[-1]["caused_by"]) == receipts
        assert len(records[-1]["caused_by"]) == 4

    assert current["status"] == "finished"
    assert resolved.state.winner == "red"
    assert resolved.state.reason == "enemy_relay"
    before_replay = len(publications)
    replay = SquadWorkflow.restore(workflow.dump_journal())
    assert replay.view() == current
    assert len(publications) == before_replay


def test_rejection_reports_the_failed_admission_on_the_real_bus(
    publications: list[tuple[str, bytes]],
) -> None:
    workflow = _new()
    command = _commands(workflow)["red-1"]
    invalid = command.model_copy(update={"order": rules.Order(path=((0, 0),), action="Hold")})
    before = workflow.view()
    receipt = workflow.submit(invalid)
    assert receipt.status == "rejected"
    assert [topic for topic, _ in publications] == [_COMMAND, _ADMISSION, _BATCH]
    assert json.loads(publications[1][1])["receipt"]["reason"] == "invalid_order"
    assert json.loads(publications[2][1])["records"] == []
    assert workflow.view() == before


def test_malformed_wire_command_cannot_admit_a_lock() -> None:
    workflow = _new()
    wire = _commands(workflow)["red-1"].model_dump(mode="json")
    wire["order"] = {"action": "Attack", "path": []}  # A shot must name its target.
    with pytest.raises(ValidationError, match="target"):
        OrderCommand.model_validate_json(json.dumps(wire))
    assert json.loads(workflow.dump_journal())["records"] == []


def test_failed_round_compute_keeps_the_prior_three_locks_for_retry() -> None:
    def unavailable(state: rules.State, orders: Mapping[str, rules.Order]) -> rules.Round:
        raise RuntimeError("scripted compute outage")

    workflow = SquadWorkflow.create(_MATCH, rules.initial_state(), compute=unavailable)
    commands = _commands(workflow)
    for tank in _TANKS[:3]:
        assert workflow.submit(commands[tank]).status == "accepted"
    checkpoint = workflow.dump_journal()
    with pytest.raises(RuntimeError, match="ResolveReadyRound"):
        workflow.submit(commands[_TANKS[3]])
    assert workflow.dump_journal() == checkpoint
    assert workflow.view()["ready"] == {tank: tank != _TANKS[3] for tank in _TANKS}

    recovered = SquadWorkflow.restore(checkpoint)
    assert recovered.submit(commands[_TANKS[3]]).resolved
    assert recovered.view()["round"] == 2
    assert len(recovered.view()["rounds"]) == 1


def test_misrouted_real_contract_cannot_publish_an_accepted_batch(
    tmp_path: Path, publications: list[tuple[str, bytes]], caplog: pytest.LogCaptureFixture
) -> None:
    workflow = _new()
    state = rules.initial_state()
    command = _commands(workflow)["red-1"]
    request = Submission(
        match_id=_MATCH,
        state=state,
        command=command,
        observation_id=command.observation_id,
        pending={},
    )
    contract = yaml.safe_load(
        files("steel_onslaught.v2.squad_workflow").joinpath("contract.yaml").read_text()
    )
    routes = contract["handler_routing"]["handlers"]
    consumer = next(route for route in routes if route["subscribe_topic"] == _ADMISSION)
    consumer["subscribe_topic"] = "onex.evt.steel-onslaught.unconnected-admission.v1"
    broken = tmp_path / "contract.yaml"
    broken.write_text(yaml.safe_dump(contract))
    initial = tmp_path / "input.json"
    initial.write_text(request.model_dump_json())
    runtime = RuntimeLocal(
        broken,
        state_root=tmp_path / "state",
        input_path=initial,
        timeout=1,
        backend_overrides={"event_bus": "inmemory"},
    )
    assert runtime.run() == EnumWorkflowResult.FAILED
    assert "unconnected-admission.v1' is not in event_bus.subscribe_topics" in caplog.text
    assert runtime.handler_result is None
    assert _BATCH not in [topic for topic, _ in publications]
