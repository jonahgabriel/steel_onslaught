"""Matched experimentation uses completed training battles and the same rosters across phases."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from steel_onslaught.cli.main import main
from steel_onslaught.v2 import squad_experiment as experiment
from steel_onslaught.v2 import squad_rules as rules

pytestmark = pytest.mark.integration

# Digest of the completed 20x20 practice battles before the evaluation-grid option.
_PRACTICE_DIGEST = "48e9aa7d55bbf1ce302a55707219e5929f118e704830c6984b242a6faf89bd7f"


@pytest.fixture(scope="module")
def scripted_report() -> dict[str, Any]:
    def unexpected_request(*_args: object, **_kwargs: object) -> None:
        pytest.fail("The deterministic study tried to contact an external pilot")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(experiment, "_ask_model", unexpected_request)
        return experiment.run_experiment(pilot="scripted")


def test_history_and_trials_are_disjoint_and_trial_outcomes_replay(
    scripted_report: dict[str, Any],
) -> None:
    assert scripted_report["version"] == "squad-experiment.v2"
    assert scripted_report["historyDigest"] == _PRACTICE_DIGEST
    assert scripted_report["gridSize"] == scripted_report["selectionGridSize"] == 20
    assert scripted_report["historyGridSize"] == 20
    training_ids: set[str] = set()
    for seat in ("red", "blue"):
        examples = scripted_report["history"][seat]
        assert {example["outcome"] for example in examples} >= {"win", "loss"}
        assert all(example["seat"] == seat and example["rounds"] for example in examples)
        for example in examples:
            turns = example["rounds"]
            assert [r["round"] for r in turns] == list(range(1, len(turns) + 1))
            assert (
                any(turn["from"] != turn["end"] for row in turns for turn in row["tanks"].values())
                or example["outcome"] == "loss"
            )
            assert all(rules.team_of(unit_id) == seat for row in turns for unit_id in row["tanks"])
            training_ids.add(example["id"])

    trials = scripted_report["trials"]
    assert len({trial["id"] for trial in trials}) == len(trials)
    assert training_ids.isdisjoint(trial["id"] for trial in trials)
    for trial in trials:
        state = rules.State.model_validate(trial["initial"])
        assert {key: unit.loadout for key, unit in state.tanks.items()} == trial["loadouts"]
        assert state.number == 1 and state.winner is None
        for record in trial["rounds"]:
            orders = {
                key: rules.Order.model_validate(order) for key, order in record["orders"].items()
            }
            resolved = rules.resolve_round(state, orders)
            assert resolved.model_dump(mode="json") == record
            state = resolved.state
        assert state.winner == trial["winner"] and state.winner is not None
        outcome = (
            "draw" if state.winner == "draw" else "win" if state.winner == trial["seat"] else "loss"
        )
        assert trial["outcome"] == outcome


def test_matched_trials_share_rosters_and_initial_positions(
    scripted_report: dict[str, Any],
) -> None:
    pairs = scripted_report["comparisons"]
    assert len(pairs) == 8
    assert all(
        not pair["changedLoadouts"] and pair["firstDifferentOrderRound"] is None for pair in pairs
    )
    assert all(pair["outcomes"][0] == pair["outcomes"][1] for pair in pairs)
    for seat in ("red", "blue"):
        rows = {row["condition"]: row for row in scripted_report["trials"] if row["seat"] == seat}
        assert set(rows) == {"baseline", "loadout", "planning", "both"}
        assert rows["baseline"]["initial"] == rows["planning"]["initial"]
        assert rows["loadout"]["initial"] == rows["both"]["initial"]
        opponent = [tank_id for tank_id in rules.TANK_IDS if rules.team_of(tank_id) != seat]
        for row in rows.values():
            assert row["mirrored"] == rows["baseline"]["mirrored"]
            for tank_id in rules.TANK_IDS:
                actual = row["initial"]["tanks"][tank_id]
                initial = rows["baseline"]["initial"]["tanks"][tank_id]
                assert actual["position"] == initial["position"]
                if tank_id in opponent:
                    assert actual == initial


def test_each_phase_gets_only_its_frozen_history_and_missing_reuse_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: list[dict[str, Any]] = []

    def model(prompt: str, schema: dict[str, Any], codex_home: Path | None) -> dict[str, Any]:
        observation = json.loads(prompt.splitlines()[-1])
        observed.append(observation)
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])
        return {name: field["enum"][0] for name, field in schema["properties"].items()}

    monkeypatch.setattr(experiment, "_ask_model", model)
    grid_size = 31
    selection = experiment.run_experiment(
        pilot="luna", seats=("red",), selection_only=True, grid_size=grid_size
    )
    assert selection["gridSize"] == selection["selectionGridSize"] == grid_size
    assert selection["historyGridSize"] == 20
    assert selection["historyDigest"] == _PRACTICE_DIGEST
    history = selection["history"]["red"]
    assert selection["trials"] == []
    assert len(observed) == 2
    assert all(row["phase"] == "loadout" and row["board"]["size"] == grid_size for row in observed)
    assert all(row.get("historyGridSize") == (20 if row["history"] else None) for row in observed)
    assert [row["history"] for row in observed].count(history) == 1
    assert [row["history"] for row in observed].count([]) == 1

    for condition in ("baseline", "loadout", "planning", "both"):
        observed.clear()
        report = experiment.run_experiment(
            pilot="luna",
            seats=("red",),
            conditions=(condition,),
            reuse_loadouts=selection,
            grid_size=grid_size,
        )
        assert report["historyDigest"] == selection["historyDigest"]
        assert report["history"]["red"] == history
        [trial] = report["trials"]
        assert report["gridSize"] == report["selectionGridSize"] == grid_size
        assert trial["initial"]["size"] == grid_size
        assert len(observed) == len(trial["rounds"])
        assert all(call["phase"] == "planning" for call in observed)
        allowed_history = history if condition in ("planning", "both") else []
        assert all(call["history"] == allowed_history for call in observed)
        assert all(
            call.get("historyGridSize") == (20 if allowed_history else None) for call in observed
        )
        assert all(call["board"]["size"] == call["state"]["size"] == grid_size for call in observed)
        assert all(call["selectionGridSize"] == grid_size for call in observed)
        # Every request sees exactly the public start snapshot and its own completed turns.
        state = trial["initial"]
        for number, (call, resolved) in enumerate(zip(observed, trial["rounds"], strict=True), 1):
            assert call["state"] == state and call["round"] == number
            assert [r["round"] for r in call["currentMatchCompletedRounds"]] == list(
                range(1, number)
            )
            assert not {"sealedOrders", "pendingOrders", "opponentOrders", "ready"}.intersection(
                call
            )
            assert trial["id"] not in {example["id"] for example in call["history"]}
            state = resolved["state"]

    observed.clear()
    larger = experiment.run_experiment(
        pilot="luna",
        seats=("red",),
        conditions=("planning",),
        grid_size=32,
        reuse_loadouts=selection,
        allow_cross_grid_loadouts=True,
    )
    assert larger["gridSize"] == 32 and larger["selectionGridSize"] == grid_size
    assert observed and all(
        call["phase"] == "planning"
        and call["board"]["size"] == call["state"]["size"] == 32
        and call["selectionGridSize"] == grid_size
        and call["historyGridSize"] == 20
        for call in observed
    )

    forged = deepcopy(selection)
    forged["historyDigest"] = "not-the-frozen-history"
    missing = deepcopy(selection)
    del missing["selections"]["red"]["blind"]
    altered = deepcopy(selection)
    previous = altered["selections"]["red"]["blind"]["red-1"]
    altered["selections"]["red"]["blind"]["red-1"] = (
        "sniper" if previous == "brawler" else "brawler"
    )
    for bad in (forged, missing, altered):
        observed.clear()
        with pytest.raises(ValueError):
            experiment.run_experiment(
                pilot="luna",
                seats=("red",),
                conditions=("baseline",),
                reuse_loadouts=bad,
                grid_size=grid_size,
            )
        assert observed == []


def test_operator_command_preserves_prior_report_and_stops_on_invalid_model_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = CliRunner()
    output = tmp_path / "selection.json"
    cmd = ["squad-experiment", "--selection-only", "--seat", "red", "--output", str(output)]
    assert runner.invoke(main, cmd).exit_code == 0
    saved = output.read_bytes()
    report = json.loads(saved)
    assert report["status"] == "complete" and report["trials"] == []
    assert set(report["selections"]["red"]) == {"blind", "informed"}
    assert runner.invoke(main, cmd).exit_code != 0
    assert output.read_bytes() == saved

    def invalid_reply(*_args: object, **_kwargs: object) -> dict[str, str]:
        return {"red-1": "unsupported-private-label", "red-2": "sniper"}

    monkeypatch.setattr(experiment, "_ask_model", invalid_reply)
    failed_path = tmp_path / "failed.json"
    failed = runner.invoke(main, [*cmd[:-1], str(failed_path), "--pilot", "luna"])
    assert failed.exit_code != 0
    failure = json.loads(failed_path.read_text())
    assert failure["status"] == "failed" and "unavailable squad choice" in failure["error"]
    assert "unsupported-private-label" not in failed_path.read_text()


def test_unexpected_failure_retains_requested_study_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_before_first_checkpoint(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("Workflow failed")

    monkeypatch.setattr(experiment, "run_experiment", fail_before_first_checkpoint)
    output = tmp_path / "interrupted.json"
    result = CliRunner().invoke(
        main,
        [
            "squad-experiment",
            "--seat",
            "blue",
            "--condition",
            "planning",
            "--pilot",
            "scripted",
            "--grid-size",
            "37",
            "--output",
            str(output),
        ],
    )
    assert result.exit_code != 0
    report = json.loads(output.read_text())
    assert report["status"] == "failed"
    assert report["pilot"] == "scripted"
    assert report["gridSize"] == 37 and report["historyGridSize"] == 20
    assert report["requestedSeats"] == ["blue"] and report["requestedConditions"] == ["planning"]


def test_frozen_rosters_require_explicit_cross_grid_reuse_and_retain_original_selection(
    scripted_report: dict[str, Any], tmp_path: Path
) -> None:
    legacy = deepcopy(scripted_report)
    for key in ("gridSize", "historyGridSize", "selectionGridSize", "selectionContextDigest"):
        legacy.pop(key)
    # Missing metadata is valid only for the released 20x20 format.
    with pytest.raises(ValueError):
        experiment.run_experiment(seats=("red",), selection_only=True, reuse_loadouts=legacy)
    mislabeled = {**scripted_report, "version": "squad-experiment.v1"}
    with pytest.raises(ValueError):
        experiment.run_experiment(seats=("red",), selection_only=True, reuse_loadouts=mislabeled)
    legacy["version"] = "squad-experiment.v1"
    legacy["rulesVersion"] = "freight-exchange.squad.v1"
    source = tmp_path / "legacy.json"
    source.write_text(json.dumps(legacy))
    native = experiment.run_experiment(
        seats=("red",),
        selection_only=True,
        conditions=("baseline",),
        reuse_loadouts=legacy,
    )
    assert native["gridSize"] == native["selectionGridSize"] == 20
    assert native["selections"]["red"]["blind"] == legacy["selections"]["red"]["blind"]

    runner = CliRunner()
    cmd = [
        "squad-experiment",
        "--selection-only",
        "--seat",
        "red",
        "--condition",
        "baseline",
        "--grid-size",
        "64",
        "--reuse-loadouts",
        str(source),
    ]
    refused = tmp_path / "refused.json"
    assert runner.invoke(main, [*cmd, "--output", str(refused)]).exit_code != 0
    assert json.loads(refused.read_text())["status"] == "failed"
    accepted = tmp_path / "accepted.json"
    assert (
        runner.invoke(
            main, [*cmd, "--allow-cross-grid-loadouts", "--output", str(accepted)]
        ).exit_code
        == 0
    )
    reused = json.loads(accepted.read_text())
    assert (
        reused["gridSize"] == 64 and reused["selectionGridSize"] == reused["historyGridSize"] == 20
    )
    assert reused["selections"] == native["selections"]
    changed_origin = deepcopy(reused)
    changed_origin["selectionGridSize"] = 64
    with pytest.raises(ValueError):
        experiment.run_experiment(
            seats=("red",),
            selection_only=True,
            conditions=("baseline",),
            grid_size=64,
            reuse_loadouts=changed_origin,
            allow_cross_grid_loadouts=True,
        )
    with pytest.raises(ValueError):
        experiment.run_experiment(
            seats=("red",),
            selection_only=True,
            conditions=("baseline",),
            grid_size=64,
            reuse_loadouts=reused,
        )
    carried = experiment.run_experiment(
        seats=("red",),
        conditions=("baseline",),
        grid_size=27,
        reuse_loadouts=reused,
        allow_cross_grid_loadouts=True,
    )
    assert carried["gridSize"] == 27 and carried["selectionGridSize"] == 20
    assert carried["historyDigest"] == _PRACTICE_DIGEST and carried["historyGridSize"] == 20
    assert carried["trials"][0]["initial"]["size"] == 27
    assert carried["selections"] == native["selections"]


@pytest.mark.parametrize("size", [19, 65])
def test_grid_size_outside_supported_range_fails_at_command_and_api(
    size: int, tmp_path: Path
) -> None:
    output = tmp_path / "rejected.json"
    result = CliRunner().invoke(
        main,
        [
            "squad-experiment",
            "--grid-size",
            str(size),
            "--selection-only",
            "--output",
            str(output),
        ],
    )
    assert result.exit_code == 2 and not output.exists()
    with pytest.raises(ValueError):
        experiment.run_experiment(seats=("blue",), selection_only=True, grid_size=size)
