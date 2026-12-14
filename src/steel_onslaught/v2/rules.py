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
Action = Literal["Attack", "Hold", "Smoke"]
Cards = Literal["none", "smoke"]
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
Arena = Literal["switchyard", "siding"]
SIDING_WALLS: Final = (WALLS - {(5, 9), (10, 6)}) | {(6, 7), (9, 8)}


def walls_for(arena: Arena) -> frozenset[Cell]:
    return SIDING_WALLS if arena == "siding" else WALLS


WEST: Final[frozenset[Cell]] = frozenset({(4, 6), (4, 7), (5, 7), (5, 8)})
EAST: Final[frozenset[Cell]] = frozenset((SIZE - 1 - x, SIZE - 1 - y) for x, y in WEST)
GOAL_CYCLE: Final = (WEST, EAST)
RED_START: Final[Cell] = (5, 8)
BLUE_START: Final[Cell] = (10, 7)


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


Matchup = Literal["standard", "brawler-v-sniper", "sniper-v-brawler"]


class Weapon(_Frozen):
    name: str
    minimum: int
    maximum: int
    damage: int

    def reaches(self, distance: int) -> bool:
        return self.minimum <= distance <= self.maximum


_STANDARD = Weapon(name="Standard", minimum=1, maximum=RANGE, damage=DAMAGE)
_BRAWLER = Weapon(name="Brawler", minimum=1, maximum=3, damage=3)
_SNIPER = Weapon(name="Sniper", minimum=4, maximum=8, damage=2)


def weapon(matchup: Matchup, seat: str) -> Weapon:
    if matchup == "standard":
        return _STANDARD
    return _BRAWLER if (seat == "red") == (matchup == "brawler-v-sniper") else _SNIPER


class Order(_Frozen):
    """Exact route excluding the start, and an action paid after movement."""

    path: Route
    action: Action

    @property
    def cost(self) -> int:
        return len(self.path) + (ATTACK_COST if self.action == "Attack" else 0)


class State(_Frozen):
    cards: Cards = Field(default="none", exclude_if=lambda value: value == "none")
    redSmoke: StrictBool | None = Field(default=None, exclude_if=lambda value: value is None)  # noqa: N815
    blueSmoke: StrictBool | None = Field(default=None, exclude_if=lambda value: value is None)  # noqa: N815
    opening: Seat = Field(default="red", exclude_if=lambda value: value == "red")
    arena: Arena = Field(default="switchyard", exclude_if=lambda value: value == "switchyard")
    matchup: Matchup = Field(default="standard", exclude_if=lambda value: value == "standard")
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
        if any(
            (charge is not None) != (self.cards == "smoke")
            for charge in (self.redSmoke, self.blueSmoke)
        ):
            raise ValueError("Smoke games track a card for each tank.")
        walls = walls_for(self.arena)
        if self.red == self.blue or self.red in walls or self.blue in walls:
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


class Hits(_Frozen):
    red: StrictBool
    blue: StrictBool


class Sight(_Frozen):
    seatReach: Hits | None = Field(default=None, exclude_if=lambda value: value is None)  # noqa: N815
    distance: Annotated[int, Field(strict=True, ge=0, le=2 * (SIZE - 1))]
    blocker: Cell | None
    canHit: StrictBool  # noqa: N815 - replay wire field
    # The first trial archives recorded only the Red-to-Blue blocker.
    blockers: Blockers | None = None

    def first_wall(self, seat: Seat) -> Cell | None:
        return self.blockers.blue if seat == "blue" and self.blockers is not None else self.blocker


class Round(_Frozen):
    smokeStops: Hits | None = Field(default=None, exclude_if=lambda value: value is None)  # noqa: N815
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


def start_state(
    matchup: Matchup = "standard",
    arena: Arena = "switchyard",
    opening: Seat = "red",
    cards: Cards = "none",
) -> State:
    return State(
        cards=cards,
        redSmoke=True if cards == "smoke" else None,
        blueSmoke=True if cards == "smoke" else None,
        matchup=matchup,
        arena=arena,
        opening=opening,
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


def goals_for(number: int, opening: Seat = "red") -> frozenset[Cell]:
    if type(number) is not int or number < 1:
        raise ValueError("Relay round numbers start at one.")
    phase = (number - 1) // GOAL_INTERVAL + (opening == "blue")
    return GOAL_CYCLE[phase % len(GOAL_CYCLE)]


def _cells(cells: frozenset[Cell]) -> list[list[int]]:
    return [list(cell) for cell in sorted(cells)]


def board(
    matchup: Matchup = "standard",
    arena: Arena = "switchyard",
    opening: Seat = "red",
    cards: Cards = "none",
) -> dict[str, object]:
    """Return a fresh JSON-ready snapshot for each new match's durable opening."""
    return {
        "name": "Switchyard Relay · Siding" if arena == "siding" else "Switchyard Relay",
        **({"arena": arena} if arena == "siding" else {}),
        **({"cards": cards} if cards == "smoke" else {}),
        "rulesVersion": RULES_VERSION,
        "size": SIZE,
        "walls": _cells(walls_for(arena)),
        **({"opening": opening} if opening == "blue" else {}),
        "goals": _cells(goals_for(1, opening)),
        "goalCycle": [_cells(goals_for(n, opening)) for n in (1, 1 + GOAL_INTERVAL)],
        "goalInterval": GOAL_INTERVAL,
        "spawns": {"red": list(RED_START), "blue": list(BLUE_START)},
        "maxSteps": MAX_STEPS,
        "maxHull": MAX_HULL,
        "attackCost": ATTACK_COST,
        **(
            {"attackDamage": DAMAGE, "attackRange": RANGE}
            if matchup == "standard"
            else {
                "matchup": matchup,
                "weapons": {seat: weapon(matchup, seat).model_dump() for seat in ("red", "blue")},
            }
        ),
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


def _first_blocker(a: Cell, b: Cell, walls: frozenset[Cell]) -> Cell | None:
    """Clip the segment against each *closed* wall square, including exact corner touches."""
    # If two walls share the entry corner, order their cells along the ray's
    # axes so a rotated play highlights the rotated blocker as well.
    x_sign = 1 if b[0] >= a[0] else -1
    y_sign = 1 if b[1] >= a[1] else -1
    intersections: list[tuple[Fraction, int, int, Cell]] = []
    for wall in walls:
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


def _sight(red: Cell, blue: Cell, arena: Arena) -> Sight:
    walls = walls_for(arena)
    gap, blocker = _distance(red, blue), _first_blocker(red, blue, walls)
    blockers = Blockers(red=blocker, blue=_first_blocker(blue, red, walls) if blocker else None)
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
    if order.action == "Smoke" and not (start.redSmoke if seat == "red" else start.blueSmoke):
        raise ValueError(f"{seat.title()} has no Smoke card available.")
    if order.cost > pressure:
        raise ValueError(f"{seat.title()} needs {order.cost} pressure and has {pressure}.")
    walls = walls_for(start.arena)
    used = {here}
    for step in order.path:
        if step in walls:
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
    goals_for(number, state.opening)
    start, enemy, pressure = _seat(state, seat)
    sign = 1 if seat == "red" else -1
    steps = ((sign, 0), (0, -sign), (-sign, 0), (0, sign))
    frontier: deque[tuple[Cell, tuple[Cell, ...]]] = deque([(start, ())])
    walls = walls_for(state.arena)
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
            if not (0 <= x < SIZE and 0 <= y < SIZE) or neighbor in walls or neighbor in seen:
                continue
            seen.add(neighbor)
            frontier.append((neighbor, (*path, neighbor)))
    return routes


def preview(number: int, state: State, seat: str, order: Order) -> dict[str, object]:
    goals_for(number, state.opening)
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
    output["canHit"] = blocker is None and weapon(state.matchup, seat).reaches(
        outcome.sight.distance
    )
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
        view = _sight(red, blue, start.arena)
        red_weapon, blue_weapon = weapon(start.matchup, "red"), weapon(start.matchup, "blue")
        reach = Hits(
            red=view.blocker is None and red_weapon.reaches(view.distance),
            blue=view.blocker is None and blue_weapon.reaches(view.distance),
        )
        if start.matchup != "standard":
            view = view.model_copy(update={"seatReach": reach, "canHit": reach.red})
        red_smoke, blue_smoke = orders.red.action == "Smoke", orders.blue.action == "Smoke"
        shots = Hits(
            red=orders.red.action == "Attack" and reach.red,
            blue=orders.blue.action == "Attack" and reach.blue,
        )
        stops = Hits(red=shots.red and blue_smoke, blue=shots.blue and red_smoke)
        hits = Hits(red=shots.red and not stops.red, blue=shots.blue and not stops.blue)
        if red_smoke:
            events.append(f"Red deploys Smoke at {red}.")
        if blue_smoke:
            events.append(f"Blue deploys Smoke at {blue}.")
        if (
            start.matchup == "standard" and not (red_smoke or blue_smoke)
        ) or orders.red.action == orders.blue.action == "Hold":
            events.append(_shot_report(orders, hits, view))
        else:
            for seat, gun, blocker, stopped, order in (
                ("Red", red_weapon, view.first_wall("red"), stops.red, orders.red),
                ("Blue", blue_weapon, view.first_wall("blue"), stops.blue, orders.blue),
            ):
                if order.action == "Attack":
                    if not gun.reaches(view.distance):
                        detail = f"misses (range {gun.minimum}-{gun.maximum})"
                    elif blocker is not None:
                        detail = f"is blocked by the wall at {blocker}"
                    elif stopped:
                        detail = "is stopped by Smoke"
                    else:
                        detail = f"hits for {gun.damage} hull"
                    events.append(f"{seat} {gun.name} {detail} at distance {view.distance}.")
        red_hull = max(0, start.redHull - (blue_weapon.damage if hits.blue else 0))
        blue_hull = max(0, start.blueHull - (red_weapon.damage if hits.red else 0))
        goals = goals_for(number, start.opening)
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
            cards=start.cards,
            redSmoke=False if red_smoke else start.redSmoke,
            blueSmoke=False if blue_smoke else start.blueSmoke,
            matchup=start.matchup,
            arena=start.arena,
            opening=start.opening,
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
            smokeStops=stops if stops.red or stops.blue else None,
            end=end,
            goals=tuple(sorted(goals)),
            nextGoals=tuple(sorted(goals_for(number + 1, start.opening))),
            events=tuple(events),
            result=result,
        )


_COMPUTE: Final = RelayRoundCompute()


def resolve_round(number: int, start: State, red: Order, blue: Order) -> Round:
    return _COMPUTE.handle(
        RoundRequest(number=number, start=start, orders=Orders(red=red, blue=blue))
    )
