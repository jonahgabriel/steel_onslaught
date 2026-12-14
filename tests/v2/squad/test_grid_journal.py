"""Round-trip saved 20-cell contracts and dispatch against the selected match geometry."""

from __future__ import annotations

import json
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path

import pytest

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import SquadTuning
from steel_onslaught.v2.squad_workflow import OrderCommand, SquadWorkflow
from steel_onslaught.v2.squad_workflow.models import identity

pytestmark = pytest.mark.integration
_HOLD = rules.Order(path=(), action="Hold")


def _command(workflow: SquadWorkflow, tank: str, order: rules.Order = _HOLD) -> OrderCommand:
    view = workflow.view()
    return OrderCommand(
        match_id=view["match_id"],
        tank_id=tank,
        command_id=f"order.{view['round']}.{tank}",
        round=view["round"],
        observation_id=view["observation_id"],
        order=order,
    )


def test_legacy_private_checkpoint_finishes_with_original_event_identities() -> None:
    # Exported by 8c5371f before the board-size field existed. The fourth command and
    # expected digest were recorded by the same release, independently of the current referee.
    original = Path(__file__).with_name("legacy_20_pending.json").read_bytes()
    expected = "6abcc3d3e2982d96c644c1b966ee8f2601ab8c3caa5fb4f2488c50dd87ec03ea"
    assert sha256(original).hexdigest() == expected
    workflow = SquadWorkflow.restore(original.decode())
    assert workflow.dump_journal().encode() == original
    view = workflow.view()
    assert "size" not in view["current"]
    assert rules.State.model_validate(view["current"]).size == 20
    assert view["ready"] == {"red-1": True, "red-2": True, "blue-1": False, "blue-2": True}
    assert view["rounds"] == []
    assert "original-blue-2" not in json.dumps(view)

    fourth = _command(workflow, "blue-1").model_copy(update={"command_id": "original-blue-1"})
    receipt = workflow.submit(fourth)
    assert receipt.status == "accepted" and receipt.resolved
    complete = workflow.dump_journal()
    expected = "ac25a2e973cc437c30ef41e593fcde28e7f1c69f8c75efa547627ed2c609350c"
    assert sha256(complete.encode()).hexdigest() == expected
    replay = SquadWorkflow.restore(complete)
    assert replay.dump_journal() == complete
    assert replay.view() == workflow.view()
    assert replay.submit(fourth).receipt_id == receipt.receipt_id
    assert replay.dump_journal() == complete


def test_large_match_resolves_an_edge_move_and_a_shot_against_scaled_cover() -> None:
    state = rules.initial_state(size=40)
    cells = {"red-1": (38, 39), "red-2": (24, 26), "blue-1": (30, 26), "blue-2": (30, 14)}
    state = state.evolve(
        update={
            "tanks": {
                tank: state.tanks[tank].evolve(update={"position": cell})
                for tank, cell in cells.items()
            }
        }
    )
    workflow = SquadWorkflow.create("match.extended", state)
    assert rules.reachable(state, "red-1")[(39, 39)] == ((39, 39),)
    assert (40, 39) not in rules.reachable(state, "red-1")
    first = {
        "red-1": rules.Order(path=((39, 39),), action="Hold"),
        "red-2": rules.Order(path=(), action="Attack", target="blue-1"),
    }
    for tank in ("red-2", "blue-1", "red-1", "blue-2"):
        receipt = workflow.submit(_command(workflow, tank, first.get(tank, _HOLD)))
        assert receipt.status == "accepted"
    replay = SquadWorkflow.restore(workflow.dump_journal())
    assert replay.view() == workflow.view()
    before = replay.view()
    assert before["current"]["size"] == 40
    resolved = rules.Round.model_validate(before["rounds"][0])
    assert resolved.state.tanks["red-1"].position == (39, 39)
    (shot,) = (event for event in resolved.events if event.kind == "shot")
    assert (shot.reason, shot.cell, shot.amount) == ("wall", (26, 26), 0)
    assert resolved.state.tanks["blue-1"].hull == 6
    outside = rules.Order(path=((40, 39),), action="Hold")
    rejected = replay.submit(_command(replay, "red-1", outside))
    assert (rejected.status, rejected.reason) == ("rejected", "invalid_order")
    assert replay.view() == before
    assert replay.dump_journal() == workflow.dump_journal()


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"size": 40}, "arena size or orientation"),
        ({"mirrored": True}, "arena size or orientation"),
        (
            {"tuning": SquadTuning(walls_block_shots=False).model_dump(mode="json")},
            "changed the match ruleset",
        ),
    ],
    ids=["size", "orientation", "ruleset"],
)
def test_round_cannot_change_its_arena_even_with_matching_fact_hash(
    change: dict[str, object],
    reason: str,
) -> None:
    def wrong_arena(state: rules.State, orders: Mapping[str, rules.Order]) -> rules.Round:
        outcome = rules.resolve_round(state, orders)
        return outcome.evolve(update={"state": outcome.state.evolve(update=change)})

    workflow = SquadWorkflow.create(
        "match.stable-arena", rules.initial_state(), compute=wrong_arena
    )
    for tank in ("red-1", "blue-1", "blue-2"):
        assert workflow.submit(_command(workflow, tank)).status == "accepted"
    private_prefix = workflow.dump_journal()
    fourth = _command(workflow, "red-2")
    with pytest.raises(ValueError, match=reason):
        workflow.submit(fourth)
    assert workflow.dump_journal() == private_prefix

    recovered = SquadWorkflow.restore(private_prefix)
    assert recovered.submit(fourth).resolved
    journal = json.loads(recovered.dump_journal())
    final = journal["records"][-1]
    final["payload"]["state"].update(change)
    final["event_id"] = identity(
        final["kind"], journal["match_id"], final["payload"], tuple(final["caused_by"])
    )
    with pytest.raises(ValueError, match=reason):
        SquadWorkflow.restore(json.dumps(journal))


def test_restore_checks_pending_order_against_its_historical_board_size() -> None:
    state = rules.initial_state()
    tanks = dict(state.tanks)
    tanks["red-1"] = tanks["red-1"].evolve(update={"position": (19, 19)})
    workflow = SquadWorkflow.create("match.edge20", state.evolve(update={"tanks": tanks}))
    command = _command(workflow, "red-1", rules.Order(path=((20, 19),), action="Hold"))
    assert workflow.submit(command).reason == "invalid_order"

    assert workflow.submit(_command(workflow, "red-1")).status == "accepted"
    journal = json.loads(workflow.dump_journal())
    lock = journal["records"][0]
    lock["payload"]["order"] = command.order.model_dump(mode="json")
    lock["event_id"] = identity(
        lock["kind"], journal["match_id"], lock["payload"], tuple(lock["caused_by"])
    )
    with pytest.raises(ValueError, match="Illegal step"):
        SquadWorkflow.restore(json.dumps(journal))
