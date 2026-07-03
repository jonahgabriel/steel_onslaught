"""Grid geometry helpers for obstacle terrain (movement + line-of-sight).

Pure integer geometry over the square arena grid — no wall-clock, no RNG, no
floats in the line rasterizers, so every helper is a deterministic function of
its inputs (replay-safe).

Two rasterizers:
  - ``chebyshev_line`` — king-move stepping used to walk a mech's move path one
    cell at a time (movement is Chebyshev-metric, movement.py).
  - ``bresenham_line`` — the classic integer line used for weapon
    line-of-sight: any obstacle strictly between attacker and target blocks the
    shot.

``blocked_directions`` and ``line_of_sight_clear`` build the cheap terrain
awareness the pilot observation exposes.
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


def line_of_sight_clear(a: ModelSOPosition, b: ModelSOPosition, obstacles: frozenset[Cell]) -> bool:
    """True iff no obstacle cell lies *strictly between* ``a`` and ``b``.

    Endpoints are excluded: a shooter or target standing on (or beside) terrain
    is not self-blocked. An empty obstacle set is always clear.
    """
    if not obstacles:
        return True
    interior = bresenham_line(a.x, a.y, b.x, b.y)[1:-1]
    return all(cell not in obstacles for cell in interior)


def blocked_directions(
    position: ModelSOPosition, size: int, obstacles: frozenset[Cell]
) -> tuple[SOCompassDirection, ...]:
    """King-move directions whose adjacent cell is off-arena or an obstacle.

    These are the steps a mech can never take from ``position`` — the cheap,
    fully self-knowable half of terrain awareness.
    """
    blocked: list[SOCompassDirection] = []
    for direction, (dx, dy) in DIRECTION_OFFSETS.items():
        nx, ny = position.x + dx, position.y + dy
        if nx < 0 or ny < 0 or nx >= size or ny >= size or (nx, ny) in obstacles:
            blocked.append(direction)
    return tuple(blocked)


def greedy_sidestep(
    origin: ModelSOPosition,
    target: ModelSOPosition,
    obstacles: frozenset[Cell],
    size: int,
    *,
    toward: bool,
    forbidden: frozenset[Cell] = frozenset(),
) -> ModelSOPosition:
    """One deterministic king-step that skirts terrain toward/away from *target*.

    Used only when the direct Chebyshev step is blocked (a mech otherwise butts
    against an obstacle forever). Mirrors the decision-tree style of the pilots:
    a fixed priority scan over the eight king-moves, no RNG, no wall-clock, so
    the choice is a pure function of the grid — replay-safe.

    Candidate filter (a mech never trades ground the wrong way for a *lateral*
    escape):
      - ``toward``: keep neighbours no farther than the current Chebyshev
        distance to *target*, then pick the closest (a step that reduces the gap
        when one exists, otherwise a lateral slide around the obstacle).
      - not ``toward`` (defensive): keep neighbours no closer than the current
        distance, then pick the farthest.
    Ties break by the fixed :data:`DIRECTION_OFFSETS` enum order. Off-arena,
    obstacle, and ``forbidden`` cells (e.g. the enemy's own cell) are never
    candidates. Returns *origin* unchanged when no admissible step exists
    (genuinely pinned — a wall pocket or a swept corner).
    """
    current = max(abs(target.x - origin.x), abs(target.y - origin.y))
    best: ModelSOPosition | None = None
    best_distance: int | None = None
    for dx, dy in DIRECTION_OFFSETS.values():
        nx, ny = origin.x + dx, origin.y + dy
        if nx < 0 or ny < 0 or nx >= size or ny >= size:
            continue
        if (nx, ny) in obstacles or (nx, ny) in forbidden:
            continue
        candidate = ModelSOPosition(x=nx, y=ny)
        distance = max(abs(target.x - nx), abs(target.y - ny))
        if toward and distance > current:
            continue  # never step strictly farther from the target
        if not toward and distance < current:
            continue  # never step strictly closer to the target
        if best_distance is None or (
            distance < best_distance if toward else distance > best_distance
        ):
            best = candidate
            best_distance = distance
    return best if best is not None else origin
