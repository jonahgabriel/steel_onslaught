"""Simultaneous-order squads on the Freight Exchange board."""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Mapping
from functools import lru_cache
from typing import Annotated, Any, Final, Literal, NamedTuple, Self

from pydantic import (
    AfterValidator,
    BeforeValidator,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StrictBool,
    StrictInt,
    TypeAdapter,
    model_serializer,
    model_validator,
)

from steel_onslaught.immutable import FrozenMapping, ModelFrozenValidated, freeze_mapping
from steel_onslaught.v2 import rules as duel
from steel_onslaught.v2.squad_tuning import STANDARD, SquadTuning, Terrain

from ..nodes.node_steel_round_resolve_compute.models.model_steel_roll import ModelSteelRoll
from ..nodes.node_steel_round_resolve_compute.rules import rule_steel_combat

SIZE: Final = 20
MIN_SIZE: Final = SIZE
MAX_SIZE: Final = 64
ROUND_LIMIT: Final = 12
MAX_ROUND_LIMIT: Final = 40
ROUND_LIMITS: Final = (ROUND_LIMIT, 24, MAX_ROUND_LIMIT)
SCORE_TARGET: Final = STANDARD.score_target
MAX_STEPS: Final = duel.MAX_STEPS
ATTACK_COST: Final = duel.ATTACK_COST
MAX_HULL: Final = duel.MAX_HULL
MAX_GUILD_TIER: Final = 2
MAX_PRESSURE: Final = duel.MAX_PRESSURE
REGEN: Final = duel.REGEN
RULES_VERSION: Final = "freight-exchange.squad.v1"
TEAMS: Final = ("red", "blue")
type Team = Literal["red", "blue"]
type Winner = Literal["red", "blue", "draw"]
type Loadout = Literal["brawler", "sniper"]
type GridSize = Annotated[int, Field(strict=True, ge=MIN_SIZE, le=MAX_SIZE)]
type Coordinate = Annotated[int, Field(strict=True, ge=0, lt=MAX_SIZE)]
type Cell = Annotated[tuple[Coordinate, Coordinate], BeforeValidator(duel._array)]
type Route = Annotated[
    tuple[Cell, ...], BeforeValidator(duel._array), Field(max_length=MAX_SIZE * MAX_SIZE)
]
type Score = Annotated[int, Field(strict=True, ge=0)]


def _valid_limit(value: int) -> int:
    if value not in ROUND_LIMITS:
        raise ValueError("Supported turn limits are 12, 24 and 40.")
    return value


type RoundLimit = Annotated[
    int,
    Field(strict=True, json_schema_extra={"enum": list(ROUND_LIMITS)}),
    AfterValidator(_valid_limit),
]
type RoundNumber = Annotated[int, Field(strict=True, ge=1, le=MAX_ROUND_LIMIT)]
_ROUND_LIMIT: TypeAdapter[int] = TypeAdapter(RoundLimit)


@lru_cache(maxsize=2, typed=True)
def tank_ids(squad_size: int = 2) -> tuple[str, ...]:
    if type(squad_size) is not int or squad_size not in (2, 5):
        raise ValueError("Squad size must be 2 or 5.")
    return tuple(f"{team}-{n}" for team in TEAMS for n in range(1, squad_size + 1))


TANK_IDS: Final = tank_ids()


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


class _Layout(NamedTuple):
    walls: frozenset[Cell]
    west: frozenset[Cell]
    east: frozenset[Cell]
    starts: tuple[Cell, ...]


@lru_cache(maxsize=MAX_SIZE - MIN_SIZE + 1, typed=True)
def _layout(size: int, terrain: Terrain = STANDARD.terrain) -> _Layout:
    """Rasterize the original west half and reflect it, including on odd-sized grids."""
    validate_grid_size(size)
    grid = terrain.wall_grid
    if grid != SIZE and grid != size:
        raise ValueError("Native walls require a matching board size.")
    west_walls = frozenset(
        (x, y)
        for i, j in terrain.west_walls
        for x in range(i * size // grid, (i + 1) * size // grid)
        for y in range(j * size // grid, (j + 1) * size // grid)
    )
    walls = west_walls | frozenset(rotate(c, size=size) for c in west_walls)
    # Anchor each relay at its scaled grid intersection.
    anchor_x, anchor_y = (n * size // SIZE for n in terrain.relay_anchor)
    west = frozenset(
        (anchor_x - dx, anchor_y - dy)
        for dx in range(terrain.relay_width)
        for dy in range(terrain.relay_width)
    )
    if not all(_on_board(c, size) for c in west):
        raise ValueError("The relay extends beyond the board.")
    east = frozenset(rotate(c, size=size) for c in west)
    red = tuple(
        ((2 * x + 1) * size // (2 * SIZE), (2 * y + 1) * size // (2 * SIZE))
        for x, y in terrain.starts
    )
    starts = (*red, *(rotate(c, size=size) for c in red))
    if west & east or walls & (west | east | set(starts)):
        raise ValueError("Walls must leave relays and starts open, and relays must be distinct.")
    return _Layout(walls, west, east, starts)


WALLS: Final = _layout(SIZE).walls
WEST: Final = _layout(SIZE).west
EAST: Final = _layout(SIZE).east


def _starts(size: int, terrain: Terrain, squad_size: int, mirrored: bool) -> dict[str, Cell]:
    roster = tank_ids(squad_size)
    layout = _layout(size, terrain)
    cells = layout.starts
    if squad_size == 5:
        # One unit per equal-width strip. Rotate the opposite rank as a whole.
        rows = tuple((2 * i + 1) * size // (2 * squad_size) for i in range(squad_size))
        column = size // 8
        # Rounding can put the center unit on its own relay on the 24-cell grid.
        if any((column, row) in layout.west for row in rows):
            column -= 1
        rank = tuple((column, row) for row in rows)
        cells = (*rank, *(rotate(c, size=size) for c in rank))
        if set(cells) & (layout.walls | layout.west | layout.east):
            raise ValueError("Five-pilot starting cells must be open and clear of the relays.")
    return {k: rotate(c, size=size) if mirrored else c for k, c in zip(roster, cells, strict=True)}


def team_of(tank_id: str) -> Team:
    if tank_id not in tank_ids(5):
        raise ValueError(f"Unknown squad tank {tank_id!r}.")
    return "red" if tank_id.startswith("red-") else "blue"


def weapon_for(loadout: Loadout, tuning: SquadTuning = STANDARD) -> duel.Weapon:
    return tuning.brawler if loadout == "brawler" else tuning.sniper


@lru_cache(maxsize=8192, typed=True)
def first_blocker(
    origin: Cell, target: Cell, *, size: int = SIZE, terrain: Terrain = STANDARD.terrain
) -> Cell | None:
    layout = _layout(size, terrain)
    if not _on_board(origin, size) or not _on_board(target, size):
        raise ValueError(f"Line of sight leaves the {size}-cell grid.")
    # A center-to-center ray cannot contact a cell outside its coordinate bounds.
    left, right = sorted((origin[0], target[0]))
    top, bottom = sorted((origin[1], target[1]))
    nearby = frozenset((x, y) for x, y in layout.walls if left <= x <= right and top <= y <= bottom)
    return duel._first_blocker(origin, target, nearby)


def shot_blocker(state: State, origin: Cell, target: Cell) -> Cell | None:
    if not state.tuning.walls_block_shots:
        return None
    return first_blocker(origin, target, size=state.size, terrain=state.tuning.terrain)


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


def stats_for_loadout(
    loadout: Loadout, overlay: GuildOverlay | None = None, tuning: SquadTuning = STANDARD
) -> TankStats:
    courier = overlay.tier if overlay and overlay.guild == "courier" and loadout == "brawler" else 0
    foundry = overlay.tier if overlay and overlay.guild == "foundry" and loadout == "sniper" else 0
    stats = TankStats(
        max_steps=tuning.max_steps + courier * tuning.courier_steps_per_tier,
        max_hull=tuning.max_hull
        - courier * tuning.courier_hull_cost_per_tier
        - foundry * tuning.foundry_hull_cost_per_tier,
        attack_cost=tuning.attack_cost - foundry * tuning.foundry_attack_discount_per_tier,
    )
    if stats.max_steps < 0 or stats.max_hull < 1 or stats.attack_cost < 0:
        raise ValueError("Guild and tuning produce invalid movement, hull or attack cost.")
    return stats


class Tank(_Frozen):
    position: Cell
    hull: Annotated[int, Field(strict=True, ge=0)] = MAX_HULL
    pressure: Annotated[int, Field(strict=True, ge=0)] = MAX_PRESSURE
    loadout: Loadout


class Order(_Frozen):
    path: Route
    action: Literal["Hold", "Attack"]
    target: str | None = None

    @model_validator(mode="after")
    def _target_matches_action(self) -> Self:
        if self.action == "Attack" and self.target not in tank_ids(5):
            raise ValueError("Attack needs a target tank ID.")
        if self.action == "Hold" and self.target is not None:
            raise ValueError("Hold cannot select a target.")
        return self

    @property
    def cost(self) -> int:
        """Neutral cost. Match-specific admission uses order_cost with the acting tank."""
        return len(self.path) + (ATTACK_COST if self.action == "Attack" else 0)


class State(_Frozen):
    tuning: SquadTuning = Field(default=STANDARD, exclude_if=lambda value: value == STANDARD)
    guilds: Guilds = Field(
        default_factory=dict, validate_default=True, exclude_if=lambda value: not value
    )
    size: GridSize = Field(default=SIZE, exclude_if=lambda n: n == SIZE)
    squad_size: StrictInt = Field(default=2, exclude_if=lambda n: n == 2)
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
        if set(self.tanks) != set(self.tank_ids) or set(self.scores) != set(TEAMS):
            raise ValueError("Squad state needs the complete roster and both team scores.")
        if any(
            tank.hull > stats_for(self, tank_id).max_hull for tank_id, tank in self.tanks.items()
        ):
            raise ValueError("Tank hull exceeds its configured maximum.")
        if any(t.pressure > self.tuning.max_pressure for t in self.tanks.values()):
            raise ValueError("Tank pressure exceeds its configured capacity.")
        if max(self.scores.values()) > self.tuning.score_target + max(
            0, self.tuning.relay_points - 1
        ):
            raise ValueError("Score exceeds the configured finishing award.")
        positions = [self.tanks[k].position for k in self.living]
        walls = _layout(self.size, self.tuning.terrain).walls
        if len(set(positions)) != len(positions) or any(
            not _on_board(t.position, self.size) or t.position in walls for t in self.tanks.values()
        ):
            raise ValueError("Tanks must occupy open grid cells; living tanks cannot share a cell.")
        if (self.winner is None) != (self.reason is None):
            raise ValueError("A terminal result needs both winner and reason.")
        if self.winner is None and (
            max(self.scores.values()) >= self.tuning.score_target
            or any(not any(team_of(k) == team for k in self.living) for team in TEAMS)
        ):
            raise ValueError("This board already has a terminal result.")
        return self

    @property
    def tank_ids(self) -> tuple[str, ...]:
        return tank_ids(self.squad_size)

    @property
    def living(self) -> tuple[str, ...]:
        return tuple(k for k in self.tank_ids if self.tanks[k].hull > 0)


def stats_for(state: State, tank_id: str) -> TankStats:
    if tank_id not in state.tanks:
        raise ValueError("Tank is absent from this squad roster.")
    team = team_of(tank_id)
    return stats_for_loadout(state.tanks[tank_id].loadout, state.guilds.get(team), state.tuning)


def order_cost(state: State, tank_id: str, order: Order) -> int:
    return len(order.path) * state.tuning.step_cost + (
        stats_for(state, tank_id).attack_cost if order.action == "Attack" else 0
    )


class Event(_Frozen):
    kind: Literal[
        "move", "stop", "shot", "destroyed", "score", "contested", "result", "support", "capacitor"
    ]
    tank_id: str | None = None
    target: str | None = None
    team: Team | None = None
    cell: Cell | None = None
    step: StrictInt | None = None
    amount: StrictInt | None = None
    reason: str
    roll: ModelSteelRoll | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _shot(self) -> Self:
        if self.roll is not None and (
            self.kind != "shot"
            or not self.tank_id
            or not self.target
            or self.reason != ("hit" if self.roll.hit else "miss")
            or self.amount != self.roll.damage
        ):
            raise ValueError("Shot record disagrees with its draw evidence.")
        return self

    @model_validator(mode="after")
    def _recovery(self) -> Self:
        if self.kind in ("support", "capacitor") and (
            not self.tank_id
            or not self.target
            or team_of(self.tank_id) != team_of(self.target)
            or (self.tank_id == self.target) != (self.kind == "capacitor")
            or self.amount is None
            or self.amount <= 0
            or self.reason != "pressure"
            or self.cell is not None
            or self.step is not None
            or self.team is not None
        ):
            raise ValueError("Invalid recovery event.")
        return self

    @model_serializer(mode="wrap")
    def _wire(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        # Arena recovery records omit these keys. Existing squad events retain nulls.
        data = dict(handler(self))
        if self.kind in ("support", "capacitor"):
            for key in ("team", "step", "cell"):
                data.pop(key, None)
        return data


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
        pilots = set(self.state.living)
        for event in self.events:
            if event.kind == "shot":
                eligible = self.state.tuning.combat is not None and event.reason in ("hit", "miss")
                if (event.roll is not None) != eligible or (
                    event.reason == "miss" and not eligible
                ):
                    raise ValueError("Shot evidence does not match the active combat profile.")
            if event.kind in ("support", "capacitor") and (
                self.state.winner is not None
                or event.tank_id not in self.state.living
                or event.target not in self.state.living
            ):
                raise ValueError("Recovery requires living allies in a continuing match.")
            if event.kind == "destroyed":
                tank = event.tank_id
                if tank is None or tank not in self.state.tanks or tank in pilots:
                    raise ValueError("Each destruction must name a distinct fallen tank.")
                pilots.add(tank)
        if set(self.orders) != pilots or set(self.paths) != pilots:
            raise ValueError("Recorded orders and paths must include exactly the acting roster.")
        if any(
            tank_id is not None and tank_id not in pilots
            for event in self.events
            for tank_id in (event.tank_id, event.target)
        ):
            raise ValueError("Recorded events must reference the acting roster.")
        if any(
            order.target is not None
            and (order.target not in pilots or team_of(k) == team_of(order.target))
            for k, order in self.orders.items()
        ):
            raise ValueError("Recorded attacks must target an acting opponent.")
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
    mirrored: bool = False,
    *,
    size: int = SIZE,
    squad_size: int = 2,
    round_limit: int = ROUND_LIMIT,
    tuning: SquadTuning = STANDARD,
) -> dict[str, object]:
    layout = _layout(size, tuning.terrain)
    starts = _starts(size, tuning.terrain, squad_size, mirrored)
    return {
        "name": "Freight Exchange",
        "version": RULES_VERSION,
        "size": size,
        "walls": sorted(layout.walls),
        "west": sorted(layout.west),
        "east": sorted(layout.east),
        "starts": starts,
        **({"squadSize": squad_size} if squad_size != 2 else {}),
        "enemyRelays": {
            "red": "west" if mirrored else "east",
            "blue": "east" if mirrored else "west",
        },
        "roundLimit": _ROUND_LIMIT.validate_python(round_limit),
        "scoreTarget": tuning.score_target,
        "maxSteps": tuning.max_steps,
        **(
            {"tuning": tuning.model_dump(mode="json", exclude={"combat": {"seed"}})}
            if tuning != STANDARD
            else {}
        ),
    }


def initial_state(
    loadouts: Mapping[str, Loadout] | None = None,
    mirrored: bool = False,
    *,
    size: int = SIZE,
    squad_size: int = 2,
    guilds: Mapping[str, GuildOverlay] | None = None,
    round_limit: int = ROUND_LIMIT,
    tuning: SquadTuning = STANDARD,
) -> State:
    active = _GUILDS.validate_python({} if guilds is None else guilds)
    choices = {} if loadouts is None else loadouts
    starts = _starts(size, tuning.terrain, squad_size, mirrored)
    if set(choices) - set(starts) or (
        squad_size == 5 and loadouts is not None and set(choices) != set(starts)
    ):
        raise ValueError("Loadouts must match the selected squad roster.")
    tanks = {}
    for tank_id, cell in starts.items():
        default: Loadout = "brawler" if tank_id.endswith(("-1", "-3", "-5")) else "sniper"
        loadout = choices.get(tank_id, default)
        tanks[tank_id] = Tank(
            position=cell,
            loadout=loadout,
            pressure=tuning.max_pressure,
            hull=stats_for_loadout(loadout, active.get(team_of(tank_id)), tuning).max_hull,
        )
    return State(
        tuning=tuning,
        tanks=tanks,
        scores={"red": 0, "blue": 0},
        mirrored=mirrored,
        size=size,
        squad_size=squad_size,
        guilds=active,
        round_limit=round_limit,
    )


def enemy_relay(state: State, tank_id: str) -> frozenset[Cell]:
    if tank_id not in state.tanks:
        raise ValueError("Tank is absent from this squad roster.")
    east = (team_of(tank_id) == "red") != state.mirrored
    layout = _layout(state.size, state.tuning.terrain)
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
    walls = _layout(state.size, state.tuning.terrain).walls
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
    walls = _layout(state.size, state.tuning.terrain).walls
    sign = 1 if (team_of(tank_id) == "red") != state.mirrored else -1
    offsets = ((sign, 0), (0, -sign), (-sign, 0), (0, sign))
    routes: dict[Cell, tuple[Cell, ...]] = {unit.position: ()}
    frontier = deque([unit.position])
    budget = min(stats_for(state, tank_id).max_steps, unit.pressure // state.tuning.step_cost)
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
            elif (
                not state.tuning.allow_swaps
                and neighbor is not None
                and moves.get(neighbor) == positions[k]
            ):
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
    number: int,
    hulls: dict[str, int],
    scores: dict[str, int],
    round_limit: int,
    tuning: SquadTuning = STANDARD,
) -> tuple[Winner | None, str | None]:
    red = sum(hp for k, hp in hulls.items() if team_of(k) == "red")
    blue = sum(hp for k, hp in hulls.items() if team_of(k) == "blue")
    if min(red, blue) == 0:
        if red == blue:
            if scores["red"] == scores["blue"]:
                return "draw", "mutual_destruction"
            return (
                "red" if scores["red"] > scores["blue"] else "blue"
            ), "mutual_destruction_points"
        return ("red" if red else "blue"), "elimination"
    if max(scores.values()) >= tuning.score_target:
        if scores["red"] == scores["blue"]:
            return "draw", "simultaneous_relay_target"
        return ("red" if scores["red"] > scores["blue"] else "blue"), "enemy_relay"
    if number == round_limit:
        breakers = (
            (scores["red"], scores["blue"], "round_limit_points"),
            (red, blue, "round_limit_hull"),
        )
        if tuning.tiebreak == "hull_then_points":
            breakers = breakers[::-1]
        for a, b, reason in breakers:
            if reason == "round_limit_hull" and tuning.tiebreak == "points_then_draw":
                continue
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
    positions = {
        k: paths[k][-1] if paths.get(k) else state.tanks[k].position for k in state.tank_ids
    }
    damage: Counter[str] = Counter()
    for k, order in locked.items():
        target = order.target
        if target is None:
            continue
        gun = weapon_for(state.tanks[k].loadout, state.tuning)
        distance = duel._distance(positions[k], positions[target])
        blocker = shot_blocker(state, positions[k], positions[target])
        roll = None
        amount = 0
        if not gun.reaches(distance):
            reason = "out_of_range"
        elif blocker is not None:
            reason = "wall"
        elif state.tuning.combat is None:
            reason, amount = "hit", gun.damage
        else:
            roll = rule_steel_combat.resolve(
                state.tuning.combat,
                turn=state.number,
                actor=k,
                target=target,
                attacker=state.tanks[k].loadout,
                defender=state.tanks[target].loadout,
                distance=distance,
                attacker_steps=len(paths[k]),
                target_steps=len(paths[target]),
                base_damage=gun.damage,
            )
            reason, amount = ("hit" if roll.hit else "miss"), roll.damage
        damage[target] += amount
        events.append(
            Event(
                kind="shot",
                tank_id=k,
                target=target,
                reason=reason,
                cell=blocker if reason == "wall" else positions[target],
                amount=amount,
                roll=roll,
            )
        )
    hulls = {k: max(0, state.tanks[k].hull - damage[k]) for k in state.tank_ids}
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
            if attackers and state.tuning.relay_points:
                if not state.tuning.contested_blocks_scoring or len(attackers) == len(occupants):
                    scores[team] += state.tuning.relay_points
                    events.append(
                        Event(
                            kind="score",
                            team=team,
                            amount=state.tuning.relay_points,
                            reason="enemy_relay",
                        )
                    )
                else:
                    events.append(
                        Event(kind="contested", team=team, reason="home_defender_present")
                    )
    winner, verdict = _terminal(state.number, hulls, scores, state.round_limit, state.tuning)
    if verdict is not None:
        events.append(Event(kind="result", reason=verdict))
    tanks = {}
    for k in state.tank_ids:
        unit = state.tanks[k]
        spent = len(paths.get(k, ())) * state.tuning.step_cost + (
            stats_for(state, k).attack_cost if k in locked and locked[k].action == "Attack" else 0
        )
        regen = state.tuning.regeneration if hulls[k] and winner is None else 0
        tanks[k] = Tank(
            position=positions[k],
            loadout=unit.loadout,
            hull=hulls[k],
            pressure=min(state.tuning.max_pressure, unit.pressure - spent + regen),
        )
    following = State(
        tuning=state.tuning,
        round_limit=state.round_limit,
        guilds=state.guilds,
        size=state.size,
        squad_size=state.squad_size,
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
