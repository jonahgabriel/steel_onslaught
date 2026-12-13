"""The same ruleset drives the pilot menu, referee, journal and replay comparison."""

import importlib
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import SquadTuning

pytestmark = pytest.mark.unit
HOLD = rules.Order(path=(), action="Hold")


@pytest.fixture(autouse=True)
def search_arena(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "examples/search-arena"))


def test_layers_inherit_nested_defaults_and_export_the_complete_match() -> None:
    resolve = importlib.import_module("ruleset").resolve
    seed = resolve({"size": 20, "round_limit": 12, "guilds": {"red": {"tier": 1}}})
    edited = resolve(
        seed.document(),
        {"tuning": {"brawler": {"maximum": 4, "damage": 2}}},
        {"tuning": {"brawler": {"damage": 5}}, "roster": {"blue-2": "brawler"}},
    )
    assert seed.guilds["red"].tier == 1
    assert seed.tuning.brawler.damage == 3
    assert edited.initial_state().tanks["blue-2"].loadout == "brawler"
    assert edited.tuning.brawler.model_dump() == {
        "name": "Brawler",
        "minimum": 1,
        "maximum": 4,
        "damage": 5,
    }
    assert edited.document()["round_limit"] == 12
    assert resolve(json.loads(json.dumps(edited.document()))).fingerprint() == edited.fingerprint()
    assert seed.fingerprint() != edited.fingerprint()
    for guilds in ({}, {"blue": seed.document()["guilds"]["blue"]}):
        sealed = {**seed.document(), "guilds": guilds}
        assert resolve(sealed).document()["guilds"] == guilds


@pytest.mark.parametrize(
    "patch",
    [
        {"score_targt": 3},
        {"tuning": {"score_target": True}},
        {"tuning": {"walls_block_sight": 1}},
        {"tuning": {"brawler": {"minimum": 6}}},
        {"rewind_window_rounds": 13, "round_limit": 12},
        {"tuning": {"terrain": {"relay_anchor": [0, 0]}}},
        {"tuning": {"max_hull": 2}},
    ],
)
def test_invalid_layers_are_rejected_before_the_match(patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        importlib.import_module("ruleset").resolve(patch)


@pytest.mark.parametrize("blocked,score,winner", [(True, 1, None), (False, 4, "red")])
def test_contested_relay_uses_the_configured_award_and_target(
    blocked: bool,
    score: int,
    winner: str | None,
) -> None:
    tuning = SquadTuning(score_target=3, relay_points=3, contested_blocks_scoring=blocked)
    opening = rules.initial_state(tuning=tuning)
    positions = [(15, 9), (1, 1), (16, 9), (17, 11)]
    state = opening.evolve(
        update={
            "tanks": {
                k: t.evolve(update={"position": p})
                for (k, t), p in zip(opening.tanks.items(), positions, strict=True)
            },
            "scores": {"red": 1, "blue": 0},
        }
    )
    resolved = rules.resolve_round(state, dict.fromkeys(state.living, HOLD))
    assert resolved.state.scores["red"] == score
    assert resolved.winner == winner
    event = next(e for e in resolved.events if e.kind in ("score", "contested"))
    assert event.kind == ("contested" if blocked else "score")
    if not blocked:
        assert event.amount == 3


def test_configured_movement_cost_and_cover_agree_across_menu_and_referee() -> None:
    search = importlib.import_module("search_rules")
    tuning = SquadTuning(step_cost=2, regeneration=1, attack_cost=1, walls_block_shots=False)
    initial = rules.initial_state(tuning=tuning)
    obs = search.observe(initial, "red", None)
    move = rules.Order(path=((5, 12),), action="Attack", target="blue-1")
    assert move in search.legal_orders(obs)["red-2"].values()
    assert all(
        rules.order_cost(initial, "red-2", o) <= 6
        for o in search.legal_orders(obs)["red-2"].values()
    )
    assert max(map(len, rules.reachable(initial, "red-2").values())) == 3
    orders = {
        **dict.fromkeys(initial.living, HOLD),
        "red-2": move,
        "blue-1": rules.Order(path=((14, 12), (13, 12)), action="Hold"),
    }
    resolved = rules.resolve_round(initial, orders)
    shot = next(e for e in resolved.events if e.kind == "shot")
    assert (shot.reason, shot.amount, resolved.state.tanks["red-2"].pressure) == ("hit", 2, 4)
    search.observe(resolved.state, "red", None, json.loads(json.dumps(obs)))
    with pytest.raises(ValueError, match="preceding observation"):
        search.observe(resolved.state.evolve(update={"tuning": SquadTuning()}), "red", None, obs)


def test_long_routes_and_round_cap_follow_the_selected_ruleset() -> None:
    state = rules.initial_state(
        tuning=SquadTuning(max_steps=7, max_pressure=10, tiebreak="hull_then_points")
    )
    route = next(p for p in rules.reachable(state, "red-1").values() if len(p) == 7)
    rules.validate_order(state, "red-1", rules.Order(path=route, action="Hold"))
    tanks = {**state.tanks, "red-1": state.tanks["red-1"].evolve(update={"hull": 1})}
    state = state.evolve(update={"number": 12, "scores": {"red": 2, "blue": 0}, "tanks": tanks})
    result = rules.resolve_round(state, dict.fromkeys(state.living, HOLD))
    assert (result.winner, result.state.reason) == ("blue", "round_limit_hull")


@pytest.mark.integration
def test_serialized_orders_replay_or_identify_an_unavailable_order(tmp_path: Path) -> None:
    scenario = importlib.import_module("scenario")
    compare = importlib.import_module("compare_rules")
    resolve = importlib.import_module("ruleset").resolve
    case = scenario.run_demo(20, 8, round_limit=12)
    profile = compare.recorded_profile(case)
    original = compare.simulate(case["result"], profile, verify=True)
    assert original["status"] == "finished"
    assert original["rulesetSha256"] == case["result"]["rulesetSha256"]
    impossible = resolve(profile.document(), {"tuning": {"step_cost": 7}})
    path = tmp_path / "variant.json"
    change = compare.simulate(case["result"], impossible, write_case=path)
    assert change["status"] == "order_unavailable" and change["rounds"] == 0
    assert change["unavailable"]["round"] == 1 and not path.exists()
    compare.simulate(case["result"], profile, write_case=path)
    variant = json.loads(path.read_bytes())
    assert compare.recorded_profile(variant) == profile
    assert variant["result"]["sourceMatch"] == case["result"]["id"]
    assert variant["result"]["rounds"] == case["result"]["rounds"]
    case["result"]["ruleset"]["size"] = 22
    with pytest.raises(ValueError, match="intact"):
        compare.recorded_profile(case)
