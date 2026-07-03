"""Grid geometry helpers for cover terrain (movement + line-of-fire).

Pure integer geometry over the square arena grid — no wall-clock, no RNG, no
floats in the line rasterizers, so every helper is a deterministic function of
its inputs (replay-safe).

Two rasterizers:
  - ``chebyshev_line`` — king-move stepping used to walk a mech's move path one
    cell at a time (movement is Chebyshev-metric, movement.py).
  - ``bresenham_line`` — the classic integer line used for weapon fire:
    ``cover_cells_between`` counts the obstacle cells strictly between attacker
    and target, which grades the shot (terrain Rev 2: cover, not walls).

Terrain Rev 2 semantics: obstacle cells are COVER — enterable at a clamber
cost (movement.py) and translucent to fire at a graduated accuracy/lock
penalty (reducers/weapons.py, reducers/sensors.py) — never hard walls.
``blocked_directions`` therefore reports only off-arena steps (the one thing a
mech can truly never do); ``cover_directions`` reports which adjacent cells
are cover. ``line_of_sight_clear`` remains as the ``cover_cells_for_attack ==
0`` predicate the pilot observation exposes.
"""

from __future__ import annotations

from steel_onslaught.pilots.schemas import ModelSOPosition, SOCompassDirection

# King-move offset per compass direction (screen convention: +y is "south").
DIRECTION_OFFSETS: dict[SOCompassDirection, tuple[int, int]] = {
    SOCompassDirection.N: (0, -1),
    SOCompassDirection.NE: (1, -1),
    SOCompassDirection.E: (1, 0),
    SOCompassDirection.SE: (1, 1),
    SOCompassDirection.S: (0, 1),
    SOCompassDirection.SW: (-1, 1),
    SOCompassDirection.W: (-1, 0),
    SOCompassDirection.NW: (-1, -1),
}

Cell = tuple[int, int]


def _sign(n: int) -> int:
    return (n > 0) - (n < 0)


def chebyshev_line(ax: int, ay: int, bx: int, by: int) -> list[Cell]:
    """King-move path from ``a`` to ``b``, excluding ``a`` and including ``b``.

    Each step advances every not-yet-aligned axis by one toward the target, so
    the number of cells equals the Chebyshev distance ``max(|dx|, |dy|)``.
    Returns an empty list when ``a == b``.
    """
    x, y = ax, ay
    cells: list[Cell] = []
    while (x, y) != (bx, by):
        x += _sign(bx - x)
        y += _sign(by - y)
        cells.append((x, y))
    return cells


def bresenham_line(ax: int, ay: int, bx: int, by: int) -> list[Cell]:
    """Integer Bresenham line from ``a`` to ``b``, inclusive of both endpoints."""
    cells: list[Cell] = []
    dx = abs(bx - ax)
    dy = abs(by - ay)
    sx = _sign(bx - ax)
    sy = _sign(by - ay)
    err = dx - dy
    x, y = ax, ay
    while True:
        cells.append((x, y))
        if x == bx and y == by:
            return cells
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x += sx
        if e2 < dx:
            err += dx
            y += sy


def cover_cells_between(a: ModelSOPosition, b: ModelSOPosition, obstacles: frozenset[Cell]) -> int:
    """Count of cover cells lying *strictly between* ``a`` and ``b``.

    Walks the Bresenham interior (endpoints excluded — a shooter or target
    standing on/beside cover is not self-covered). This single count is the
    one terrain signal with two consumers: the weapon reducer folds it into
    hit probability and the sensor reducer folds it into lock confidence.
    An empty obstacle set is always 0.
    """
    if not obstacles:
        return 0
    interior = bresenham_line(a.x, a.y, b.x, b.y)[1:-1]
    return sum(1 for cell in interior if cell in obstacles)


def cover_cells_for_attack(
    attacker: ModelSOPosition, target: ModelSOPosition, obstacles: frozenset[Cell]
) -> int:
    """Covered-cell count an attack from *attacker* against *target* crosses.

    The Bresenham interior count PLUS one when the target itself stands IN a
    cover cell — cover is a resource to stand *in/behind* (terrain Rev 2), so
    occupying it grants the defender the same graduated protection as one
    intervening cell. The attacker's own cell never counts: firing out of
    cover is clean; firing into it is not. This is the single cover signal
    fed to both hit probability and sensor lock confidence.
    """
    in_cover = 1 if (target.x, target.y) in obstacles else 0
    return cover_cells_between(attacker, target, obstacles) + in_cover


def line_of_sight_clear(a: ModelSOPosition, b: ModelSOPosition, obstacles: frozenset[Cell]) -> bool:
    """True iff an attack from ``a`` against ``b`` crosses no cover at all.

    The ``cover_cells_for_attack == 0`` predicate: a *clean shot* — nothing
    between the two AND the target not dug into cover. Cover no longer
    hard-blocks a shot (terrain Rev 2) — this remains the cheap boolean the
    pilot observation exposes alongside the graded count.
    """
    return cover_cells_for_attack(a, b, obstacles) == 0


def blocked_directions(position: ModelSOPosition, size: int) -> tuple[SOCompassDirection, ...]:
    """King-move directions whose adjacent cell is off-arena.

    These are the steps a mech can never take from ``position``. Cover cells
    are NOT blocked (terrain Rev 2: they are enterable at a clamber cost) —
    adjacent cover is reported separately by :func:`cover_directions`.
    """
    blocked: list[SOCompassDirection] = []
    for direction, (dx, dy) in DIRECTION_OFFSETS.items():
        nx, ny = position.x + dx, position.y + dy
        if nx < 0 or ny < 0 or nx >= size or ny >= size:
            blocked.append(direction)
    return tuple(blocked)


def cover_directions(
    position: ModelSOPosition, obstacles: frozenset[Cell]
) -> tuple[SOCompassDirection, ...]:
    """King-move directions whose adjacent cell is a cover cell.

    The pilot-facing half of cover awareness: each of these steps is legal but
    costs the clamber surcharge (movement.py), and standing in/behind that
    cell degrades enemy fire and locks. Order follows the fixed
    :data:`DIRECTION_OFFSETS` enum order (deterministic).
    """
    covered: list[SOCompassDirection] = []
    for direction, (dx, dy) in DIRECTION_OFFSETS.items():
        if (position.x + dx, position.y + dy) in obstacles:
            covered.append(direction)
    return tuple(covered)
