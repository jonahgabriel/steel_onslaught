"""The 5v5 opening contract binds all gameplay data before either captain acts."""

import json
from itertools import product

import arena
import draft
import opening
import pytest
import shadow

from steel_onslaught.v2.squad_workflow import OrderCommand, SquadWorkflow

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "wide,style",
    [
        (False, "classic"),
        (False, "scatter"),
        (False, "screens"),
        (False, "pockets"),
        (True, "classic"),
        (True, "scatter"),
    ],
)
def test_every_equipment_pair_matches_the_arena(wide, style, monkeypatch):
    if wide:
        for key, value in json.loads((draft.ROOT / "wide.json").read_bytes()).items():
            monkeypatch.setitem(draft.CFG, key, value)
    draw = draft.spec(283463311, True, style, 35)
    opening.validate_draw(draw)
    for red, blue in product(draft.CFG["kits"], repeat=2):
        kits = {"red": red, "blue": blue}
        board, request = opening.resolve_opening(draw, kits)
        assert (board, request.initial) == arena.opening(draw, kits)
        assert request.kits == kits
        for unit in request.initial.tank_ids:
            assert request.roles[unit] == arena.unit(draw, unit)["role"]
            assert request.visibility.cloak[unit] == arena.unit(draw, unit)["cloak"]


def test_serialized_opening_rebuilds_after_league_change(monkeypatch):
    draw = draft.spec(25, False, "screens", 991)
    kits = {"red": "Capacitor", "blue": "Radar"}
    board, request = opening.resolve_opening(draw, kits)
    same = dict(draft.CFG, seeds=[], matchSeeds=[], memory={"private": "not gameplay data"})
    assert opening.resolve_opening(draw, kits, config=same) == (board, request)
    profile = opening.profile(same)
    public = profile.model_dump(mode="json", by_alias=True)
    assert not {"seeds", "matchSeeds", "memory"} & public.keys()
    assert public["supportRegen"] == request.support_regen
    assert opening.resolve_opening(draw, kits, config=profile) == (board, request)
    workflow = SquadWorkflow.create_five(draw["id"], request)
    blob = workflow.dump_journal()
    draw["teams"]["red"]["units"].clear()
    kits.clear()
    monkeypatch.setitem(draft.CFG, "sight", 1)
    monkeypatch.setitem(draft.CFG, "armor", 1)
    restored = SquadWorkflow.restore(blob)
    assert restored.manifest == workflow.manifest
    assert opening.board_for(restored.manifest.initial) == board


@pytest.mark.parametrize(
    "change",
    [
        {"version": "five-trial.v2"},
        {"unexpected": True},
        {"size": 64},
        {"armor": False},
        {"scoutCost": 128},
        {"sight": -1},
        {"supportRadius": 1.5},
        {"roundLimit": 13},
    ],
)
def test_invalid_profile_fails_before_shop(change):
    with pytest.raises(ValueError):
        opening.validate_draw(draft.spec(25, False), config=draft.CFG | change)


@pytest.mark.parametrize("invalid", ["role", "missing", "offers", "cloak", "id", "tier"])
def test_invalid_draw_fails_before_shop(invalid):
    draw = draft.spec(25, False)
    red = draw["teams"]["red"]
    units = red["units"]
    if invalid == "role":
        units["red-1"]["role"] = units["red-2"]["role"]
    if invalid == "missing":
        del units["red-1"]
    if invalid == "offers":
        red["kits"].pop()
    if invalid == "cloak":
        units["red-1"]["cloak"] = True
    if invalid == "id":
        draw["id"] = "s26-plain"
    if invalid == "tier":
        red["tier"] = True
    with pytest.raises(ValueError):
        opening.validate_draw(draw)


def test_typed_overlay_and_combat_reach_the_private_manifest():
    profile = {"version": "squad-combat.v1", "seed": 123456789, "brawler": {}, "sniper": {}}
    overlay = {"id": "priority", "recovery": ["support", "capacitor"]}
    draw = draft.spec(25, False)
    kits = {"red": "Capacitor", "blue": "Radar"}
    board, request = opening.resolve_opening(draw, kits, overlays=(overlay,), combat=profile)
    workflow = SquadWorkflow.create_five(draw["id"], request)
    assert workflow.manifest.recovery == ("support", "capacitor")
    assert workflow.manifest.initial.tuning.combat.seed == profile["seed"]
    assert "seed" not in board["tuning"]["combat"]
    assert SquadWorkflow.restore(workflow.dump_journal()).manifest == workflow.manifest

    before = workflow.view()
    assert "seed" not in before["current"]["tuning"]["combat"]
    frame = next(shadow.scripted_frames(draw, kits, request.initial, "mobile"))
    for unit, order in frame["orders"].items():
        receipt = workflow.submit(
            OrderCommand(
                match_id=draw["id"],
                tank_id=unit,
                round=1,
                command_id=f"one-{unit}",
                observation_id=before["observation_id"],
                order=order,
            )
        )
        assert receipt.status == "accepted"
    restored = SquadWorkflow.restore(workflow.dump_journal())
    restored.verify()
    assert restored.manifest.initial.tuning.combat.seed == profile["seed"]
    assert "seed" not in restored.view()["rounds"][0]["state"]["tuning"]["combat"]
