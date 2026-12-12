"""Deterministic Switchyard Relay referee shared by planning, play and the pilots."""

from __future__ import annotations

from collections import deque
from fractions import Fraction
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, model_validator

SIZE: Final = 16
ROUND_LIMIT: Final = 12
SCORE_TARGET: Final = 3
MAX_STEPS: Final = 4
MAX_HULL: Final = 6
MAX_PRESSURE: Final = 6
REGEN: Final = 3
ATTACK_COST: Final = 3
DAMAGE: Final = 2
RANGE: Final = 5
GOAL_INTERVAL: Final = 2
RULES_VERSION: Final = "switchyard-relay.v1"


def _array(value: object) -> object:
    if not isinstance(value, (tuple, list)):
        raise ValueError("Expected an ordered array.")
    return value


Coordinate = Annotated[int, Field(strict=True, ge=0, lt=SIZE)]
Cell = Annotated[tuple[Coordinate, Coordinate], BeforeValidator(_array)]
Route = Annotated[tuple[Cell, ...], BeforeValidator(_array), Field(max_length=MAX_STEPS)]
Action = Literal["Attack", "Hold"]
Seat = Literal["red", "blue"]
Hull = Annotated[int, Field(strict=True, ge=0, le=MAX_HULL)]
Pressure = Annotated[int, Field(strict=True, ge=0, le=MAX_PRESSURE)]
Score = Annotated[int, Field(strict=True, ge=0, le=SCORE_TARGET)]
RoundNumber = Annotated[int, Field(strict=True, ge=1, le=ROUND_LIMIT)]

WALLS: Final[frozenset[Cell]] = frozenset(
    {
        (5, 5),
        (5, 6),
        (6, 5),
        (5, 9),
        (6, 9),
        (9, 6),
        (10, 6),
        (9, 10),
        (10, 9),
        (10, 10),
    }
)
WEST: Final[frozenset[Cell]] = frozenset({(4, 6), (4, 7), (5, 7), (5, 8)})
EAST: Final[frozenset[Cell]] = frozenset((SIZE - 1 - x, SIZE - 1 - y) for x, y in WEST)
GOAL_CYCLE: Final = (WEST, EAST)
RED_START: Final[Cell] = (5, 8)
BLUE_START: Final[Cell] = (10, 7)


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Order(_Frozen):
    """Exact route excluding the start, and an action paid after movement."""

    path: Route
    action: Action

    @property
    def cost(self) -> int:
        return len(self.path) + (ATTACK_COST if self.action == "Attack" else 0)


class State(_Frozen):
    red: Cell
    blue: Cell
    redHull: Hull  # noqa: N815 - replay wire field
    blueHull: Hull  # noqa: N815 - replay wire field
    redPressure: Pressure  # noqa: N815 - replay wire field
    bluePressure: Pressure  # noqa: N815 - replay wire field
    redScore: Score  # noqa: N815 - replay wire field
    blueScore: Score  # noqa: N815 - replay wire field

    @model_validator(mode="after")
    def _valid_positions(self) -> Self:
        if self.red == self.blue or self.red in WALLS or self.blue in WALLS:
            raise ValueError("Each tank needs a separate open cell.")
        return self


class Orders(_Frozen):
    red: Order
    blue: Order


class Paths(_Frozen):
    red: Route
    blue: Route


class Blockers(_Frozen):
    red: Cell | None
    blue: Cell | None


class Sight(_Frozen):
    distance: Annotated[int, Field(strict=True, ge=0, le=2 * (SIZE - 1))]
    blocker: Cell | None
    canHit: StrictBool  # noqa: N815 - replay wire field
    # The first trial archives recorded only the Red-to-Blue blocker.
    blockers: Blockers | None = None

    def first_wall(self, seat: Seat) -> Cell | None:
        return self.blockers.blue if seat == "blue" and self.blockers is not None else self.blocker


class Hits(_Frozen):
    red: StrictBool
    blue: StrictBool


class Round(_Frozen):
    number: RoundNumber
    start: State
    orders: Orders
    paths: Paths
    sight: Sight
    hits: Hits
    end: State
    goals: tuple[Cell, ...]
    nextGoals: tuple[Cell, ...]  # noqa: N815 - replay wire field
    events: tuple[str, ...]
    result: str | None


class RoundRequest(_Frozen):
    number: RoundNumber
    start: State
    orders: Orders


def start_state() -> State:
    return State(
        red=RED_START,
        blue=BLUE_START,
        redHull=MAX_HULL,
        blueHull=MAX_HULL,
        redPressure=MAX_PRESSURE,
        bluePressure=MAX_PRESSURE,
        redScore=0,
        blueScore=0,
    )


def next_state(end: State) -> State:
    """Regenerate only when opening the next planning snapshot."""
    return end.model_copy(
        update={
            "redPressure": min(MAX_PRESSURE, end.redPressure + REGEN),
            "bluePressure": min(MAX_PRESSURE, end.bluePressure + REGEN),
        }
    )


def goals_for(number: int) -> frozenset[Cell]:
    if type(number) is not int or number < 1:
        raise ValueError("Relay round numbers start at one.")
    return GOAL_CYCLE[((number - 1) // GOAL_INTERVAL) % len(GOAL_CYCLE)]


def _cells(cells: frozenset[Cell]) -> list[list[int]]:
    return [list(cell) for cell in sorted(cells)]


def board() -> dict[str, object]:
    """Return a fresh JSON-ready snapshot for each new match's durable opening."""
    return {
        "name": "Switchyard Relay",
        "rulesVersion": RULES_VERSION,
        "size": SIZE,
        "walls": _cells(WALLS),
        "goals": _cells(WEST),
        "goalCycle": [_cells(goal) for goal in GOAL_CYCLE],
        "goalInterval": GOAL_INTERVAL,
        "spawns": {"red": list(RED_START), "blue": list(BLUE_START)},
        "maxSteps": MAX_STEPS,
        "maxHull": MAX_HULL,
        "attackCost": ATTACK_COST,
        "attackDamage": DAMAGE,
        "attackRange": RANGE,
        "maxPressure": MAX_PRESSURE,
        "regeneration": REGEN,
        "roundLimit": ROUND_LIMIT,
        "scoreTarget": SCORE_TARGET,
        "lineOfFire": "center-segment-closed-wall-squares",
        "movement": "simultaneous-orthogonal-simple-paths",
        "routeTieOrder": {
            "red": ["east", "north", "west", "south"],
            "blue": ["west", "south", "east", "north"],
        },
        "terminalOrder": [
            "mutual destruction: points",
            "elimination",
            "relay target",
            "round limit: points, hull, draw",
        ],
    }


def _distance(a: Cell, b: Cell) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _first_blocker(a: Cell, b: Cell) -> Cell | None:
    """Clip the segment against each *closed* wall square, including exact corner touches."""
    # If two walls share the entry corner, order their cells along the ray's
    # axes so a rotated play highlights the rotated blocker as well.
    x_sign = 1 if b[0] >= a[0] else -1
    y_sign = 1 if b[1] >= a[1] else -1
    intersections: list[tuple[Fraction, int, int, Cell]] = []
    for wall in WALLS:
        lo, hi = Fraction(0), Fraction(1)
        for start, end, center in zip(a, b, wall, strict=True):
            delta = end - start
            if delta == 0:
                if start != center:
                    break
                continue
            times = sorted(Fraction(2 * (center - start) + edge, 2 * delta) for edge in (-1, 1))
            lo, hi = max(lo, times[0]), min(hi, times[1])
            if lo > hi:
                break
        else:
            intersections.append((lo, x_sign * wall[0], y_sign * wall[1], wall))
    return min(intersections)[-1] if intersections else None


def _sight(red: Cell, blue: Cell) -> Sight:
    gap, blocker = _distance(red, blue), _first_blocker(red, blue)
    blockers = Blockers(red=blocker, blue=_first_blocker(blue, red) if blocker else None)
    return Sight(
        distance=gap, blocker=blocker, canHit=gap <= RANGE and blocker is None, blockers=blockers
    )


def _seat(start: State, seat: str) -> tuple[Cell, Cell, int]:
    if seat == "red":
        return start.red, start.blue, start.redPressure
    if seat == "blue":
        return start.blue, start.red, start.bluePressure
    raise ValueError("Seat must be red or blue.")


def validate_order(start: State, seat: str, order: Order) -> None:
    here, _, pressure = _seat(start, seat)
    if order.cost > pressure:
        raise ValueError(f"{seat.title()} needs {order.cost} pressure and has {pressure}.")
    used = {here}
    for step in order.path:
        if step in WALLS:
            raise ValueError(f"A wall blocks {step}.")
        if step in used or _distance(step, here) != 1:
            raise ValueError(f"{step} is repeated or is not one orthogonal step from {here}.")
        used.add(step)
        here = step


def _walk(start: State, orders: Orders, events: list[str]) -> Paths:
    red, blue = start.red, start.blue
    red_steps: list[Cell] = []
    blue_steps: list[Cell] = []
    for i in range(max(len(orders.red.path), len(orders.blue.path))):
        r = orders.red.path[i] if i < len(orders.red.path) else red
        b = orders.blue.path[i] if i < len(orders.blue.path) else blue
        if (r, b) == (blue, red):
            events.append(f"Swap blocked between {red} and {blue}. Both tanks stop.")
            break
        if r == b:
            if r != red and b != blue:
                events.append(f"Both claim {r}. Both tanks stop short.")
            else:
                moving = "Red" if r != red else "Blue"
                events.append(f"{moving} stops before the occupied cell {r}.")
            break
        if r != red:
            red_steps.append(r)
        if b != blue:
            blue_steps.append(b)
        red, blue = r, b
    return Paths(red=tuple(red_steps), blue=tuple(blue_steps))


def options(number: int, state: State, seat: str) -> list[dict[str, object]]:
    """BFS with seat-relative tie order. An enemy can vacate any contested route cell."""
    goals_for(number)
    start, enemy, pressure = _seat(state, seat)
    sign = 1 if seat == "red" else -1
    steps = ((sign, 0), (0, -sign), (-sign, 0), (0, sign))
    frontier: deque[tuple[Cell, tuple[Cell, ...]]] = deque([(start, ())])
    seen = {start}
    routes: list[dict[str, object]] = []
    while frontier:
        cell, path = frontier.popleft()
        routes.append(
            {"end": list(cell), "path": [list(c) for c in path], "contested": enemy in path}
        )
        if len(path) == min(MAX_STEPS, pressure):
            continue
        for dx, dy in steps:
            neighbor = (cell[0] + dx, cell[1] + dy)
            x, y = neighbor
            if not (0 <= x < SIZE and 0 <= y < SIZE) or neighbor in WALLS or neighbor in seen:
                continue
            seen.add(neighbor)
            frontier.append((neighbor, (*path, neighbor)))
    return routes


def preview(number: int, state: State, seat: str, order: Order) -> dict[str, object]:
    goals_for(number)
    validate_order(state, seat, order)
    position, enemy, _ = _seat(state, seat)
    stationary = Order(path=(), action="Hold")
    orders = (
        Orders(red=order, blue=stationary) if seat == "red" else Orders(red=stationary, blue=order)
    )
    outcome = resolve_round(number, state, orders.red, orders.blue)
    route = outcome.paths.red if seat == "red" else outcome.paths.blue
    end = route[-1] if route else position
    output: dict[str, object] = outcome.sight.model_dump(mode="json", exclude={"blockers"})
    blocker = outcome.sight.first_wall("red" if seat == "red" else "blue")
    output["blocker"] = list(blocker) if blocker is not None else None
    output.update(
        cost=order.cost,
        end=list(end),
        path=[list(c) for c in route],
        spent=len(route) + (ATTACK_COST if order.action == "Attack" else 0),
        contested=enemy in order.path,
        stop=outcome.events[0] if len(route) < len(order.path) else None,
        forecast=outcome.end.model_dump(mode="json"),
    )
    return output


def _shot_report(orders: Orders, hits: Hits, view: Sight) -> str:
    if hits.red and hits.blue:
        return f"Both shots land at range {view.distance}. Each tank loses {DAMAGE} hull."
    if hits.red or hits.blue:
        return f"{'Red' if hits.red else 'Blue'} hits for {DAMAGE} hull at range {view.distance}."
    if orders.red.action == orders.blue.action == "Hold":
        return "Both tanks hold fire."
    if view.blocker is not None:
        if orders.blue.action == "Attack":
            blue_wall = view.first_wall("blue")
            if orders.red.action == "Hold":
                return f"The wall at {blue_wall} blocks the line of fire."
            if blue_wall != view.blocker:
                return f"Red's shot stops at {view.blocker}. Blue's shot stops at {blue_wall}."
        return f"The wall at {view.blocker} blocks the line of fire."
    return f"No hit at distance {view.distance}. Maximum range is {RANGE}."


def _verdict(number: int, end: State) -> str | None:
    if end.redHull == end.blueHull == 0:
        if end.redScore == end.blueScore:
            return "Draw by mutual destruction."
        winner = "Red" if end.redScore > end.blueScore else "Blue"
        return f"{winner} wins on points after mutual destruction."
    if min(end.redHull, end.blueHull) == 0:
        return f"{'Red' if end.redHull else 'Blue'} wins by elimination."
    if max(end.redScore, end.blueScore) == SCORE_TARGET:
        winner = "Red" if end.redScore == SCORE_TARGET else "Blue"
        return f"{winner} wins by controlling the objective."
    if number == ROUND_LIMIT:
        for red, blue, reason in (
            (end.redScore, end.blueScore, "points"),
            (end.redHull, end.blueHull, "remaining hull"),
        ):
            if red != blue:
                return f"{'Red' if red > blue else 'Blue'} wins on {reason} at the round limit."
        return "Draw at the round limit."
    return None


class RelayRoundCompute:
    """In-process handler bound by contract.yaml, with no clock, RNG, storage or transport."""

    def handle(self, request: RoundRequest) -> Round:
        start, orders, number = request.start, request.orders, request.number
        if (
            min(start.redHull, start.blueHull) == 0
            or max(start.redScore, start.blueScore) == SCORE_TARGET
        ):
            raise ValueError("This match has already finished.")
        validate_order(start, "red", orders.red)
        validate_order(start, "blue", orders.blue)
        events: list[str] = []
        paths = _walk(start, orders, events)
        red = paths.red[-1] if paths.red else start.red
        blue = paths.blue[-1] if paths.blue else start.blue
        view = _sight(red, blue)
        hits = Hits(
            red=orders.red.action == "Attack" and view.canHit,
            blue=orders.blue.action == "Attack" and view.canHit,
        )
        events.append(_shot_report(orders, hits, view))
        red_hull = max(0, start.redHull - (DAMAGE if hits.blue else 0))
        blue_hull = max(0, start.blueHull - (DAMAGE if hits.red else 0))
        goals = goals_for(number)
        red_score, blue_score = start.redScore, start.blueScore
        if min(red_hull, blue_hull) > 0:
            red_in, blue_in = red in goals, blue in goals
            if red_in != blue_in:
                red_score += int(red_in)
                blue_score += int(blue_in)
                events.append(
                    f"{'Red' if red_in else 'Blue'} holds the objective alone and scores."
                )
            else:
                events.append(
                    "The objective is contested." if red_in else "The objective is empty."
                )
        end = State(
            red=red,
            blue=blue,
            redHull=red_hull,
            blueHull=blue_hull,
            redPressure=start.redPressure
            - len(paths.red)
            - (ATTACK_COST if orders.red.action == "Attack" else 0),
            bluePressure=start.bluePressure
            - len(paths.blue)
            - (ATTACK_COST if orders.blue.action == "Attack" else 0),
            redScore=red_score,
            blueScore=blue_score,
        )
        result = _verdict(number, end)
        if result is not None:
            events.append(result)
        return Round(
            number=number,
            start=start,
            orders=orders,
            paths=paths,
            sight=view,
            hits=hits,
            end=end,
            goals=tuple(sorted(goals)),
            nextGoals=tuple(sorted(goals_for(number + 1))),
            events=tuple(events),
            result=result,
        )


_COMPUTE: Final = RelayRoundCompute()


def resolve_round(number: int, start: State, red: Order, blue: Order) -> Round:
    return _COMPUTE.handle(
        RoundRequest(number=number, start=start, orders=Orders(red=red, blue=blue))
    )
