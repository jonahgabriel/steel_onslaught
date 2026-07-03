"""Grid geometry tests — Chebyshev/Bresenham rasterizers, cover counting.

Cover line-of-fire and movement pathing are pure integer geometry; these
table tests pin the diagonal edge cases and adjacency behavior the weapon,
sensor, and movement reducers rely on (terrain Rev 2: cover, not walls).
"""

from __future__ import annotations

import pytest

from steel_onslaught.match.geometry import (
    DIRECTION_OFFSETS,
    blocked_directions,
    bresenham_line,
    chebyshev_line,
    cover_cells_between,
    cover_cells_for_attack,
    cover_directions,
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


# ---------------------------------------------------------------------------
# cover_cells_between — the one cover signal (hit probability + lock confidence)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_cover_count_zero_when_no_obstacles() -> None:
    assert cover_cells_between(_p(0, 0), _p(9, 9), frozenset()) == 0
    assert line_of_sight_clear(_p(0, 0), _p(9, 9), frozenset()) is True


@pytest.mark.unit
def test_cover_count_diagonal_midpoint() -> None:
    # One cover cell on the diagonal midpoint -> count 1, lane not clean.
    obstacles = frozenset({(3, 3)})
    assert cover_cells_between(_p(0, 0), _p(6, 6), obstacles) == 1
    assert line_of_sight_clear(_p(0, 0), _p(6, 6), obstacles) is False


@pytest.mark.unit
def test_cover_count_grades_with_depth() -> None:
    # Two cover cells on the horizontal interior -> count 2 (graduated signal).
    obstacles = frozenset({(3, 0), (5, 0)})
    assert cover_cells_between(_p(0, 0), _p(9, 0), obstacles) == 2


@pytest.mark.unit
def test_cover_endpoint_obstacle_does_not_self_cover() -> None:
    # Cover ON the target (or shooter) cell is excluded (strictly between).
    assert cover_cells_between(_p(0, 0), _p(4, 4), frozenset({(4, 4)})) == 0
    assert cover_cells_between(_p(0, 0), _p(4, 4), frozenset({(0, 0)})) == 0


@pytest.mark.unit
def test_attack_counts_target_in_cover_but_not_shooter() -> None:
    """Standing IN cover protects the DEFENDER (+1 covered cell) and never
    fouls the shooter's own outgoing shot (fire out of cover is clean)."""
    target_in_cover = frozenset({(4, 4)})
    assert cover_cells_for_attack(_p(0, 0), _p(4, 4), target_in_cover) == 1
    assert cover_cells_for_attack(_p(4, 4), _p(0, 0), target_in_cover) == 0
    # Interior + target-in-cover stack into one graduated count.
    both = frozenset({(2, 2), (4, 4)})
    assert cover_cells_for_attack(_p(0, 0), _p(4, 4), both) == 2
    assert line_of_sight_clear(_p(0, 0), _p(4, 4), target_in_cover) is False


@pytest.mark.unit
def test_cover_adjacent_cells_never_covered() -> None:
    # Adjacent cells have no interior — nothing can cover them.
    for d, (dx, dy) in DIRECTION_OFFSETS.items():
        assert (
            cover_cells_between(_p(10, 10), _p(10 + dx, 10 + dy), frozenset({(10 + dx, 10 + dy)}))
            == 0
        ), d


@pytest.mark.unit
def test_cover_horizontal_lane_and_offset_clear() -> None:
    obstacles = frozenset({(5, 0)})
    assert cover_cells_between(_p(0, 0), _p(9, 0), obstacles) == 1
    # A parallel line one row over is unobstructed.
    assert cover_cells_between(_p(0, 1), _p(9, 1), obstacles) == 0


# ---------------------------------------------------------------------------
# blocked_directions (arena edges only) + cover_directions (adjacent cover)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_blocked_directions_open_center_none() -> None:
    assert blocked_directions(_p(20, 20), 40) == ()


@pytest.mark.unit
def test_blocked_directions_arena_corner() -> None:
    # Min corner (0,0): every direction with dx<0 or dy<0 leaves the grid.
    blocked = set(blocked_directions(_p(0, 0), 40))
    assert blocked == {
        SOCompassDirection.N,
        SOCompassDirection.NE,
        SOCompassDirection.NW,
        SOCompassDirection.W,
        SOCompassDirection.SW,
    }


@pytest.mark.unit
def test_cover_directions_flags_adjacent_cover_only() -> None:
    # A cover cell due-east of (5,5) is cover in exactly the E direction —
    # enterable at the clamber surcharge, never a blocked step.
    assert cover_directions(_p(5, 5), frozenset({(6, 5)})) == (SOCompassDirection.E,)
    assert cover_directions(_p(5, 5), frozenset()) == ()


@pytest.mark.unit
def test_cover_directions_ignores_non_adjacent_cover() -> None:
    assert cover_directions(_p(5, 5), frozenset({(8, 5)})) == ()
