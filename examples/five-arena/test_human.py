"""Local captain tests. No browser, server or model required."""

import json

import arena
import pytest
from draft import CFG, SIDES, spec
from human import Games

pytestmark = pytest.mark.unit
BLUE = dict(seed=20261213, side="blue", veil=True, kit="Radar")


def post(games, command, **args):
    result = games.handle("/api/" + command, args)
    return json.loads(json.dumps(result))


def test_offer_can_be_redrawn_and_hides_shop_pick():
    games = Games()
    result = post(games, "draw", side="red", veil=False)
    assert 0 <= result["seed"] < 2**32
    assert post(games, "draw", side="red", seed=result["seed"], veil=False) == result
    assert set(result["options"]) == set(CFG["kits"])
    assert all("kits" not in s for s in result["teams"].values())


@pytest.mark.parametrize("terrain", ["classic", "scatter", "screens", "pockets"])
def test_terrain_preview_matches_live_game_without_disclosing_foes(terrain):
    games = Games()
    config = BLUE | dict(terrain=terrain, mapSeed=52)
    offer = post(games, "draw", **config)
    preview = offer.pop("preview")
    game = post(games, "start", **config)
    assert offer == game["draw"]
    assert offer["terrain"] == terrain
    assert offer["mapSeed"] == (0 if terrain == "classic" else 52)
    assert preview.pop("starts") == {k: unit["position"] for k, unit in game["own"].items()}
    assert all(game["board"][key] == value for key, value in preview.items())
    other = post(games, "draw", **(config | {"mapSeed": 98}))
    assert other["teams"] == offer["teams"] and other["options"] == offer["options"]
    assert (other["preview"]["walls"] == preview["walls"]) == (terrain == "classic")


@pytest.mark.parametrize("seed", [-1, 2**32, True, None, "2"])
def test_invalid_map_seed_rejected_by_preview_and_match(seed):
    for endpoint in ("draw", "start"):
        with pytest.raises(ValueError):
            post(Games(), endpoint, terrain="scatter", mapSeed=seed, **BLUE)


def test_radar_reveals_covered_hunter_without_exposing_orders():
    games = Games()
    scan = post(games, "start", **BLUE)
    blind = post(games, "start", **(BLUE | {"kit": "Plating"}))
    assert scan["draw"] == blind["draw"]
    hunter = next(k for k, v in scan["draw"]["teams"]["red"]["units"].items() if v["cloak"])
    assert hunter in scan["sight"]["radar"]
    assert hunter not in blind["sight"]["contacts"]
    assert hunter not in blind["sight"]["memory"]
    assert not any(hunter in label for menu in blind["actions"].values() for label in menu)
    assert hunter not in blind["own"]


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("kit", CFG["kits"])
def test_play_with_sealed_orders_until_register_reopens_for_replay(side, kit):
    games = Games()
    start = BLUE | dict(side=side, kit=kit)
    turn = post(games, "start", **start)
    key = turn["id"]
    count = 0
    while not turn["winner"]:
        assert count < CFG["roundLimit"]
        assert not {"rounds", "kits", "views", "orders", "events"} & turn.keys()
        assert "starts" not in turn["board"]
        assert set(turn["actions"]) == set(turn["suggested"]) == set(turn["own"])
        assert set(turn["sight"]["visible"]) == set(turn["sight"]["contacts"])
        opponents = turn["draw"]["teams"]["blue" if side == "red" else "red"]["units"]
        for hidden in set(opponents) - set(turn["sight"]["visible"]):
            assert all(hidden not in line for line in turn["last"])
        for k, actions in turn["actions"].items():
            assert k.startswith(side + "-")
            assert turn["suggested"][k] in actions
            assert all(o["target"] in (None, *turn["sight"]["visible"]) for o in actions.values())
        data = dict(id=key, turn=turn["turn"], orders=turn["suggested"])
        turn = post(games, "lock", **data)
        if not turn["winner"]:
            losses = sum(
                event["kind"] == "destroyed" and event["tank_id"] in opponents
                for event in games.games[key].rounds[-1]["events"]
            )
            assert [s for s in turn["last"] if s.startswith("Squad disabled")] == (
                [f"Squad disabled {losses} opponent" + ("s" if losses != 1 else "")]
                if losses
                else []
            )
        assert post(games, "lock", **data) == turn
        assert post(games, "current", id=key) == turn
        count += 1
    assert len(turn["rounds"]) == count
    assert turn["kits"][side] == kit
    draw = spec(start["seed"], True)
    _, state = arena.opening(draw, turn["kits"])
    previous = None
    for r in turn["rounds"]:
        locks = {s: {k: v for k, v in r["choices"].items() if k.startswith(s + "-")} for s in SIDES}
        prepared = arena.prepare(state, draw, turn["kits"], previous)
        state, previous = arena.advance(state, draw, turn["kits"], prepared, locks)
        assert json.loads(json.dumps(previous)) == r
    assert turn["winner"] == state.winner
    fresh = post(games, "start", **start)
    assert fresh["id"] != key
    assert fresh["turn"] == 1 and not fresh["winner"]
    assert post(games, "current", id=key) == turn


def test_invalid_order_and_stale_turn_do_not_advance():
    games = Games()
    with pytest.raises(ValueError):
        post(games, "start", **(BLUE | {"kit": "Bogus"}))
    turn = post(games, "start", **BLUE)
    key = turn["id"]
    for invalid in [
        {},
        turn["suggested"] | {"blue-1": "Press 999,999"},
        {"red-2": False},
    ]:
        with pytest.raises(ValueError):
            post(games, "lock", id=key, turn=1, orders=invalid)
    assert post(games, "current", id=key) == turn
    wait = {
        k: next(label for label in choices if label.startswith("Wait "))
        for k, choices in turn["actions"].items()
    }
    after = post(games, "lock", id=key, turn=1, orders=wait)
    assert after["turn"] == 2
    with pytest.raises(ValueError):
        post(games, "lock", id=key, turn=1, orders=turn["suggested"])
    assert post(games, "current", id=key) == after


@pytest.mark.parametrize(
    ("seed", "terrain", "turn", "keeper", "alternative", "score"),
    [
        (3, "screens", 5, "blue-2", "Guard 29,23", {"red": 0, "blue": 3}),
        (6, "scatter", 6, "blue-3", "Press 21,23", {"red": 1, "blue": 3}),
    ],
)
def test_single_keeper_decision_changes_the_outcome(
    seed, terrain, turn, keeper, alternative, score
):
    games = Games()
    setup = BLUE | dict(seed=seed, terrain=terrain, mapSeed=1000 + seed, kit="Plating")
    source = post(games, "watch", **setup)
    assert source["winner"] == "red"
    original = source["rounds"]
    frame = original[turn - 1]
    child = post(games, "branch", id=source["id"], turn=turn)
    assert child["turn"] == turn and child["id"] != source["id"]
    assert child["sight"] == frame["views"]["blue"]
    assert child["scores"] == frame["before"]["scores"]
    assert not {"rounds", "kits", "views", "events", "orders"} & child.keys()
    assert child["restore"] == {k: frame["choices"][k] for k in child["own"]}
    assert child == post(games, "current", id=child["id"])
    assert child["restore"][keeper] != alternative
    orders = child["restore"] | {keeper: alternative}
    result = post(games, "finish", id=child["id"], turn=turn, orders=orders)
    assert result["winner"] == "blue" and result["scores"] == score
    assert result["rounds"][: turn - 1] == original[: turn - 1]
    pivot = result["rounds"][turn - 1]
    assert pivot["choices"] == frame["choices"] | {keeper: alternative}
    for k, path in frame["paths"].items():
        if k != keeper:
            assert pivot["paths"][k] == path
    if terrain == "screens":
        assert any(e["kind"] == "score" and e["team"] == "red" for e in frame["events"])
        assert any(e["kind"] == "contested" and e["team"] == "red" for e in pivot["events"])
    assert post(games, "current", id=source["id"]) == source


def test_only_an_exact_finish_retry_can_refer_to_a_closed_turn():
    games = Games()
    watched = post(
        games, "watch", **(BLUE | dict(seed=3, terrain="screens", mapSeed=1003, kit="Plating"))
    )
    child = post(games, "branch", id=watched["id"], turn=5)
    lock = dict(id=child["id"], turn=5, orders=child["restore"])
    sixth = post(games, "lock", **lock)
    assert sixth["turn"] == 6 and not sixth["winner"]
    with pytest.raises(ValueError):
        post(games, "finish", **lock)
    assert post(games, "current", id=child["id"]) == sixth

    finish = dict(id=child["id"], turn=6, orders=sixth["suggested"])
    result = post(games, "finish", **finish)
    assert result["winner"] and len(result["rounds"]) > 6
    assert post(games, "finish", **finish) == result
    with pytest.raises(ValueError):
        post(games, "finish", **(finish | {"orders": {}}))
    assert post(games, "current", id=child["id"]) == result


def test_branch_requires_finished_game_and_replays_manual_choices():
    games = Games()
    data = post(games, "start", **BLUE, policy="routes")
    with pytest.raises(ValueError):
        post(games, "branch", id=data["id"], turn=1)
    manual = {
        k: next(label for label in choices if label.startswith("Wait "))
        for k, choices in data["actions"].items()
    }
    source = post(games, "finish", id=data["id"], turn=1, orders=manual)
    for bad in (True, "2", -1, 0, len(source["rounds"]) + 1):
        with pytest.raises(ValueError):
            post(games, "branch", id=source["id"], turn=bad)
    for turn in (1, len(source["rounds"])):
        retry = post(games, "branch", id=source["id"], turn=turn)
        assert retry["policy"] == "routes"
        if turn == 1:
            assert retry["restore"] == manual
        same = post(games, "finish", id=retry["id"], turn=turn, orders=retry["restore"])
        assert same["rounds"] == source["rounds"]
    for bad in ([], "missing", None):
        with pytest.raises(ValueError):
            post(games, "watch", **BLUE, policy=bad)


def browser_check():
    """Run this file directly for a loopback-only browser check with screenshots."""
    import os
    from http.server import ThreadingHTTPServer
    from threading import Thread

    from human import Handler
    from playwright.sync_api import sync_playwright

    errors = []
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.games = Games()
        url = f"http://127.0.0.1:{server.server_port}/"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    headless=True, executable_path=os.getenv("CHROMIUM_EXECUTABLE")
                )
                for width, height, side, kit in (
                    (1380, 900, "blue", "Radar"),
                    (390, 844, "blue", "Plating"),
                    (320, 700, "red", "Capacitor"),
                ):
                    page = browser.new_page(
                        viewport=dict(width=width, height=height),
                        has_touch=width < 500,
                        is_mobile=width < 500,
                    )
                    page.set_default_timeout(4000)
                    page.on("pageerror", lambda err: errors.append(str(err)))
                    page.goto(url)
                    page.wait_for_selector(".kit")
                    page.fill("#seed", "20261213")
                    with page.expect_response(url + "api/draw"):
                        page.select_option("#side", side) if side == "blue" else page.click(
                            "button[type=submit]"
                        )
                    page.wait_for_function("offer.seed===20261213")
                    page.locator(".kit").filter(has_text=kit).click()
                    if width != 320:
                        page.screenshot(path=f"human-lobby-{width}.png", full_page=True)
                    with page.expect_response(url + "api/start") as initial:
                        page.click("#start")
                    page.wait_for_selector("#suggest")
                    view = initial.value.json()
                    assert (
                        "rounds" not in view
                        and "kits" not in view
                        and "starts" not in view["board"]
                    )
                    if side == "blue":
                        assert ("red-2" in view["sight"]["radar"]) == (kit == "Radar")
                        assert ("R2" in page.inner_text("#contacts")) == (kit == "Radar")
                    assert page.is_disabled("#lock")
                    assert page.locator(".unit").count() == 5
                    page.click("#zoom")
                    page.click("#zoom")
                    page.click("#wait")
                    assert not page.is_disabled("#lock")
                    page.reload()
                    page.wait_for_selector("#suggest")
                    assert page.is_disabled("#lock")
                    turn = 0
                    while not view["winner"]:
                        turn += 1
                        assert turn <= CFG["roundLimit"]
                        assert view["turn"] == turn
                        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
                        assert not page.is_visible("#result")
                        assert "undefined" not in page.inner_text("#match")
                        assert set(view["actions"]) == set(view["own"])
                        for k, labels in view["actions"].items():
                            assert k.startswith(side + "-")
                            assert all(
                                x["target"] is None or x["target"] in view["sight"]["visible"]
                                for x in labels.values()
                            )
                        if turn == 1:
                            page.locator(".unit").nth(1).click()
                            assert (
                                page.locator(".unit").nth(1).get_attribute("aria-pressed") == "true"
                            )
                            if width < 500:
                                assert page.is_visible("#inspectMap")
                                page.click("#inspectMap")
                                assert page.evaluate(
                                    "document.getElementById('board').getBoundingClientRect()"
                                    ".top < innerHeight"
                                )
                            command = page.locator("#choices button").first
                            command.click()
                            assert "1 / 5" in page.inner_text("#ready")
                            if width == 390:
                                page.screenshot(path=f"human-orders-{width}.png", full_page=True)
                        page.click("#suggest")
                        if turn == 1 and width != 320:
                            page.evaluate("scrollTo(0,0)")
                            page.screenshot(path=f"human-match-{width}.png", full_page=True)
                        with page.expect_response(url + "api/lock") as response:
                            page.click("#lock")
                        view = response.value.json()
                        page.wait_for_function("n=>game.turn>n||game.winner", arg=turn)
                        if not view["winner"]:
                            assert not {"rounds", "kits", "orders", "events", "views"} & view.keys()
                            log = page.locator("#log").text_content()
                            if any("hit for" in s for s in view["last"]):
                                assert "hit for" in log and "→ for" not in log
                            if any("Squad disabled" in s for s in view["last"]):
                                assert "Squad disabled" in page.inner_text("#recap")
                    page.wait_for_selector("#save")
                    assert page.input_value("#seek") == str(turn)
                    if width != 320:
                        page.screenshot(path=f"human-replay-{width}.png", full_page=True)
                    page.click("#prev")
                    assert page.input_value("#seek") == str(turn - 1)
                    page.click("#next")
                    page.click("#play")
                    page.wait_for_function("Number(document.getElementById('seek').value)===1")
                    page.click("#play")
                    assert page.inner_text("#play") == "Play"
                    for i in range(turn + 1):
                        page.evaluate(
                            "i=>{const s=document.getElementById('seek');s.value=i;"
                            "s.dispatchEvent(new Event('input'))}",
                            i,
                        )
                        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
                        assert "undefined" not in page.inner_text("#match")
                    with page.expect_download() as download:
                        page.click("#save")
                    data = json.loads(download.value.path().read_text())
                    assert data["rounds"] == view["rounds"] and "id" not in data
                    page.click("#new")
                    page.wait_for_function("offer && !busy")
                    page.click("#back")
                    assert page.is_visible("#replay")
                    page.click("#new")
                    page.wait_for_function("!busy")
                    page.locator(".kit").first.click()
                    page.click("#start")
                    page.wait_for_selector("#suggest")
                    assert page.evaluate("game.turn===1&&!game.winner")
                    # Open a comparison link while the previous match can still be resumed.
                    previous_id = page.evaluate("game.id")
                    page.goto(url + "?terrain=screens&mapSeed=52&seed=73&side=blue&veil=yes")
                    page.wait_for_function("offer && !busy")
                    assert page.input_value("#terrain") == "screens"
                    assert page.input_value("#mapSeed") == "52"
                    assert page.input_value("#seed") == "73"
                    assert page.input_value("#side") == "blue"
                    assert page.is_visible("#mapPreview") and page.is_visible("#back")
                    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
                    assert page.evaluate("game.id") == previous_id
                    roster = page.evaluate("offer.teams")
                    page.locator(".kit").first.click()
                    with page.expect_response(url + "api/draw"):
                        page.click("#rollMap")
                    page.wait_for_function("!busy")
                    assert page.evaluate("offer.teams") == roster
                    assert page.evaluate("offer.seed===73 && offer.mapSeed===settings().mapSeed")
                    assert not page.is_disabled("#start")
                    with page.expect_response(url + "api/draw"):
                        page.select_option("#terrain", "scatter")
                    page.wait_for_function("!busy")
                    preview = page.evaluate("offer.preview")
                    page.click("#start")
                    page.wait_for_selector("#suggest")
                    assert page.evaluate("game.draw.terrain") == "scatter"
                    assert page.evaluate("game.board.walls") == preview["walls"]
                    assert page.evaluate("game.id") != previous_id
                    page.goto(
                        url + "?terrain=screens&mapSeed=1003&seed=3&side=blue&watch=mobile&turn=5"
                    )
                    page.wait_for_function("game?.winner && index===5 && !busy")
                    original_id = page.evaluate("game.id")
                    assert "R2 earned Red a point" in page.inner_text("#recap")
                    page.click("#branch")
                    page.wait_for_function("game?.turn===5 && !game.winner && !busy")
                    page.reload()
                    page.wait_for_selector("#finish")
                    assert page.evaluate("queued['blue-2']") == "Aim 26,24 hit red-2"
                    page.locator("#choices button").filter(has_text="Guard 29,23").click()
                    page.click("#finish")
                    page.wait_for_function("game?.winner==='blue' && !busy")
                    page.click("#play")
                    assert page.evaluate("game.scores") == {"red": 0, "blue": 3}
                    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
                    page.click("#return")
                    page.wait_for_function("id=>game.id===id && index===5", arg=original_id)
                    page.evaluate("seek(0)")
                    page.click("#branch")
                    page.wait_for_selector("#finish")
                    page.click("#return")
                    page.wait_for_function("id=>game.id===id && index===0", arg=original_id)
                    page.goto(
                        url + "?terrain=screens&mapSeed=1006&seed=6&side=red&watch=original&turn=2"
                    )
                    page.wait_for_function("game?.policy==='original' && index===2 && !busy")
                    assert "R1 stopped at (19, 24) · blocked entering (20, 24)" in page.inner_text(
                        "#log"
                    )
                    assert "R3 stopped at (20, 25) · blocked entering (20, 24)" in page.inner_text(
                        "#log"
                    )
                    assert not errors, errors
                    page.close()
                    print(width, kit, turn, view["winner"], view["reason"], flush=True)
                browser.close()
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    browser_check()
