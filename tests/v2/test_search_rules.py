"""Exercise the planning boundary between the canonical referee and a squad pilot."""

import importlib
import json
from pathlib import Path
from types import ModuleType

import pytest

from steel_onslaught.v2 import squad_rules as rules

pytestmark = pytest.mark.unit


@pytest.fixture
def search(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    arena = Path(__file__).resolve().parents[2] / "examples" / "search-arena"
    monkeypatch.syspath_prepend(str(arena))
    return importlib.import_module("search_rules")


def scene(
    blue: rules.Cell,
    *,
    number: int = 1,
    hull: int = 6,
    red_one: rules.Cell = (2, 9),
    red_two: rules.Cell = (2, 10),
) -> rules.State:
    initial = rules.initial_state()
    positions = (red_one, red_two, blue, (18, 17))
    tanks = {
        key: initial.tanks[key].evolve(update={"position": cell})
        for key, cell in zip(rules.TANK_IDS, positions, strict=True)
    }
    tanks["blue-1"] = tanks["blue-1"].evolve(update={"hull": hull})
    return initial.evolve(update={"number": number, "tanks": tanks})


def test_hidden_worlds_produce_identical_model_inputs_and_human_menus(search: ModuleType) -> None:
    baseline = search.observe(scene((16, 10)), "red", 4)
    alternate = scene((17, 10), hull=0)
    tanks = dict(alternate.tanks)
    tanks["blue-1"] = tanks["blue-1"].evolve(update={"loadout": "sniper", "pressure": 1})
    observation = search.observe(alternate.evolve(update={"tanks": tanks}), "red", 4)
    assert observation == baseline
    assert search.model_prompt(observation) == search.model_prompt(baseline)
    assert search.legal_orders(observation) == search.legal_orders(baseline)
    assert observation["contacts"] == {}
    assert set(observation["board"]) == {
        "name",
        "size",
        "walls",
        "west",
        "east",
        "enemyRelays",
        "roundLimit",
        "scoreTarget",
    }
    message, schema = search.model_prompt(observation)
    assert "blue-1" not in message and "blue-1" not in json.dumps(schema)


def test_walls_block_sensors_and_either_living_ally_can_share_contact(search: ModuleType) -> None:
    blocked = scene((5, 7), red_one=(5, 4), red_two=(2, 1))
    assert rules.first_blocker((5, 4), (5, 7)) is not None
    assert "blue-1" not in search.observe(blocked, "red", 3)["contacts"]
    assert search.observe(blocked, "red", None)["contacts"]["blue-1"]["status"] == "visible"

    state = scene((5, 10))
    obs = search.observe(state, "red", 3)
    assert obs["contacts"]["blue-1"]["seenRound"] == 1
    assert "2,9 Attack blue-1" in search.legal_orders(obs)["red-1"]
    tanks = dict(state.tanks)
    tanks["red-2"] = tanks["red-2"].evolve(update={"hull": 0})
    obs = search.observe(state.evolve(update={"tanks": tanks}), "red", 3)
    assert "blue-1" not in obs["contacts"]
    assert set(search.legal_orders(obs)) == {"red-1"}


def test_lost_reacquired_and_confirmed_destroyed_contact(search: ModuleType) -> None:
    opening = search.observe(scene((5, 10)), "red", 3)
    lost = search.observe(scene((15, 10), number=2), "red", 3, opening)
    hidden_death = search.observe(scene((16, 10), number=2, hull=0), "red", 3, opening)
    assert hidden_death == lost
    assert lost["contacts"]["blue-1"] == {**opening["contacts"]["blue-1"], "status": "lastSeen"}
    assert all(
        "blue-1" not in route["shotIfEnemyStays"]
        for routes in lost["routes"].values()
        for route in routes
    )
    assert "blue-1" not in json.dumps(search.model_prompt(lost)[1])
    with pytest.raises(ValueError, match="Unavailable order"):
        search.select_orders(lost, {"red-1": "2,9 Attack blue-1", "red-2": "2,10 Hold"})
    reacquired = search.observe(scene((4, 10), number=3, hull=3), "red", 3, lost)
    assert reacquired["contacts"]["blue-1"] == {
        "status": "visible",
        "position": [4, 10],
        "seenRound": 3,
        "hull": 3,
        "loadout": "brawler",
    }
    assert reacquired["ownTrail"]["red-2"] == [[2, 10]] * 3
    confirmed = search.observe(scene((4, 10), number=4, hull=0), "red", 3, reacquired)
    assert confirmed["contacts"]["blue-1"]["status"] == "destroyed"
    later = search.observe(
        scene((4, 10), number=5, red_one=(12, 9), red_two=(12, 10), hull=0), "red", 3, confirmed
    )
    assert later["contacts"] == confirmed["contacts"]
    assert "blue-1" not in json.dumps(search.model_prompt(later)[1])


def test_target_is_locked_from_sight_then_referee_resolves_after_movement(
    search: ModuleType,
) -> None:
    state = scene((13, 9), red_one=(2, 1), red_two=(5, 9))
    obs = search.observe(state, "red", 8)
    route = next(route for route in obs["routes"]["red-2"] if not route["path"])
    assert route["shotIfEnemyStays"] == ["blue-1"]
    red = search.select_orders(obs, {"red-1": "2,1 Hold", "red-2": "5,9 Attack blue-1"})
    blue = search.select_orders(
        search.observe(state, "blue", 8), {"blue-1": "14,9 Hold", "blue-2": "18,17 Hold"}
    )
    result = rules.resolve_round(state, red | blue)
    shot = next(event for event in result.events if event.kind == "shot")
    assert (shot.tank_id, shot.target, shot.reason, shot.amount) == (
        "red-2",
        "blue-1",
        "out_of_range",
        0,
    )


def test_cannot_reuse_another_seats_or_modes_observation(search: ModuleType) -> None:
    opening = search.observe(scene((5, 10)), "red", 3)
    following = scene((5, 10), number=2)
    for seat, sight in (("blue", 3), ("red", None)):
        with pytest.raises(ValueError, match="preceding observation"):
            search.observe(following, seat, sight, opening)
    with pytest.raises(ValueError, match="preceding observation"):
        search.observe(scene((5, 10), number=3), "red", 3, opening)
