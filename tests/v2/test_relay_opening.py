"""Opening relay selection stays independent across saves, loadouts and pilots."""

import json
from pathlib import Path

import pytest

from steel_onslaught.match.composition import build_event_factory
from steel_onslaught.v2 import pilots, rules
from steel_onslaught.v2.store import MatchStore

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("opening", ["red", "blue"])
def test_first_relay_rotates_after_two_rounds_and_survives_restart(
    opening: rules.Seat, tmp_path: Path
) -> None:
    path = tmp_path / "relay.sqlite3"
    store = MatchStore(path, event_factory=build_event_factory())
    match = store.create("human", "brawler-v-sniper", "siding", opening)
    first, second = (rules.WEST, rules.EAST) if opening == "red" else (rules.EAST, rules.WEST)
    initial = store.view(match)
    board = initial["board"]
    assert store.list_matches()[0]["opening"] == opening
    assert set(map(tuple, board["goals"])) == first
    assert [set(map(tuple, phase)) for phase in board["goalCycle"]] == [first, second]
    assert ("opening" in board) == (opening == "blue")
    hold = rules.Order(path=(), action="Hold")
    for number, (active, following) in enumerate(
        ((first, first), (first, second), (second, second)), 1
    ):
        state = rules.State.model_validate(store.view(match)["current"])
        assert state.opening == opening
        prompt = pilots._luna_prompt(number, state, "red", pilots._legal_choices(state, "red"))
        observation = json.loads(prompt.splitlines()[-1])
        assert observation["board"] == board
        assert observation["state"] == state.model_dump(mode="json")
        assert set(map(tuple, observation["activeGoal"])) == active
        assert set(map(tuple, observation["nextRoundGoal"])) == following
        store.lock(match, "red", number, f"red-{number}", hold)
        store = MatchStore(path, event_factory=build_event_factory())
        store.lock(match, "blue", number, f"blue-{number}", hold)
        resolved = store.view(match)["rounds"][-1]
        assert set(map(tuple, resolved["goals"])) == active
        assert set(map(tuple, resolved["nextGoals"])) == following
        scorer = "red" if active == rules.WEST else "blue"
        assert resolved["end"][f"{scorer}Score"] == resolved["start"][f"{scorer}Score"] + 1
