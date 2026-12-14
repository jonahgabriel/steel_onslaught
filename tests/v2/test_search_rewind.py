"""Replaying a revised command uses the match contract and the original journal."""

import importlib
import json
from pathlib import Path
from typing import Any

import pytest

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow import SquadWorkflow

pytestmark = pytest.mark.integration
type Json = dict[str, Any]


def hold(view: Json) -> dict[str, str]:
    return {
        k: f"{unit['position'][0]},{unit['position'][1]} Hold"
        for k, unit in view["observation"]["own"].items()
        if unit["hull"]
    }


@pytest.mark.parametrize("window,eligible", [(0, []), (1, [3]), (2, [2, 3]), (3, [1, 2, 3])])
def test_rewind_window_and_branch_restore(
    window: int, eligible: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "examples/search-arena"))
    gateway = importlib.import_module("serve")
    match = gateway.HumanMatch(24, 4, 12, window)
    openings = []
    for n in range(1, 4):
        opening = match.player_view()
        openings.append(opening["observation"])
        view = match.submit({"round": n, "choices": hold(opening)})
    before = match.workflow.dump_journal()
    prior = match.workflow.view()
    if window == 0:
        assert "undo" not in view
        with pytest.raises(gateway.RequestError):
            match.rewind({"head": "no-head", "round": 3, "choice": "0,0 Hold"})
        assert before == match.workflow.dump_journal()
        return
    assert [item["round"] for item in view["undo"]["available"]] == eligible
    item = view["undo"]["available"][0]
    n = item["round"]
    assert item["contacts"] == openings[n - 1]["contacts"]
    request = {"head": view["undo"]["head"], "round": n, "choice": item["options"][0]}
    for bad in (
        {"round": n - 1},
        {"head": "other-head"},
        {"choice": item["original"]},
        {"choice": "0,0 Attack unseen"},
    ):
        with pytest.raises(gateway.RequestError):
            match.rewind({**request, **bad})
        assert match.workflow.dump_journal() == before
    revised = match.rewind(request)
    revision = match.workflow.view()
    assert revised["undo"]["spent"] and not revised["undo"]["available"]
    assert revised["round"] == n + 1 and revision["rounds"][:-1] == prior["rounds"][: n - 1]
    assert revision["rewind"]["discarded"] == prior["rounds"][n - 1 :]
    original = prior["rounds"][n - 1]
    changed = revision["rounds"][-1]
    assert changed["orders"]["red-2"] != original["orders"]["red-2"] and all(
        o == changed["orders"][k] for k, o in original["orders"].items() if k != "red-2"
    )
    starting = (
        match.initial if n == 1 else rules.State.model_validate(prior["rounds"][n - 2]["state"])
    )
    resolved = rules.resolve_round(
        starting, {k: rules.Order.model_validate(o) for k, o in changed["orders"].items()}
    )
    assert resolved.model_dump(mode="json") == changed
    restored = SquadWorkflow.restore(match.workflow.dump_journal())
    assert restored.view() == revision
    with pytest.raises(ValueError, match="unavailable"):
        restored.redo(
            n, rules.Order.model_validate(original["orders"]["red-2"]), revision["rewindHead"]
        )
    tampered = json.loads(match.workflow.dump_journal())
    tampered["rewind_window_rounds"] = 0
    with pytest.raises(ValueError, match="outside"):
        SquadWorkflow.restore(json.dumps(tampered))
    raw_before = json.loads(before)["records"]
    assert json.loads(match.workflow.dump_journal())["records"][: len(raw_before)] == raw_before
    assert match.rewind(request) == revised
    with pytest.raises(gateway.RequestError):
        match.rewind({**request, "round": n + 1})
    with pytest.raises(gateway.RequestError):
        match.submit({"round": revised["round"], "choices": hold(revised)})
    while not revised["finished"]:
        revised = match.submit(
            {"round": revised["round"], "branch": revised["branch"], "choices": hold(revised)}
        )
    assert match.replay["result"]["rewind"] == revision["rewind"]
    assert match.replay["result"]["rounds"][n - 1] == changed


def test_terminal_round_can_be_reopened_without_recharging(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "examples/search-arena"))
    gateway = importlib.import_module("serve")
    monkeypatch.setattr(gateway, "choose", lambda obs: hold({"observation": obs}))
    match = gateway.HumanMatch(48, 4, 12, 2)
    view = match.player_view()
    while not view["finished"]:
        view = match.submit({"round": view["round"], "choices": hold(view)})
    old = match.replay["result"]
    assert old["rewindWindowRounds"] == 2 and "rewind" not in old
    item = view["undo"]["available"][0]
    n = item["round"]
    assert n < old["rounds"][-1]["number"]
    reopened = match.rewind(
        {"round": n, "head": view["undo"]["head"], "choice": item["options"][0]}
    )
    assert not reopened["finished"] and reopened["undo"]["spent"] and match.replay is None
    assert match.workflow.view()["rewind"]["discarded"][-1] == old["rounds"][-1]
