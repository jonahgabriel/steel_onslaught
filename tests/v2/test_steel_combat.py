"""Replay and movement invariants for the opt-in squad combat profile."""

from hashlib import sha256

import pytest
from pydantic import ValidationError

from steel_onslaught.nodes.node_steel_round_resolve_compute.models import (
    model_steel_combat as profiles,
)
from steel_onslaught.nodes.node_steel_round_resolve_compute.rules import rule_steel_combat
from steel_onslaught.v2 import squad_rules as s
from steel_onslaught.v2.squad_tuning import STANDARD

pytestmark = pytest.mark.unit
HOLD = s.Order(path=(), action="Hold")
ADVANCE = s.Order(path=((2, 1),), action="Attack", target="blue-1")


def profile(
    *,
    seed: int = 17,
    brawler: dict[str, int] | None = None,
    sniper: dict[str, int] | None = None,
) -> profiles.ModelSteelCombat:
    return profiles.ModelSteelCombat.model_validate(
        {
            "version": "squad-combat.v1",
            "seed": seed,
            "melee_distance": 1,
            "brawler": brawler or {},
            "sniper": sniper or {},
        }
    )


def layout(state: s.State, positions: dict[str, s.Cell]) -> s.State:
    tanks = dict(state.tanks)
    for k, cell in positions.items():
        tanks[k] = tanks[k].evolve(update={"position": cell})
    return state.evolve(update={"tanks": tanks})


def opening(combat: profiles.ModelSteelCombat) -> s.State:
    state = s.initial_state(tuning=STANDARD.evolve(update={"combat": combat}))
    return layout(state, {"red-1": (1, 1), "blue-1": (3, 1)})


def resolve(state: s.State, orders: dict[str, s.Order]) -> s.Round:
    return s.resolve_round(state, {**dict.fromkeys(state.living, HOLD), **orders})


def shot(frame: s.Round, actor: str = "red-1") -> s.Event:
    return next(e for e in frame.events if e.kind == "shot" and e.tank_id == actor)


@pytest.mark.parametrize(
    ("state", "digest"),
    [
        (s.initial_state(), "f86fc94def7d49194a9b3e0d16a9b6712a2578abb23578b0373530f2b27c216a"),
        (
            s.initial_state(
                squad_size=5,
                size=64,
                round_limit=40,
                tuning=STANDARD.evolve(update={"max_hull": 7}),
            ),
            "d4c9f49907da6128e7c698b2c1c3726aedcd5b9f79d2cfb5ff8f8053f25aebd8",
        ),
    ],
)
def test_legacy_wire_without_profile(state: s.State, digest: str) -> None:
    # Captured before the profile existed, including a nonstandard tuning on the large board.
    state = layout(state, {"red-1": (1, 1), "blue-1": (3, 1)})
    frame = resolve(state, {"red-1": ADVANCE})
    assert state.tuning.combat is None and shot(frame).roll is None
    assert sha256(frame.model_dump_json().encode()).hexdigest() == digest
    assert s.Round.model_validate_json(frame.model_dump_json()) == frame


def test_range_and_wall_precede_roll() -> None:
    state = s.initial_state(tuning=STANDARD.evolve(update={"combat": profile()}))
    frame = resolve(
        state,
        {
            "red-1": s.Order(path=(), action="Attack", target="blue-1"),
            "red-2": s.Order(path=((5, 12),), action="Attack", target="blue-1"),
            "blue-1": s.Order(path=((14, 12), (13, 12)), action="Hold"),
        },
    )
    assert [(e.reason, e.amount, e.roll) for e in frame.events if e.kind == "shot"] == [
        ("out_of_range", 0, None),
        ("wall", 0, None),
    ]
    assert frame.state.tanks["blue-1"].hull == state.tanks["blue-1"].hull


def test_inclusive_d100_and_skill_at_completed_distance() -> None:
    attack = ADVANCE.evolve(update={"path": ()})
    neutral = shot(resolve(opening(profile()), {"red-1": attack}))
    assert neutral.roll and neutral.roll.skill == "ranged" and neutral.roll.hit_chance == 100
    assert neutral.amount == 3 and neutral.reason == "hit" and not neutral.roll.critical
    die = neutral.roll.hit_roll
    assert 1 <= die <= 100
    for threshold, reason in ((die, "hit"), (die - 1, "miss")):
        state = opening(profile(brawler={"ranged_skill": threshold}))
        frame = resolve(state, {"red-1": attack})
        event = shot(frame)
        assert event.roll and event.roll.hit_roll == die and event.reason == reason
        if reason == "miss":
            assert event.amount == 0 and not event.roll.critical
            assert event.roll.critical_roll is None and event.roll.variation is None
            assert frame.state.tanks["blue-1"].hull == state.tanks["blue-1"].hull
    close = shot(resolve(opening(profile(brawler={"ranged_skill": 0})), {"red-1": ADVANCE}))
    assert close.roll and close.roll.skill == "melee" and close.reason == "hit"


def test_partial_routes_count_only_completed_steps_for_each_participant() -> None:
    combat = profile(
        brawler={"ranged_skill": 80, "accuracy_per_step": -7},
        sniper={"evasion": 9, "evasion_per_step": 5},
    )
    state = layout(opening(combat), {"blue-1": (3, 1), "red-2": (4, 3), "blue-2": (5, 1)})
    orders = {
        "red-1": s.Order(path=((2, 1), (3, 1)), action="Attack", target="blue-2"),
        "blue-2": s.Order(path=((4, 1), (4, 2), (4, 3)), action="Hold"),
    }
    frame = resolve(state, orders)
    assert [e.reason for e in frame.events if e.kind == "stop"] == ["occupied", "occupied"]
    roll = shot(frame).roll
    assert roll and (roll.attacker_steps, roll.target_steps) == (1, 2)
    assert roll.hit_chance == 80 - 7 - 9 - 2 * 5
    shorter = {k: o.evolve(update={"path": o.path[:-1]}) for k, o in orders.items()}
    clean = resolve(state, shorter)
    assert shot(frame) == shot(clean)
    assert frame.state == clean.state


def test_failed_moves_do_not_trigger_bonuses_or_penalties() -> None:
    state = opening(
        profile(brawler={"accuracy_per_step": -8, "evasion_per_step": 12, "damage_per_step": 1})
    )
    blocked = resolve(state, {"red-1": ADVANCE, "blue-1": s.Order(path=((2, 1),), action="Hold")})
    assert [e.reason for e in blocked.events if e.kind == "stop"] == ["same_destination"] * 2
    event = shot(blocked)
    assert event.roll and (event.roll.attacker_steps, event.roll.target_steps) == (0, 0)
    assert (event.roll.hit_chance, event.amount) == (100, 3)
    assert event == shot(resolve(state, {"red-1": ADVANCE.evolve(update={"path": ()})}))


def test_seeded_variation_and_critical_are_replayable_and_independent_of_other_orders() -> None:
    observed = set()
    for seed in range(1, 33):
        combat = profile(
            seed=seed,
            brawler={
                "accuracy_per_step": 10,
                "damage_per_step": -1,
                "critical_chance": 100,
                "critical_bonus": 2,
                "variance": 1,
            },
        )
        state = opening(combat)
        counter = s.Order(path=((2, 1),), action="Attack", target="red-1")
        frame = resolve(state, {"blue-1": counter})
        event = shot(frame, "blue-1")
        roll = event.roll
        assert roll and roll.hit_chance == 100 and roll.critical and event.reason == "hit"
        assert roll.critical_roll is not None and 1 <= roll.critical_roll <= 100
        assert roll.variation in (-1, 0, 1)
        observed.add(roll.variation)
        assert event.amount == 3 - 1 + 2 + roll.variation
        assert frame.state.tanks["red-1"].hull == 6 - event.amount
        both = resolve(state, {"blue-1": counter, "red-1": ADVANCE.evolve(update={"path": ()})})
        assert shot(both, "blue-1") == event
        restored = s.State.model_validate_json(state.model_dump_json())
        replay = s.resolve_round(restored, dict(reversed(list(both.orders.items()))))
        assert replay.model_dump_json() == both.model_dump_json()
        assert s.Round.model_validate_json(both.model_dump_json()) == both
    assert observed == {-1, 0, 1}


@pytest.mark.parametrize(
    "bad",
    [{"melee_skill": 101}, {"evasion_per_step": -1}, {"critical_chance": -1}, {"variance": True}],
)
def test_profile_rejects_invalid_parameters(bad: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        profile(brawler=bad)


def test_keyed_golden_draw_and_public_preview() -> None:
    combat = profile(brawler={"critical_chance": 100, "critical_bonus": 1, "variance": 3})
    odds = rule_steel_combat.preview(
        combat,
        attacker="brawler",
        defender="brawler",
        distance=1,
        attacker_steps=1,
        target_steps=0,
        base_damage=3,
    )
    assert odds.hit_chance == 100
    assert "hit_roll" not in odds.model_dump()
    state = opening(combat)
    event = shot(resolve(state, {"red-1": ADVANCE}))
    assert event.roll
    assert (event.roll.hit_roll, event.roll.critical_roll, event.roll.variation) == (6, 48, 1)
    assert (event.roll.critical_bonus, event.amount) == (1, 5)
    assert "seed" not in event.model_dump_json()
    tuning = state.tuning
    board = s.board(tuning=tuning)
    assert isinstance(board["tuning"], dict)
    assert "seed" not in board["tuning"]["combat"]
    assert "17" not in tuning.brief(state.round_limit)
    assert s.State.model_validate_json(state.model_dump_json()) == state


def test_melee_band_is_explicit_and_movement_clamps_apply_last() -> None:
    base = profile(brawler={"ranged_skill": 0, "damage_per_step": -12})
    combat = base.evolve(update={"melee_distance": None, "min_chance": 9, "min_damage": 2})
    event = shot(resolve(opening(combat), {"red-1": ADVANCE}))
    assert event.roll and event.roll.skill == "ranged"
    assert (event.roll.hit_chance, event.roll.movement_damage, event.amount) == (9, -12, 2)
    bonus = profile(brawler={"damage_per_step": 8}).evolve(update={"max_damage": 4})
    assert shot(resolve(opening(bonus), {"red-1": ADVANCE})).amount == 4


def test_simultaneous_eliminations_use_one_snapshot() -> None:
    combat = profile(brawler={"reduction_per_step": 1})
    state = opening(combat)
    tanks = dict(state.tanks)
    for actor, unit in state.tanks.items():
        tanks[actor] = unit.evolve(update={"hull": 2 if actor.endswith("-1") else 0})
    frame = resolve(
        state.evolve(update={"tanks": tanks}),
        {"red-1": ADVANCE, "blue-1": s.Order(path=(), action="Attack", target="red-1")},
    )
    assert frame.state.winner == "draw" and frame.state.reason == "mutual_destruction"
    assert shot(frame, "blue-1").amount == 2
    assert shot(frame).amount == 3
    assert [e.kind for e in frame.events].count("destroyed") == 2


@pytest.mark.parametrize(
    "change",
    [
        {"version": "squad-combat.v2"},
        {"seed": False},
        {"seed": 2**256},
        {"min_damage": 5, "max_damage": 4},
        {"min_chance": 50, "max_chance": 40},
        {"melee_distance": 0},
        {"sniper": {"bonus": 20}},
    ],
)
def test_rejects_unknown_and_inconsistent_profiles(change: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        profile().evolve(update=change)


def test_replay_rejects_omitted_roll_or_inconsistent_damage() -> None:
    frame = resolve(opening(profile()), {"red-1": ADVANCE})
    for change in ({"roll": None}, {"amount": 0}):
        wire = frame.model_dump(mode="json")
        action = next(e for e in wire["events"] if e["kind"] == "shot")
        action.update(change)
        with pytest.raises(ValidationError):
            s.Round.model_validate(wire)
