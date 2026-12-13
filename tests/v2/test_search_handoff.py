"""Check which evidence a completed search match can pass to its successor."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import Mock

import pytest

from steel_onslaught.v2.pilots import LUNA_MODEL
from steel_onslaught.v2.transfer_runner import _digest

pytestmark = pytest.mark.integration
_EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "search-arena"
_INSTRUCTION = "Keep the two tanks close enough to share a fresh sighting."


@pytest.fixture
def handoff(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(_EXAMPLE)
    return importlib.import_module("handoff")


@pytest.fixture
def source(handoff: ModuleType) -> dict[str, Any]:
    case: dict[str, Any] = importlib.import_module("scenario").run_demo(
        24, 8, pilot_name=LUNA_MODEL
    )
    return case


@pytest.fixture
def provider(handoff: ModuleType, monkeypatch: pytest.MonkeyPatch) -> Mock:
    call = Mock(return_value=json.dumps({"instruction": _INSTRUCTION}))
    monkeypatch.setattr(handoff, "request_luna_json", call)
    return call


@pytest.mark.parametrize(("mentor", "recipient"), [("red", "blue"), ("blue", "red")])
def test_handoff_uses_only_the_mentor_seat(
    handoff: ModuleType, source: dict[str, Any], provider: Mock, mentor: str, recipient: str
) -> None:
    card = handoff.author_handoff(source, mentor, recipient)
    assert card["version"] == "search-arena-prompt-handoff.v1"
    assert card["sourceMatch"] == source["result"]["id"]
    assert card["sourceSeat"] == mentor and card["recipientSeat"] == recipient
    assert card["sourceResultSha256"] == _digest(source["result"])
    assert card["model"] == LUNA_MODEL and card["instruction"] == _INSTRUCTION
    provider.assert_called_once()
    debrief = json.loads(provider.call_args.args[0].split("\n", 1)[1])
    assert debrief["side"] == mentor
    assert debrief["publicFinal"]["winner"] == source["result"]["winner"]
    assert "starts" not in debrief["board"]
    assert not debrief["rounds"][0]["contactsAtLock"]
    for actual, view, turn in zip(
        debrief["rounds"], source["views"][mentor], source["result"]["rounds"], strict=True
    ):
        assert set(actual) == {"round", "own", "contactsAtLock", "scores", "ownChosenOrders"}
        assert actual["own"] == view["own"]
        assert actual["contactsAtLock"] == view["contacts"]
        assert actual["scores"] == view["scores"]
        assert set(actual["ownChosenOrders"]) == {
            tank for tank in turn["orders"] if tank.startswith(mentor + "-")
        }


@pytest.mark.parametrize(
    "bad_case",
    ["scripted", "incomplete", "invented contact", "wrong board", "wrong loadout", "false result"],
)
def test_ineligible_sources_refused_before_authorship(
    handoff: ModuleType, source: dict[str, Any], provider: Mock, bad_case: str
) -> None:
    if bad_case == "scripted":
        source["result"]["pilots"]["red"] = "scripted"
    elif bad_case == "incomplete":
        source["result"]["rounds"].pop()
        for views in source["views"].values():
            views.pop()
    elif bad_case == "invented contact":
        source["views"]["red"][0]["contacts"]["blue-2"] = {
            "status": "visible",
            "position": source["result"]["initial"]["tanks"]["blue-2"]["position"],
        }
    elif bad_case == "wrong board":
        source["result"]["board"]["walls"] = []
    elif bad_case == "wrong loadout":
        source["result"]["loadouts"]["red-1"] = "brawler"
    else:
        source["result"]["winner"] = "draw" if source["result"]["winner"] != "draw" else "red"
    for key in ("result", "views", "sensorViews"):
        source[key + "Sha256"] = _digest(source[key])
    with pytest.raises(ValueError):
        handoff.author_handoff(source, "red", "blue")
    provider.assert_not_called()


def test_legitimate_referee_round_with_hidden_attack_cannot_teach(
    handoff: ModuleType, provider: Mock
) -> None:
    scenario = importlib.import_module("scenario")
    projection = importlib.import_module("search_rules")

    def shoot_at_opening(view: dict[str, Any]) -> dict[str, str]:
        selections = {}
        for tank, routes in projection.legal_orders(view).items():
            if view["round"] == 1 and tank == "red-1":
                selections[tank] = next(
                    choice for choice in routes if choice.endswith("Attack blue-1")
                )
            else:
                selections[tank] = next(iter(routes))
        return selections

    open_game = scenario.run_demo(48, None, choose_order=shoot_at_opening, pilot_name=LUNA_MODEL)
    result = open_game["result"]
    case = scenario.replay_case(result["id"], 8, result, pilots=result["pilots"])
    assert result["rounds"][0]["orders"]["red-1"]["target"] == "blue-1"
    assert not case["views"]["red"][0]["contacts"]
    with pytest.raises(ValueError):
        handoff.author_handoff(case, "red", "blue")
    provider.assert_not_called()


@pytest.mark.parametrize("answer", [{"instruction": "hold " * 65 + "hold"}, {}, ["hold"]])
def test_only_a_bounded_instruction_can_be_inherited(
    handoff: ModuleType, source: dict[str, Any], provider: Mock, answer: object
) -> None:
    provider.return_value = json.dumps(answer)
    with pytest.raises(ValueError):
        handoff.author_handoff(source, "red", "blue")
    provider.assert_called_once()


@pytest.mark.parametrize(("mentor", "receives_prior"), [("red", False), ("blue", True)])
def test_only_the_previous_recipient_can_revise_its_tactics(
    handoff: ModuleType, source: dict[str, Any], provider: Mock, mentor: str, receives_prior: bool
) -> None:
    prior = handoff.author_handoff(source, "red", "blue")
    # Generate the next match's record with exactly the lineage the launcher attaches.
    source["result"]["id"] = "successor-game"
    source["result"]["handoff"] = prior
    source["resultSha256"] = _digest(source["result"])
    handoff.author_handoff(source, mentor, "red")
    debrief = json.loads(provider.call_args.args[0].split("\n", 1)[1])
    if receives_prior:
        assert debrief["priorTactics"] == _INSTRUCTION
    else:
        assert "priorTactics" not in debrief


@pytest.mark.parametrize("mentor", ["red", "blue"])
@pytest.mark.parametrize(
    ("field", "replacement"), [("instruction", "Abandon the relay."), ("model", "scripted")]
)
def test_invalid_nested_handoff_refused_before_either_seat_authors(
    handoff: ModuleType,
    source: dict[str, Any],
    provider: Mock,
    field: str,
    replacement: str,
    mentor: str,
) -> None:
    prior = handoff.author_handoff(source, "red", "blue")
    prior[field] = replacement
    source["result"]["id"] = "successor-game"
    source["result"]["handoff"] = prior
    source["resultSha256"] = _digest(source["result"])
    provider.reset_mock()
    with pytest.raises(ValueError):
        handoff.author_handoff(source, mentor, "red")
    provider.assert_not_called()
