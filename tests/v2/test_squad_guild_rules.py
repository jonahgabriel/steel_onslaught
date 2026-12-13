"""Guild configuration, reserving orders, movement and committed attack spending."""

from typing import Literal

import pytest
from pydantic import ValidationError

from steel_onslaught.v2 import squad_rules as s

pytestmark = pytest.mark.unit
HOLD = s.Order(path=(), action="Hold")


def configured(
    name: Literal["courier", "foundry"], tier: int, *, actor: str, pressure: int = 6
) -> s.State:
    overlay = s.GuildOverlay(version="squad-guild.v1", guild=name, tier=tier)
    state = s.initial_state(guilds={"red": overlay})
    cells = ((1, 0), (1, 1), (12, 1), (16, 0))
    tanks = {
        k: state.tanks[k].evolve(
            update={"position": p, "pressure": pressure if k == actor else s.MAX_PRESSURE}
        )
        for k, p in zip(s.TANK_IDS, cells, strict=True)
    }
    # Round limit leaves actual pressure on the terminal state without regeneration.
    return state.evolve(update={"number": s.ROUND_LIMIT, "tanks": tanks})


@pytest.mark.parametrize("tier", range(-2, 3))
@pytest.mark.parametrize("guild", ["courier", "foundry"])
def test_every_tier_applies_only_to_selected_team_and_class(
    guild: Literal["courier", "foundry"], tier: int
) -> None:
    state = configured(guild, tier, actor="red-1")
    for tank_id, unit in state.tanks.items():
        move = tier if tank_id == "red-1" and guild == "courier" else 0
        shot = tier if tank_id == "red-2" and guild == "foundry" else 0
        assert s.stats_for(state, tank_id).model_dump() == {
            "max_steps": 4 + move,
            "max_hull": 6 - move - shot,
            "attack_cost": 3 - shot,
        }
        assert unit.hull == 6 - move - shot
        assert max(map(len, s.reachable(state, tank_id).values())) == 4 + move
    assert s.State.model_validate_json(state.model_dump_json()) == state


@pytest.mark.parametrize(
    "overlay",
    [
        {"version": 1, "guild": "courier", "tier": 1},
        {"version": "squad-guild.v2", "guild": "courier", "tier": 1},
        {"version": "squad-guild.v1", "guild": "optional", "tier": 1},
        {"version": "squad-guild.v1", "guild": "courier", "tier": False},
        {"version": "squad-guild.v1", "guild": "foundry", "tier": 1.0},
        {"version": "squad-guild.v1", "guild": "courier", "tier": "1"},
        {"version": "squad-guild.v1", "guild": "foundry", "tier": 3},
        {"version": "squad-guild.v1", "guild": "foundry", "tier": -3},
        {"version": "squad-guild.v1", "guild": "courier", "tier": 0, "hull": 8},
        {"version": "squad-guild.v1", "guild": "courier"},
    ],
)
def test_rejects_malformed_overlay(overlay: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        s.GuildOverlay.model_validate(overlay)


def test_unknown_team_rejected_and_zero_preserves_deterministic_wire() -> None:
    overlay = s.GuildOverlay(version="squad-guild.v1", guild="courier", tier=0)
    neutral = s.initial_state()
    zero = s.initial_state(guilds={"red": overlay, "blue": overlay})
    assert zero.model_dump_json() == neutral.model_dump_json()
    assert "guilds" not in zero.model_dump(mode="json")
    with pytest.raises(ValueError):
        s.initial_state(guilds={"other": overlay})
    with pytest.raises(ValidationError):
        s.initial_state(guilds={"red": overlay.model_copy(update={"tier": 99})})
    for guild in ("courier", "foundry"):
        for suffix in ("m2", "m1", "p1", "p2"):
            preset = f"{guild}-{suffix}"
            assert s.guild_preset_id(s.guild_preset(preset)) == preset
    assert s.guild_preset_id(s.guild_preset("neutral")) == "neutral"
    for unknown in ("courier-p3", "foundry-0", "mixed", "neutral-extra"):
        with pytest.raises(ValueError):
            s.guild_preset(unknown)


def test_immutable_snapshots_and_hull_ceiling_follow_loadout() -> None:
    courier = s.GuildOverlay(version="squad-guild.v1", guild="courier", tier=2)
    foundry = s.GuildOverlay(version="squad-guild.v1", guild="foundry", tier=-2)
    supplied = {"red": courier, "blue": foundry}
    state = s.initial_state(guilds=supplied)
    supplied.clear()
    assert state.guilds == {"red": courier, "blue": foundry}
    suspect = state.tanks["red-1"].evolve(update={"hull": 5})
    with pytest.raises(ValueError, match="configured maximum"):
        state.evolve(update={"tanks": {**state.tanks, "red-1": suspect}})
    # The neutral sniper on the courier team still has its own six-hull ceiling.
    with pytest.raises(ValueError, match="configured maximum"):
        state.evolve(
            update={
                "tanks": {**state.tanks, "red-2": state.tanks["red-2"].evolve(update={"hull": 7})}
            }
        )
    following = s.resolve_round(state, dict.fromkeys(state.living, HOLD)).state
    assert following.guilds == state.guilds and following.tanks == state.tanks
    assert s.initial_state().tanks["red-1"].hull == 6


def test_courier_six_steps_and_pressure_still_bind() -> None:
    state = configured("courier", 2, actor="red-1")
    route = tuple((x, 0) for x in range(2, 8))
    move = s.Order(path=route, action="Hold")
    assert s.order_cost(state, "red-1", move) == 6
    rr = s.resolve_round(state, {**dict.fromkeys(state.living, HOLD), "red-1": move})
    assert rr.paths["red-1"] == route and rr.state.tanks["red-1"].pressure == 0
    with pytest.raises(ValueError, match="pressure"):
        s.validate_order(state, "red-1", s.Order(path=route, action="Attack", target="blue-1"))
    with pytest.raises(ValueError, match="movement limit"):
        s.validate_order(configured("courier", -2, actor="red-1"), "red-1", move)
    with pytest.raises(ValueError, match="movement limit"):
        s.validate_order(state, "red-1", s.Order(path=(*route, (8, 0)), action="Hold"))


@pytest.mark.parametrize("tier", [-2, 0, 2])
def test_foundry_spends_adjusted_attack_only_plus_completed_steps(tier: int) -> None:
    shot_cost = 3 - tier
    state = configured("foundry", tier, actor="red-2", pressure=shot_cost + 1)
    # An ally standing at the planned destination stops the movement. Target is out of range.
    attack = s.Order(path=((1, 0),), action="Attack", target="blue-1")
    assert s.order_cost(state, "red-2", attack) == shot_cost + 1
    rr = s.resolve_round(state, {**dict.fromkeys(state.living, HOLD), "red-2": attack})
    assert rr.paths["red-2"] == ()
    assert rr.state.tanks["red-2"].pressure == 1
    assert any(e.reason == "out_of_range" for e in rr.events)
    poor = configured("foundry", tier, actor="red-2", pressure=shot_cost)
    with pytest.raises(ValueError, match="pressure"):
        s.validate_order(poor, "red-2", attack)
