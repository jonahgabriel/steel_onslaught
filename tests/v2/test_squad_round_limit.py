"""The match clock is part of the squad's immutable arena and its replay identity."""

import json

import pytest
from pydantic import TypeAdapter, ValidationError

from steel_onslaught.v2 import squad_experiment as trial
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow import OrderCommand, SquadWorkflow
from steel_onslaught.v2.squad_workflow.models import identity, observation_id

HOLD = rules.Order(path=(), action="Hold")


def command(match: SquadWorkflow, tank: str) -> OrderCommand:
    view = match.view()
    return OrderCommand(
        match_id=view["match_id"],
        round=view["round"],
        tank_id=tank,
        command_id=f"{view['round']}-{tank}",
        observation_id=view["observation_id"],
        order=HOLD,
    )


@pytest.mark.unit
def test_configured_clock_is_strict_and_part_of_board_prompt_and_observation_id() -> None:
    assert TypeAdapter(rules.RoundLimit).json_schema()["enum"] == [12, 24, 40]
    legacy = rules.initial_state(size=48)
    assert "round_limit" not in legacy.model_dump()
    assert (
        rules.initial_state(size=48, round_limit=12).model_dump_json() == legacy.model_dump_json()
    )
    extended = rules.initial_state(size=48, round_limit=24)
    assert observation_id("match", legacy) != observation_id("match", extended)
    assert rules.State.model_validate_json(extended.model_dump_json()) == extended
    for value in (True, 12.0, "24", 13, 25, 36, 40.0, 41):
        with pytest.raises(ValidationError):
            rules.State.model_validate({**legacy.model_dump(), "round_limit": value})
    with pytest.raises(ValidationError):
        rules.board(round_limit=13)
    with pytest.raises(ValidationError):
        legacy.evolve(update={"number": 13})
    with pytest.raises(ValidationError):
        extended.evolve(update={"winner": "draw", "reason": "round_limit_tie"})

    seen: list[str] = []

    def reply(prompt: str, _schema: dict[str, object]) -> str:
        seen.append(prompt)
        return "{}"

    for state in (legacy, extended, rules.initial_state(size=64, round_limit=40)):
        board = trial._battle_board(state)
        assert board["roundLimit"] == state.round_limit
        trial._select({"board": board}, {}, None, requester=reply)
        assert f"after round {state.round_limit} points then hull" in seen[-1]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("points", "hull", "winner", "reason"),
    [(2, 1, "red", "points"), (0, 1, "blue", "hull"), (0, 6, "draw", "tie")],
)
def test_extended_cap_preserves_tiebreak_order(
    points: int, hull: int, winner: str, reason: str
) -> None:
    initial = rules.initial_state(round_limit=24)
    tanks = dict(initial.tanks)
    tanks["red-1"] = tanks["red-1"].evolve(update={"hull": hull})
    state = initial.evolve(
        update={"tanks": tanks, "scores": {"red": points, "blue": 0}, "number": 12}
    )
    while not state.winner:
        result = rules.resolve_round(state, dict.fromkeys(state.living, HOLD))
        state = result.state
    assert (result.number, state.number, state.winner, state.reason) == (
        24,
        24,
        winner,
        f"round_limit_{reason}",
    )


@pytest.mark.unit
def test_relay_and_elimination_still_end_an_extended_match_early() -> None:
    initial = rules.initial_state(round_limit=24)
    tanks = dict(initial.tanks)
    tanks["red-1"] = tanks["red-1"].evolve(
        update={"position": min(rules.enemy_relay(initial, "red-1"))}
    )
    state = initial.evolve(update={"tanks": tanks, "number": 14, "scores": {"red": 2, "blue": 0}})
    victory = rules.resolve_round(state, dict.fromkeys(state.living, HOLD))
    assert (victory.number, victory.winner, victory.state.reason) == (14, "red", "enemy_relay")

    tanks["red-1"] = tanks["red-1"].evolve(update={"position": (1, 1)})
    tanks["blue-1"] = tanks["blue-1"].evolve(update={"position": (2, 1), "hull": 1})
    tanks["blue-2"] = tanks["blue-2"].evolve(update={"hull": 0})
    state = initial.evolve(update={"number": 14, "tanks": tanks})
    orders = {
        **dict.fromkeys(state.living, HOLD),
        "red-1": rules.Order(path=(), action="Attack", target="blue-1"),
    }
    victory = rules.resolve_round(state, orders)
    assert (victory.number, victory.winner, victory.state.reason) == (14, "red", "elimination")


@pytest.mark.integration
def test_extended_journal_recovers_partial_locks_across_original_cap_and_finishes() -> None:
    start = rules.initial_state(round_limit=24).evolve(update={"number": 12})
    match = SquadWorkflow.create("search.clock", start)
    for number in range(12, 25):
        for tank in rules.TANK_IDS:
            cmd = command(match, tank)
            assert match.submit(cmd).status == "accepted"
            if number == 12 and tank == "red-1":
                match = SquadWorkflow.restore(match.dump_journal())
                assert match.submit(cmd).status == "duplicate"
        assert match.view()["status"] == ("finished" if number == 24 else "playing")
    saved = match.dump_journal()
    restored = SquadWorkflow.restore(saved)
    assert restored.dump_journal() == saved
    assert restored.view() == match.view()
    assert [frame["number"] for frame in restored.view()["rounds"]] == list(range(12, 25))
    assert restored.view()["current"]["reason"] == "round_limit_tie"
    stale = command(restored, "red-1").model_copy(update={"command_id": "too-late"})
    assert restored.submit(stale).reason == "match_finished"


@pytest.mark.integration
def test_checksumming_a_changed_limit_cannot_reconfigure_an_ongoing_match() -> None:
    match = SquadWorkflow.create("search.limit-locked", rules.initial_state(round_limit=24))
    for tank in rules.TANK_IDS:
        assert match.submit(command(match, tank)).status == "accepted"
    journal = json.loads(match.dump_journal())
    resolution = journal["records"][-1]
    del resolution["payload"]["state"]["round_limit"]
    resolution["event_id"] = identity(
        resolution["kind"],
        journal["match_id"],
        resolution["payload"],
        tuple(resolution["caused_by"]),
    )
    with pytest.raises(ValueError, match="changed the round limit"):
        SquadWorkflow.restore(json.dumps(journal))
