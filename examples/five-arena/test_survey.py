"""Paired counterfactuals use the same draws, kit and policy, with fresh observations."""

import json

import arena
import cover
import draft
import pytest
import survey

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import Terrain

pytestmark = pytest.mark.unit


def test_single_cell_wall_is_native_and_rotates_exactly():
    terrain = Terrain.model_validate({"wall_grid": 48, "west_walls": [[22, 22]]})
    assert rules.first_blocker((21, 22), (27, 22), size=48, terrain=terrain) == (22, 22)
    assert rules.first_blocker((21, 23), (27, 23), size=48, terrain=terrain) is None
    assert rules.first_blocker((26, 25), (20, 25), size=48, terrain=terrain) == (25, 25)
    with pytest.raises(ValueError, match="matching board"):
        rules.first_blocker((1, 1), (4, 4), size=24, terrain=terrain)
    assert "wall_grid" not in Terrain().model_dump()


@pytest.mark.parametrize(
    "width,cell",
    [(20.0, (5, 5)), (20, (10, 3)), (20, (9, 20)), (48, (24, 1)), (48, (3, 48)), (32, (2, 2))],
)
def test_reject_wall_outside_west_template(width, cell):
    with pytest.raises(ValueError):
        Terrain.model_validate({"wall_grid": width, "west_walls": [cell]})


def test_map_change_keeps_both_rosters_and_purchases_fixed():
    default = draft.spec(46, True)
    kits = dict.fromkeys(draft.SIDES, "Plating")
    _, original = arena.opening(default, kits)
    for style in cover.STYLES[1:]:
        draw = draft.spec(46, True, style, 19)
        assert draw["teams"] == default["teams"]
        for side in draft.SIDES:
            assert draft.shop(default, side) == draft.shop(draw, side)
        board, state = arena.opening(draw, kits)
        assert len(board["walls"]) == 140
        assert state.tanks == original.tanks
        assert rules.State.model_validate_json(state.model_dump_json()) == state
        assert state.tuning.terrain != original.tuning.terrain
        for actor in state.living:
            reachable = rules.reachable(state, actor)
            assert not set(reachable).intersection(board["walls"])


def test_screen_against_same_classic_orders_and_authoritative_events():
    data = survey.screen([18], [20261214])
    assert data == survey.screen([18], [20261214])
    assert len(data["maps"]) == 4 and len(data["games"]) == 8
    for game in data["games"]:
        s = game["summary"]
        frames = game["frames"]
        assert len(frames) == s["turns"] + 1
        assert 0 <= s["openingSight"] <= 10
        assert sum(f["contested"] for f in frames) == s["contested"]
        assert s["firstHit"] == next(
            (f["t"] for f in frames if any(t[2] for t in f["shots"])), None
        )
        base = next(g for g in data["games"] if g["map"] == "classic" and g["kit"] == game["kit"])
        assert s["routeChanges"] == sum(
            path != base["frames"][1]["paths"][k] for k, path in frames[1]["paths"].items()
        )
        assert frames[0]["tanks"] == base["frames"][0]["tanks"]
        assert s["winner"] in ("red", "blue", "draw")
    assert "/*REPORT*/" not in survey.render(data)
    assert json.loads(json.dumps(data))["games"][0]["summary"]["routeChanges"] == 0
    with pytest.raises(ValueError):
        survey.screen([3, 3], [21])
