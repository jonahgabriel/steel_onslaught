"""Focused coverage of the four-way simultaneous referee and fixed enemy relays."""

from itertools import permutations

import pytest
from pydantic import ValidationError

from steel_onslaught.v2 import squad_rules as s

pytestmark = pytest.mark.unit
HOLD = s.Order(path=(), action="Hold")


def from_positions(*positions: s.Cell, hulls: tuple[int, ...] = (6, 6, 6, 6)) -> s.State:
    state = s.initial_state()
    tanks = {
        k: state.tanks[k].evolve(update={"position": p, "hull": h})
        for k, p, h in zip(s.TANK_IDS, positions, hulls, strict=True)
    }
    return state.evolve(update={"tanks": tanks})


def plan(state: s.State) -> dict[str, s.Order]:
    return dict.fromkeys(state.living, HOLD)


def test_four_actor_opening_cover_and_mirrored_routes() -> None:
    st = s.initial_state()
    mirror = s.initial_state(mirrored=True)
    assert s.WALLS == frozenset(map(s.rotate, s.WALLS))
    orders = plan(st)
    orders["red-2"] = s.Order(path=((5, 12),), action="Attack", target="blue-1")
    orders["blue-1"] = s.Order(path=((14, 12), (13, 12)), action="Hold")
    rr = s.resolve_round(st, orders)
    shot = next(x for x in rr.events if x.kind == "shot")
    assert (shot.reason, shot.cell, shot.amount) == ("wall", (7, 12), 0)
    assert rr.state.tanks["blue-1"].hull == 6 and rr.state.tanks["red-2"].pressure == 5
    for tank in st.living:
        mirrored_paths = {
            s.rotate(c): tuple(map(s.rotate, path)) for c, path in s.reachable(st, tank).items()
        }
        assert s.reachable(mirror, tank) == mirrored_paths
    mirrored = s.resolve_round(
        mirror,
        {k: o.evolve(update={"path": tuple(map(s.rotate, o.path))}) for k, o in orders.items()},
    )
    other = next(x for x in mirrored.events if x.kind == "shot")
    assert other.cell == s.rotate((7, 12))
    assert mirrored.state.scores == rr.state.scores
    for k in st.living:
        assert mirrored.state.tanks[k].position == s.rotate(rr.state.tanks[k].position)


def test_held_line_propagates_conflicts_and_serialization_is_order_independent() -> None:
    st = from_positions((3, 1), (4, 1), (5, 1), (6, 1))
    locked = {k: s.Order(path=((4 + i, 1),), action="Hold") for i, k in enumerate(s.TANK_IDS[:-1])}
    locked["blue-2"] = HOLD
    rr = s.resolve_round(st, locked)
    assert not any(rr.paths.values())
    assert [(e.tank_id, e.reason) for e in rr.events] == [(k, "occupied") for k in s.TANK_IDS[:-1]]
    for sequence in permutations(s.TANK_IDS):
        assert (
            s.resolve_round(st, {k: locked[k] for k in sequence}).model_dump_json()
            == rr.model_dump_json()
        )
    assert s.Round.model_validate_json(rr.model_dump_json()) == rr
    locked["blue-2"] = s.Order(path=((7, 1),), action="Hold")
    moving = s.resolve_round(st, locked)
    assert all(len(path) == 1 for path in moving.paths.values())


def test_same_destination_swap_and_four_way_cycle() -> None:
    st = from_positions((1, 2), (3, 2), (2, 1), (2, 3))
    rr = s.resolve_round(st, {k: s.Order(path=((2, 2),), action="Hold") for k in st.living})
    assert len(rr.events) == 4 and all(e.reason == "same_destination" for e in rr.events)
    st = from_positions((1, 1), (2, 1), (2, 2), (1, 2))
    cycle = {
        k: s.Order(path=(st.tanks[s.TANK_IDS[(i + 1) % 4]].position,), action="Hold")
        for i, k in enumerate(s.TANK_IDS)
    }
    assert all(len(route) == 1 for route in s.resolve_round(st, cycle).paths.values())
    swap = {**plan(st), "red-1": cycle["red-1"], "red-2": s.Order(path=((1, 1),), action="Hold")}
    assert [e.reason for e in s.resolve_round(st, swap).events] == ["swap", "swap"]


def test_enemy_relay_denial_and_double_attackers_score_once() -> None:
    st = from_positions((15, 9), (15, 10), (16, 9), (17, 11))
    defended = s.resolve_round(st, plan(st))
    assert defended.state.scores == {"red": 0, "blue": 0}
    assert [(e.kind, e.team) for e in defended.events] == [("contested", "red")]
    orders = {**plan(st), "blue-1": s.Order(path=((17, 9),), action="Hold")}
    assert s.resolve_round(st, orders).state.scores == {"red": 1, "blue": 0}
    st = from_positions((15, 9), (1, 1), (4, 9), (10, 1)).evolve(
        update={"scores": {"red": 2, "blue": 2}}
    )
    draw = s.resolve_round(st, plan(st))
    assert (draw.winner, draw.state.reason) == ("draw", "simultaneous_relay_target")


def test_simultaneous_lethal_shots_and_dead_tanks_do_not_block_future_movement() -> None:
    st = from_positions((1, 1), (1, 2), (2, 1), (1, 3), hulls=(3, 6, 3, 6))
    attack = {
        **plan(st),
        "red-1": s.Order(path=(), action="Attack", target="blue-1"),
        "blue-1": s.Order(path=(), action="Attack", target="red-1"),
    }
    rr = s.resolve_round(st, attack)
    assert [(e.tank_id, e.target, e.amount) for e in rr.events if e.kind == "shot"] == [
        ("red-1", "blue-1", 3),
        ("blue-1", "red-1", 3),
    ]
    assert rr.state.living == ("red-2", "blue-2")
    with pytest.raises(ValueError, match="living tank"):
        s.resolve_round(rr.state, attack)
    next_round = s.resolve_round(
        rr.state, {**plan(rr.state), "red-2": s.Order(path=((1, 1),), action="Hold")}
    )
    assert next_round.state.tanks["red-2"].position == (1, 1)
    killed = from_positions((1, 1), (1, 2), (2, 1), (1, 3), hulls=(3, 0, 3, 0))
    result = s.resolve_round(killed, {k: attack[k] for k in killed.living})
    assert result.winner == "draw" and result.state.reason == "mutual_destruction"


def test_explicit_target_range_and_two_attacks_on_one_tank() -> None:
    st = from_positions((1, 1), (0, 1), (4, 1), (8, 1))
    attacks = {
        **plan(st),
        "red-1": s.Order(path=(), action="Attack", target="blue-1"),
        "red-2": s.Order(path=(), action="Attack", target="blue-1"),
    }
    result = s.resolve_round(st, attacks)
    assert result.state.tanks["blue-1"].hull == 1 and result.state.tanks["blue-2"].hull == 6
    shots = {**attacks, "red-1": s.Order(path=(), action="Attack", target="blue-2")}
    assert [e.reason for e in s.resolve_round(st, shots).events if e.kind == "shot"] == [
        "out_of_range",
        "hit",
    ]


def test_round_cap_score_then_hull_then_draw() -> None:
    for hp, score, win, why in [
        (6, 0, "draw", "round_limit_tie"),
        (1, 0, "blue", "round_limit_hull"),
        (1, 2, "red", "round_limit_points"),
    ]:
        st = from_positions((1, 1), (2, 1), (3, 1), (4, 1), hulls=(hp, 6, 6, 6))
        st = st.evolve(update={"number": s.ROUND_LIMIT, "scores": {"red": score, "blue": 0}})
        rr = s.resolve_round(st, plan(st))
        assert (rr.winner, rr.state.reason) == (win, why)
        with pytest.raises(ValueError, match="finished"):
            s.resolve_round(rr.state, plan(rr.state))


def test_input_validation_membership_geometry_cost_and_no_cards() -> None:
    st = s.initial_state({"red-1": "sniper", "blue-2": "brawler"})
    assert st.tanks["red-1"].loadout == "sniper" and st.tanks["blue-2"].loadout == "brawler"
    for value in (
        {"path": [[20, 0]], "action": "Hold"},
        {"path": [[False, 0]], "action": "Hold"},
        {"path": [], "action": "Attack"},
        {"path": [], "action": "Smoke"},
    ):
        with pytest.raises(ValidationError):
            s.Order.model_validate(value)
    for bad in [
        s.Order(path=((5, 7), (5, 6)), action="Hold"),
        s.Order(path=((5, 7), (4, 7)), action="Hold"),
        s.Order(path=((4, 6), (4, 5), (4, 4), (4, 3)), action="Attack", target="blue-2"),
        s.Order(path=(), action="Attack", target="red-2"),
    ]:
        with pytest.raises(ValueError):
            s.validate_order(st, "red-1", bad)
    with pytest.raises(ValueError):
        s.initial_state({"other": "sniper"})
    with pytest.raises(ValidationError):
        st.evolve(update={"tanks": {}})
