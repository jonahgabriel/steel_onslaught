"""Offline checks for purchases, counterfactual vision and resolved hits."""

import arena
import draft
import pytest
from test_arena import arrange, lock_shot, role, scenario, wait

import evidence

pytestmark = pytest.mark.unit


def test_paired_switches_ignore_opposing_buyers_and_radar_defaults():
    shops = []
    for seed, buys in enumerate([("Radar", "Radar"), ("Radar", "Plating"), ("Capacitor", "Radar")]):
        for veil, kit in zip((False, True), buys, strict=True):
            draw = draft.spec(seed, veil)
            shops.append(dict(seed=seed, side=draw["tested"], tested=True, kit=kit, draw=draw))
            shops.append(dict(tested=False, kit="Radar"))
    result = evidence.summarize(dict(shops=shops, games=[]))
    assert result["plainRadar"] == result["veilRadar"] == 2
    assert result["switchedToRadar"] == result["switchedFromRadar"] == 1
    assert len(result["pairs"]) == 3
    assert not result["contacts"]
    with pytest.raises(ValueError, match="Missing paired"):
        evidence.summarize(dict(shops=shops[:-2], games=[]))
    with pytest.raises(ValueError, match="Duplicate"):
        evidence.summarize(dict(shops=[*shops, shops[0]], games=[]))


@pytest.mark.parametrize("choice", ["hold", "miss", "hit"])
def test_contact_is_not_an_order_or_guaranteed_damage(choice):
    draw, kits, state = scenario(kit="Radar")
    hunter = role(draw, "blue", "Hunter")
    ally = role(draw, "red", "Brawler")
    state = arrange(state, {hunter: (6, 3), ally: (3, 3)})
    raw = state.model_dump(mode="json")
    raw["tanks"][hunter]["hull"] = 1
    state = arena.rules.State.model_validate(raw)
    prepared = arena.prepare(state, draw, kits, None)
    orders = wait(prepared)
    if choice != "hold":
        lock_shot(prepared, orders, ally, hunter)
    if choice == "miss":
        orders["blue"][hunter] = next(
            name
            for name, order in prepared[2]["blue"][hunter].items()
            if order.path and arena.dist((3, 3), order.path[-1]) > 3
        )
    _, frame = arena.advance(state, draw, kits, prepared, orders)
    game = dict(draw=draw, kits=kits, rounds=[frame])
    result = evidence.summarize(dict(shops=[], games=[game]))
    (row,) = result["contacts"]
    assert row["target"] == hunter and row["cloaked"] and row["cause"] == "cloak"
    assert row["eligible"] == [ally]
    assert row["ordered"] == ([] if choice == "hold" else [ally])
    tally = result["totals"]["cloak"]
    assert tally["contacts"] == tally["targetable"] == 1
    assert tally["targeted"] == tally["orders"] == tally["shots"] == int(choice != "hold")
    assert tally["hits"] == tally["damage"] == int(choice == "hit")


@pytest.mark.parametrize("veil", [False, True])
def test_wall_is_independent_of_cloak(veil):
    draw, kits, state = scenario(kit="Radar", veil=veil)
    keeper = role(draw, "red", "Keeper")
    hunter = role(draw, "blue", "Hunter")
    state = arrange(
        state,
        {keeper: (10, 12), hunter: (18, 12)},
        {keeper: arena.rules.stats_for(state, keeper).attack_cost},
    )
    prepared = arena.prepare(state, draw, kits, None)
    _, frame = arena.advance(state, draw, kits, prepared, wait(prepared))
    game = dict(draw=draw, kits=kits, rounds=[frame])
    result = evidence.summarize(dict(shops=[], games=[game]))
    (row,) = result["contacts"]
    assert row["cloaked"] == veil
    assert row["cause"] == "wall" and not row["eligible"]
    assert result["totals"]["cloak"]["contacts"] == 0


def test_attack_visible_at_close_range_does_not_count_as_radar_use():
    draw, kits, state = scenario(kit="Radar")
    hunter = role(draw, "blue", "Hunter")
    ally = role(draw, "red", "Brawler")
    state = arrange(state, {hunter: (5, 3), ally: (3, 3)})
    prepared = arena.prepare(state, draw, kits, None)
    orders = wait(prepared)
    lock_shot(prepared, orders, ally, hunter)
    _, frame = arena.advance(state, draw, kits, prepared, orders)
    game = dict(draw=draw, kits=kits, rounds=[frame])
    assert not evidence.summarize(dict(shops=[], games=[game]))["contacts"]
