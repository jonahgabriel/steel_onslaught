"""Arena contract tests — load/validation, symmetry, wire round-trip.

Covers the two shipped maps plus the fail-fast validators (off-grid cells,
spawn-on-obstacle, coincident spawns) and the ``ModelSOArenaBlock`` wire
projection used in the ``MATCH_STARTED`` payload.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from steel_onslaught.contracts.arena import (
    ModelSOArena,
    ModelSOArenaBlock,
    ModelSOArenaRect,
    load_arena,
)
from steel_onslaught.pilots.schemas import ModelSOPosition


def _pos(x: int, y: int) -> ModelSOPosition:
    return ModelSOPosition(x=x, y=y)


@pytest.mark.unit
def test_open_field_loads_with_no_obstacles() -> None:
    arena = load_arena("open_field")
    assert arena.arena_id == "open_field"
    assert arena.size == 40
    assert arena.obstacle_cells == frozenset()
    assert (arena.spawn_a.x, arena.spawn_a.y) == (5, 5)
    assert (arena.spawn_b.x, arena.spawn_b.y) == (35, 35)


@pytest.mark.unit
def test_foundry_loads_symmetric_and_within_coverage_band() -> None:
    arena = load_arena("foundry")
    cells = arena.obstacle_cells
    size = arena.size
    coverage = len(cells) / (size * size)
    assert 0.08 <= coverage <= 0.12, f"coverage {coverage:.3f} outside 8-12% band"
    # Terrain Rev 2 board scale: 60x60, TRUE opposite-corner spawns whose
    # Chebyshev separation (51) exceeds every weapon's reach.
    assert size == 60
    assert (arena.spawn_a.x, arena.spawn_a.y) == (4, 4)
    assert (arena.spawn_b.x, arena.spawn_b.y) == (55, 55)
    assert max(abs(arena.spawn_b.x - arena.spawn_a.x), abs(arena.spawn_b.y - arena.spawn_a.y)) == 51
    # Symmetric across the main diagonal (locked design) AND 180-degree
    # rotation about the centre (opposite-corner fairness) — neither corner
    # gets a positional edge.
    assert all((y, x) in cells for (x, y) in cells), "not main-diagonal symmetric"
    assert all((size - 1 - x, size - 1 - y) in cells for (x, y) in cells), "not 180 symmetric"


@pytest.mark.unit
def test_foundry_cover_is_sparse_2_to_4_cell_clusters() -> None:
    """Terrain Rev 2 layout: discrete 2-4-cell cover clusters, open lanes.

    Every king-adjacency connected component of the foundry's cover must be a
    2-4-cell clump — no wall arms, no corridors, no merged mega-clusters.
    """
    arena = load_arena("foundry")
    cells = set(arena.obstacle_cells)
    seen: set[tuple[int, int]] = set()
    sizes: list[int] = []
    for start in cells:
        if start in seen:
            continue
        stack = [start]
        seen.add(start)
        count = 0
        while stack:
            x, y = stack.pop()
            count += 1
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    neighbor = (x + dx, y + dy)
                    if neighbor in cells and neighbor not in seen:
                        seen.add(neighbor)
                        stack.append(neighbor)
        sizes.append(count)
    assert sizes, "foundry has no cover at all"
    assert min(sizes) >= 2, f"lone 1-cell cover pebble found (sizes: {sorted(set(sizes))})"
    assert max(sizes) <= 4, f"cover cluster larger than 4 cells (sizes: {sorted(set(sizes))})"


@pytest.mark.unit
def test_rect_expansion_matches_manual_cells() -> None:
    rect = ModelSOArenaRect(x0=2, y0=3, x1=3, y1=5)
    assert rect.cells() == frozenset({(2, 3), (2, 4), (2, 5), (3, 3), (3, 4), (3, 5)})


@pytest.mark.unit
def test_arena_union_of_explicit_cells_and_rects() -> None:
    arena = ModelSOArena(
        arena_id="mix",
        display_name="Mix",
        size=10,
        spawn_a=_pos(0, 0),
        spawn_b=_pos(9, 9),
        obstacles=(_pos(1, 1),),
        rects=(ModelSOArenaRect(x0=4, y0=4, x1=5, y1=4),),
    )
    assert arena.obstacle_cells == frozenset({(1, 1), (4, 4), (5, 4)})


@pytest.mark.unit
def test_spawn_on_obstacle_is_rejected() -> None:
    with pytest.raises(ValidationError, match="sits on an obstacle"):
        ModelSOArena(
            arena_id="bad",
            display_name="Bad",
            size=10,
            spawn_a=_pos(4, 4),
            spawn_b=_pos(9, 9),
            rects=(ModelSOArenaRect(x0=4, y0=4, x1=4, y1=4),),
        )


@pytest.mark.unit
def test_obstacle_off_grid_is_rejected() -> None:
    with pytest.raises(ValidationError, match="outside a 10x10 arena"):
        ModelSOArena(
            arena_id="oob",
            display_name="OOB",
            size=10,
            spawn_a=_pos(0, 0),
            spawn_b=_pos(9, 9),
            obstacles=(_pos(10, 2),),
        )


@pytest.mark.unit
def test_coincident_spawns_rejected() -> None:
    with pytest.raises(ValidationError, match="spawns coincide"):
        ModelSOArena(
            arena_id="same",
            display_name="Same",
            size=10,
            spawn_a=_pos(4, 4),
            spawn_b=_pos(4, 4),
        )


@pytest.mark.unit
def test_bad_arena_id_pattern_rejected() -> None:
    with pytest.raises(ValidationError, match="does not match"):
        ModelSOArena(
            arena_id="Bad-Id",
            display_name="X",
            size=10,
            spawn_a=_pos(0, 0),
            spawn_b=_pos(9, 9),
        )


@pytest.mark.unit
def test_block_round_trips_obstacle_cells() -> None:
    arena = load_arena("foundry")
    block = arena.to_block()
    assert block.obstacle_cells == arena.obstacle_cells
    # Serialize -> revalidate (the MATCH_STARTED wire path).
    reparsed = ModelSOArenaBlock.model_validate(block.model_dump(mode="json"))
    assert reparsed.obstacle_cells == arena.obstacle_cells
    assert reparsed.arena_id == "foundry"


@pytest.mark.unit
def test_load_arena_missing_id_fails_fast() -> None:
    with pytest.raises(FileNotFoundError, match="arena contract not found"):
        load_arena("no_such_arena")
