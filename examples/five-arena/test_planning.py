"""Offline route reservations and partial captain orders on the Screens board."""

from itertools import combinations

import arena
import human
import pytest
from draft import SIDES, spec

from steel_onslaught.v2 import squad_rules as rules

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("a", "b", "blocks"),
    [
        # Distinct destinations can still share an intermediate step.
        (((0, 1), (1, 1), (2, 1)), ((1, 0), (1, 1), (1, 2)), True),
        # A unit that finished moving still occupies its last cell.
        (((1, 0), (1, 1)), ((3, 1), (2, 1), (1, 1)), True),
        (((1, 1),), ((3, 1), (2, 1), (1, 1)), True),
        # Following and crossing after the other unit passes are legal.
        (((0, 1), (1, 1), (2, 1)), ((1, 1), (2, 1), (3, 1)), False),
        (((0, 1), (1, 1), (2, 1)), ((1, 3), (1, 2), (1, 1)), False),
    ],
)
def test_conflict_compares_positions_at_the_same_step(a, b, blocks):
    assert human.conflict(a, b) is blocks
    assert human.conflict(b, a) is blocks
    assert human.conflict(a, b, allow_swaps=True) is blocks


def test_swap_depends_on_the_rule_even_mid_route():
    a = ((0, 1), (1, 1), (2, 1))
    b = ((3, 1), (2, 1), (1, 1))
    assert human.conflict(a, b)
    assert not human.conflict(a, b, allow_swaps=True)


def screens():
    draw = spec(6, True, "screens", 1006)
    kits = {side: draw["teams"][side]["kits"][0] for side in SIDES}
    _, state = arena.opening(draw, kits)
    return draw, kits, state


@pytest.mark.parametrize("policy", ["original", "routes", "mobile"])
def test_screens_repeated_first_step_collision(policy):
    draw, kits, state = screens()
    previous = None
    for turn in range(1, 4):
        prepared = arena.prepare(state, draw, kits, previous)
        _, views, menus = prepared
        locks = {
            s: human.scripted(state, draw, s, views[s], menus[s], policy=policy) for s in SIDES
        }
        if policy != "original":
            for side, labels in locks.items():
                paths = [
                    (state.tanks[k].position, *menus[side][k][label].path)
                    for k, label in labels.items()
                ]
                assert all(not human.conflict(a, b) for a, b in combinations(paths, 2))
        state, previous = arena.advance(state, draw, kits, prepared, locks)
        if turn >= 2:
            blocked = {
                e["tank_id"]
                for e in previous["events"]
                if e["kind"] == "stop"
                and e["reason"] == "same_destination"
                and e["step"] == 1
                and e["cell"] == [20, 24]
            }
            assert blocked == ({"red-1", "red-3"} if policy == "original" else set())


@pytest.mark.parametrize(
    ("turn", "red", "blue", "defend"),
    [(4, 0, 0, True), (5, 0, 0, False), (5, 0, 1, False), (5, 1, 0, True)],
)
def test_mobile_keeper_reconsiders_a_quiet_home_relay(turn, red, blue, defend):
    draw, kits, initial = screens()
    raw = initial.model_dump(mode="json")
    raw.update(number=turn, scores={"red": red, "blue": blue})
    raw["tanks"]["red-5"]["position"] = [18, 23]
    state = rules.State.model_validate(raw)
    _, views, menus = arena.prepare(state, draw, kits, None)
    # Keep the other four stationary so the keeper can take either route.
    fixed = {
        k: next(label for label in choices if label.startswith("Wait "))
        for k, choices in menus["red"].items()
        if k != "red-5"
    }
    labels = human.scripted(state, draw, "red", views["red"], menus["red"], orders=fixed)
    path = menus["red"]["red-5"][labels["red-5"]].path
    end = path[-1] if path else state.tanks["red-5"].position
    assert (end in rules.enemy_relay(state, "blue-1")) is defend


@pytest.fixture
def captain():
    games = human.Games()
    data = dict(side="red", seed=6, veil=True, terrain="screens", mapSeed=1006)
    offer = games.handle("/api/draw", data)
    return games, games.handle("/api/start", data | {"kit": offer["options"][0]})


def test_suggest_reserves_player_routes_without_locking_or_revealing_foes(captain):
    games, turn = captain
    key = turn["id"]
    request = dict(id=key, turn=1, orders={})
    assert games.handle("/api/suggest", request) == {"suggested": turn["suggested"]}

    # These two routes both reach (21, 24) at step two. Give the later unit priority.
    assert turn["suggested"]["red-2"] == "Press 23,24"
    request["orders"] = {"red-3": "Press 23,24"}
    reply = games.handle("/api/suggest", request)
    assert set(reply) == {"suggested"}
    labels = reply["suggested"]
    assert set(labels) == set(turn["actions"])
    assert labels["red-3"] == "Press 23,24"
    assert labels["red-2"] != "Press 23,24"
    for k, label in labels.items():
        assert turn["actions"][k][label]["target"] in (None, *turn["sight"]["visible"])
    assert games.handle("/api/current", {"id": key}) == turn
    match = games.games[key]
    assert not match.rounds

    # Move the cloaked opponent onto that route without changing Red's observations.
    raw = match.state.model_dump(mode="json")
    raw["tanks"]["blue-1"]["position"] = [23, 24]
    match.state = rules.State.model_validate(raw)
    match.prepared = arena.prepare(match.state, match.draw, match.kits, None)
    assert "blue-1" not in turn["sight"]["visible"]
    assert games.handle("/api/current", {"id": key}) == turn
    assert games.handle("/api/suggest", request) == reply


def test_suggest_reroutes_an_earlier_ally_even_when_endpoints_differ(captain):
    games, turn = captain
    key = turn["id"]
    second = games.handle("/api/lock", dict(id=key, turn=1, orders=turn["suggested"]))
    choices = second["actions"]["red-1"]
    route = choices[second["suggested"]["red-1"]]["path"]
    assert route[0] == (20, 24) != route[-1]
    request = dict(id=key, turn=2, orders={"red-3": "Guard 20,24"})
    labels = games.handle("/api/suggest", request)["suggested"]
    assert labels["red-3"] == "Guard 20,24"
    assert (20, 24) not in choices[labels["red-1"]]["path"]
    assert games.handle("/api/current", {"id": key}) == second


def test_invalid_and_stale_suggestions_never_consume_a_turn(captain):
    games, turn = captain
    key = turn["id"]
    request = dict(id=key, turn=1, orders={})
    for orders in (None, [], {"red-2": False}, {"red-1": "Wait 0,0"}, {"blue-1": "Wait 26,25"}):
        with pytest.raises(ValueError):
            games.handle("/api/suggest", request | {"orders": orders})
    for invalid in (True, "1", 2):
        with pytest.raises(ValueError):
            games.handle("/api/suggest", request | {"turn": invalid})
    assert games.handle("/api/current", {"id": key}) == turn
    after = games.handle("/api/lock", request | {"orders": turn["suggested"]})
    assert after["turn"] == 2
    with pytest.raises(ValueError):
        games.handle("/api/suggest", request)
    assert games.handle("/api/current", {"id": key}) == after
