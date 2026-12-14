"""Per-match arena isolation at the planning, resolution and persistence boundaries."""

import json
from pathlib import Path

import pytest

from steel_onslaught.match.composition import build_event_factory
from steel_onslaught.v2 import pilots, rules
from steel_onslaught.v2.store import MatchStore

pytestmark = pytest.mark.integration


def test_parallel_arenas_offer_resolve_and_resume_their_own_geometry(tmp_path: Path) -> None:
    database = tmp_path / "relay.sqlite3"
    store = MatchStore(database, event_factory=build_event_factory())
    switchyard = store.create("human")
    siding = store.create("human", "brawler-v-sniper", "siding")
    south = rules.Order(path=((5, 9),), action="Hold")
    hold = rules.Order(path=(), action="Hold")
    store.lock(siding, "red", 1, "south", south)
    with pytest.raises(ValueError, match="wall"):
        store.lock(switchyard, "red", 1, "south", south)
    store = MatchStore(database, event_factory=build_event_factory())
    store.lock(switchyard, "red", 1, "hold", hold)
    for match in (siding, switchyard):
        store.lock(match, "blue", 1, "hold-blue", hold)
    original = store.view(switchyard)
    assert original["board"] == rules.board()
    assert "arena" not in original["board"] and "arena" not in original["current"]
    assert original["current"]["red"] == [5, 8]
    resumed = store.view(siding)
    assert resumed["board"]["arena"] == resumed["current"]["arena"] == "siding"
    assert resumed["current"]["matchup"] == "brawler-v-sniper"
    assert resumed["current"]["red"] == [5, 9]
    for arena in ("switchyard", "siding"):
        state = rules.start_state(arena=arena)
        options = rules.options(1, state, "red")
        assert any(row["end"] == [5, 9] for row in options) == (arena == "siding")
        sight_state = state.model_copy(update={"red": (4, 7), "blue": (9, 7)})
        assert rules.preview(2, sight_state, "red", hold)["canHit"] == (arena == "switchyard")
        prompt = pilots._luna_prompt(1, state, "red", pilots._legal_choices(state, "red"))
        observation = json.loads(prompt.splitlines()[-1])
        assert observation["board"]["walls"] == rules.board(arena=arena)["walls"]
        assert observation["state"] == state.model_dump(mode="json")
