"""Offline geometry checks against the same deployment and relay data as the referee."""

import hashlib
import json

import cover
import pytest
from draft import CFG

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import SquadTuning

pytestmark = pytest.mark.unit
BOARD = {(x, y) for x in range(48) for y in range(48)}


def neighbors(cell):
    x, y = cell
    return {(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)}


def components(cells):
    todo = set(cells)
    while todo:
        group = {todo.pop()}
        pending = list(group)
        while pending:
            adjacent = neighbors(pending.pop()) & todo
            todo.difference_update(adjacent)
            pending.extend(adjacent)
            group.update(adjacent)
        yield group


@pytest.mark.parametrize(
    ("style", "fingerprint"),
    [
        ("scatter", "3476c359fed23fbf"),
        ("screens", "0711d9aa4721bdce"),
        ("pockets", "3488836cf90ca33b"),
    ],
)
def test_seed_preserves_budget_connections_and_obstacle_shapes(style, fingerprint):
    assert (
        hashlib.sha256(json.dumps(cover.walls(style, 20261213)).encode())
        .hexdigest()
        .startswith(fingerprint)
    )
    tuning = SquadTuning.model_validate({"terrain": {"relay_anchor": CFG["relayAnchor"]}})
    protected = set(cover.STARTS.values())
    for size in (2, 5):
        for preset in (SquadTuning(), tuning):
            board = rules.board(size=48, squad_size=size, tuning=preset)
            protected.update(board["starts"].values())
            protected.update(board["west"])
            protected.update(board["east"])
    protected.update({(47 - x, 47 - y) for x, y in protected})
    seen = set()
    for seed in (*range(48), 2**32 - 1):
        west = cover.walls(style, seed)
        assert west == tuple(sorted(set(west))) and len(west) == 70
        assert west not in seen
        seen.add(west)
        assert all(0 <= x < 24 and 0 <= y < 48 for x, y in west)
        obstacles = set(west) | {(47 - x, 47 - y) for x, y in west}
        assert len(obstacles) == 140
        assert not protected & obstacles
        floor = BOARD - obstacles
        assert all(len(neighbors(cell) & floor) >= 2 for cell in protected)
        assert list(components(floor)) == [floor]
        pieces = list(components(obstacles))
        assert len(pieces) == (100 if style == "scatter" else 36)
        for piece in pieces:
            xs, ys = zip(*piece, strict=True)
            straight = len(set(xs)) == 1 or len(set(ys)) == 1
            assert straight == (style != "pockets")
            assert len(piece) in ((1, 2) if style == "scatter" else (3, 4, 5))
        if style == "screens":
            assert any((x, 22) in obstacles for x in range(22, 27))


@pytest.mark.parametrize(
    ("style", "seed"),
    [("classic", 0), ("unknown", 1), ("screens", -1), ("scatter", True), ("pockets", 2**32)],
)
def test_invalid_generated_layout(style, seed):
    with pytest.raises(ValueError):
        cover.walls(style, seed)
