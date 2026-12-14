"""Switchyard Relay mechanics, wire shape and exact mirrored route suggestions."""

from __future__ import annotations

from importlib import import_module
from importlib.resources import files

import pytest
import yaml  # type: ignore[import-untyped]
from pydantic import ValidationError

from steel_onslaught.v2.rules import (
    EAST,
    WEST,
    Cell,
    Matchup,
    Order,
    Orders,
    Round,
    RoundRequest,
    State,
    board,
    goals_for,
    next_state,
    options,
    preview,
    resolve_round,
    start_state,
    validate_order,
)

pytestmark = pytest.mark.unit
HOLD = Order(path=(), action="Hold")
ATTACK = Order(path=(), action="Attack")


def state(red: Cell, blue: Cell, **fields: int) -> State:
    return State.model_validate({**start_state().model_dump(), "red": red, "blue": blue, **fields})


def test_worked_meeting_fixture_and_executable_binding() -> None:
    start = state((4, 2), (8, 2))
    red = Order(path=((5, 2), (6, 2)), action="Attack")
    blue = Order(path=((7, 2), (6, 2)), action="Attack")
    result = resolve_round(1, start, red, blue)
    assert result.paths.red == ((5, 2),)
    assert result.paths.blue == ((7, 2),)
    assert result.hits.red and result.hits.blue
    assert result.end == state((5, 2), (7, 2), redPressure=2, bluePressure=2, redHull=4, blueHull=4)
    assert next_state(result.end).redPressure == next_state(result.end).bluePressure == 5
    assert result.sight.distance == 2
    assert "Both claim (6, 2)." in result.events[0]
    assert Round.model_validate_json(result.model_dump_json()) == result
    assert start == state((4, 2), (8, 2))
    descriptor = yaml.safe_load(files("steel_onslaught.v2").joinpath("contract.yaml").read_text())
    binding = descriptor["handler"]
    handler = getattr(import_module(binding["module"]), binding["class"])()
    assert (
        handler.handle(RoundRequest(number=1, start=start, orders=Orders(blue=blue, red=red)))
        == result
    )


def test_swap_follow_and_stationary_preview() -> None:
    start = state((4, 2), (5, 2))
    red = Order(path=((5, 2), (6, 2)), action="Attack")
    swap = resolve_round(1, start, red, Order(path=((4, 2),), action="Hold"))
    assert "Swap blocked" in swap.events[0]
    assert swap.paths.red == swap.paths.blue == ()
    stationary = resolve_round(1, start, red, HOLD)
    suggestion = next(o for o in options(1, start, "red") if o["end"] == [5, 2])
    assert suggestion == {"end": [5, 2], "path": [[5, 2]], "contested": True}
    forecast = preview(1, start, "red", red)
    assert forecast["end"] == [4, 2] and forecast["path"] == []
    assert forecast["cost"] == 5 and forecast["spent"] == 3
    assert forecast["distance"] == 1 and forecast["canHit"] is True and forecast["blocker"] is None
    assert forecast["forecast"] == stationary.end.model_dump(mode="json")
    assert forecast["stop"] == stationary.events[0]
    moving = resolve_round(1, start, red, Order(path=((6, 2), (7, 2)), action="Hold"))
    assert (moving.end.red, moving.end.blue) == ((6, 2), (7, 2))
    assert moving.end.redPressure == 1


@pytest.mark.parametrize(("a", "b"), [((6, 10), (8, 8)), ((5, 10), (7, 9))])
def test_corner_and_interior_cover_both_directions(a: Cell, b: Cell) -> None:
    for origin, target in ((a, b), (b, a)):
        result = resolve_round(1, state(origin, target), ATTACK, ATTACK)
        assert result.sight.blocker == (6, 9)
        assert not result.sight.canHit and not (result.hits.red or result.hits.blue)
        assert result.end.redPressure == result.end.bluePressure == 3
    assert resolve_round(1, state((6, 11), (7, 9)), ATTACK, HOLD).hits.red
    assert not resolve_round(1, state((0, 0), (0, 6)), ATTACK, HOLD).hits.red


def test_first_wall_for_each_shooter_in_multi_wall_lane() -> None:
    start = state((2, 5), (7, 5))
    both = resolve_round(1, start, ATTACK, ATTACK)
    assert both.sight.blockers is not None
    assert both.sight.blockers.red == both.sight.blocker == (5, 5)
    assert both.sight.blockers.blue == (6, 5)
    assert not both.sight.canHit
    assert "Red's shot stops at (5, 5). Blue's shot stops at (6, 5)." in both.events
    for seat, blocker, red, blue in (("red", [5, 5], ATTACK, HOLD), ("blue", [6, 5], HOLD, ATTACK)):
        single = resolve_round(1, start, red, blue)
        assert f"The wall at {tuple(blocker)} blocks the line of fire." in single.events
        assert preview(1, start, seat, ATTACK)["blocker"] == blocker
    # A finished trial's recorded outcome remains readable with its original sight shape.
    old = both.model_dump(mode="json")
    del old["sight"]["blockers"]
    archived = Round.model_validate(old)
    assert archived.sight.blocker == (5, 5) and archived.sight.blockers is None
    assert archived.end == both.end


def test_two_walls_sharing_the_first_corner_highlight_the_rotated_blocker() -> None:
    west = resolve_round(1, state((3, 5), (6, 6)), ATTACK, HOLD)
    east = resolve_round(3, state((12, 10), (9, 9)), ATTACK, HOLD)
    assert west.sight.blocker == (5, 5)
    assert east.sight.blocker == (10, 10)
    assert not east.hits.red and not west.hits.red


def test_direction_and_symmetry_of_relay_and_spawns() -> None:
    start = start_state()
    assert (start.red, start.blue) == ((5, 8), (10, 7))
    assert [goals_for(n) for n in range(1, 6)] == [WEST, WEST, EAST, EAST, WEST]
    original = board()
    original["walls"] = []
    assert board()["walls"]
    assert board()["rulesVersion"] == "switchyard-relay.v1"
    for number, expected_scores in ((1, (1, 0)), (2, (1, 0)), (3, (0, 1)), (12, (0, 1))):
        result = resolve_round(number, start, HOLD, HOLD)
        assert (result.end.redScore, result.end.blueScore) == expected_scores
        assert result.nextGoals == tuple(sorted(goals_for(number + 1)))
    result = resolve_round(1, state((5, 7), (5, 8)), HOLD, HOLD)
    assert result.end.redScore == result.end.blueScore == 0
    assert "The objective is contested." in result.events


def test_mirrored_route_suggestions_and_outcomes() -> None:
    start = start_state()

    def flip(cell: Cell) -> Cell:
        return 15 - cell[0], 15 - cell[1]

    def orders_for(seat: str) -> list[Order]:
        return [
            Order.model_validate({"path": route["path"], "action": "Hold"})
            for route in options(1, start, seat)
        ]

    red_routes, blue_routes = orders_for("red"), orders_for("blue")
    assert [tuple(map(flip, r.path)) for r in red_routes] == [b.path for b in blue_routes]
    for red, blue in zip(red_routes, blue_routes, strict=True):
        west = resolve_round(1, start, red, blue)
        east = resolve_round(3, start, red, blue)
        assert west.end.red == flip(east.end.blue)
        assert west.end.redScore == east.end.blueScore
    red = Order(path=((5, 2), (6, 2)), action="Attack")
    blue = Order(path=((7, 2),), action="Hold")
    original = resolve_round(1, state((4, 2), (8, 2)), red, blue)
    swapped = resolve_round(1, state((8, 2), (4, 2)), blue, red)
    assert original.end.red == swapped.end.blue
    assert original.end.redHull == swapped.end.blueHull
    assert original.end.blueHull == swapped.end.redHull
    assert original.hits.red == swapped.hits.blue


def test_score_after_survival_then_limit_tiebreaks() -> None:
    start = state((5, 7), (6, 7), redHull=2, blueHull=2, redScore=2)
    death = resolve_round(1, start, ATTACK, ATTACK)
    assert death.result == "Red wins on points after mutual destruction."
    assert death.end.redScore == 2
    tied = start.model_copy(update={"blueScore": 2})
    assert resolve_round(1, tied, ATTACK, ATTACK).result == "Draw by mutual destruction."
    eliminated = resolve_round(1, start, HOLD, ATTACK)
    assert eliminated.result == "Blue wins by elimination."
    assert eliminated.end.redScore == 2
    assert resolve_round(1, start, HOLD, HOLD).result == "Red wins by controlling the objective."
    clear = state((0, 0), (0, 1))
    assert resolve_round(12, clear, HOLD, HOLD).result == "Draw at the round limit."
    assert (
        resolve_round(12, clear, ATTACK, HOLD).result
        == "Red wins on remaining hull at the round limit."
    )
    ahead = clear.model_copy(update={"blueScore": 1})
    assert (
        resolve_round(12, ahead, ATTACK, HOLD).result == "Blue wins on points at the round limit."
    )
    with pytest.raises(ValueError, match="finished"):
        resolve_round(2, death.end, HOLD, HOLD)


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "Attack", "path": [[True, 0]]},
        {"action": "Hold", "path": [["4", 2]]},
        {"action": "Hold", "path": [[-1, 2]]},
        {"action": "Hold", "path": [[16, 0]]},
        {"action": "Hold", "path": [()]},
        {"action": "Hold", "path": frozenset({(1, 2)})},
        {"action": "Hold", "path": [[1, 2]] * 5},
        {"action": "Hold", "path": [], "cheat": 1},
        {"action": "attack", "path": []},
        {"path": []},
        {"action": "Hold"},
    ],
)
def test_strict_order_wire_schema(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Order.model_validate(payload)


@pytest.mark.parametrize(
    ("start", "order"),
    [
        (state((4, 5), (8, 2)), Order(path=((5, 5),), action="Hold")),
        (state((4, 5), (8, 2)), Order(path=((4, 4), (4, 5)), action="Hold")),
        (state((4, 5), (8, 2)), Order(path=((4, 3),), action="Hold")),
        (state((4, 5), (8, 2)), Order(path=((4, 4), (3, 4), (2, 4), (1, 4)), action="Attack")),
        (state((4, 2), (5, 2), redPressure=3), Order(path=((5, 2),), action="Attack")),
    ],
)
def test_refuse_illegal_or_unaffordable_full_routes(start: State, order: Order) -> None:
    with pytest.raises(ValueError):
        resolve_round(1, start, order, HOLD)


def test_planning_limits_and_validation() -> None:
    start = state((0, 0), (0, 1), redPressure=0)
    assert options(1, start, "red") == [{"end": [0, 0], "path": [], "contested": False}]
    assert next_state(start).redPressure == 3
    assert next_state(start).bluePressure == 6
    with pytest.raises(ValueError):
        validate_order(start, "observer", HOLD)
    for number in (True, 0, 13):
        with pytest.raises(ValueError):
            resolve_round(number, start, HOLD, HOLD)
    with pytest.raises(ValueError):
        state((0, 0), (0, 0))
    with pytest.raises(ValueError):
        state((5, 5), (0, 0))


@pytest.mark.parametrize("matchup", ["brawler-v-sniper", "sniper-v-brawler"])
@pytest.mark.parametrize("distance", [1, 3, 4, 5, 8, 9])
def test_duel_weapon_bands_and_private_forecasts(matchup: Matchup, distance: int) -> None:
    initial = start_state(matchup).model_copy(update={"red": (0, 0), "blue": (distance, 0)})
    result = resolve_round(1, initial, ATTACK, ATTACK)
    for seat in ("red", "blue"):
        brawler = (seat == "red") == (matchup == "brawler-v-sniper")
        hit = distance <= 3 if brawler else 4 <= distance <= 8
        shot = preview(1, initial, seat, ATTACK)
        assert shot["canHit"] is hit
        assert getattr(result.hits, seat) is hit
        assert shot["spent"] == 3
        hull = result.end.blueHull if seat == "red" else result.end.redHull
        assert hull == 6 - ((3 if brawler else 2) if hit else 0)
    assert next_state(result.end).matchup == matchup


@pytest.mark.parametrize(
    ("red", "blue", "expected"),
    [
        ((4, 5), (7, 5), ("is blocked by the wall at (5, 5)", "misses (range 4-8)")),
        ((3, 5), (7, 5), ("misses (range 1-3)", "is blocked by the wall at (6, 5)")),
        ((3, 0), (7, 0), ("misses (range 1-3)", "hits for 2 hull")),
    ],
)
def test_specialized_shot_reports_check_range_before_cover(
    red: Cell, blue: Cell, expected: tuple[str, str]
) -> None:
    start = start_state("brawler-v-sniper").model_copy(update={"red": red, "blue": blue})
    outcome = resolve_round(1, start, ATTACK, ATTACK)
    assert outcome.events[:2] == (
        f"Red Brawler {expected[0]} at distance {outcome.sight.distance}.",
        f"Blue Sniper {expected[1]} at distance {outcome.sight.distance}.",
    )
