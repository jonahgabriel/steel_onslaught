"""Five-pilot Rules Lab checks. No pilot requests, stored calls or network required."""

import json
from collections import Counter
from copy import deepcopy

import arena
import draft
import pytest

from steel_onslaught.v2 import squad_rules as rules

pytestmark = pytest.mark.unit


def role(draw, side, title):
    units = draw["teams"][side]["units"]
    (tank,) = (k for k, v in units.items() if v["role"] == title)
    return tank


def scenario(veil=True, kit="Plating"):
    # Isolate the units under test on an empty edge. Retain all ten pilots.
    draw = draft.spec(20261214, veil)
    kits = {"red": kit, "blue": "Plating"}
    _, state = arena.opening(draw, kits)
    data = state.model_dump(mode="json")
    for k, tank in data["tanks"].items():
        tank["position"] = [0 if k.startswith("red") else state.size - 1, 38 + int(k[-1])]
    return draw, kits, rules.State.model_validate(data)


def arrange(state, positions, pressure=None):
    data = state.model_dump(mode="json")
    for k, cell in positions.items():
        data["tanks"][k]["position"] = cell
    for k, value in (pressure or {}).items():
        data["tanks"][k]["pressure"] = value
    return rules.State.model_validate(data)


def wait(prepared):
    return {
        side: {
            k: next(label for label in menu if label.startswith("Wait "))
            for k, menu in team.items()
        }
        for side, team in prepared[2].items()
    }


def targets(prepared, side):
    return {
        o.target
        for menu in prepared[2][side].values()
        for o in menu.values()
        if o.action == "Attack"
    }


def lock_shot(prepared, answers, actor, target):
    side = rules.team_of(actor)
    answers[side][actor] = next(
        label
        for label, order in prepared[2][side][actor].items()
        if order.target == target and not order.path
    )


def briefing(state, draw, kits, side, prepared):
    hidden, views, menus = prepared
    return arena.brief(state, draw, kits, side, views[side], hidden, menus[side])


@pytest.mark.parametrize("seed", draft.CFG["seeds"])
def test_paired_draw_only_changes_opposing_hunter_cloak(seed):
    plain, veil = (draft.spec(seed, active) for active in (False, True))
    assert plain == draft.spec(seed, False)
    assert veil == draft.spec(seed, True)
    tested = plain["tested"]
    rival = draft.other(tested)
    hunter = role(veil, rival, "Hunter")
    assert [k for k in rules.tank_ids(5) if arena.unit(veil, k)["cloak"]] == [hunter]
    normalized = deepcopy(veil["teams"])
    normalized[rival]["units"][hunter]["cloak"] = False
    assert normalized == plain["teams"]
    text, contract = draft.shop(veil, tested)
    baseline, same_contract = draft.shop(plain, tested)
    assert contract == same_contract
    assert text.replace(' Cloak"', ' standard"') == baseline
    assert set(contract["properties"]["kit"]["enum"]) == set(draft.CFG["kits"])
    kits = dict.fromkeys(draft.SIDES, "Plating")
    board, state = arena.opening(veil, kits)
    assert (board, state) == arena.opening(plain, kits)
    assert board["size"] == state.size == draft.CFG["size"] == 48
    assert board["roundLimit"] == state.round_limit == draft.CFG["roundLimit"]
    assert board["scoreTarget"] == state.tuning.score_target == draft.CFG["target"]
    assert state.living == rules.tank_ids(5)
    assert board["starts"] == {k: list(t.position) for k, t in state.tanks.items()}
    for title in draft.CFG["roles"]:
        red = role(veil, "red", title)
        blue = role(veil, "blue", title)
        assert (
            rules.rotate(state.tanks[red].position, size=state.size) == state.tanks[blue].position
        )
    for k, t in state.tanks.items():
        expected = rules.stats_for(state, k).max_hull
        if arena.unit(veil, k)["role"] == "Scout":
            expected -= draft.CFG["scoutCost"]
        assert t.hull == expected
        assert t.loadout == arena.unit(veil, k)["loadout"]
    _, unplated = arena.opening(veil, dict.fromkeys(draft.SIDES, "Radar"))
    assert all(
        t.hull - unplated.tanks[k].hull == draft.CFG["armor"] for k, t in state.tanks.items()
    )


def test_shop_jobs_have_balanced_seats_and_no_duplicate_calls():
    jobs = list(draft.jobs())
    assert len({(d["id"], side) for d, side in jobs}) == len(jobs)
    for seed in draft.CFG["seeds"]:
        expected = (
            set(draft.SIDES)
            if seed in draft.CFG["matchSeeds"]
            else {draft.spec(seed, False)["tested"]}
        )
        assert {(s, d["veil"]) for d, s in jobs if d["seed"] == seed} == {
            (s, flag) for s in expected for flag in (False, True)
        }
    counts = Counter(s for d, s in jobs if d["tested"] == s)
    assert counts["red"] == counts["blue"]


@pytest.mark.parametrize("seed,flag", [(-1, True), (2**32, False), (False, True), (0, 0)])
def test_seed_and_veil_are_strict(seed, flag):
    with pytest.raises(ValueError):
        draft.spec(seed, flag)


def test_concealment_ends_at_break_range():
    draw, kits, state = scenario()
    ally = role(draw, "red", "Brawler")
    hunter = role(draw, "blue", "Hunter")
    for extra in (0, 1):
        d = draft.CFG["breakRange"] + extra
        st = arrange(state, {ally: (2, 2), hunter: (2 + d, 2)})
        p = arena.prepare(st, draw, kits, None)
        assert (hunter in p[1]["red"]["contacts"]) == (extra == 0)
        assert (hunter in targets(p, "red")) == (extra == 0)


def test_attack_reveals_for_one_round_then_memory_is_not_a_target():
    draw, kits, state = scenario()
    ally = role(draw, "red", "Brawler")
    hunter = role(draw, "blue", "Hunter")
    state = arrange(state, {ally: (2, 2), hunter: (5, 2)})
    p = arena.prepare(state, draw, kits, None)
    assert hunter in p[0] and hunter not in targets(p, "red")
    answers = wait(p)
    lock_shot(p, answers, hunter, ally)
    state, frame = arena.advance(state, draw, kits, p, answers)
    assert any(e["kind"] == "shot" and e["tank_id"] == hunter for e in frame["events"])
    p = arena.prepare(state, draw, kits, frame)
    assert hunter not in p[0] and hunter in targets(p, "red")
    assert p[1]["red"]["contacts"][hunter]["position"] == [5, 2]
    state, frame = arena.advance(state, draw, kits, p, wait(p))
    p = arena.prepare(state, draw, kits, frame)
    assert hunter in p[0] and hunter not in targets(p, "red")
    assert p[1]["red"]["memory"] == {hunter: {"position": [5, 2], "round": 2}}
    moved = arrange(state, {hunter: (6, 2)})
    other = arena.prepare(moved, draw, kits, frame)
    assert briefing(moved, draw, kits, "red", other) == briefing(state, draw, kits, "red", p)
    close = arrange(state, {hunter: (4, 2)})
    revealed = arena.prepare(close, draw, kits, frame)
    assert not revealed[1]["red"]["memory"] and hunter in targets(revealed, "red")


def test_hidden_occupant_does_not_change_menu_or_brief_even_on_a_route():
    draw, kits, state = scenario()
    ally = role(draw, "red", "Brawler")
    hunter = role(draw, "blue", "Hunter")
    state = arrange(state, {ally: (3, 3)})
    p = arena.prepare(state, draw, kits, None)
    end = next(
        order.path[-1]
        for order in p[2]["red"][ally].values()
        if order.path and arena.dist(order.path[-1], (3, 3)) > draft.CFG["breakRange"]
    )
    shifted = arrange(state, {hunter: end})
    q = arena.prepare(shifted, draw, kits, None)
    assert q[1]["red"] == p[1]["red"]
    assert q[2]["red"] == p[2]["red"]
    assert briefing(shifted, draw, kits, "red", q) == briefing(state, draw, kits, "red", p)
    msg, _ = briefing(shifted, draw, kits, "red", q)
    public = json.loads(msg.splitlines()[-1])
    assert not public["contacts"] and not public["lastSeen"]
    assert hunter not in json.dumps(public)


@pytest.mark.parametrize("veil", [False, True])
def test_radar_sees_through_wall_but_does_not_enable_blocked_shot(veil):
    draw, kits, state = scenario(veil=veil)
    keeper = role(draw, "red", "Keeper")
    hunter = role(draw, "blue", "Hunter")
    # Wall spans x 12..13 on this row. Exactly enough pressure for a stationary attack.
    state = arrange(
        state,
        {keeper: (10, 12), hunter: (18, 12)},
        {keeper: rules.stats_for(state, keeper).attack_cost},
    )
    assert rules.shot_blocker(state, (10, 12), (18, 12))
    assert hunter not in arena.prepare(state, draw, kits, None)[1]["red"]["contacts"]
    radar = kits | {"red": "Radar"}
    p = arena.prepare(state, draw, radar, None)
    assert p[1]["red"]["radar"] == [hunter]
    assert hunter not in targets(p, "red")
    msg, _ = briefing(state, draw, radar, "red", p)
    assert json.loads(msg.splitlines()[-1])["contacts"][hunter]["source"] == "Radar"
    far = arrange(state, {hunter: (19, 12)})
    assert hunter not in arena.prepare(far, draw, radar, None)[1]["red"]["contacts"]
    clear = arrange(state, {keeper: (10, 10), hunter: (18, 10)})
    assert hunter in targets(arena.prepare(clear, draw, radar, None), "red")


def test_scout_extends_shared_sight_not_attack_range():
    draw, kits, state = scenario(veil=False)
    enemy = role(draw, "blue", "Hunter")
    for title, extra in [("Scout", draft.CFG["scoutExtra"]), ("Brawler", 0)]:
        ally = role(draw, "red", title)
        for offset in (0, 1):
            d = draft.CFG["sight"] + extra + offset
            s = arrange(state, {ally: (2, 2), enemy: (2 + d, 2)})
            p = arena.prepare(s, draw, kits, None)
            assert (enemy in p[1]["red"]["contacts"]) == (offset == 0)
            assert enemy not in targets(p, "red")


@pytest.mark.parametrize(
    "kit,fire,extra",
    [("Plating", False, 0), ("Plating", False, 1), ("Plating", True, 0), ("Capacitor", False, 0)],
)
def test_support_and_capacitor_require_eligible_source_and_apply_only_to_capacity(kit, fire, extra):
    draw, kits, state = scenario(veil=False, kit=kit)
    ally = role(draw, "red", "Brawler")
    support = role(draw, "red", "Support")
    enemy = role(draw, "blue", "Hunter")
    d = draft.CFG["supportRadius"] + extra
    state = arrange(state, {support: (3, 3), ally: (3, 3 + d), enemy: (8, 3)}, {ally: 0})
    p = arena.prepare(state, draw, kits, None)
    answers = wait(p)
    if fire:
        lock_shot(p, answers, support, enemy)
    after, frame = arena.advance(state, draw, kits, p, answers)
    bonus = draft.CFG["supportRegen"] if not fire and not extra else 0
    cap = draft.CFG["capacitor"] if kit == "Capacitor" else 0
    assert after.tanks[ally].pressure == min(
        state.tuning.max_pressure, state.tuning.regeneration + bonus + cap
    )
    gifted = [e for e in frame["events"] if e["kind"] == "support"]
    assert [(e["tank_id"], e["target"], e["amount"]) for e in gifted] == (
        [(support, ally, bonus)] if bonus else []
    )
    assert all(t.pressure <= state.tuning.max_pressure for t in after.tanks.values())


def test_invalid_locks_and_target_outside_view_are_rejected():
    draw, kits, state = scenario()
    hunter = role(draw, "blue", "Hunter")
    ally = role(draw, "red", "Brawler")
    state = arrange(state, {ally: (3, 3), hunter: (6, 3)})
    p = arena.prepare(state, draw, kits, None)
    answers = wait(p)
    for invalid in [
        None,
        list(draft.SIDES),
        {"red": answers["red"]},
        answers | {"red": {}},
        answers | {"red": list(answers["red"])},
        answers | {"red": answers["red"] | {ally: []}},
        answers | {"red": answers["red"] | {ally: {}}},
        answers | {"red": answers["red"] | {ally: None}},
        answers | {"red": answers["red"] | {ally: 9}},
        answers | {"red": answers["red"] | {"red-6": "Wait 1,1"}},
        answers | {"red": answers["red"] | {ally: "Teleport 8,8"}},
        answers | {"red": answers["red"] | {ally: answers["blue"][hunter]}},
    ]:
        with pytest.raises(ValueError):
            arena.advance(state, draw, kits, p, invalid)
    forged = "Aim 3,3 hit " + hunter
    p[2]["red"][ally][forged] = rules.Order(path=(), action="Attack", target=hunter)
    answers["red"][ally] = forged
    with pytest.raises(ValueError, match="pilot view"):
        arena.advance(state, draw, kits, p, answers)


def test_prepared_contacts_and_even_legal_substituted_paths_are_checked():
    draw, kits, state = scenario()
    hunter = role(draw, "blue", "Hunter")
    ally = role(draw, "red", "Brawler")
    state = arrange(state, {ally: (3, 3), hunter: (6, 3)})
    p = arena.prepare(state, draw, kits, None)
    answers = wait(p)
    replacement = rules.Order(path=((4, 3),), action="Hold")
    rules.validate_order(state, ally, replacement)
    p[2]["red"][ally][answers["red"][ally]] = replacement
    with pytest.raises(ValueError, match="Prepared menu"):
        arena.advance(state, draw, kits, p, answers)
    p = arena.prepare(state, draw, kits, None)
    p[1]["red"] = arena.view(state, draw, kits, "red", [])
    p[2]["red"] = arena.options(state, draw, "red", p[1]["red"])
    lock_shot(p, answers, ally, hunter)
    with pytest.raises(ValueError, match="Prepared view"):
        arena.advance(state, draw, kits, p, answers)
    p[0].clear()
    with pytest.raises(ValueError, match="cloak"):
        arena.advance(state, draw, kits, p, answers)


def test_offline_play_missing_delegation_cannot_fall_back_to_simulated_choices(monkeypatch):
    import matches
    import pilot

    def reject_dispatch(*args, **kwargs):
        pytest.fail("Offline reconstruction attempted to start a process")

    monkeypatch.setattr(pilot.subprocess, "run", reject_dispatch)
    monkeypatch.setattr(pilot, "ROOT", draft.ROOT / "absent-test-receipts")
    draw = draft.spec(draft.CFG["matchSeeds"][0], True)
    with pytest.raises(FileNotFoundError):
        matches.run([draw], live=False, workers=1)
    draw, kits, state = scenario()
    p = arena.prepare(state, draw, kits, None)
    text, schema = briefing(state, draw, kits, "red", p)
    with pytest.raises(FileNotFoundError):
        pilot.request(draw["id"], "round-01-red", text, schema, live=False)


@pytest.mark.parametrize("seed", draft.CFG["matchSeeds"])
@pytest.mark.parametrize("veil", [False, True])
def test_offline_chain_never_creates_new_or_dead_pilots(seed, veil):
    draw = draft.spec(seed, veil)
    kits = {draw["tested"]: "Radar", draft.other(draw["tested"]): "Plating"}
    _, state = arena.opening(draw, kits)
    frame = None
    for _ in range(state.round_limit):
        p = arena.prepare(state, draw, kits, frame)
        answers = wait(p)
        for side in draft.SIDES:
            living = {k for k in state.living if rules.team_of(k) == side}
            assert set(p[2][side]) == living
            assert targets(p, side) <= set(p[1][side]["contacts"]) <= set(state.living) - living
            msg, schema = briefing(state, draw, kits, side, p)
            public = json.loads(msg.splitlines()[-1])
            assert set(public["own"]) == set(public["choices"]) == set(schema["required"]) == living
            for k, menu in p[2][side].items():
                assert list(menu) == schema["properties"][k]["enum"]
                for order in menu.values():
                    rules.validate_order(state, k, order)
                answers[side][k] = min(
                    menu,
                    key=lambda label: (
                        not label.startswith("Aim "),
                        not label.startswith("Press "),
                    ),
                )
        before = state
        state, frame = arena.advance(state, draw, kits, p, answers)
        assert (
            set(frame["orders"])
            == set(frame["paths"])
            == set(frame["choices"])
            == set(before.living)
        )
        assert state.tank_ids == before.tank_ids
        assert set(state.living) <= set(before.living)
        if state.winner:
            break
    assert state.winner and state.number <= state.round_limit
