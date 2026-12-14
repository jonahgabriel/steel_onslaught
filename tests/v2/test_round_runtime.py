"""The shipped round contract runs on pinned Core and agrees with the durable match."""

from importlib.resources import as_file, files
from pathlib import Path

import pytest
from omnibase_core.enums.enum_workflow_result import EnumWorkflowResult
from omnibase_core.runtime.runtime_local import RuntimeLocal

from steel_onslaught.match.composition import build_event_factory
from steel_onslaught.v2 import rules
from steel_onslaught.v2.store import MatchStore

pytestmark = pytest.mark.integration


def test_live_round_matches_core_runtime_contract(tmp_path: Path) -> None:
    store = MatchStore(tmp_path / "relay.sqlite3", event_factory=build_event_factory())
    match_id = store.create("human")
    request = rules.RoundRequest(
        number=1,
        start=rules.State.model_validate(store.view(match_id)["current"]),
        orders=rules.Orders(
            red=rules.Order(path=((5, 7),), action="Hold"),
            blue=rules.Order(path=(), action="Attack"),
        ),
    )
    input_path = tmp_path / "orders.json"
    input_path.write_text(request.model_dump_json(), encoding="utf-8")
    with as_file(files(rules.__package__).joinpath("contract.yaml")) as path:
        core = RuntimeLocal(path, input_path=input_path, state_root=tmp_path / "core", timeout=3)
        assert core.run() == EnumWorkflowResult.COMPLETED
    round_result = core.handler_result
    assert isinstance(round_result, rules.Round)
    store.lock(match_id, "red", 1, "one", request.orders.red)
    assert store.view(match_id)["rounds"] == []
    store.lock(match_id, "blue", 1, "two", request.orders.blue)
    assert store.view(match_id)["rounds"] == [round_result.model_dump(mode="json")]


def test_store_invokes_resolved_handler_once_per_new_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolved: list[str] = []
    requests: list[rules.RoundRequest] = []

    class Probe(rules.RelayRoundCompute):
        def handle(self, request: rules.RoundRequest) -> rules.Round:
            requests.append(request)
            return super().handle(request)

    def resolve(path: str) -> type[Probe]:
        resolved.append(path)
        return Probe

    monkeypatch.setattr("steel_onslaught.v2.round_runtime.resolve_handler", resolve)
    store = MatchStore(tmp_path / "relay.sqlite3", event_factory=build_event_factory())
    match = store.create("human")
    hold = rules.Order(action="Hold", path=())
    for number in (1, 2):
        store.lock(match, "red", number, f"red-{number}", hold)
        assert len(requests) == number - 1
        receipt = store.lock(match, "blue", number, f"blue-{number}", hold)
        assert store.lock(match, "blue", number, f"blue-{number}", hold) == receipt
        assert store.view(match)["rounds"][-1]["number"] == number

    assert resolved == ["steel_onslaught.v2.rules:RelayRoundCompute"]
    assert [request.number for request in requests] == [1, 2]
