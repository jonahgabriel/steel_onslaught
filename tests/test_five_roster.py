"""Offline checks for the optional five-pilot roster and unchanged two-pilot games."""

import json
from hashlib import sha256

import pytest

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import SquadTuning, Terrain

pytestmark = pytest.mark.unit
HOLD = rules.Order(path=(), action="Hold")


def orders(state: rules.State) -> dict[str, rules.Order]:
    return dict.fromkeys(state.living, HOLD)


def changed(state: rules.State, edits: dict[str, dict[str, object]]) -> rules.State:
    data = state.model_dump(mode="json")
    for tank, values in edits.items():
        data["tanks"][tank].update(values)
    return rules.State.model_validate(data)


# Captured with the unmodified Freight Exchange referee at 6e0645b, before 5v5.
# Pin board JSON, the exact opening wire state and two distinct first-round branches.
@pytest.mark.parametrize(
    ("size", "mirrored", "digest"),
    [
        (20, False, "ac363d0f8b504a3f570656f74db3b76b60a36bf97444e527f0fe21148d4462a5"),
        (20, True, "90855a158fb753630b8763c2e5be1a5edd2e76234c8b0e861be37a3529218842"),
        (21, False, "d4108b358ea3e1fb28e5831225291b60b1cb59c2f5a75efa18b6dbe6928e8612"),
        (21, True, "c040aa921c6707ce0628580685e89322b929b33c3dea1fc0de4d344a08be637a"),
        (48, False, "abcca8c896562d329fb9e834d41bbc466aefc21c5a097cd345749a752e4692bc"),
        (48, True, "df265c2304e7c2edc7545c19fc22d119a733f76ef65db86b4a0bf521dfaf545d"),
        (64, False, "bfc91df89367bec30f4f3ecb9bad2ec1c636a80a7c56699fc12a4d75aaaf84f7"),
        (64, True, "1fdeb43b6436d23157cf258918f4d4ed6075804002e7806fcf41a51fdbf1ba28"),
    ],
)
def test_two_pilot_wire_identity(size: int, mirrored: bool, digest: str) -> None:
    board = rules.board(size=size, mirrored=mirrored)
    state = rules.initial_state({"blue-2": "brawler"}, mirrored, size=size)
    assert state.tank_ids == state.living == rules.TANK_IDS
    assert "squadSize" not in board and "squad_size" not in state.model_dump()
    assert board == rules.board(size=size, mirrored=mirrored, squad_size=2)
    locked = orders(state)
    idle = rules.resolve_round(state, locked)
    x, y = state.tanks["red-2"].position
    locked["red-2"] = rules.Order(
        path=((x + (-1 if mirrored else 1), y),), action="Attack", target="blue-1"
    )
    active = rules.resolve_round(state, locked)
    wire = "\n".join(
        (
            json.dumps(board, sort_keys=True, separators=(",", ":")),
            state.model_dump_json(),
            idle.model_dump_json(),
            active.model_dump_json(),
        )
    )
    assert sha256(wire.encode()).hexdigest() == digest


@pytest.mark.parametrize("mirrored", [False, True])
def test_five_pilot_alignment_at_every_grid_size(mirrored: bool) -> None:
    for size in range(rules.MIN_SIZE, rules.MAX_SIZE + 1):
        full = rules.initial_state(size=size, mirrored=mirrored, squad_size=5)
        board = rules.board(size=size, mirrored=mirrored, squad_size=5)
        assert board["squadSize"] == 5
        assert board["starts"] == {k: t.position for k, t in full.tanks.items()}
        assert full.living == full.tank_ids == rules.tank_ids(5)
        assert len(full.living) == 10
        assert len({full.tanks[f"red-{i}"].position[1] for i in range(1, 6)}) == 5
        relays = rules.enemy_relay(full, "red-1") | rules.enemy_relay(full, "blue-1")
        assert not relays.intersection(t.position for t in full.tanks.values())
        # Only the 24-cell board's center start would overlap the standard relay.
        column = 2 if size == 24 else size // 8
        for i in range(1, 6):
            start = (column, (2 * i - 1) * size // 10)
            other = rules.rotate(start, size=size)
            assert full.tanks[f"red-{i}"].position == (other if mirrored else start)
            assert full.tanks[f"blue-{i}"].position == (start if mirrored else other)
        assert rules.State.model_validate_json(full.model_dump_json()) == full


def test_five_pilot_start_must_be_clear_of_walls() -> None:
    tuning = SquadTuning(terrain=Terrain(west_walls=((2, 2),)))
    with pytest.raises(ValueError, match="starting cells"):
        rules.initial_state(squad_size=5, tuning=tuning)
    with pytest.raises(ValueError, match="starting cells"):
        rules.board(squad_size=5, tuning=tuning)


@pytest.mark.parametrize(
    "event",
    [
        {"kind": "move", "tank_id": "red-5", "reason": "completed"},
        {"kind": "shot", "tank_id": "red-1", "target": "blue-5", "reason": "hit"},
        {"kind": "destroyed", "tank_id": "red-1", "reason": "hull_depleted"},
    ],
)
def test_recorded_events_must_match_the_acting_roster(event: dict[str, str]) -> None:
    state = rules.initial_state()
    record = rules.resolve_round(state, orders(state)).model_dump(mode="json")
    record["events"] = [event]
    with pytest.raises(ValueError):
        rules.Round.model_validate(record)


@pytest.mark.parametrize("n", [0, 1, 3, 4, 6, True, 5.0, "5"])
def test_bad_size(n: int) -> None:
    with pytest.raises(ValueError):
        rules.board(squad_size=n)
    with pytest.raises(ValueError):
        rules.initial_state(squad_size=n)


def test_full_roster_and_invalid_inputs() -> None:
    choices: dict[str, rules.Loadout] = dict.fromkeys(rules.tank_ids(5), "sniper")
    state = rules.initial_state(choices, squad_size=5)
    assert all(t.loadout == "sniper" for t in state.tanks.values())
    for extra in (True, False):
        wrong = choices.copy()
        data = state.model_dump(mode="json")
        locked = orders(state)
        if extra:
            wrong["red-6"] = "sniper"
            data["tanks"]["red-6"] = data["tanks"]["red-5"]
            locked["red-6"] = HOLD
        else:
            del wrong["red-5"], data["tanks"]["red-5"], locked["red-5"]
        with pytest.raises(ValueError):
            rules.initial_state(wrong, squad_size=5)
        with pytest.raises(ValueError):
            rules.State.model_validate(data)
        with pytest.raises(ValueError):
            rules.resolve_round(state, locked)
    with pytest.raises(ValueError):
        rules.initial_state(choices)
    with pytest.raises(ValueError):
        rules.Order(path=(), action="Attack", target="blue-6")
    shot = rules.Order(path=(), action="Attack", target="blue-5")
    for who, start in (
        ("red-1", rules.initial_state()),
        ("blue-4", state),
        ("red-5", changed(state, {"blue-5": {"hull": 0}})),
    ):
        with pytest.raises(ValueError, match="living enemy"):
            rules.resolve_round(start, orders(start) | {who: shot})
    saved = rules.resolve_round(rules.initial_state(), orders(rules.initial_state()))
    record = saved.model_dump(mode="json")
    record["orders"]["red-1"] = shot.model_dump(mode="json")
    with pytest.raises(ValueError):
        rules.Round.model_validate(record)


def test_ten_way_conflict_and_following() -> None:
    state = rules.initial_state(squad_size=5)
    state = changed(state, {k: {"position": [i, 1]} for i, k in enumerate(state.living)})
    moves = {k: rules.Order(path=((i + 1, 1),), action="Hold") for i, k in enumerate(state.living)}
    stuck = rules.resolve_round(state, moves | {"blue-5": HOLD})
    assert not any(stuck.paths.values())
    assert len(stuck.events) == 9 and all(e.reason == "occupied" for e in stuck.events)
    clear = rules.resolve_round(state, moves)
    assert all(clear.paths.values())
    assert clear.state.squad_size == 5
    assert rules.resolve_round(state, dict(reversed(moves.items()))) == clear
    assert rules.Round.model_validate_json(clear.model_dump_json()) == clear


def test_relay_and_contest_include_fifth_pilot() -> None:
    state = rules.initial_state(size=48, squad_size=5)
    a, b, c, *_ = sorted(rules.enemy_relay(state, "red-5"))
    state = changed(state, {"red-5": {"position": a}, "red-3": {"position": b}})
    scored = rules.resolve_round(state, orders(state))
    assert scored.state.scores == {"red": 1, "blue": 0}
    stopped = changed(state, {"blue-5": {"position": c}})
    denied = rules.resolve_round(stopped, orders(stopped))
    assert denied.state.scores == {"red": 0, "blue": 0}
    assert [(x.kind, x.team) for x in denied.events] == [("contested", "red")]


def test_surviving_fifth_units_and_elimination() -> None:
    base = rules.initial_state(squad_size=5)
    state = changed(
        base,
        {
            **{k: {"hull": 0} for k in base.living if not k.endswith("-5")},
            "red-5": {"position": [5, 1], "hull": 3},
            "blue-5": {"position": [6, 1], "hull": 3},
        },
    )
    assert state.living == ("red-5", "blue-5")
    assert rules.resolve_round(state, orders(state)).winner is None
    attack = rules.Order(path=(), action="Attack", target="blue-5")
    single = rules.resolve_round(state, {"red-5": attack, "blue-5": HOLD})
    assert (single.winner, single.state.reason) == ("red", "elimination")
    assert single.state.living == ("red-5",)
    both = rules.resolve_round(
        state, {"red-5": attack, "blue-5": rules.Order(path=(), action="Attack", target="red-5")}
    )
    assert (both.winner, both.state.reason) == ("draw", "mutual_destruction")
    assert rules.Round.model_validate_json(both.model_dump_json()) == both


def test_hull_tiebreak_counts_the_last_tank() -> None:
    state = rules.initial_state(squad_size=5, round_limit=24)
    state = changed(state, {"red-5": {"hull": 5}}).evolve(update={"number": 24})
    result = rules.resolve_round(state, orders(state))
    assert (result.winner, result.state.reason) == ("blue", "round_limit_hull")
