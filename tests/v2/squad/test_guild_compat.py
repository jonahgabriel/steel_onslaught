"""Guild configurations survive dispatch and recovery without changing historical facts."""

from __future__ import annotations

import json
from collections.abc import Mapping
from hashlib import sha256
from importlib.resources import files

import pytest
from pydantic import ValidationError

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow import OrderCommand, SquadWorkflow
from steel_onslaught.v2.squad_workflow.handler import RoundCompute
from steel_onslaught.v2.squad_workflow.models import identity, observation_id

pytestmark = pytest.mark.integration
_HOLD = rules.Order(path=(), action="Hold")


def _command(workflow: SquadWorkflow, tank: str, order: rules.Order = _HOLD) -> OrderCommand:
    view = workflow.view()
    return OrderCommand(
        match_id=view["match_id"],
        round=view["round"],
        tank_id=tank,
        command_id=f"order.{view['round']}.{tank}",
        observation_id=view["observation_id"],
        order=order,
    )


def _guild(guild: str, tier: int) -> rules.GuildOverlay:
    return rules.GuildOverlay.model_validate(
        {"version": "squad-guild.v1", "guild": guild, "tier": tier}
    )


def test_recorded_luna_match_keeps_the_pre_guild_journal_and_observations() -> None:
    asset = files("steel_onslaught.v2").joinpath("web", "freight-exchange-luna-control.json")
    recorded = json.loads(asset.read_bytes())
    original = rules.State.model_validate(recorded["initial"])
    assert original.model_dump(mode="json") == recorded["initial"]
    workflow = SquadWorkflow.create("guild-compat-featured", original)
    for frame in recorded["rounds"]:
        for tank in rules.TANK_IDS:
            if tank in frame["orders"]:
                order = rules.Order.model_validate(frame["orders"][tank])
                assert workflow.submit(_command(workflow, tank, order)).status == "accepted"
        assert workflow.view()["rounds"][-1] == frame

    # digests from dispatching all 35 recorded locks on the pre-guild release 693a819
    blob = workflow.dump_journal()
    assert sha256(blob.encode()).hexdigest() == (
        "f4ae20e7918dfc8e4b7cf784c1e264fb99444a065b0cb314e678c5987df508c4"
    )
    restored = SquadWorkflow.restore(blob)
    assert restored.dump_journal() == blob
    assert restored.view()["observation_id"] == (
        "533596397d332b48274f7d3dd0caebef7642a218c5d45731164358b4b5eb6670"
    )


def test_opposing_guilds_keep_independent_tank_budgets_across_partial_recovery() -> None:
    config = {"red": _guild("courier", 2), "blue": _guild("foundry", -2)}
    state = rules.initial_state(guilds=config)
    config.clear()
    assert {tank: unit.hull for tank, unit in state.tanks.items()} == {
        "red-1": 4,
        "red-2": 6,
        "blue-1": 6,
        "blue-2": 8,
    }
    workflow = SquadWorkflow.create("guilds.opposing", state)
    red_route = ((4, 8), (4, 9), (5, 9), (6, 9), (7, 9), (8, 9))
    assert len(rules.reachable(state, "red-1")[(8, 9)]) == 6
    march = rules.Order(path=red_route, action="Hold")
    fire = rules.Order(path=((14, 7),), action="Attack", target="red-2")
    over_budget = rules.Order(path=((14, 7), (13, 7)), action="Attack", target="red-2")
    over_steps = rules.Order(path=((4, 11), (5, 11), (6, 11), (7, 11), (8, 11)), action="Hold")
    initial_journal = workflow.dump_journal()
    assert workflow.submit(_command(workflow, "red-2", over_steps)).reason == "invalid_order"
    assert rules.order_cost(state, "blue-2", over_budget) == 7
    assert workflow.submit(_command(workflow, "blue-2", over_budget)).reason == "invalid_order"
    assert workflow.dump_journal() == initial_journal

    for tank, order in (("red-1", march), ("blue-2", fire)):
        assert workflow.submit(_command(workflow, tank, order)).status == "accepted"
    blob = workflow.dump_journal()
    replay = SquadWorkflow.restore(blob)
    assert replay.dump_journal() == blob
    planning = replay.view()
    assert planning["current"] == state.model_dump(mode="json")
    assert planning["rounds"] == []
    assert planning["ready"] == {"red-1": True, "red-2": False, "blue-1": False, "blue-2": True}
    for tank in ("red-2", "blue-1"):
        command = _command(replay, tank)
        assert replay.submit(command) == workflow.submit(command)
    completed = replay.dump_journal()
    assert completed == workflow.dump_journal()
    assert SquadWorkflow.restore(completed).dump_journal() == completed
    round_ = rules.Round.model_validate(replay.view()["rounds"][0])
    assert round_.state.guilds == state.guilds
    assert round_.paths["red-1"] == red_route
    assert round_.state.tanks["red-1"].pressure == round_.state.tanks["blue-2"].pressure == 3
    assert round_.state.tanks["red-2"].pressure == round_.state.tanks["blue-1"].pressure == 6
    shot = next(e for e in round_.events if e.kind == "shot")
    assert (shot.tank_id, shot.reason, shot.amount) == ("blue-2", "out_of_range", 0)


@pytest.mark.parametrize("change", ["guild", "chassis"])
def test_even_checksummed_outcome_cannot_reconfigure_a_tank_mid_match(change: str) -> None:
    state = rules.initial_state(guilds={"red": _guild("courier", 2)})

    def reconfigure(current: rules.State, orders: Mapping[str, rules.Order]) -> rules.Round:
        good = rules.resolve_round(current, orders)
        if change == "guild":
            altered = good.state.evolve(update={"guilds": {"red": _guild("courier", 1)}})
        else:
            tanks = dict(good.state.tanks)
            tanks["red-1"] = tanks["red-1"].evolve(update={"loadout": "sniper"})
            altered = good.state.evolve(update={"tanks": tanks})
        return good.evolve(update={"state": altered})

    _assert_reconfiguration_rejected(state, reconfigure, "guild overlay or tank loadout")


@pytest.mark.parametrize("target", ["red-3", "red-4", "red-5", "blue-3", "blue-4", "blue-5"])
def test_five_pilot_loadouts_are_pinned(target: str) -> None:
    state = rules.initial_state(size=64, squad_size=5)

    def swap(current: rules.State, orders: Mapping[str, rules.Order]) -> rules.Round:
        good = rules.resolve_round(current, orders)
        tanks = dict(good.state.tanks)
        loadout = "sniper" if tanks[target].loadout == "brawler" else "brawler"
        tanks[target] = tanks[target].evolve(update={"loadout": loadout})
        return good.evolve(update={"state": good.state.evolve(update={"tanks": tanks})})

    _assert_reconfiguration_rejected(state, swap, "tank loadout")


@pytest.mark.parametrize("change", ["drop", "swap"])
def test_destroyed_units_still_belong_to_the_roster(change: str) -> None:
    opening = rules.initial_state(size=64, squad_size=5)
    # Only the original four units still act, so a smaller roster would pass the order check.
    tanks = {
        k: t if k in rules.TANK_IDS else t.evolve(update={"hull": 0})
        for k, t in opening.tanks.items()
    }
    state = opening.evolve(update={"tanks": tanks})

    def reconfigure(current: rules.State, orders: Mapping[str, rules.Order]) -> rules.Round:
        good = rules.resolve_round(current, orders)
        survivors = {k: good.state.tanks[k] for k in good.state.living}
        if change == "drop":
            altered = good.state.evolve(update={"squad_size": 2, "tanks": survivors})
        else:
            changed = good.state.tanks["blue-5"].evolve(update={"loadout": "sniper"})
            altered = good.state.evolve(update={"tanks": {**good.state.tanks, "blue-5": changed}})
        return good.evolve(update={"state": altered})

    _assert_reconfiguration_rejected(
        state, reconfigure, "roster" if change == "drop" else "tank loadout"
    )


def _assert_reconfiguration_rejected(
    state: rules.State, reconfigure: RoundCompute, error: str
) -> None:
    workflow = SquadWorkflow.create("guilds.pinned", state, compute=reconfigure)
    for tank in state.living[:-1]:
        assert workflow.submit(_command(workflow, tank)).status == "accepted"
    prefix = workflow.dump_journal()
    last = _command(workflow, state.living[-1])
    with pytest.raises(ValueError, match=error):
        workflow.submit(last)
    assert workflow.dump_journal() == prefix

    original = SquadWorkflow.restore(prefix)
    assert original.submit(last).resolved
    journal = json.loads(original.dump_journal())
    fact = journal["records"][-1]
    changed = reconfigure(state, dict.fromkeys(state.living, _HOLD))
    fact["payload"] = changed.model_dump(mode="json")
    fact["event_id"] = identity(
        fact["kind"], journal["match_id"], fact["payload"], tuple(fact["caused_by"])
    )
    with pytest.raises(ValueError, match=error):
        SquadWorkflow.restore(json.dumps(journal))


def test_neutral_overlay_has_the_same_serialization_and_observation_as_legacy() -> None:
    neutral = rules.initial_state()
    explicit = rules.initial_state(
        guilds={"red": _guild("courier", 0), "blue": _guild("foundry", 0)}
    )
    assert explicit.model_dump_json() == neutral.model_dump_json()
    assert observation_id("same", explicit) == observation_id("same", neutral)
    assert observation_id("same", neutral) != observation_id(
        "same", rules.initial_state(guilds={"red": _guild("courier", 1)})
    )


def test_saved_initial_state_refuses_unsupported_or_ambiguous_overlays() -> None:
    base = rules.initial_state(guilds={"red": _guild("courier", 1)}).model_dump(mode="json")
    assert rules.State.model_validate(base).guilds["red"].tier == 1
    for invalid in (
        {"tier": 3},
        {"tier": -3},
        {"tier": True},
        {"tier": 1.0},
        {"tier": "1"},
        {"version": "squad-guild.v2"},
        {"guild": "unknown"},
        {"bonus": 999},
    ):
        with pytest.raises(ValidationError):
            rules.State.model_validate(
                {
                    **base,
                    "guilds": {
                        "red": {
                            "version": "squad-guild.v1",
                            "guild": "courier",
                            "tier": 1,
                            **invalid,
                        }
                    },
                }
            )
    with pytest.raises(ValidationError):
        rules.State.model_validate({**base, "guilds": {"green": _guild("courier", 0)}})
