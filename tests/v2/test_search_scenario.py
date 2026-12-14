"""Check that every exported planning frame matches what its pilot was actually given."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any

import pytest

from steel_onslaught.v2.transfer_runner import _digest

pytestmark = pytest.mark.integration
_EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "search-arena"


@pytest.mark.parametrize(
    ("size", "sight", "variant"), [(24, 8, "small-search"), (48, None, "large-open")]
)
def test_scripted_replay_preserves_each_real_pilot_view(
    monkeypatch: pytest.MonkeyPatch, size: int, sight: int | None, variant: str
) -> None:
    monkeypatch.syspath_prepend(_EXAMPLE)
    scenario = importlib.import_module("scenario")
    witnessed: dict[str, list[dict[str, Any]]] = {"red": [], "blue": []}

    def decide(view: dict[str, Any]) -> dict[str, str]:
        witnessed[view["seat"]].append(view)
        orders = scenario.choose(view)
        assert isinstance(orders, dict)
        return orders

    case = scenario.run_demo(size, sight, choose_order=decide, pilot_name="test pilot")
    result = case["result"]
    assert case["views"] == witnessed
    assert result["winner"] == result["rounds"][-1]["state"]["winner"]
    assert result["pilots"] == {"red": "test pilot", "blue": "test pilot"}
    assert result["variant"] == variant
    assert result["board"]["roundLimit"] == 12
    for key in ("result", "views", "sensorViews"):
        assert case[f"{key}Sha256"] == _digest(case[key])
    for seat, views in witnessed.items():
        assert len(views) == len(result["rounds"])
        assert bool(views[0]["contacts"]) == (sight is None)
        assert not case["sensorViews"][seat][0]["contacts"]


@pytest.mark.parametrize("round_limit", [12, 24])
def test_search_match_ends_on_advertised_round(
    monkeypatch: pytest.MonkeyPatch, round_limit: int
) -> None:
    monkeypatch.syspath_prepend(_EXAMPLE)
    scenario = importlib.import_module("scenario")
    projection = importlib.import_module("search_rules")

    def hold(view: dict[str, Any]) -> dict[str, str]:
        orders = {}
        for tank, unit in view["own"].items():
            x, y = unit["position"]
            orders[tank] = f"{x},{y} Hold"
        return orders

    case = scenario.run_demo(48, 8, round_limit=round_limit, choose_order=hold)
    result = case["result"]
    assert result["board"]["roundLimit"] == len(result["rounds"]) == round_limit
    assert result["reason"].startswith("round_limit_")
    for views in case["views"].values():
        assert len(views) == round_limit
        last = views[-1]
        assert last["round"] == round_limit
        prompt, _ = projection.model_prompt(last)
        assert json.loads(prompt.rsplit("\n", 1)[1])["board"]["roundLimit"] == round_limit
