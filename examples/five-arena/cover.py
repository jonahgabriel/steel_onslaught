"""Seeded Freight Exchange layouts, authored once on the west half."""

from functools import lru_cache
from random import Random

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import SquadTuning

SIZE = 48
WIDE_SIZE = 64
STYLES = ("classic", "scatter", "screens", "pockets")
STARTS = {
    "Hunter": (21, 22),
    "Brawler": (20, 25),
    "Keeper": (17, 23),
    "Support": (17, 26),
    "Scout": (21, 17),
}

WIDE_STARTS = {
    "Hunter": (8, 6),
    "Brawler": (8, 19),
    "Keeper": (8, 32),
    "Support": (8, 44),
    "Scout": (8, 57),
}

# The wide Scatter preset spends 28 cells in the central band and 96 elsewhere.
_WIDE_SCATTER = ((2, 1, 1, 2, 1) * 4, (2, 1, 1, 2, 2, 1) * 10 + (1, 2, 1, 2))

# The three 48-cell layouts use 14 opening cells and 56 more across the board.
_CLUSTERS = ((4, 4, 3, 3), (5, 4, 3, 5, 4, 3, 4) * 2)
_LENGTHS = {
    "scatter": ((2, 1, 1, 2, 1, 1, 2, 1, 1, 2), (2, 1, 1, 2, 1) * 8),
    "screens": _CLUSTERS,
    "pockets": _CLUSTERS,
}

type Cell = tuple[int, int]


def _halo(cells: set[Cell]) -> set[Cell]:
    return {(x + dx, y + dy) for x, y in cells for dx in (-1, 0, 1) for dy in (-1, 0, 1)}


def starts(size: int) -> dict[str, Cell]:
    return {SIZE: STARTS, WIDE_SIZE: WIDE_STARTS}[size]


def _reserved(size: int, relay_anchor: Cell) -> set[Cell]:
    reserved = set(starts(size).values())
    if size == WIDE_SIZE:
        reserved = _halo(reserved)
    for count in (2, 5):
        board = rules.board(size=size, squad_size=count)
        reserved.update(board["starts"].values())
        reserved.update(board["west"])
    tuning = SquadTuning.model_validate({"terrain": {"relay_anchor": relay_anchor}})
    league = rules.board(size=size, squad_size=5, tuning=tuning)
    reserved.update(_halo(set(league["west"])))
    return reserved


def _shape(rng: Random, style: str, x: int, y: int, length: int) -> set[Cell]:
    if style == "pockets":
        # Two arms share a corner. Vary which way the opening faces.
        dx, dy = rng.choice((-1, 1)), rng.choice((-1, 1))
        split = rng.randint(2, length - 1)
        return {(x + i * dx, y) for i in range(split)} | {
            (x, y + j * dy) for j in range(1, length - split + 1)
        }
    dx, dy = rng.choice(((1, 0), (0, 1)))
    return {(x + i * dx, y + i * dy) for i in range(length)}


@lru_cache(maxsize=256, typed=True)
def walls(
    style: str, seed: int, *, size: int = SIZE, relay_anchor: Cell = (8, 10)
) -> tuple[Cell, ...]:
    """Return sorted west-side cells. The referee supplies their rotated twins."""
    if style not in _LENGTHS or type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("Invalid generated terrain draw")
    rng = Random(f"freight.v1/{style}/{seed}")
    if size not in (SIZE, WIDE_SIZE) or (size == WIDE_SIZE and style != "scatter"):
        raise ValueError("Wide terrain requires the Scatter preset")
    bands = _WIDE_SCATTER if size == WIDE_SIZE else _LENGTHS[style]
    central_x, central_y = (16, (23, 40)) if size == WIDE_SIZE else (15, (14, 33))
    blocked = _reserved(size, relay_anchor)
    chosen: set[Cell] = set()
    for band, lengths in enumerate(bands):
        for index, length in enumerate(lengths):
            for _ in range(512):
                if style == "screens" and not band and not index:
                    # Interrupt the opening Hunter-to-Brawler row without sealing the flanks.
                    x, y = rng.choice(((22, 20), (22, 21), (22, 22), (23, 19)))
                    piece = {(x, y + i) for i in range(length)}
                else:
                    x = rng.randint(central_x if band == 0 else 2, size // 2 - 1)
                    y = rng.randint(*central_y) if band == 0 else rng.randint(3, size - 4)
                    piece = _shape(rng, style, x, y, length)
                if piece & blocked or any(
                    not (1 <= a < size // 2 and 1 <= b < size - 1) for a, b in piece
                ):
                    continue
                twin = {rules.rotate(c, size=size) for c in piece}
                halo = _halo(piece)
                if twin & halo:
                    continue
                # Leave a walkable ring around every segment or L, even at the seam.
                blocked.update(halo | _halo(twin))
                chosen.update(piece)
                break
            else:
                raise ValueError("Cannot place the requested obstacles with open approaches")
    return tuple(sorted(chosen))
