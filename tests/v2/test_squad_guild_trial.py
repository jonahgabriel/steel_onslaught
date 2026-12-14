"""Exercise the guild trial at the operator command and the model's public planning boundary."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from steel_onslaught.cli.main import main
from steel_onslaught.v2 import squad_experiment, squad_rules

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_provider(*_args: object, **_kwargs: object) -> None:
        pytest.fail("A guild-trial fixture attempted a live model call.")

    monkeypatch.setattr(squad_experiment, "request_luna_json", no_provider)


def _overlay(path: Path, guild: str, tier: int) -> None:
    path.write_text(f"version: squad-guild.v1\nguild: {guild}\ntier: {tier}\n", encoding="utf-8")


def _assert_original_board(board: dict[str, Any]) -> None:
    assert board["maxSteps"] == 4 and "baseMaxSteps" not in board
    encoded = json.dumps(board, sort_keys=True, separators=(",", ":")).encode()
    # The neutral 20x20 board published prior to guild overlays.
    assert hashlib.sha256(encoded).hexdigest() == (
        "6c492c48a2f80b46a61ca2a71c573614a029172e391aa219011b4c37fc0d02a8"
    )


def test_grid_viewer_exposes_base_and_effective_step_limits_for_guilds() -> None:
    neutral = squad_experiment.scripted_grid_battle(20)
    _assert_original_board(neutral["board"])
    assert "effectiveStats" not in neutral

    guilds = squad_experiment.scripted_grid_battle(
        20,
        red_guild=squad_rules.guild_preset("courier-p2"),
        blue_guild=squad_rules.guild_preset("foundry-p2"),
    )
    assert guilds["board"]["baseMaxSteps"] == 4 and "maxSteps" not in guilds["board"]
    assert {tank: stats["max_steps"] for tank, stats in guilds["effectiveStats"].items()} == {
        "red-1": 6,
        "red-2": 4,
        "blue-1": 4,
        "blue-2": 4,
    }


def test_scripted_without_overlays_preserves_original_battle(tmp_path: Path) -> None:
    output = tmp_path / "neutral.json"
    result = CliRunner().invoke(
        main, ["squad-guild-trial", "--pilot", "scripted", "--output", str(output)]
    )
    assert result.exit_code == 0, result.output
    trial = json.loads(output.read_text())
    assert trial["version"] == "squad-guild-trial.v1"
    _assert_original_board(trial["board"])
    assert trial["guilds"] == {"red": None, "blue": None}
    assert trial["pilots"] == {"red": "scripted", "blue": "scripted"}
    assert (trial["winner"], trial["reason"]) == ("draw", "simultaneous_relay_target")
    assert trial["rounds"][-1]["state"]["scores"] == {"red": 3, "blue": 3}
    records = json.dumps(trial["rounds"], sort_keys=True, separators=(",", ":"))
    # Complete six-round scripted trace from the pre-guild referee.
    assert hashlib.sha256(records.encode()).hexdigest() == (
        "0e3e500fba15c6bdd5e0771b6da0ca51626e6f532ae612643a07c00e8bd61418"
    )


def test_public_guild_menus_match_sealed_orders_and_replay_after_overlay_deletion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    red_file, blue_file = tmp_path / "red.yml", tmp_path / "blue.yml"
    _overlay(red_file, "courier", 2)
    _overlay(blue_file, "foundry", 2)
    output = tmp_path / "guild-trial.json"
    decisions: dict[tuple[int, str], tuple[dict[str, Any], dict[str, Any], dict[str, str]]] = {}

    def model(prompt: str, schema: dict[str, Any], codex_home: Path | None) -> dict[str, str]:
        red_file.unlink(missing_ok=True)
        blue_file.unlink(missing_ok=True)
        obs = json.loads(prompt.splitlines()[-1])
        answer: dict[str, str] = {}
        for tank_id, routes in obs["routes"].items():
            path = (
                max(routes, key=lambda route: len(route["path"]))
                if obs["round"] == 1
                else routes[0]
            )
            x, y = path["end"]
            answer[tank_id] = f"{x},{y} Hold"
        decisions[obs["round"], obs["seat"]] = (obs, schema, answer)
        return answer

    monkeypatch.setattr(squad_experiment, "_ask_model", model)
    result = CliRunner().invoke(
        main,
        [
            "squad-guild-trial",
            "--pilot",
            "luna",
            "--red-overlay",
            str(red_file),
            "--blue-overlay",
            str(blue_file),
            "--mirrored",
            "--grid-size",
            "31",
            "--output",
            str(output),
        ],
    )
    assert result.exit_code == 0, result.output
    assert not red_file.exists() and not blue_file.exists()
    trial = json.loads(output.read_text())
    assert trial["guilds"] == {
        "red": {"version": "squad-guild.v1", "guild": "courier", "tier": 2},
        "blue": {"version": "squad-guild.v1", "guild": "foundry", "tier": 2},
    }
    assert trial["board"]["baseMaxSteps"] == 4 and "maxSteps" not in trial["board"]
    assert trial["board"]["size"] == 31 and trial["initial"]["mirrored"] is True
    assert trial["pilots"] == {"red": "gpt-6-luna", "blue": "gpt-6-luna"}
    stats = trial["effectiveStats"]
    assert {k: (v["max_hull"], v["max_steps"], v["attack_cost"]) for k, v in stats.items()} == {
        "red-1": (4, 6, 3),
        "red-2": (6, 4, 3),
        "blue-1": (6, 4, 3),
        "blue-2": (4, 4, 1),
    }
    state = squad_rules.State.model_validate(trial["initial"])
    assert len(decisions) == len(trial["rounds"]) * 2
    for number, record in enumerate(trial["rounds"], 1):
        sealed: dict[str, squad_rules.Order] = {}
        for side in ("red", "blue"):
            rivals = {k for k in state.living if squad_rules.team_of(k) != side}
            allies = set(state.living) - rivals
            obs, schema, answer = decisions[number, side]
            assert obs["round"] == number and obs["state"] == state.model_dump(mode="json")
            assert not {"ready", "sealedOrders", "opponentOrders", "orders"}.intersection(obs)
            assert obs["board"] == trial["board"]
            assert obs["tankStats"] == stats
            assert [r["round"] for r in obs["currentMatchCompletedRounds"]] == list(
                range(1, number)
            )
            assert all(set(turn["tanks"]) <= allies for turn in obs["currentMatchCompletedRounds"])
            assert set(schema["properties"]) == set(schema["required"]) == allies
            for tank in allies:
                options = set()
                limit = min(stats[tank]["max_steps"], state.tanks[tank].pressure)
                routes = obs["routes"][tank]
                assert max(len(r["path"]) for r in routes) == limit
                for route in routes:
                    x, y = route["end"]
                    options.add(f"{x},{y} Hold")
                    if (
                        len(route["path"]) + stats[tank]["attack_cost"]
                        <= state.tanks[tank].pressure
                    ):
                        options.update(f"{x},{y} Attack {rival}" for rival in rivals)
                    if answer[tank] == f"{x},{y} Hold":
                        sealed[tank] = squad_rules.Order.model_validate(
                            {"action": "Hold", "path": route["path"]}
                        )
                assert set(schema["properties"][tank]["enum"]) == options
        resolved = squad_rules.resolve_round(state, sealed)
        assert resolved.model_dump(mode="json") == record
        state = resolved.state
    assert state.winner == trial["winner"] and state.reason == trial["reason"]


@pytest.mark.parametrize(
    "overlay",
    [
        "- courier\n",
        "version: squad-guild.v0\nguild: courier\ntier: 1",
        "version: squad-guild.v1\nguild: courier\ntier: '2'",
        "version: squad-guild.v1\nguild: courier",
        "version: squad-guild.v1\nguild: courier\ntier: true",
        "version: squad-guild.v1\nguild: courier\ntier: 3",
        "version: squad-guild.v1\nguild: courier\ntier: 1\ntier: -1",
        "version: squad-guild.v1\nguild: Courier\ntier: 1",
        "version: squad-guild.v1\nguild: courier\ntier: 1\nunused: 2",
    ],
)
def test_invalid_overlay_fails_before_any_pilot_request(
    overlay: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Invalid guild overlays must be rejected before asking a pilot.")

    monkeypatch.setattr(squad_experiment, "_ask_model", forbidden)
    path = tmp_path / "invalid.yml"
    path.write_text(overlay)
    result = CliRunner().invoke(
        main,
        [
            "squad-guild-trial",
            "--pilot",
            "luna",
            "--blue-overlay",
            str(path),
            "--output",
            str(tmp_path / "rejected.json"),
        ],
    )
    assert result.exit_code != 0 and isinstance(result.exception, SystemExit)
    assert "Error:" in result.output


def test_existing_output_survives_without_any_pilot_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "prior.json"
    output.write_text("prior match")

    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("The command called a pilot before reserving the output.")

    monkeypatch.setattr(squad_experiment, "_ask_model", forbidden)
    result = CliRunner().invoke(
        main, ["squad-guild-trial", "--pilot", "luna", "--output", str(output)]
    )
    assert result.exit_code != 0 and output.read_text() == "prior match"


def test_neutral_planning_keeps_the_original_action_description(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def model(prompt: str, schema: dict[str, Any], codex_home: Path | None) -> dict[str, str]:
        instructions, observation = prompt.rsplit("\n", 1)
        assert "Attack costs 3 pressure plus movement." in instructions
        observed = json.loads(observation)
        assert "tankStats" not in observed
        _assert_original_board(observed["board"])
        # Pin the full original neutral R1 prompt, including the serialized route projection.
        assert hashlib.sha256(prompt.encode()).hexdigest() == (
            "7938aef87703daba317fe98bec000938ea3f8f0ba6def2ce25256473e09879e0"
        )
        return {k: field["enum"][0] for k, field in schema["properties"].items()}

    monkeypatch.setattr(squad_experiment, "_ask_model", model)
    result = squad_experiment._luna_plan("red", [], None, 20)(squad_rules.initial_state(), [])
    assert set(result) == {"red-1", "red-2"}
