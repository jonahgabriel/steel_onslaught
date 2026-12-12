"""Verify a persisted scripted experiment using only the installed game's public interfaces."""

import gzip
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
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


def verify(report: dict[str, Any], size: int) -> None:
    assert report["gridSize"] == report["selectionGridSize"] == size
    assert report["historyGridSize"] == 20
    assert report["version"] == "squad-experiment.v2"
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
        assert trial["gridSize"] == state.size == size
        assert len(state.living) == 4 and trial["rounds"]
        geometry = rules.board(mirrored=state.mirrored, size=size)
        assert geometry["size"] == size
        if size > 20:
            assert trial["initial"]["size"] == size
            assert any(max(tank.position) >= 20 for tank in state.tanks.values())
        for record in trial["rounds"]:
            orders = {
                tank: rules.Order.model_validate(order) for tank, order in record["orders"].items()
            }
            assert set(orders) == set(state.living)
            result = rules.resolve_round(state, orders)
            assert result.model_dump(mode="json") == record
            state = result.state
            assert state.size == size
            for tank in state.tanks.values():
                assert all(0 <= coordinate < size for coordinate in tank.position)
            rounds += 1
        assert state.winner == trial["winner"] and state.winner is not None
    resume_first_round(trials[0])
    print(
        f"Installed {size}x{size} 2v2 CLI: {len(trials)} trials, {rounds} rounds replayed exactly."
    )
    print("Both seats had win/loss histories. One restart recovered and resolved four orders.")


def verify_legacy_journal() -> None:
    # This unmodified journal came from the installed 20-cell rules at release 8c5371f.
    blob = Path(__file__).with_name("squad-no-size-journal.json").read_text(encoding="utf-8")
    journal = json.loads(blob)
    assert "size" not in journal["initial"]
    stored_round = journal["records"][-1]["payload"]
    assert "size" not in stored_round["state"]
    restored = SquadWorkflow.restore(blob)
    view = restored.view()
    assert view["rounds"] == [stored_round]
    state = rules.State.model_validate(view["current"])
    assert state.size == 20 and state.number == 2
    for tank in state.living:
        receipt = restored.submit(
            OrderCommand(
                match_id=view["match_id"],
                command_id=f"legacy-resume-{tank}",
                tank_id=tank,
                round=state.number,
                observation_id=view["observation_id"],
                order=rules.Order(action="Hold", path=()),
            )
        )
        assert receipt.status == "accepted"
    continued = restored.view()
    assert continued["round"] == 3 and continued["rounds"][0] == stored_round
    assert rules.State.model_validate(continued["current"]).size == 20
    assert SquadWorkflow.restore(restored.dump_journal()).view() == continued
    print(
        "The pre-grid journal restored its original public round, resumed at 20 cells and replayed."
    )


def main() -> None:
    default, large, maximum, executable = map(Path, sys.argv[1:])
    verify(json.loads(default.read_text()), 20)
    verify(json.loads(large.read_text()), 40)
    assert json.loads(maximum.read_text())["gridSize"] == 64
    for invalid in ("19", "65"):
        rejected = subprocess.run(
            [str(executable), "squad-experiment", "--grid-size", invalid, "--pilot", "scripted"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert rejected.returncode == 2 and "--grid-size" in rejected.stderr, rejected.stderr
    print("CLI accepted endpoints 20 and 64 and rejected 19 and 65.")
    verify_legacy_journal()
    # Generated by the previous installed CLI at 8c5371f with --selection-only.
    compressed = Path(__file__).with_name("squad-v1-selection.json.gz")
    with TemporaryDirectory() as scratch:
        old = Path(scratch) / "legacy.json"
        old.write_bytes(gzip.decompress(compressed.read_bytes()))
        saved = json.loads(old.read_text())
        assert saved["version"] == "squad-experiment.v1" and "gridSize" not in saved
        resumed = Path(scratch) / "resumed.json"
        subprocess.run(
            [
                str(executable),
                "squad-experiment",
                "--pilot",
                "scripted",
                "--selection-only",
                "--reuse-loadouts",
                str(old),
                "--output",
                str(resumed),
            ],
            check=True,
        )
        selections = json.loads(resumed.read_text())
        assert selections["gridSize"] == selections["selectionGridSize"] == 20
        assert selections["selections"] == saved["selections"]
    print("Original v1 selections from the pre-grid CLI were reused at their native 20-cell size.")


if __name__ == "__main__":
    main()
