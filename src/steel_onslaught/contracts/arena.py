"""Arena contract — the fought-over terrain (obstacle grid + spawns).

An arena is a square grid of ``size`` cells. Obstacle cells are impassable
(a mech can never occupy one) and opaque (they block weapon line-of-sight).
Two authored maps ship in ``contracts_data/arenas/``:

  - ``open_field`` — no obstacles; the historical default, back-compat behavior.
  - ``foundry``    — spawns at true opposite corners with symmetric cover.

Authoring: obstacles may be given cell-by-cell (``obstacles``) and/or as
inclusive rectangles (``rects``) expanded at load. The union is exposed as the
frozen ``obstacle_cells`` set.

Wire form: :class:`ModelSOArenaBlock` is the minimal subset embedded in the
``MATCH_STARTED`` payload (arena_id, size, spawns, obstacle cells) — everything
the deterministic fold, movement guard, and replay engine need without a disk
read.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, model_validator

from steel_onslaught.pilots.schemas import ModelSOPosition

_ARENA_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")

# Resolve contracts_data/arenas/ relative to the package tree:
# src/steel_onslaught/contracts/arena.py -> project root is 4 levels up.
DEFAULT_ARENAS_DIR = Path(__file__).parent.parent.parent.parent / "contracts_data" / "arenas"


def _cells_in_bounds(cells: frozenset[tuple[int, int]], size: int, label: str) -> None:
    out = sorted(c for c in cells if not (0 <= c[0] < size and 0 <= c[1] < size))
    if out:
        raise ValueError(f"{label}: cells outside a {size}x{size} arena: {out}")


class ModelSOArenaRect(BaseModel):
    """Inclusive rectangle of obstacle cells (authoring convenience)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    x0: int = Field(ge=0)
    y0: int = Field(ge=0)
    x1: int = Field(ge=0)
    y1: int = Field(ge=0)

    @model_validator(mode="after")
    def _ordered(self) -> ModelSOArenaRect:
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError(
                f"rect corners must be ordered (x0<=x1, y0<=y1); got "
                f"({self.x0},{self.y0})..({self.x1},{self.y1})"
            )
        return self

    def cells(self) -> frozenset[tuple[int, int]]:
        return frozenset(
            (x, y) for x in range(self.x0, self.x1 + 1) for y in range(self.y0, self.y1 + 1)
        )


class ModelSOArenaBlock(BaseModel):
    """Wire subset of an arena embedded in the ``MATCH_STARTED`` payload.

    Self-contained: carries the obstacle cells explicitly so the fold and the
    replay engine reconstruct terrain from the ledger alone (no disk read).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    arena_id: str
    size: int = Field(gt=0)
    spawn_a: ModelSOPosition
    spawn_b: ModelSOPosition
    obstacles: tuple[ModelSOPosition, ...] = ()

    @property
    def obstacle_cells(self) -> frozenset[tuple[int, int]]:
        return frozenset((c.x, c.y) for c in self.obstacles)


class ModelSOArena(BaseModel):
    """Contract spec for a Steel Onslaught arena — terrain + spawns."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["0.1.0"] = "0.1.0"
    kind: Literal["steel_onslaught.arena"] = "steel_onslaught.arena"

    arena_id: str = Field(description="Unique arena slug matching ^[a-z][a-z0-9_]*$")
    display_name: str
    size: int = Field(default=40, gt=0, description="Cells per side; grid is size x size")
    spawn_a: ModelSOPosition
    spawn_b: ModelSOPosition
    obstacles: tuple[ModelSOPosition, ...] = Field(
        default=(), description="Explicitly authored obstacle cells"
    )
    rects: tuple[ModelSOArenaRect, ...] = Field(
        default=(), description="Inclusive obstacle rectangles, expanded to cells at load"
    )

    @property
    def obstacle_cells(self) -> frozenset[tuple[int, int]]:
        """Union of explicit obstacle cells and every rect's expansion."""
        cells: set[tuple[int, int]] = {(c.x, c.y) for c in self.obstacles}
        for rect in self.rects:
            cells |= rect.cells()
        return frozenset(cells)

    @model_validator(mode="after")
    def _validate_layout(self) -> ModelSOArena:
        if not _ARENA_ID_PATTERN.match(self.arena_id):
            raise ValueError(f"arena_id {self.arena_id!r} does not match ^[a-z][a-z0-9_]*$")
        obstacles = self.obstacle_cells
        _cells_in_bounds(obstacles, self.size, f"arena {self.arena_id!r}")
        for label, spawn in (("spawn_a", self.spawn_a), ("spawn_b", self.spawn_b)):
            if not (0 <= spawn.x < self.size and 0 <= spawn.y < self.size):
                raise ValueError(
                    f"arena {self.arena_id!r} {label} {(spawn.x, spawn.y)} is off the "
                    f"{self.size}x{self.size} grid"
                )
            if (spawn.x, spawn.y) in obstacles:
                raise ValueError(
                    f"arena {self.arena_id!r} {label} {(spawn.x, spawn.y)} sits on an "
                    "obstacle cell — spawns must be clear"
                )
        if (self.spawn_a.x, self.spawn_a.y) == (self.spawn_b.x, self.spawn_b.y):
            raise ValueError(f"arena {self.arena_id!r} spawns coincide at {self.spawn_a}")
        return self

    def to_block(self) -> ModelSOArenaBlock:
        """Project to the wire subset embedded in ``MATCH_STARTED``."""
        cells = sorted(self.obstacle_cells)
        return ModelSOArenaBlock(
            arena_id=self.arena_id,
            size=self.size,
            spawn_a=self.spawn_a,
            spawn_b=self.spawn_b,
            obstacles=tuple(ModelSOPosition(x=x, y=y) for x, y in cells),
        )


def load_arena(id_or_path: str | Path, *, arenas_dir: Path | None = None) -> ModelSOArena:
    """Resolve an arena by id (``contracts_data/arenas/<id>.yaml``) or file path.

    A value that resolves to an existing ``.yaml`` file is loaded directly;
    otherwise it is treated as an arena id under *arenas_dir* (fail fast if the
    contract is missing).
    """
    directory = arenas_dir if arenas_dir is not None else DEFAULT_ARENAS_DIR
    candidate = Path(id_or_path)
    if candidate.suffix in {".yaml", ".yml"} or candidate.exists():
        path = candidate
    else:
        path = directory / f"{id_or_path}.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"arena contract not found: {path}")
    return ModelSOArena.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
