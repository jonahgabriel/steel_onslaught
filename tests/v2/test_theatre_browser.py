"""Exercise the complete public match player under a project-site URL."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urljoin, urlsplit

import pytest
from playwright.sync_api import Browser, Page, Route, expect, sync_playwright

pytestmark = pytest.mark.integration
BUILDER = Path(__file__).resolve().parents[2] / "examples" / "replay-explorer" / "build_public.py"
PREFIX = "/steel_onslaught/"


@pytest.fixture(scope="module")
def theatre(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Browser, str]]:
    root = tmp_path_factory.mktemp("theatre")
    subprocess.run(
        [sys.executable, str(BUILDER), "--output", str(root / PREFIX.strip("/"))],
        check=True,
        timeout=60,
    )
    handler = partial(SimpleHTTPRequestHandler, directory=str(root))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        try:
            with sync_playwright() as engine, engine.chromium.launch() as browser:
                yield browser, f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join(timeout=5)


@pytest.fixture
def page(theatre: tuple[Browser, str]) -> Iterator[Page]:
    browser, origin = theatre
    faults: list[str] = []

    def static_only(route: Route) -> None:
        if route.request.url.startswith(origin + PREFIX):
            route.continue_()
        else:
            faults.append(route.request.url)
            route.abort()

    with browser.new_page(base_url=origin, reduced_motion="reduce") as tab:
        tab.on("pageerror", lambda error: faults.append(str(error)))
        tab.route("**/*", static_only)
        tab.clock.install()
        yield tab
        assert not faults


def test_play_across_rounds_pause_and_restart(page: Page) -> None:
    page.goto(PREFIX)
    scene = page.locator("#scene")
    timeline = page.locator("#timeline")
    expect(scene).to_have_attribute("data-phase", "deployment")
    expect(page.locator("#game")).to_have_value("luna")
    expect(page.locator("#board")).to_be_visible()
    expect(timeline).to_have_value("0")
    page.locator("#next").click()
    expect(scene).to_have_attribute("data-phase", "orders")
    page.locator("#previous").click()
    expect(timeline).to_have_value("0")
    page.locator("#play").click()
    # Cross the first scoring check, where the single-round guide would stop.
    for _ in range(10):
        page.clock.fast_forward(5000)
        if int(scene.get_attribute("data-round") or "0") >= 2:
            break
    assert int(scene.get_attribute("data-round") or "0") >= 2
    page.locator("#play").click()
    paused = timeline.input_value()
    page.clock.fast_forward(10000)
    expect(timeline).to_have_value(paused)
    page.locator("#restart").click()
    expect(timeline).to_have_value("0")
    expect(scene).to_have_attribute("data-phase", "deployment")


def test_mobile_event_link_keeps_the_exact_simultaneous_move(page: Page) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(PREFIX)
    page.locator("#next").click()
    page.locator("#next").click()
    scene = page.locator("#scene")
    expect(scene).to_have_attribute("data-phase", "move")
    events = page.locator("#events [data-event]")
    expect(events).to_have_count(4)
    events.nth(1).click()
    query = parse_qs(urlsplit(page.url).query)
    assert query["game"] == ["luna"]
    assert query["step"] == [page.locator("#timeline").input_value()]
    assert query["event"] == ["1"]
    page.reload()
    expect(scene).to_have_attribute("data-phase", "move")
    expect(scene).to_have_attribute("data-round", "1")
    expect(page.locator("#timeline")).to_have_value(query["step"][0])
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    link = page.locator("#workflow").get_attribute("href")
    assert link
    page.goto(urljoin(page.url, link))
    assert urlsplit(page.url).path == PREFIX + "replay.html"
    expect(page.locator("#trial")).to_have_attribute("data-selected-node", "r1:e1")
    expect(page.locator("#selection-note")).to_be_visible()
    page.locator("#back-to-matches").click()
    expect(scene).to_have_attribute("data-phase", "move")
    expect(page.locator('#events [data-event="1"]')).to_have_attribute("aria-pressed", "true")


def test_trace_a_move_through_its_order_and_required_lock(page: Page) -> None:
    page.goto(PREFIX + "?game=luna&step=2&event=1")
    expect(page.locator('#events [data-event="1"]')).to_have_attribute("aria-pressed", "true")
    links = page.locator("#connections button")
    links.filter(has_text="Ordered route").click()
    expect(page.locator("#scene")).to_have_attribute("data-phase", "orders")
    expect(page.locator('#events [data-node="r1:order:red-2"]')).to_have_attribute(
        "aria-pressed", "true"
    )
    links.filter(has_text="Command accepted").click()
    assert parse_qs(urlsplit(page.url).query)["node"] == ["r1:lock:red-2"]
    links.filter(has_text="Required order lock").click()
    expect(links.filter(has_text="Required order lock")).to_have_count(4)
    assert parse_qs(urlsplit(page.url).query)["node"] == ["r1:resolve"]


def test_simultaneous_damage_and_verdict_stay_in_their_phases(page: Page) -> None:
    page.goto(PREFIX + "?game=luna&node=r7:e1")
    expect(page.locator("#scene")).to_have_attribute("data-phase", "fire")
    expect(page.locator("#summary")).to_contain_text("R1 hull 6 → 1")
    expect(page.locator("#events")).not_to_contain_text("6 → 1")
    page.locator("#workflow").click()
    expect(page.locator('#roster [data-id="red-1"]')).to_contain_text("1 hull")

    page.goto(PREFIX + "?game=luna&node=r11:e3")
    page.locator("#workflow").click()
    expect(page.locator("#feed-title")).to_contain_text("Fire")
    expect(page.locator('#roster [data-id="red-1"]')).to_contain_text("Destroyed")
    expect(page.locator("#outcome")).to_be_hidden()
    page.locator("#back-to-matches").click()
    page.locator("#next").click()
    expect(page.locator("#headline")).to_have_text("Blue wins")


def test_seek_to_each_result_and_switch_without_carrying_points(page: Page) -> None:
    page.goto(PREFIX)
    scene = page.locator("#scene")
    for game, last_round, red, blue in (
        ("luna", 11, 0, 0),
        ("opening", 6, 3, 3),
        ("rematch", 6, 3, 2),
    ):
        if game != "luna":
            page.locator("#game").select_option(game)
        expect(scene).to_have_attribute("data-phase", "deployment")
        expect(page.locator("#red-score")).to_have_text("0")
        expect(page.locator("#blue-score")).to_have_text("0")
        page.locator("#timeline").press("End")
        expect(scene).to_have_attribute("data-phase", "score")
        expect(scene).to_have_attribute("data-round", str(last_round))
        expect(page.locator("#red-score")).to_have_text(str(red))
        expect(page.locator("#blue-score")).to_have_text(str(blue))
        expect(page.locator("#next")).to_be_disabled()
        assert parse_qs(urlsplit(page.url).query)["game"] == [game]
