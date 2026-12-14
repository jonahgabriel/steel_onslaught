"""Check the same event guide against scripted rematches and the archived Luna game."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlencode

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright

from steel_onslaught.v2.server import make_server

pytestmark = pytest.mark.integration
BUILDER = Path(__file__).resolve().parents[2] / "examples" / "replay-explorer" / "build_site.py"


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as engine, engine.chromium.launch() as chromium:
        yield chromium


@contextmanager
def replay_page(browser: Browser, server: ThreadingHTTPServer) -> Iterator[Page]:
    with server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        try:
            with browser.new_page(base_url=f"http://127.0.0.1:{server.server_port}") as page:
                faults: list[str] = []
                page.on("pageerror", lambda error: faults.append(str(error)))
                page.clock.install()
                yield page
                assert not faults
        finally:
            server.shutdown()
            worker.join(timeout=5)


def test_flow_hides_points_until_resolution_and_restores_score_links(
    browser: Browser, tmp_path: Path
) -> None:
    site = tmp_path / "explorer"
    subprocess.run(
        [sys.executable, str(BUILDER), "--output", str(site), "--rematch-demo"],
        check=True,
        timeout=60,
    )
    games = json.loads((site / "season.json").read_bytes())["games"]
    fixtures = {game["experimentId"]: game["id"] for game in games}
    handler = partial(SimpleHTTPRequestHandler, directory=str(site))
    with replay_page(browser, ThreadingHTTPServer(("127.0.0.1", 0), handler)) as page:
        flow = page.locator(".squad-flow")
        score = flow.locator(".flow-score")
        # Blue reaches West in the opener, but stops one cell short in the rematch.
        for case, blue in (("replay-demo", 1), ("rematch-demo", 0)):
            query = urlencode({"game": fixtures[case], "view": "flow", "round": 4})
            page.goto("/replay.html?" + query)
            expect(page.locator("#tab-flow")).to_have_attribute("aria-selected", "true")
            expect(flow).to_have_attribute("data-round", "4")
            expect(flow).to_have_attribute("data-phase", "orders")
            expect(score).to_have_text("Red 0 · Blue 0")
            expect(page.locator("#score")).to_have_text("Red 0 / Blue 0")
            flow.locator(".flow-next").click()
            expect(flow).to_have_attribute("data-phase", "move")
            expect(flow).to_have_attribute("data-step", "1")
            expect(score).to_have_text("Red 0 · Blue 0")
            expect(page.locator("#score")).to_have_text("Red 0 / Blue 0")
            flow.locator('[data-stage="score"]').click()
            expect(flow).to_have_attribute("data-phase", "score")
            expect(score).to_have_text(f"Red 1 · Blue {blue}")
            expect(page.locator("#score")).to_have_text(f"Red 1 / Blue {blue}")
            story = flow.locator(".flow-story")
            expect(story).to_contain_text("R1 on East earned 1 point")
            expect(story).to_contain_text(
                "B1 on West earned 1 point" if blue else "Blue finished one cell short"
            )
            page.reload()
            expect(flow).to_have_attribute("data-round", "4")
            expect(flow).to_have_attribute("data-phase", "score")
            expect(score).to_have_text(f"Red 1 · Blue {blue}")
            page.locator("#tab-events").click()
            expect(flow).to_be_hidden()
            expect(page.locator("#timeline")).to_have_value("4")
            page.locator("#tab-flow").click()
            expect(score).to_have_text(f"Red 1 · Blue {blue}")


def test_recorded_flow_pauses_on_manual_steps_and_close_on_mobile(
    browser: Browser, tmp_path: Path
) -> None:
    with replay_page(browser, make_server(tmp_path, has_luna=lambda: False)) as page:
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto("/squad-replay?flow=1&round=5")
        flow = page.locator(".squad-flow")
        expect(flow).to_be_visible()
        expect(flow).to_have_attribute("data-round", "5")
        expect(page.locator("#timeline")).to_have_value("5")
        expect(flow).to_have_attribute("data-phase", "orders")
        red = page.locator('#roster [data-id="red-2"]')
        expect(red).to_contain_text("6 hull")
        play = flow.locator(".flow-play")
        play.click()
        expect(play).to_have_text("Pause")
        flow.locator(".flow-next").click()
        expect(flow).to_have_attribute("data-phase", "move")
        expect(flow).to_have_attribute("data-step", "1")
        expect(play).to_have_text("Play flow")
        page.clock.fast_forward(5000)
        expect(flow).to_have_attribute("data-step", "1")
        flow.locator(".flow-prev").click()
        expect(flow).to_have_attribute("data-phase", "orders")
        flow.locator('[data-stage="fire"]').click()
        expect(flow).to_have_attribute("data-phase", "fire")
        expect(flow.locator(".flow-story")).to_contain_text("Blue 2 hit Red 2 for 2 hull")
        expect(red).to_contain_text("4 hull")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        play.click()
        page.locator("#flow-toggle").click()
        expect(flow).to_be_hidden()
        page.clock.fast_forward(5000)
        expect(flow).to_have_attribute("data-phase", "fire")
        expect(play).to_have_text("Play flow")
        expect(page.locator("#timeline")).to_have_value("5")
        page.locator("#next").click()
        expect(page.locator("#timeline")).to_have_value("6")
        page.locator("#flow-toggle").click()
        expect(flow).to_be_visible()
        expect(flow).to_have_attribute("data-round", "6")
