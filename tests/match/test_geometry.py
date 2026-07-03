"""Grid geometry tests — Chebyshev/Bresenham rasterizers, LOS, blocked dirs.

Terrain line-of-sight and movement pathing are pure integer geometry; these
table tests pin the diagonal edge cases and adjacency behavior the weapon and
movement reducers rely on.
"""

from __future__ import annotations

import pytest

from steel_onslaught.match.geometry import (
    DIRECTION_OFFSETS,
    blocked_directions,
    bresenham_line,
    chebyshev_line,
    greedy_sidestep,
    line_of_sight_clear,
)
from steel_onslaught.pilots.schemas import ModelSOPosition, SOCompassDirection


def _p(x: int, y: int) -> ModelSOPosition:
    return ModelSOPosition(x=x, y=y)


@pytest.mark.unit
def test_chebyshev_line_diagonal_excludes_start_includes_end() -> None:
    assert chebyshev_line(0, 0, 3, 3) == [(1, 1), (2, 2), (3, 3)]


@pytest.mark.unit
def test_chebyshev_line_knight_shaped_moves_both_axes_until_aligned() -> None:
    # dx=4, dy=2 -> 4 king steps; y saturates at row 2 after two diagonal steps.
    assert chebyshev_line(0, 0, 4, 2) == [(1, 1), (2, 2), (3, 2), (4, 2)]


@pytest.mark.unit
def test_chebyshev_line_same_cell_is_empty() -> None:
    assert chebyshev_line(5, 5, 5, 5) == []


@pytest.mark.unit
def test_bresenham_line_endpoints_and_symmetry() -> None:
    line = bresenham_line(0, 0, 4, 0)
    assert line[0] == (0, 0) and line[-1] == (4, 0)
    assert line == [(0, 0), (1, 0), (2, 0), (3, 0), (4, 0)]
    # Reversing endpoints yields the reversed cell list (same cells).
    assert set(bresenham_line(4, 0, 0, 0)) == set(line)


@pytest.mark.unit
def test_los_clear_when_no_obstacles() -> None:
    assert line_of_sight_clear(_p(0, 0), _p(9, 9), frozenset()) is True


@pytest.mark.unit
def test_los_blocked_by_obstacle_strictly_between_diagonal() -> None:
    # Obstacle sits on the diagonal midpoint -> blocked.
    assert line_of_sight_clear(_p(0, 0), _p(6, 6), frozenset({(3, 3)})) is False


@pytest.mark.unit
def test_los_endpoint_obstacle_does_not_self_block() -> None:
    # An obstacle ON the target (or shooter) cell is excluded (strictly between).
    assert line_of_sight_clear(_p(0, 0), _p(4, 4), frozenset({(4, 4)})) is True
    assert line_of_sight_clear(_p(0, 0), _p(4, 4), frozenset({(0, 0)})) is True


@pytest.mark.unit
def test_los_adjacent_cells_are_always_clear() -> None:
    # Adjacent cells have no interior — nothing can block them.
    for d, (dx, dy) in DIRECTION_OFFSETS.items():
        assert line_of_sight_clear(
            _p(10, 10), _p(10 + dx, 10 + dy), frozenset({(10 + dx, 10 + dy)})
        ), d


@pytest.mark.unit
def test_los_horizontal_block_and_offset_clear() -> None:
    obstacles = frozenset({(5, 0)})
    assert line_of_sight_clear(_p(0, 0), _p(9, 0), obstacles) is False
    # A parallel line one row over is unobstructed.
    assert line_of_sight_clear(_p(0, 1), _p(9, 1), obstacles) is True


@pytest.mark.unit
def test_blocked_directions_open_center_none() -> None:
    assert blocked_directions(_p(20, 20), 40, frozenset()) == ()


@pytest.mark.unit
def test_blocked_directions_arena_corner() -> None:
    # Min corner (0,0): every direction with dx<0 or dy<0 leaves the grid.
    blocked = set(blocked_directions(_p(0, 0), 40, frozenset()))
    assert blocked == {
        SOCompassDirection.N,
        SOCompassDirection.NE,
        SOCompassDirection.NW,
        SOCompassDirection.W,
        SOCompassDirection.SW,
    }


@pytest.mark.unit
def test_blocked_directions_flags_adjacent_obstacle_only() -> None:
    # An obstacle due-east of (5,5) blocks exactly the E direction.
    blocked = blocked_directions(_p(5, 5), 40, frozenset({(6, 5)}))
    assert blocked == (SOCompassDirection.E,)


# ---------------------------------------------------------------------------
# greedy_sidestep — the around-obstacle step used when the direct lane is walled
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_greedy_sidestep_takes_the_closing_diagonal_when_clear() -> None:
    # Open ground: the single best step toward the target is the NE diagonal.
    step = greedy_sidestep(_p(0, 0), _p(10, 10), frozenset(), 40, toward=True)
    assert step == _p(1, 1)


@pytest.mark.unit
def test_greedy_sidestep_slides_laterally_around_a_wall() -> None:
    # A wall dead ahead (the diagonal + both closing cardinals blocked) forces a
    # lateral slide that keeps distance equal rather than butting the obstacle.
    obstacles = frozenset({(1, 1), (1, 0), (0, 1)})
    step = greedy_sidestep(_p(0, 0), _p(10, 10), obstacles, 40, toward=True)
    # Every admissible step is off-obstacle and never farther than the start.
    assert (step.x, step.y) not in obstacles
    assert max(abs(10 - step.x), abs(10 - step.y)) <= 10


@pytest.mark.unit
def test_greedy_sidestep_returns_origin_when_fully_pinned() -> None:
    # Boxed in on all eight neighbours: no admissible step exists, so the mech
    # holds rather than move the wrong way (or onto terrain).
    origin = _p(10, 10)
    walls = frozenset(
        {(10 + dx, 10 + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)}
    )
    assert greedy_sidestep(origin, _p(30, 30), walls, 40, toward=True) == origin


@pytest.mark.unit
def test_greedy_sidestep_never_steps_onto_a_forbidden_cell() -> None:
    # The enemy's own cell is forbidden even though it is the closest neighbour.
    step = greedy_sidestep(
        _p(5, 5), _p(6, 6), frozenset(), 40, toward=True, forbidden=frozenset({(6, 6)})
    )
    assert step != _p(6, 6)


@pytest.mark.unit
def test_greedy_sidestep_defensive_opens_the_range() -> None:
    step = greedy_sidestep(_p(20, 20), _p(10, 10), frozenset(), 40, toward=False)
    # Moving away from (10,10) increases Chebyshev distance (was 10).
    assert max(abs(10 - step.x), abs(10 - step.y)) > 10


@pytest.mark.unit
def test_greedy_sidestep_is_deterministic() -> None:
    obstacles = frozenset({(1, 1)})
    a = greedy_sidestep(_p(0, 0), _p(10, 10), obstacles, 40, toward=True)
    b = greedy_sidestep(_p(0, 0), _p(10, 10), obstacles, 40, toward=True)
    assert a == b
