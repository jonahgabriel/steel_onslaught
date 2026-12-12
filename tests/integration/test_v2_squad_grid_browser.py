"""Exercise the separate Freight Exchange trial against its real loopback referee."""

import re
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import Page, Request, expect

from tests.integration.test_v2_browser import ObservedPilots
from tests.integration.test_v2_browser import game as game

pytestmark = pytest.mark.integration


def _requests_for_trial(page: Page) -> list[str]:
    sizes: list[str] = []

    def requested(request: Request) -> None:
        target = urlsplit(request.url)
        if target.path == "/api/squad-grid":
            assert request.method == "GET"
            sizes.extend(parse_qs(target.query).get("size", [""]))

    page.on("request", requested)
    return sizes


def test_grid_trial_requires_an_explicit_valid_integer_and_links_back(
    game: tuple[Page, ObservedPilots],
) -> None:
    page, pilots = game
    requests = _requests_for_trial(page)
    page.get_by_role("link", name="2v2 grid trial").click()
    expect(page.get_by_role("heading", name="Freight Exchange", exact=True)).to_be_visible()
    size = page.get_by_role("spinbutton", name="Grid size")
    expect(size).to_have_attribute("id", "size")
    expect(size).to_have_attribute("type", "number")
    expect(size).to_have_attribute("min", "20")
    expect(size).to_have_attribute("max", "64")
    run = page.get_by_role("button", name="Run trial")
    expect(run).to_have_attribute("id", "run")
    for invalid in ("19", "20.5", "65", ""):
        size.fill(invalid)
        assert size.evaluate("el => !el.validity.valid")
        size.press("Enter")
    for valid in ("20", "37", "64"):
        size.fill(valid)
        assert size.evaluate("el => el.validity.valid")
    page.wait_for_load_state("networkidle")
    assert requests == []
    page.goto("/squad-grid?size=65")
    expect(page.get_by_role("status")).to_contain_text("20 through 64")
    expect(page.locator("#trial")).to_be_hidden()
    assert requests == []
    page.get_by_role("link", name="Duel lobby").click()
    expect(page.get_by_role("button", name="Play a match")).to_be_visible()
    assert not pilots.calls


def test_mobile_squad_replay_uses_recorded_positions_and_terminal_reason(
    game: tuple[Page, ObservedPilots],
) -> None:
    page, pilots = game
    page.set_viewport_size({"width": 390, "height": 844})
    requests = _requests_for_trial(page)
    page.get_by_role("link", name="2v2 grid trial").tap()
    size = page.get_by_role("spinbutton", name="Grid size")
    run = page.get_by_role("button", name="Run trial")
    outcome = page.locator("#outcome")
    round_label = page.locator("#round-label")
    timeline = page.locator("#timeline")
    board = page.locator("#squad-board")
    for grid_size in (21, 64):
        size.fill(str(grid_size))
        assert requests == ([] if grid_size == 21 else ["21"])
        with page.expect_response(
            lambda response: urlsplit(response.url).path == "/api/squad-grid",
            timeout=60_000,
        ) as response_info:
            run.tap()
        response = response_info.value
        assert response.ok
        record = response.json()
        assert record["board"]["size"] == grid_size
        expect(page.locator("#geometry")).to_contain_text(f"{grid_size} \u00d7 {grid_size}")
        expect(page.locator("#map-key")).to_contain_text("1 square = 1 cell")
        expect(board).to_be_visible()
        expect(board).to_have_attribute("role", "img")
        expect(round_label).to_have_text("Deployment")
        expect(outcome).to_be_hidden()
        expect(timeline).to_have_value("0")
        expect(timeline).to_have_attribute("max", str(len(record["rounds"])))
        assert page.evaluate("document.documentElement.scrollWidth") == 390
        bounds = board.bounding_box()
        assert bounds and bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= 390
        for tank_id, tank in record["initial"]["tanks"].items():
            row = page.locator(f'#roster [data-id="{tank_id}"]')
            team, number = tank_id.split("-")
            expect(row).to_contain_text(re.compile(rf"{team}[ -]?{number}", re.I))
            expect(row).to_contain_text(tank["loadout"], ignore_case=True)
            x, y = tank["position"]
            expect(row).to_contain_text(f"({x}, {y})")

        page.locator("#next").tap()
        expect(round_label).to_have_text("Round 1")
        expect(timeline).to_have_value("1")
        x, y = record["rounds"][0]["state"]["tanks"]["red-1"]["position"]
        expect(page.locator('#roster [data-id="red-1"]')).to_contain_text(f"({x}, {y})")
        page.locator("#prev").tap()
        expect(round_label).to_have_text("Deployment")
        page.locator("#play").tap()
        page.wait_for_function("Number(document.querySelector('#timeline').value) > 0")
        page.locator("#play").tap()
        expect(outcome).to_be_hidden()

        timeline.press("End")
        end = record["rounds"][-1]
        expect(round_label).to_have_text(f"Round {end['number']}")
        expect(outcome).to_be_visible()
        winner, reason = end["state"]["winner"], end["state"]["reason"]
        assert (winner, reason) == (record["winner"], record["reason"])
        expected_title = "Draw" if winner == "draw" else f"{winner.title()} wins"
        expect(outcome.get_by_role("heading")).to_have_text(expected_title)
        expect(outcome).to_have_attribute("data-reason", reason)
        expect(outcome).to_have_attribute("data-winner", winner)
        prose = outcome.locator("p").inner_text()
        assert prose.strip() and "_" not in prose
        if reason == "round_limit_tie":
            assert prose == "Points and hull were tied at the round limit."
        elif reason == "simultaneous_relay_target":
            assert prose == "Both squads reached the relay score target in the same round."
        elif reason == "round_limit_hull":
            assert prose == "Remaining hull decided the battle at the round limit."
        for tank_id, tank in end["state"]["tanks"].items():
            x, y = tank["position"]
            expect(page.locator(f'#roster [data-id="{tank_id}"]')).to_contain_text(f"({x}, {y})")
        timeline.press("Home")
        expect(round_label).to_have_text("Deployment")
        expect(outcome).to_be_hidden()
    assert requests == ["21", "64"]
    assert not pilots.calls


def test_shared_grid_url_runs_once_and_restores_browser_history(
    game: tuple[Page, ObservedPilots],
) -> None:
    page, _ = game
    requests = _requests_for_trial(page)
    page.goto("/squad-grid?size=40")
    size = page.get_by_role("spinbutton", name="Grid size")
    geometry = page.locator("#geometry")
    expect(size).to_have_value("40")
    expect(geometry).to_contain_text("40 \u00d7 40 cells")
    expect(page.locator("#round-label")).to_have_text("Deployment")
    assert requests == ["40"]

    size.fill("20")
    page.get_by_role("button", name="Run trial").click()
    expect(geometry).to_contain_text("20 \u00d7 20 cells")
    expect(page).to_have_url(re.compile(r"/squad-grid\?size=20$"))
    assert requests == ["40", "20"]

    page.go_back()
    expect(size).to_have_value("40")
    expect(geometry).to_contain_text("40 \u00d7 40 cells")
    page.go_forward()
    expect(size).to_have_value("20")
    expect(geometry).to_contain_text("20 \u00d7 20 cells")
    before_reload = len(requests)
    page.reload()
    expect(size).to_have_value("20")
    expect(geometry).to_contain_text("20 \u00d7 20 cells")
    assert requests[before_reload:] == ["20"]


def test_duplicate_size_link_can_be_repaired_by_running_the_visible_size(
    game: tuple[Page, ObservedPilots],
) -> None:
    page, _ = game
    requests = _requests_for_trial(page)
    page.goto("/squad-grid?size=20&size=40")
    expect(page.get_by_role("status")).to_contain_text("20 through 64")
    expect(page.get_by_role("spinbutton", name="Grid size")).to_have_value("20")
    assert requests == []

    page.get_by_role("button", name="Run trial").click()
    expect(page.locator("#geometry")).to_have_text("20 \u00d7 20 cells")
    assert urlsplit(page.url).query == "size=20"
    page.reload()
    expect(page.locator("#geometry")).to_have_text("20 \u00d7 20 cells")
    assert requests == ["20", "20"]


def test_lobby_plays_recorded_luna_match_then_opens_scripted_trial(
    game: tuple[Page, ObservedPilots],
) -> None:
    page, pilots = game
    replay = page.get_by_role("link", name="Watch 2v2 Luna replay")
    expect(replay).to_have_attribute("href", "/squad-replay")
    page.wait_for_load_state("networkidle")
    origin = page.url.rstrip("/")
    requests: list[tuple[str, str]] = []

    def track_fetch(request: Request) -> None:
        if request.resource_type in ("xhr", "fetch"):
            requests.append((request.method, request.url.removeprefix(origin)))

    page.on("request", track_fetch)
    replay.click()
    expect(page).to_have_url(f"{origin}/squad-replay")
    expect(page.locator(".kicker")).to_contain_text("Recorded Luna match", ignore_case=True)
    expect(page.locator(".trial-head")).to_contain_text("gpt-6-luna", ignore_case=True)
    expect(page.get_by_role("spinbutton", name="Grid size")).to_be_hidden()
    expect(page.get_by_role("button", name="Run trial")).to_be_hidden()
    expect(page.locator("#geometry")).to_have_text("40 \u00d7 40 cells")
    timeline = page.get_by_role("slider", name="Replay round")
    expect(timeline).to_have_value("0")
    expect(timeline).to_have_attribute("max", "11")
    outcome = page.locator("#outcome")
    expect(outcome).to_be_hidden()

    page.get_by_label("Speed").select_option("4")
    page.get_by_role("button", name="Play", exact=True).click()
    expect(page.get_by_role("button", name="Replay", exact=True)).to_be_visible(timeout=30_000)
    expect(page.locator("#round-label")).to_have_text("Round 11")
    expect(page.locator("#score")).to_have_text("Red 0 · Blue 0")
    expect(outcome.get_by_role("heading")).to_have_text("Blue wins")
    expect(outcome).to_have_attribute("data-reason", "elimination")
    for tank in ("red-1", "red-2"):
        expect(page.locator(f'#roster [data-id="{tank}"]')).to_contain_text("Destroyed")

    timeline.press("Home")
    expect(page.locator("#round-label")).to_have_text("Deployment")
    expect(outcome).to_be_hidden()
    timeline.press("End")
    expect(outcome.get_by_role("heading")).to_have_text("Blue wins")
    assert requests == [("GET", "/api/squad-replay")]
    assert not pilots.calls

    page.get_by_role("link", name="2v2 grid trial").click()
    expect(page).to_have_url(f"{origin}/squad-grid")
    expect(page.get_by_role("spinbutton", name="Grid size")).to_be_visible()
    page.get_by_role("button", name="Run trial").click()
    expect(page.locator("#geometry")).to_have_text("20 \u00d7 20 cells", timeout=30_000)
    assert requests == [("GET", "/api/squad-replay"), ("GET", "/api/squad-grid?size=20")]
    assert not pilots.calls
