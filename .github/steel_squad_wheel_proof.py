"""Verify a persisted scripted experiment using only the installed game's public interfaces."""

import json
import sys
from pathlib import Path
from typing import Any

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow import OrderCommand, SquadWorkflow


def resume_first_round(trial: dict[str, Any]) -> None:
    state = rules.State.model_validate(trial["initial"])
    match_id = trial["id"]
    workflow = SquadWorkflow.create(match_id, state)
    observation = workflow.view()["observation_id"]
    recorded = trial["rounds"][0]
    commands = [
        OrderCommand(
            match_id=match_id,
            round=1,
            tank_id=tank,
            command_id=f"wheel-round-1-{tank}",
            observation_id=observation,
            order=rules.Order.model_validate(recorded["orders"][tank]),
        )
        for tank in reversed(state.living)
    ]
    assert len(commands) == 4
    receipts = {}
    for command in commands[:3]:
        receipt = workflow.submit(command)
        assert receipt.status == "accepted" and not receipt.resolved
        receipts[command.command_id] = receipt.receipt_id
    assert workflow.view()["rounds"] == []
    restored = SquadWorkflow.restore(workflow.dump_journal())
    assert restored.view() == workflow.view()
    for command in commands[:3]:
        duplicate = restored.submit(command)
        assert (
            duplicate.status == "duplicate" and duplicate.receipt_id == receipts[command.command_id]
        )
    final = restored.submit(commands[3])
    assert final.status == "accepted" and final.resolved
    assert restored.view()["rounds"] == [recorded]
    assert SquadWorkflow.restore(restored.dump_journal()).view() == restored.view()


def verify(report: dict[str, Any]) -> None:
    assert report["version"] == "squad-experiment.v1"
    sides = {"red", "blue"}
    conditions = {"baseline", "loadout", "planning", "both"}
    histories = report["history"]
    assert set(histories) == sides
    for seat, examples in histories.items():
        assert {example["outcome"] for example in examples} >= {"win", "loss"}
        assert all(example["seat"] == seat and example["rounds"] for example in examples)
    trials = report["trials"]
    assert {(trial["condition"], trial["seat"]) for trial in trials} == {
        (condition, seat) for condition in conditions for seat in sides
    }
    training_ids = {example["id"] for examples in histories.values() for example in examples}
    assert training_ids.isdisjoint(trial["id"] for trial in trials)
    rounds = 0
    for trial in trials:
        state = rules.State.model_validate(trial["initial"])
        assert len(state.living) == 4 and trial["rounds"]
        for record in trial["rounds"]:
            orders = {
                tank: rules.Order.model_validate(order) for tank, order in record["orders"].items()
            }
            assert set(orders) == set(state.living)
            result = rules.resolve_round(state, orders)
            assert result.model_dump(mode="json") == record
            state = result.state
            rounds += 1
        assert state.winner == trial["winner"] and state.winner is not None
    resume_first_round(trials[0])
    print(f"Installed 2v2 CLI: {len(trials)} matched trials, {rounds} rounds replayed exactly.")
    print("Both seats had win/loss histories. One restart recovered and resolved four orders.")


if __name__ == "__main__":
    verify(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
