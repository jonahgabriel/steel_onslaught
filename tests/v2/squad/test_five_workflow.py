"""Ten independent orders share the same sealed rules across restarts and retries."""

import json

import pytest

from steel_onslaught.nodes.node_steel_match_manifest_compute.models import (
    model_steel_manifest_request as inputs,
)
from steel_onslaught.nodes.node_steel_match_manifest_compute.models import (
    model_steel_overlay as edits,
)
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow import OrderCommand, SquadWorkflow, bindings
from steel_onslaught.v2.squad_workflow.models import Journal, identity

pytestmark = pytest.mark.integration

_MATCH = "five.recovery"


def _new(*overlays: edits.ModelSteelOverlay) -> SquadWorkflow:
    start = rules.initial_state(squad_size=5)
    tanks = dict(start.tanks)
    # After Hold, only one pressure slot remains for the two recovery operations.
    tanks["red-3"] = tanks["red-3"].evolve(update={"pressure": 2})
    roles = ("Hunter", "Keeper", "Brawler", "Support", "Scout")
    request = inputs.ModelSteelManifestRequest(
        initial=start.evolve(update={"tanks": tanks}),
        roles=dict(zip(start.tank_ids, roles * 2, strict=True)),
        kits={"red": "Capacitor", "blue": "Radar"},
        capacitor=2,
        support_regen=1,
        support_radius=4,
        overlays=overlays,
    )
    return SquadWorkflow.create_five(_MATCH, request)


def _commands(workflow: SquadWorkflow) -> list[OrderCommand]:
    view = workflow.view()
    return [
        OrderCommand(
            match_id=_MATCH,
            round=view["round"],
            observation_id=view["observation_id"],
            tank_id=unit,
            command_id=f"order.{view['round']}.{unit}",
            order=rules.Order(path=(), action="Hold"),
        )
        for unit in reversed(view["ready"])
    ]


def test_nine_locks_survive_restart_and_rejections_before_tenth_retry() -> None:
    reverse = edits.ModelSteelOverlay(id="reverse", recovery=("support", "capacitor"))
    workflow = _new(reverse)
    commands = _commands(workflow)
    assert len(commands) == 10
    for command in commands[:-1]:
        receipt = workflow.submit(command)
        assert receipt.status == "accepted" and not receipt.resolved

    paused = workflow.dump_journal()
    assert json.loads(paused)["version"] == 2
    resumed = SquadWorkflow.restore(paused)
    assert resumed.view() == workflow.view()
    last = commands[-1]
    assert resumed.view()["ready"] == {c.tank_id: c != last for c in commands}
    assert resumed.view()["rounds"] == []
    stale = _commands(_new())[-1]
    assert stale.observation_id != last.observation_id
    rejected = resumed.submit(stale)
    assert (rejected.status, rejected.reason) == ("rejected", "stale_observation")
    occupied = resumed.submit(commands[0].model_copy(update={"command_id": "second.order"}))
    assert (occupied.status, occupied.reason) == ("rejected", "seat_locked")
    assert resumed.dump_journal() == paused

    accepted = resumed.submit(last)
    assert accepted.status == "accepted" and accepted.resolved
    complete = resumed.dump_journal()
    replay = SquadWorkflow.restore(complete)
    replay.verify()
    assert replay.view() == resumed.view()
    assert replay.view()["round"] == 2
    (outcome,) = replay.view()["rounds"]
    (credit,) = outcome["events"]
    assert (credit["kind"], credit["target"]) == ("support", "red-3")
    repeated = replay.submit(last)
    assert repeated.status == "duplicate" and repeated.resolved
    assert repeated.receipt_id == accepted.receipt_id
    assert replay.dump_journal() == complete


@pytest.mark.parametrize("field", ["source_hash", "behavior_hash"])
def test_restore_rejects_an_unverifiable_manifest_before_the_first_order(field: str) -> None:
    journal = json.loads(_new().dump_journal())
    journal["manifest"][field] = "0" * 64
    with pytest.raises(ValueError):
        SquadWorkflow.restore(json.dumps(journal))


def test_verify_detects_rehashed_outcome_that_the_manifest_cannot_produce() -> None:
    workflow = _new()
    for command in _commands(workflow):
        assert workflow.submit(command).status == "accepted"
    journal = json.loads(workflow.dump_journal())
    outcome = journal["records"][-1]
    assert outcome["kind"] == "round_resolved"
    outcome["payload"]["state"]["tanks"]["red-3"]["pressure"] -= 1
    outcome["event_id"] = identity(
        outcome["kind"], journal["match_id"], outcome["payload"], tuple(outcome["caused_by"])
    )
    replay = SquadWorkflow.restore(json.dumps(journal))
    with pytest.raises(ValueError):
        replay.verify()


def test_constructor_cannot_accept_unsealed_resolved_values() -> None:
    journal = json.loads(_new().dump_journal())
    journal["manifest"]["capacitor"] = 0
    with pytest.raises(ValueError, match="ordered inputs"):
        SquadWorkflow(Journal.model_validate(journal), None)


def test_no_fallback_for_missing_or_miswired_bindings(monkeypatch: pytest.MonkeyPatch) -> None:
    from omnibase_core.resolution.resolver_handler import resolve_handler

    def misdirect(route: str) -> object:
        return object if route.endswith(":HandlerSteelRoundResolve") else resolve_handler(route)

    monkeypatch.setattr(bindings, "resolve_handler", misdirect)
    with pytest.raises(ValueError, match="Unexpected handler"):
        _new()


def test_sealed_journal_rejects_version_downgrade_and_compute_override() -> None:
    blob = _new().dump_journal()
    journal = json.loads(blob)
    journal["version"] = 1
    with pytest.raises(ValueError, match="manifest"):
        SquadWorkflow.restore(json.dumps(journal))
    with pytest.raises(ValueError, match="override"):
        SquadWorkflow.restore(blob, compute=rules.resolve_round)


def test_order_arrival_does_not_change_the_resolved_event_or_its_parents() -> None:
    left, right = _new(), _new()
    orders = _commands(left)
    for order in orders:
        left.submit(order)
    for order in reversed(orders):
        right.submit(order)
    assert left.view() == right.view()
    assert (
        json.loads(left.dump_journal())["records"][-1]
        == json.loads(right.dump_journal())["records"][-1]
    )
