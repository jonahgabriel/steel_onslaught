"""Four-pilot, simultaneous-order squad experiment on the Freight Exchange board."""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Mapping
from functools import lru_cache
from typing import Annotated, Final, Literal, NamedTuple, Self

from pydantic import (
    AfterValidator,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    TypeAdapter,
    model_validator,
)

from steel_onslaught.immutable import FrozenMapping, ModelFrozenValidated, freeze_mapping
from steel_onslaught.v2 import rules as duel

SIZE: Final = 20
MIN_SIZE: Final = SIZE
MAX_SIZE: Final = 64
ROUND_LIMIT: Final = 12
MAX_ROUND_LIMIT: Final = 24
SCORE_TARGET: Final = 3
MAX_STEPS: Final = duel.MAX_STEPS
ATTACK_COST: Final = duel.ATTACK_COST
MAX_HULL: Final = duel.MAX_HULL
MAX_GUILD_TIER: Final = 2
MAX_PRESSURE: Final = duel.MAX_PRESSURE
REGEN: Final = duel.REGEN
RULES_VERSION: Final = "freight-exchange.squad.v1"
TANK_IDS: Final = ("red-1", "red-2", "blue-1", "blue-2")
TEAMS: Final = ("red", "blue")
type Team = Literal["red", "blue"]
type Winner = Literal["red", "blue", "draw"]
type Loadout = Literal["brawler", "sniper"]
type GridSize = Annotated[int, Field(strict=True, ge=MIN_SIZE, le=MAX_SIZE)]
type Coordinate = Annotated[int, Field(strict=True, ge=0, lt=MAX_SIZE)]
type Cell = Annotated[tuple[Coordinate, Coordinate], BeforeValidator(duel._array)]
type Route = Annotated[
    tuple[Cell, ...], BeforeValidator(duel._array), Field(max_length=MAX_STEPS + MAX_GUILD_TIER)
]
type Score = Annotated[int, Field(strict=True, ge=0, le=SCORE_TARGET)]
type RoundLimit = Annotated[
    int, Field(strict=True, ge=ROUND_LIMIT, le=MAX_ROUND_LIMIT, multiple_of=ROUND_LIMIT)
]
type RoundNumber = Annotated[int, Field(strict=True, ge=1, le=MAX_ROUND_LIMIT)]
_ROUND_LIMIT: TypeAdapter[int] = TypeAdapter(RoundLimit)


def validate_grid_size(size: int) -> None:
    if type(size) is not int or not MIN_SIZE <= size <= MAX_SIZE:
        raise ValueError(f"Grid size must be an integer between {MIN_SIZE} and {MAX_SIZE}.")


def _on_board(cell: Cell, size: int) -> bool:
    return 0 <= cell[0] < size and 0 <= cell[1] < size


def rotate(cell: Cell, *, size: int = SIZE) -> Cell:
    validate_grid_size(size)
    if not _on_board(cell, size):
        raise ValueError(f"Cell {cell} is outside the {size}-cell grid.")
    return size - 1 - cell[0], size - 1 - cell[1]


_WEST_WALLS: Final[frozenset[Cell]] = frozenset(
    {
        (5, 5),
        (5, 6),
        (6, 6),
        (7, 7),
        (7, 8),
        (8, 8),
        (4, 14),
        (5, 14),
        (7, 12),
        (7, 13),
        (8, 13),
        (9, 5),
    }
)


class _Layout(NamedTuple):
    walls: frozenset[Cell]
    west: frozenset[Cell]
    east: frozenset[Cell]
    starts: tuple[Cell, ...]


@lru_cache(maxsize=MAX_SIZE - MIN_SIZE + 1, typed=True)
def _layout(size: int) -> _Layout:
    """Rasterize the original west half and reflect it, including on odd-sized grids."""
    validate_grid_size(size)
    west_walls = frozenset(
        (x, y)
        for i, j in _WEST_WALLS
        for x in range(i * size // SIZE, (i + 1) * size // SIZE)
        for y in range(j * size // SIZE, (j + 1) * size // SIZE)
    )
    walls = west_walls | frozenset(rotate(c, size=size) for c in west_walls)
    # Keep each relay four playable cells centered around its scaled grid intersection.
    anchor_x, anchor_y = 4 * size // SIZE, 10 * size // SIZE
    west = frozenset((anchor_x - dx, anchor_y - dy) for dx in (0, 1) for dy in (0, 1))
    east = frozenset(rotate(c, size=size) for c in west)
    red = tuple(
        ((2 * x + 1) * size // (2 * SIZE), (2 * y + 1) * size // (2 * SIZE))
        for x, y in ((4, 7), (4, 12))
    )
    return _Layout(walls, west, east, (*red, *(rotate(c, size=size) for c in red)))


WALLS: Final = _layout(SIZE).walls
WEST: Final = _layout(SIZE).west
EAST: Final = _layout(SIZE).east


def team_of(tank_id: str) -> Team:
    if tank_id not in TANK_IDS:
        raise ValueError(f"Unknown squad tank {tank_id!r}.")
    return "red" if tank_id.startswith("red-") else "blue"


def weapon_for(loadout: Loadout) -> duel.Weapon:
    # Same two named loadouts, attack cost, hull and pressure as the duel trial.
    return duel.weapon("brawler-v-sniper", "red" if loadout == "brawler" else "blue")


@lru_cache(maxsize=8192, typed=True)
def first_blocker(origin: Cell, target: Cell, *, size: int = SIZE) -> Cell | None:
    layout = _layout(size)
    if not _on_board(origin, size) or not _on_board(target, size):
        raise ValueError(f"Line of sight leaves the {size}-cell grid.")
    # A center-to-center ray cannot contact a cell outside its coordinate bounds.
    left, right = sorted((origin[0], target[0]))
    top, bottom = sorted((origin[1], target[1]))
    nearby = frozenset((x, y) for x, y in layout.walls if left <= x <= right and top <= y <= bottom)
    return duel._first_blocker(origin, target, nearby)


class _Frozen(ModelFrozenValidated):
    model_config = ConfigDict(frozen=True, extra="forbid")


class GuildOverlay(_Frozen):
    """The complete YAML/wire definition of one team's experimental tradeoff."""

    model_config = ConfigDict(revalidate_instances="always")
    version: Literal["squad-guild.v1"]
    guild: Literal["courier", "foundry"]
    tier: Annotated[int, Field(strict=True, ge=-MAX_GUILD_TIER, le=MAX_GUILD_TIER)]


def guild_preset(preset_id: str) -> GuildOverlay | None:
    if preset_id == "neutral":
        return None
    if isinstance(preset_id, str):
        name, _, level = preset_id.partition("-")
        tiers = {"m2": -2, "m1": -1, "p1": 1, "p2": 2}
        if name in ("courier", "foundry") and level in tiers:
            return GuildOverlay.model_validate(
                {"version": "squad-guild.v1", "guild": name, "tier": tiers[level]}
            )
    raise ValueError(f"Unknown guild preset {preset_id!r}.")


def guild_preset_id(overlay: GuildOverlay | None) -> str:
    if overlay is None or overlay.tier == 0:
        return "neutral"
    return f"{overlay.guild}-{'p' if overlay.tier > 0 else 'm'}{abs(overlay.tier)}"


def _active_guilds(guilds: Mapping[str, GuildOverlay]) -> Mapping[str, GuildOverlay]:
    if set(guilds) - set(TEAMS):
        raise ValueError("Guild overlays must be keyed by red or blue.")
    return freeze_mapping(
        {team: guilds[team] for team in TEAMS if team in guilds and guilds[team].tier != 0}
    )


type Guilds = Annotated[FrozenMapping[GuildOverlay], AfterValidator(_active_guilds)]
_GUILDS: TypeAdapter[Guilds] = TypeAdapter(Guilds)


class TankStats(_Frozen):
    max_steps: int
    max_hull: int
    attack_cost: int


def stats_for_loadout(loadout: Loadout, overlay: GuildOverlay | None = None) -> TankStats:
    courier = overlay.tier if overlay and overlay.guild == "courier" and loadout == "brawler" else 0
    foundry = overlay.tier if overlay and overlay.guild == "foundry" and loadout == "sniper" else 0
    return TankStats(
        max_steps=MAX_STEPS + courier,
        max_hull=MAX_HULL - courier - foundry,
        attack_cost=ATTACK_COST - foundry,
    )


class Tank(_Frozen):
    position: Cell
    hull: Annotated[int, Field(strict=True, ge=0, le=MAX_HULL + MAX_GUILD_TIER)] = MAX_HULL
    pressure: duel.Pressure = MAX_PRESSURE
    loadout: Loadout


class Order(_Frozen):
    path: Route
    action: Literal["Hold", "Attack"]
    target: str | None = None

    @model_validator(mode="after")
    def _target_matches_action(self) -> Self:
        if self.action == "Attack" and self.target not in TANK_IDS:
            raise ValueError("Attack needs a target tank ID.")
        if self.action == "Hold" and self.target is not None:
            raise ValueError("Hold cannot select a target.")
        return self

    @property
    def cost(self) -> int:
        """Neutral cost. Match-specific admission uses order_cost with the acting tank."""
        return len(self.path) + (ATTACK_COST if self.action == "Attack" else 0)


class State(_Frozen):
    guilds: Guilds = Field(
        default_factory=dict, validate_default=True, exclude_if=lambda value: not value
    )
    size: GridSize = Field(default=SIZE, exclude_if=lambda n: n == SIZE)
    round_limit: RoundLimit = Field(default=ROUND_LIMIT, exclude_if=lambda n: n == ROUND_LIMIT)
    number: RoundNumber = 1
    mirrored: StrictBool = False
    tanks: FrozenMapping[Tank]
    scores: FrozenMapping[Score]
    winner: Winner | None = None
    reason: str | None = None

    @model_validator(mode="after")
    def _consistent_board(self) -> Self:
        if self.number > self.round_limit:
            raise ValueError("Squad round exceeds the configured round limit.")
        if (
            self.reason
            and self.reason.startswith("round_limit_")
            and self.number != self.round_limit
        ):
            raise ValueError("The squad round limit has not been reached.")
        if set(self.tanks) != set(TANK_IDS) or set(self.scores) != set(TEAMS):
            raise ValueError("Squad state needs four tank IDs and both team scores.")
        if any(
            tank.hull > stats_for(self, tank_id).max_hull for tank_id, tank in self.tanks.items()
        ):
            raise ValueError("Tank hull exceeds its configured maximum.")
        positions = [self.tanks[k].position for k in self.living]
        walls = _layout(self.size).walls
        if len(set(positions)) != len(positions) or any(
            not _on_board(t.position, self.size) or t.position in walls for t in self.tanks.values()
        ):
            raise ValueError("Tanks must occupy open grid cells; living tanks cannot share a cell.")
        if (self.winner is None) != (self.reason is None):
            raise ValueError("A terminal result needs both winner and reason.")
        if self.winner is None and (
            max(self.scores.values()) >= SCORE_TARGET
            or any(not any(team_of(k) == team for k in self.living) for team in TEAMS)
        ):
            raise ValueError("This board already has a terminal result.")
        return self

    @property
    def living(self) -> tuple[str, ...]:
        return tuple(k for k in TANK_IDS if self.tanks[k].hull > 0)


def stats_for(state: State, tank_id: str) -> TankStats:
    team = team_of(tank_id)
    return stats_for_loadout(state.tanks[tank_id].loadout, state.guilds.get(team))


def order_cost(state: State, tank_id: str, order: Order) -> int:
    return len(order.path) + (
        stats_for(state, tank_id).attack_cost if order.action == "Attack" else 0
    )


class Event(_Frozen):
    kind: Literal["move", "stop", "shot", "destroyed", "score", "contested", "result"]
    tank_id: str | None = None
    target: str | None = None
    team: Team | None = None
    cell: Cell | None = None
    step: StrictInt | None = None
    amount: StrictInt | None = None
    reason: str


class Round(_Frozen):
    number: RoundNumber
    orders: FrozenMapping[Order]
    paths: FrozenMapping[Route]
    events: tuple[Event, ...]
    state: State

    @model_validator(mode="after")
    def _coordinates_on_board(self) -> Self:
        if self.number > self.state.round_limit:
            raise ValueError("Recorded round exceeds the configured round limit.")
        for tank_id, route in (*self.paths.items(), *((k, o.path) for k, o in self.orders.items())):
            if len(route) > stats_for(self.state, tank_id).max_steps:
                raise ValueError("Recorded route exceeds this tank's movement limit.")
            if any(not _on_board(cell, self.state.size) for cell in route):
                raise ValueError("Recorded route leaves the match grid.")
        if any(e.cell is not None and not _on_board(e.cell, self.state.size) for e in self.events):
            raise ValueError("Recorded event lies outside the match grid.")
        return self

    @property
    def winner(self) -> Winner | None:
        return self.state.winner


def board(
    mirrored: bool = False, *, size: int = SIZE, round_limit: int = ROUND_LIMIT
) -> dict[str, object]:
    layout = _layout(size)
    starts = [rotate(c, size=size) if mirrored else c for c in layout.starts]
    return {
        "name": "Freight Exchange",
        "version": RULES_VERSION,
        "size": size,
        "walls": sorted(layout.walls),
        "west": sorted(layout.west),
        "east": sorted(layout.east),
        "starts": dict(zip(TANK_IDS, starts, strict=True)),
        "enemyRelays": {
            "red": "west" if mirrored else "east",
            "blue": "east" if mirrored else "west",
        },
        "roundLimit": _ROUND_LIMIT.validate_python(round_limit),
        "scoreTarget": SCORE_TARGET,
        "maxSteps": MAX_STEPS,
    }


def initial_state(
    loadouts: Mapping[str, Loadout] | None = None,
    mirrored: bool = False,
    *,
    size: int = SIZE,
    guilds: Mapping[str, GuildOverlay] | None = None,
    round_limit: int = ROUND_LIMIT,
) -> State:
    active = _GUILDS.validate_python({} if guilds is None else guilds)
    choices = {} if loadouts is None else loadouts
    if set(choices) - set(TANK_IDS):
        raise ValueError("Loadouts must name one of the four squad tanks.")
    tanks = {}
    for tank_id, cell in zip(TANK_IDS, _layout(size).starts, strict=True):
        default: Loadout = "brawler" if tank_id.endswith("-1") else "sniper"
        loadout = choices.get(tank_id, default)
        tanks[tank_id] = Tank(
            position=rotate(cell, size=size) if mirrored else cell,
            loadout=loadout,
            hull=stats_for_loadout(loadout, active.get(team_of(tank_id))).max_hull,
        )
    return State(
        tanks=tanks,
        scores={"red": 0, "blue": 0},
        mirrored=mirrored,
        size=size,
        guilds=active,
        round_limit=round_limit,
    )


def enemy_relay(state: State, tank_id: str) -> frozenset[Cell]:
    east = (team_of(tank_id) == "red") != state.mirrored
    layout = _layout(state.size)
    return layout.east if east else layout.west


def validate_order(state: State, tank_id: str, order: Order) -> None:
    if state.winner is not None:
        raise ValueError("This squad battle has finished.")
    if tank_id not in state.living:
        raise ValueError(f"{tank_id} is not a living pilot in this battle.")
    unit = state.tanks[tank_id]
    if len(order.path) > stats_for(state, tank_id).max_steps:
        raise ValueError(f"The route exceeds {tank_id}'s movement limit.")
    cost = order_cost(state, tank_id, order)
    if cost > unit.pressure:
        raise ValueError(f"{tank_id} needs {cost} pressure and has {unit.pressure}.")
    if order.target is not None and (
        order.target not in state.living or team_of(tank_id) == team_of(order.target)
    ):
        raise ValueError("Attack must target a living enemy.")
    here = unit.position
    seen = {here}
    walls = _layout(state.size).walls
    for cell in order.path:
        if (
            not _on_board(cell, state.size)
            or cell in seen
            or cell in walls
            or duel._distance(cell, here) != 1
        ):
            raise ValueError(f"Illegal step for {tank_id} from {here} to {cell}.")
        seen.add(cell)
        here = cell


def reachable(state: State, tank_id: str) -> dict[Cell, tuple[Cell, ...]]:
    """Suggested shortest routes; a currently occupied cell can be vacated at resolution."""
    if tank_id not in state.living:
        raise ValueError("Only living tanks can move.")
    unit = state.tanks[tank_id]
    walls = _layout(state.size).walls
    sign = 1 if (team_of(tank_id) == "red") != state.mirrored else -1
    offsets = ((sign, 0), (0, -sign), (-sign, 0), (0, sign))
    routes: dict[Cell, tuple[Cell, ...]] = {unit.position: ()}
    frontier = deque([unit.position])
    budget = min(stats_for(state, tank_id).max_steps, unit.pressure)
    while frontier:
        cell = frontier.popleft()
        path = routes[cell]
        if len(path) >= budget:
            continue
        for dx, dy in offsets:
            x, y = cell[0] + dx, cell[1] + dy
            if _on_board((x, y), state.size) and (x, y) not in walls and (x, y) not in routes:
                routes[(x, y)] = (*path, (x, y))
                frontier.append((x, y))
    return routes


def _walk(
    state: State, orders: Mapping[str, Order], events: list[Event]
) -> dict[str, tuple[Cell, ...]]:
    positions = {k: state.tanks[k].position for k in state.living}
    paths: dict[str, list[Cell]] = {k: [] for k in positions}
    halted: set[str] = set()
    for i in range(max(len(o.path) for o in orders.values())):
        moves = {
            k: orders[k].path[i] for k in positions if k not in halted and i < len(orders[k].path)
        }
        claims = Counter(moves.values())
        occupants = {c: k for k, c in positions.items()}
        stops: dict[str, str] = {}
        for k, dest in moves.items():
            neighbor = occupants.get(dest)
            if claims[dest] > 1:
                stops[k] = "same_destination"
            elif neighbor is not None and moves.get(neighbor) == positions[k]:
                stops[k] = "swap"
        # Propagate failure to vacate backwards through any following tanks.
        while True:
            blocked = {
                k
                for k, dest in moves.items()
                if k not in stops
                and dest in occupants
                and (occupants[dest] not in moves or occupants[dest] in stops)
            }
            if not blocked:
                break
            stops.update(dict.fromkeys(blocked, "occupied"))
        for k, dest in moves.items():
            if k in stops:
                events.append(Event(kind="stop", tank_id=k, cell=dest, step=i + 1, reason=stops[k]))
                halted.add(k)
            else:
                events.append(
                    Event(kind="move", tank_id=k, cell=dest, step=i + 1, reason="completed")
                )
                positions[k] = dest
                paths[k].append(dest)
    return {k: tuple(v) for k, v in paths.items()}


def _terminal(
    number: int, hulls: dict[str, int], scores: dict[str, int], round_limit: int
) -> tuple[Winner | None, str | None]:
    red = sum(hulls[k] for k in TANK_IDS if team_of(k) == "red")
    blue = sum(hulls[k] for k in TANK_IDS if team_of(k) == "blue")
    if min(red, blue) == 0:
        if red == blue:
            if scores["red"] == scores["blue"]:
                return "draw", "mutual_destruction"
            return (
                "red" if scores["red"] > scores["blue"] else "blue"
            ), "mutual_destruction_points"
        return ("red" if red else "blue"), "elimination"
    if max(scores.values()) == SCORE_TARGET:
        if scores["red"] == scores["blue"]:
            return "draw", "simultaneous_relay_target"
        return ("red" if scores["red"] > scores["blue"] else "blue"), "enemy_relay"
    if number == round_limit:
        for a, b, reason in (
            (scores["red"], scores["blue"], "round_limit_points"),
            (red, blue, "round_limit_hull"),
        ):
            if a != b:
                return ("red" if a > b else "blue"), reason
        return "draw", "round_limit_tie"
    return None, None


def resolve_round(state: State, orders: Mapping[str, Order]) -> Round:
    if state.winner is not None:
        raise ValueError("This squad battle has finished.")
    if set(orders) != set(state.living):
        raise ValueError("Lock exactly one order for every living tank.")
    locked = {k: orders[k] for k in state.living}
    for k, order in locked.items():
        validate_order(state, k, order)
    events: list[Event] = []
    paths = _walk(state, locked, events)
    positions = {k: paths[k][-1] if paths.get(k) else state.tanks[k].position for k in TANK_IDS}
    damage: Counter[str] = Counter()
    for k, order in locked.items():
        target = order.target
        if target is None:
            continue
        gun = weapon_for(state.tanks[k].loadout)
        distance = duel._distance(positions[k], positions[target])
        blocker = first_blocker(positions[k], positions[target], size=state.size)
        if not gun.reaches(distance):
            reason = "out_of_range"
        elif blocker is not None:
            reason = "wall"
        else:
            reason = "hit"
            damage[target] += gun.damage
        events.append(
            Event(
                kind="shot",
                tank_id=k,
                target=target,
                reason=reason,
                cell=blocker if reason == "wall" else positions[target],
                amount=gun.damage if reason == "hit" else 0,
            )
        )
    hulls = {k: max(0, state.tanks[k].hull - damage[k]) for k in TANK_IDS}
    survivors = [k for k in state.living if hulls[k] > 0]
    for k in state.living:
        if not hulls[k]:
            events.append(
                Event(kind="destroyed", tank_id=k, cell=positions[k], reason="hull_depleted")
            )
    scores = {team: state.scores[team] for team in TEAMS}
    if {team_of(k) for k in survivors} == set(TEAMS):
        for role_id in ("red-1", "blue-1"):
            team = team_of(role_id)
            station = enemy_relay(state, role_id)
            occupants = [k for k in survivors if positions[k] in station]
            attackers = [k for k in occupants if team_of(k) == team]
            if attackers:
                if len(attackers) == len(occupants):
                    scores[team] += 1
                    events.append(Event(kind="score", team=team, amount=1, reason="enemy_relay"))
                else:
                    events.append(
                        Event(kind="contested", team=team, reason="home_defender_present")
                    )
    winner, verdict = _terminal(state.number, hulls, scores, state.round_limit)
    if verdict is not None:
        events.append(Event(kind="result", reason=verdict))
    tanks = {}
    for k in TANK_IDS:
        unit = state.tanks[k]
        spent = len(paths.get(k, ())) + (
            stats_for(state, k).attack_cost if k in locked and locked[k].action == "Attack" else 0
        )
        regen = REGEN if hulls[k] and winner is None else 0
        tanks[k] = Tank(
            position=positions[k],
            loadout=unit.loadout,
            hull=hulls[k],
            pressure=min(MAX_PRESSURE, unit.pressure - spent + regen),
        )
    following = State(
        round_limit=state.round_limit,
        guilds=state.guilds,
        size=state.size,
        tanks=tanks,
        scores=scores,
        mirrored=state.mirrored,
        winner=winner,
        reason=verdict,
        number=state.number + int(winner is None),
    )
    return Round(
        number=state.number, state=following, orders=locked, paths=paths, events=tuple(events)
    )
