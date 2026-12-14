"""Offline pilot play and the boundary between board observations and the external Luna client."""

import json
import os
import sys
from itertools import product
from pathlib import Path

import pytest

from steel_onslaught.v2 import pilots
from steel_onslaught.v2.rules import (
    MAX_STEPS,
    ROUND_LIMIT,
    Action,
    Cell,
    Order,
    Round,
    Seat,
    goals_for,
    next_state,
    resolve_round,
    start_state,
    validate_order,
)

pytestmark = pytest.mark.unit


def _install_test_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, program: str) -> None:
    executable = tmp_path / "codex"
    executable.write_text(f"#!{sys.executable}\n" + program, encoding="utf-8")
    executable.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))


@pytest.mark.parametrize("model", [pilots.TERRA_MODEL, pilots.ASTRA_MODEL])
def test_selected_codex_model_receives_only_the_scoped_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    schema: dict[str, object] = {
        "type": "object",
        "properties": {"choice": {"type": "string", "enum": ["Hold", "Move"]}},
        "required": ["choice"],
        "additionalProperties": False,
    }
    prompt = "Public board. Choose one action."
    profile = tmp_path / "profile"
    profile.mkdir()
    _install_test_cli(
        tmp_path,
        monkeypatch,
        f"""
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
assert args[args.index("-m") + 1] == {model!r}
assert args[args.index("-s") + 1] == "read-only"
assert "--ignore-user-config" in args and "--ephemeral" in args
assert "shell_tool=false" in " ".join(args) and "apps=false" in " ".join(args)
assert os.environ["CODEX_HOME"] == {str(profile)!r}
assert Path.cwd().samefile(os.environ["TMPDIR"])
assert sys.stdin.read() == {prompt!r}
assert json.loads(Path(args[args.index("--output-schema") + 1]).read_text()) == {schema!r}
print("OpenAI Codex v1\\n--------\\nmodel: " + {model!r} + "\\n--------", file=sys.stderr)
print("user\\nmodel: another-model", file=sys.stderr)
Path(args[args.index("-o") + 1]).write_text('{{"choice":"Move"}}')
""",
    )
    assert json.loads(pilots.request_codex_json(prompt, schema, profile, model=model)) == {
        "choice": "Move"
    }


@pytest.mark.parametrize(
    "metadata",
    [
        "model: gpt-6-luna",
        "workdir: /scratch",
        "model: gpt-6.2-astra-extra",
        "model: gpt-6.2-astra\nmodel: gpt-6-luna",
    ],
)
def test_selected_codex_model_rejects_missing_or_conflicting_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, metadata: str
) -> None:
    # The echoed user input can repeat a valid receipt. Only the startup header counts.
    diagnostic = f"OpenAI Codex v1\n--------\n{metadata}\n--------\nuser\nmodel: gpt-6.2-astra"
    _install_test_cli(
        tmp_path,
        monkeypatch,
        f"""
import sys
from pathlib import Path
sys.stdin.read()
print({diagnostic!r}, file=sys.stderr)
Path(sys.argv[sys.argv.index("-o") + 1]).write_text('{{"choice":"Move"}}')
""",
    )
    with pytest.raises(pilots.PilotError, match=r"Codex did not confirm gpt-6\.2-astra"):
        pilots.request_codex_json("model: gpt-6.2-astra", {}, model=pilots.ASTRA_MODEL)


@pytest.mark.parametrize("model", ["", " Luna", "--version", "gpt-6.2-astra\nother", "x" * 129])
def test_invalid_model_id_fails_before_client_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(pilots.PilotError, match="model ID"):
        pilots.request_codex_json("Choose one action.", {}, model=model)


def test_projected_public_observation_uses_the_seats_own_routes() -> None:
    state = start_state()
    for seat, start in (("red", state.red), ("blue", state.blue)):
        observation = json.loads(
            pilots._luna_prompt(1, state, seat, pilots._legal_choices(state, seat)).split("\n")[-1]
        )
        assert set(observation) == {
            "round",
            "seat",
            "state",
            "board",
            "activeGoal",
            "nextRoundGoal",
            "relaySchedule",
            "routes",
        }
        assert observation["seat"] == seat
        assert observation["state"] == state.model_dump(mode="json")
        assert observation["routes"][0]["end"] == list(start)
        for route in observation["routes"]:
            validate_order(
                state, seat, Order.model_validate({"path": route["path"], "action": "Hold"})
            )


@pytest.mark.parametrize("opening", ["red", "blue"])
def test_public_relay_schedule_shows_current_scoring_window_and_next_activation(
    opening: Seat,
) -> None:
    state = start_state(opening=opening)
    choices = pilots._legal_choices(state, "red")
    for number in range(1, ROUND_LIMIT + 1):
        prompt = pilots._luna_prompt(number, state, "red", choices)
        observation = json.loads(prompt.splitlines()[-1])
        schedule = observation["relaySchedule"]
        start = number if number % 2 else number - 1
        end = start + 1
        assert (schedule["scoresFromRound"], schedule["scoresThroughRound"]) == (start, end)
        assert schedule["scoringRoundsLeftIncludingThisRound"] == end - number + 1
        active = goals_for(number, opening)
        west = any(x < 8 for x, _ in active)
        assert schedule["activeRelay"] == ("West" if west else "East")
        assert set(map(tuple, observation["activeGoal"])) == active
        if end < ROUND_LIMIT:
            upcoming = schedule["upcoming"]
            assert upcoming["relay"] == ("East" if west else "West")
            assert upcoming["activatesRound"] == end + 1
            assert set(map(tuple, upcoming["cells"])) == goals_for(end + 1, opening)
        else:
            assert schedule["upcoming"] is None
    assert observation["nextRoundGoal"] is None


@pytest.mark.parametrize(
    ("position", "pressure", "seat"),
    [((5, 8), 6, "red"), ((10, 7), 5, "blue"), ((0, 0), 2, "blue"), ((0, 0), 0, "red")],
)
def test_schema_choices_equal_every_order_the_referee_accepts(
    position: Cell, pressure: int, seat: str
) -> None:
    state = start_state().model_copy(update={seat: position, f"{seat}Pressure": pressure})
    actual = pilots._legal_choices(state, seat)
    # Independent brute force includes wall, edge, repeated-cell, and pressure violations.
    directions = {"N": (0, -1), "E": (1, 0), "S": (0, 1), "W": (-1, 0)}
    expected = {}
    actions: tuple[Action, ...] = ("Hold", "Attack")
    for length in range(MAX_STEPS + 1):
        for steps in product(directions, repeat=length):
            end = position
            path = []
            for step in steps:
                dx, dy = directions[step]
                end = (end[0] + dx, end[1] + dy)
                path.append(end)
            for action in actions:
                try:
                    order = Order(path=tuple(path), action=action)
                    validate_order(state, seat, order)
                except ValueError:
                    continue
                expected[f"{action} {''.join(steps) or 'STAY'}"] = order
    assert actual == expected


def test_external_request_is_independent_constrained_and_cleaned_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # This executable is a fixture for the CLI protocol. Each response must pass the
    # same referee used by live model calls, human clicks, and scripted moves.
    seen = tmp_path / "workdirs"
    injected_home = tmp_path / "profile"
    injected_home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "ambient-profile"))
    monkeypatch.setenv("GITHUB_TOKEN", "mock-game-owner-token")
    _install_test_cli(
        tmp_path,
        monkeypatch,
        f"""
import json, os, sys
from pathlib import Path
args = sys.argv
assert args[args.index("-m")+1] == "gpt-6-luna"
assert args[args.index("-s")+1] == "read-only"
assert "--ignore-user-config" in args and "--ephemeral" in args
assert "shell_tool=false" in " ".join(args) and "apps=false" in " ".join(args)
assert "GITHUB_TOKEN" not in os.environ
assert os.environ["HOME"] == {str(Path.home())!r}
assert os.environ["PATH"] == os.pathsep.join(({str(tmp_path)!r}, os.defpath))
assert Path.cwd().samefile(os.environ["TMPDIR"])
assert oct(Path.cwd().stat().st_mode & 0o777) == '0o700'
assert Path(args[args.index("--output-schema")+1]).exists()
with open({os.fspath(seen)!r}, "a") as trace:
    trace.write(os.getcwd()+"\\n")
obs = json.loads(sys.stdin.read().split("\\n")[-1])
if obs["seat"] == "red":
    assert "CODEX_HOME" not in os.environ
else:
    assert os.environ["CODEX_HOME"] == {str(injected_home)!r}
answer = {{"order": obs["routes"][1]["holdChoice"], "intent":"Use cover"}}
schema = json.loads(Path(args[args.index("--output-schema")+1]).read_text())
assert sorted(schema["required"]) == ["intent", "order"]
assert set(schema["properties"]) == set(schema["required"])
assert schema["additionalProperties"] is False
assert answer["order"] in schema["properties"]["order"]["enum"]
assert set(schema["properties"]["intent"]["enum"]) == {set(i.value for i in pilots.PilotIntent)!r}
Path(args[args.index("-o")+1]).write_text(json.dumps(answer))
print("model: gpt-6-luna", file=sys.stderr)
""",
    )
    assert pilots.luna_available()
    state = start_state()
    for seat in ("red", "blue"):
        decision = pilots.luna_order(
            1, state, seat, codex_home=injected_home if seat == "blue" else None
        )
        assert decision.intent is pilots.PilotIntent.COVER
        assert len(decision.order.path) == 1
        validate_order(state, seat, decision.order)
    workdirs = seen.read_text().splitlines()
    assert len(set(workdirs)) == 2
    assert all(not Path(path).exists() for path in workdirs)


@pytest.mark.parametrize("number", [10, 11, 12])
def test_next_relay_objective_requires_an_upcoming_activation(
    number: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    can_set_up = number == 10
    _install_test_cli(
        tmp_path,
        monkeypatch,
        f"""
import json, sys
from pathlib import Path
args = sys.argv
sys.stdin.read()
schema = json.loads(Path(args[args.index("--output-schema")+1]).read_text())
objectives = schema["properties"]["intent"]["enum"]
assert ("Set up for the next relay" in objectives) == {can_set_up!r}
assert "Capture the active relay" in objectives
assert sorted(schema["required"]) == ["intent", "order"] and not schema["additionalProperties"]
Path(args[args.index("-o")+1]).write_text(json.dumps({{
    "order": "Hold STAY", "intent": "Set up for the next relay"
}}))
print("model: gpt-6-luna", file=sys.stderr)
""",
    )
    if can_set_up:
        assert pilots.luna_order(number, start_state(), "red").intent == pilots.PilotIntent.SET_UP
    else:
        with pytest.raises(pilots.PilotError, match="public objective"):
            pilots.luna_order(number, start_state(), "red")


@pytest.mark.parametrize(
    ("answer", "model", "message"),
    [
        ('{"order":"Hold NN","intent":"Use cover"}', "gpt-6-luna", "illegal order"),
        (
            '{"order":"Hold STAY","intent":"Use cover","detail":"internal"}',
            "gpt-6-luna",
            "illegal order",
        ),
        ('{"order":"Attack STAY"}', "gpt-6-luna", "public objective"),
        ('{"order":"Attack STAY","intent":"Some free text."}', "gpt-6-luna", "public objective"),
        ('{"order":"Hold STAY","intent":["Use cover"]}', "gpt-6-luna", "public objective"),
        ("bad json", "gpt-6-luna", "illegal order"),
        ('{"order":[],"intent":"Preserve hull"}', "gpt-6-luna", "illegal order"),
        ('{"path":[],"action":"Hold"}', "other-model", "did not confirm"),
    ],
)
def test_invalid_response_pauses_without_substituting_a_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str, model: str, message: str
) -> None:
    _install_test_cli(
        tmp_path,
        monkeypatch,
        f"""
import sys
from pathlib import Path
sys.stdin.read()
Path(sys.argv[sys.argv.index("-o")+1]).write_text({answer!r})
print("model: " + {model!r}, file=sys.stderr)
""",
    )
    with pytest.raises(pilots.PilotError, match=message):
        pilots.luna_order(1, start_state(), "red")


def test_missing_client_and_signin_failure_are_actionable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert not pilots.luna_available()
    with pytest.raises(pilots.PilotError, match="Install the Codex CLI"):
        pilots.luna_order(1, start_state(), "blue")

    _install_test_cli(
        tmp_path,
        monkeypatch,
        """
import sys
print("401 unauthorized, private diagnostics", file=sys.stderr)
sys.exit(1)
""",
    )
    with pytest.raises(pilots.PilotError, match="codex login") as error:
        pilots.luna_order(1, start_state(), "blue")
    assert "private diagnostics" not in str(error.value)


def test_timed_out_pilot_pauses_and_discards_its_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pilots, "_TIMEOUT_SECONDS", 0.4)
    seen = tmp_path / "workdir"
    _install_test_cli(
        tmp_path,
        monkeypatch,
        f"""
import time
from pathlib import Path
Path({os.fspath(seen)!r}).write_text(str(Path.cwd()))
time.sleep(10)
""",
    )
    with pytest.raises(pilots.PilotError, match="timed out"):
        pilots.luna_order(1, start_state(), "red")
    assert not Path(seen.read_text()).exists()


def _camp(action: Action) -> list[Round]:
    state = start_state()
    records = []
    for number in range(1, ROUND_LIMIT + 1):
        blue = pilots.scripted_order(number, state, "blue")
        assert blue == pilots.scripted_order(number, state, "blue")
        row = resolve_round(number, state, Order(path=(), action=action), blue)
        records.append(row)
        if row.result:
            return records
        state = next_state(row.end)
    raise AssertionError("The game exceeded its round limit.")


def test_stationary_fire_is_answered_and_passive_camping_loses() -> None:
    shots = _camp("Attack")
    assert not str(shots[-1].result).startswith("Red wins")
    assert any(r.start.blueHull <= 2 and r.paths.blue and not r.sight.canHit for r in shots)
    assert _camp("Hold")[-1].result == "Blue wins by elimination."


def test_covered_advance_can_win_against_the_default_pilot_without_a_shot() -> None:
    # Winning human orders from a playtest. Red crosses between scoring cells as the relay turns.
    state = start_state()
    routes = {
        1: ((5, 7), (4, 7), (4, 6)),
        4: ((4, 7), (4, 8)),
        5: ((4, 7), (4, 6)),
    }
    for number in range(1, 10):
        red = Order(path=routes.get(number, ()), action="Hold")
        blue = pilots.scripted_order(number, state, "blue")
        row = resolve_round(number, state, red, blue)
        if number in (1, 5):
            assert blue.action == "Attack"
            assert row.sight.blocker == (5, 6)
            assert row.end.redScore == state.redScore + 1
        state = next_state(row.end)
    assert row.result == "Red wins by controlling the objective."
    assert (state.redScore, state.blueScore, state.redHull, state.blueHull) == (3, 2, 6, 6)
