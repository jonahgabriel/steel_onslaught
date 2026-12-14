"""Card availability travels with the saved mode, the seat's observation and its order schema."""

import json
from pathlib import Path

import pytest

from steel_onslaught.match.composition import build_event_factory
from steel_onslaught.v2 import pilots, rules
from steel_onslaught.v2.store import MatchStore

pytestmark = pytest.mark.integration


def test_smoke_choices_are_per_seat_and_consumed_in_the_saved_observation(tmp_path: Path) -> None:
    path = tmp_path / "relay.sqlite3"
    store = MatchStore(path, event_factory=build_event_factory())
    baseline = store.create("human")
    match = store.create("human", "brawler-v-sniper", "siding", "blue", "smoke")
    assert {row["id"]: row["cards"] for row in store.list_matches()} == {
        baseline: "none",
        match: "smoke",
    }
    base_state = rules.State.model_validate(store.view(baseline)["current"])
    initial = rules.State.model_validate(store.view(match)["current"])
    base_choices = pilots._legal_choices(base_state, "red")
    assert not any(label.startswith("Smoke ") for label in base_choices)
    assert "Smoke" not in pilots._luna_prompt(1, base_state, "red", base_choices)
    choices = pilots._legal_choices(initial, "red")
    for label, choice in choices.items():
        rules.validate_order(initial, "red", choice)
        if choice.action == "Hold":
            assert choices[label.replace("Hold ", "Smoke ")].path == choice.path
    store.lock(match, "red", 1, "red-card", choices["Smoke STAY"])
    # The private lock alone keeps both availability flags at their planning values.
    assert store.view(match)["current"]["redSmoke"] is True
    store = MatchStore(path, event_factory=build_event_factory())
    store.lock(match, "blue", 1, "blue-held", rules.Order(path=(), action="Hold"))
    view = store.view(match)
    current = rules.State.model_validate(view["current"])
    assert current.redSmoke is False and current.blueSmoke is True
    assert view["rounds"][0]["orders"]["red"]["action"] == "Smoke"
    for seat, held in (("red", False), ("blue", True)):
        choices = pilots._legal_choices(current, seat)
        prompt = pilots._luna_prompt(2, current, seat, choices)
        observation = json.loads(prompt.splitlines()[-1])
        assert observation["board"] == view["board"]
        assert observation["state"] == current.model_dump(mode="json")
        assert ("Smoke STAY" in choices) is held
        assert all(("smokeChoice" in row) is held for row in observation["routes"])


@pytest.mark.parametrize("opening", ["red", "blue"])
def test_scripted_pilot_can_cover_its_scoring_move_with_smoke(opening: rules.Seat) -> None:
    state = rules.start_state(opening=opening, cards="smoke")
    for number in range(1, 4):
        red = pilots.scripted_order(number, state, "red")
        blue = pilots.scripted_order(number, state, "blue")
        outcome = rules.resolve_round(number, state, red, blue)
        if number == 3:
            receiving_seat = "blue" if opening == "red" else "red"
            card = blue if receiving_seat == "blue" else red
            assert card.path and card.action == "Smoke"
            assert outcome.smokeStops and getattr(outcome.smokeStops, opening)
            assert getattr(outcome.end, f"{receiving_seat}Hull") == getattr(
                state, f"{receiving_seat}Hull"
            )
            assert (
                getattr(outcome.end, f"{receiving_seat}Score")
                == getattr(state, f"{receiving_seat}Score") + 1
            )
            assert not getattr(outcome.end, f"{receiving_seat}Smoke")
        state = rules.next_state(outcome.end)
