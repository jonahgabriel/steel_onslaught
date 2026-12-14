"""Compare captain and pilot delivery of the same offline decisions."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import arena
import draft
import human
import pytest
from controllers import collect_orders, recorded, scripted_orders

pytestmark = pytest.mark.unit


@pytest.fixture
def match():
    draw = draft.spec(20261213, True)
    kits = {"red": "Capacitor", "blue": "Plating"}
    _, state = arena.opening(draw, kits)
    return SimpleNamespace(
        state=state,
        draw=draw,
        kits=kits,
        observation_id="opening",
        locked={},
        prepared=arena.prepare(state, draw, kits, None),
    )


def test_replay_recorded_answers_at_both_granularities(match):
    _, views, menus = match.prepared
    labels = {
        side: human.scripted(match.state, match.draw, side, views[side], menus[side])
        for side in draft.SIDES
    }
    teams = {side: recorded(orders) for side, orders in labels.items()}
    pilots = {
        unit: recorded({unit: label})
        for orders in labels.values()
        for unit, label in orders.items()
    }
    assert collect_orders(match, teams) == scripted_orders(match) == labels
    assert collect_orders(match, pilots, per_pilot=True) == labels
    solo = scripted_orders(match, per_pilot=True)
    for side, choices in menus.items():
        assert set(solo[side]) == set(choices)
        assert all(solo[side][k] in choices[k] for k in choices)


def test_concurrent_pilots_receive_only_detached_private_views(match):
    hidden, views, menus = match.prepared
    pilots = match.state.living
    barrier = Barrier(len(pilots), timeout=5)
    seen = {}

    def choose(req):
        barrier.wait()
        assert set(req.menus) == {req.actor}
        assert set(req.allies) == set(menus[req.side])
        assert req.sight == views[req.side]
        assert req.kit == match.kits[req.side]
        if req.side == "blue":
            assert hidden and hidden[0] not in req.model_dump_json()
            assert match.kits["red"] not in req.model_dump_json()
        req.sight["contacts"].clear()
        req.allies.clear()
        seen[req.actor] = req.request_id
        return req.reply({req.actor: req.menus[req.actor][0]}).model_dump(mode="json")

    with ThreadPoolExecutor(max_workers=len(pilots)) as pool:
        controllers = dict.fromkeys(pilots, choose)
        first = collect_orders(match, controllers, per_pilot=True, pool=pool)
        ids = seen.copy()
        assert len(set(ids.values())) == len(pilots)
        assert collect_orders(match, controllers, per_pilot=True, pool=pool) == first
        assert seen == ids
    assert arena.prepare(match.state, match.draw, match.kits, None) == match.prepared


@pytest.mark.parametrize("problem", ["seat", "late", "id", "missing", "injected", "timeout"])
def test_reject_bad_reply_without_losing_an_accepted_team(match, problem):
    labels = scripted_orders(match)
    match.locked = {"red": labels["red"].copy()}

    def choose(req):
        assert req.side == "blue"
        answer = req.reply(labels["blue"]).model_dump(mode="json")
        if problem == "seat":
            answer["actor"] = "red"
        if problem == "late":
            answer["observation_id"] = "previous"
        if problem == "id":
            answer["request_id"] = "other"
        if problem == "missing":
            answer["orders"].pop("blue-1")
        if problem == "injected":
            req.menus["blue-5"] = ("new-option",)
            answer["orders"]["blue-5"] = "new-option"
        if problem == "timeout":
            raise TimeoutError("controller deadline")
        return answer

    with pytest.raises(TimeoutError if problem == "timeout" else ValueError):
        collect_orders(match, {"blue": choose})
    assert match.locked == {"red": labels["red"]}
    assert collect_orders(match, {"blue": recorded(labels["blue"])}) == labels


@pytest.mark.parametrize("transition", ["turn", "lock"])
def test_ignore_late_batch_if_match_advances_while_controllers_run(match, transition):
    labels = scripted_orders(match)

    def late(req):
        if transition == "turn":
            match.observation_id = "new"
        else:
            match.locked[req.side] = labels[req.side]
        return req.reply(labels[req.side])

    with pytest.raises(ValueError, match="advanced"):
        collect_orders(match, dict.fromkeys(draft.SIDES, late))
