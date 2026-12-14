"""Smoke card timing, pressure, replay wire fields and private forecasts."""

import pytest
from pydantic import ValidationError

from steel_onslaught.v2 import rules

pytestmark = pytest.mark.unit
HOLD = rules.Order(action="Hold", path=())
ATTACK = rules.Order(action="Attack", path=())
SMOKE = rules.Order(action="Smoke", path=())


def test_cardless_game_wire_and_legality() -> None:
    start = rules.start_state()
    round_ = rules.resolve_round(1, start, HOLD, ATTACK)
    assert "cards" not in rules.board()
    assert {"cards", "redSmoke", "blueSmoke"}.isdisjoint(start.model_dump())
    assert "smokeStops" not in round_.model_dump()
    with pytest.raises(ValueError, match="no Smoke card"):
        rules.validate_order(start, "red", SMOKE)
    with pytest.raises(ValidationError):
        rules.State.model_validate({**start.model_dump(), "blueSmoke": True})


@pytest.mark.parametrize("matchup", ["standard", "brawler-v-sniper", "sniper-v-brawler"])
@pytest.mark.parametrize("shooter", ["red", "blue"])
def test_smoke_stops_one_eligible_shot_and_expires(matchup: rules.Matchup, shooter: str) -> None:
    assert rules.board(cards="smoke")["cards"] == "smoke"
    gun = rules.weapon(matchup, shooter)
    state = rules.start_state(matchup, cards="smoke").model_copy(
        update={"red": (0, 0), "blue": (gun.minimum, 0)}
    )
    defended = "blue" if shooter == "red" else "red"
    orders = (ATTACK, SMOKE) if shooter == "red" else (SMOKE, ATTACK)
    result = rules.resolve_round(1, state, *orders)
    assert result.smokeStops and getattr(result.smokeStops, shooter)
    assert not getattr(result.smokeStops, defended)
    assert not result.hits.red and not result.hits.blue
    assert any("stopped by Smoke" in event for event in result.events)
    assert result.end.redHull == result.end.blueHull == 6
    following = rules.next_state(result.end)
    with pytest.raises(ValueError, match="no Smoke card"):
        rules.validate_order(following, defended, SMOKE)
    orders = (ATTACK, HOLD) if shooter == "red" else (HOLD, ATTACK)
    next_round = rules.resolve_round(2, following, *orders)
    assert getattr(next_round.hits, shooter)
    assert getattr(next_round.end, defended + "Hull") == 6 - gun.damage


def test_smoke_uses_actual_cell_and_movement_cost_and_relay_still_scores() -> None:
    initial = rules.start_state(cards="smoke").model_copy(update={"red": (4, 8), "blue": (3, 7)})
    route = rules.Order(path=((4, 7), (3, 7)), action="Smoke")
    forecast = rules.preview(1, initial, "red", route)
    assert forecast["end"] == [4, 7]
    assert (forecast["cost"], forecast["spent"]) == (2, 1)
    assert isinstance(forecast["forecast"], dict)
    assert forecast["forecast"]["redSmoke"] is False
    assert forecast["forecast"]["blueSmoke"] is True
    result = rules.resolve_round(1, initial, route, ATTACK)
    assert result.end.red == (4, 7)
    assert result.end.redPressure == 5
    assert result.end.redScore == 1
    assert result.smokeStops and result.smokeStops.blue
    assert rules.preview(1, initial, "blue", ATTACK)["canHit"] is True


@pytest.mark.parametrize(
    ("red", "blue", "reason"),
    [((4, 5), (7, 5), "wall at (5, 5)"), ((0, 0), (9, 0), "misses (range 1-3)")],
)
def test_ineffective_smoke_is_still_spent(red: rules.Cell, blue: rules.Cell, reason: str) -> None:
    initial = rules.start_state("brawler-v-sniper", cards="smoke").model_copy(
        update={"red": red, "blue": blue}
    )
    result = rules.resolve_round(1, initial, ATTACK, SMOKE)
    assert result.smokeStops is None
    assert result.end.blueSmoke is False
    assert any(reason in event for event in result.events)
    assert result.sight.blockers == rules.resolve_round(1, initial, ATTACK, HOLD).sight.blockers


def test_both_can_spend_smoke_without_shots() -> None:
    start = rules.start_state(cards="smoke")
    result = rules.resolve_round(1, start, SMOKE, SMOKE)
    assert result.end.redSmoke is result.end.blueSmoke is False
    assert "smokeStops" not in result.model_dump()
    assert sum("deploys Smoke" in event for event in result.events) == 2
