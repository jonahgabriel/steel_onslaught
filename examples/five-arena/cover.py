"""Seeded 48-cell Freight Exchange layouts, authored once on the west half."""

from functools import lru_cache
from random import Random

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import SquadTuning

SIZE = 48
STYLES = ("classic", "scatter", "screens", "pockets")
STARTS = {
    "Hunter": (21, 22),
    "Brawler": (20, 25),
    "Keeper": (17, 23),
    "Support": (17, 26),
    "Scout": (21, 17),
}

# Spend 14 cells near the opening, then 56 more across the board. All generated
# layouts have equal area and differ in obstacle size, geometry and placement.
_CLUSTERS = ((4, 4, 3, 3), (5, 4, 3, 5, 4, 3, 4) * 2)
_LENGTHS = {
    "scatter": ((2, 1, 1, 2, 1, 1, 2, 1, 1, 2), (2, 1, 1, 2, 1) * 8),
    "screens": _CLUSTERS,
    "pockets": _CLUSTERS,
}

type Cell = tuple[int, int]


def _halo(cells: set[Cell]) -> set[Cell]:
    return {(x + dx, y + dy) for x, y in cells for dx in (-1, 0, 1) for dy in (-1, 0, 1)}


def _reserved() -> set[Cell]:
    # Loaded at draw time because the league's draw module itself imports cover.
    from draft import CFG

    if CFG["size"] != SIZE:
        raise ValueError("Generated terrain requires a 48-cell board")
    reserved = set(STARTS.values())
    for count in (2, 5):
        board = rules.board(size=SIZE, squad_size=count)
        reserved.update(board["starts"].values())
        reserved.update(board["west"])
    tuning = SquadTuning.model_validate({"terrain": {"relay_anchor": CFG["relayAnchor"]}})
    league = rules.board(size=SIZE, squad_size=5, tuning=tuning)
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
def walls(style: str, seed: int) -> tuple[Cell, ...]:
    """Return sorted west-side cells. The referee supplies their rotated twins."""
    if style not in _LENGTHS or type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("Invalid generated terrain draw")
    rng = Random(f"freight.v1/{style}/{seed}")
    blocked = _reserved()
    chosen: set[Cell] = set()
    for band, lengths in enumerate(_LENGTHS[style]):
        for index, length in enumerate(lengths):
            for _ in range(512):
                if style == "screens" and not band and not index:
                    # Interrupt the opening Hunter-to-Brawler row without sealing the flanks.
                    x, y = rng.choice(((22, 20), (22, 21), (22, 22), (23, 19)))
                    piece = {(x, y + i) for i in range(length)}
                else:
                    x = rng.randint(15 if band == 0 else 2, 23)
                    y = rng.randint(14, 33) if band == 0 else rng.randint(3, 44)
                    piece = _shape(rng, style, x, y, length)
                if piece & blocked or any(not (1 <= a < 24 and 1 <= b < 47) for a, b in piece):
                    continue
                twin = {rules.rotate(c, size=SIZE) for c in piece}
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
