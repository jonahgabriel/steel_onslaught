"""Offline tests using the available five-arena rules."""

import copy
import json

import arena
import draft
import pytest
from score_fork import evaluate


def _game():
    draw = draft.spec(47, True)
    kits = {"red": "Radar", "blue": "Radar"}
    board, state = arena.opening(draw, kits)
    game = dict(draw=draw, kits=kits, board=board, initial=state.model_dump(mode="json"), rounds=[])
    frame = None
    for _ in range(3):
        prep = arena.prepare(state, draw, kits, frame)
        locks = {
            s: {
                k: next(label for label in m if label.startswith("Wait "))
                for k, m in prep[2][s].items()
            }
            for s in draft.SIDES
        }
        state, frame = arena.advance(state, draw, kits, prep, locks)
        game["rounds"].append(frame)
    return game, locks


def test_no_change_and_no_future_dependency():
    game, locks = _game()
    original = copy.deepcopy(game)
    score = evaluate(game, 2, "blue", locks["blue"])
    assert game == original
    assert score["candidate"] == score["recorded"]
    assert score["changed_units"] == []
    proxy = score["rollout"]
    assert proxy["candidate"] == proxy["recorded"]
    assert 2 < proxy["candidate"]["turn"] <= game["board"]["roundLimit"]
    game["rounds"][-1] = {"invalid": True}
    assert evaluate(game, 2, "blue", locks["blue"]) == json.loads(json.dumps(score))


def test_rebuild_and_reject():
    game, locks = _game()
    for answer in ({}, locks["blue"], locks["red"] | {"red-2": "invented"}):
        with pytest.raises(ValueError):
            evaluate(game, 1, "red", answer, rollout=False)
    for turn in (0, -1, 4, True):
        with pytest.raises(ValueError):
            evaluate(game, turn, "red", locks["red"])
    game["rounds"][1]["events"].append({"kind": "invented"})
    with pytest.raises(ValueError, match="differs from replay"):
        evaluate(game, 2, "red", locks["red"])
    game["rounds"][0]["after"]["scores"]["red"] = 2
    with pytest.raises(ValueError, match="Broken chain"):
        evaluate(game, 2, "red", locks["red"])


def test_alternate_order():
    game, locks = _game()
    draw, kits = game["draw"], game["kits"]
    state = arena.rules.State.model_validate(game["initial"])
    prepared = arena.prepare(state, draw, kits, None)
    answers = locks["red"].copy()
    answers["red-1"] = next(
        label for label in prepared[2]["red"]["red-1"] if not label.startswith("Wait ")
    )
    result = evaluate(game, 1, "red", answers, rollout=False)
    assert result["changed_units"] == ["red-1"]
    assert "rollout" not in result
    assert result["recorded"]["hull_swing"] == 0
    assert result["recorded"]["score_swing"] == 0
