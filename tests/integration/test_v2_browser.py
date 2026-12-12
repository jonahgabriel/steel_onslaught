"""Drive the playable, spectator, and archive flows through a real Chromium page."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from threading import Event, Lock, Thread

import pytest
from playwright.sync_api import Page, expect, sync_playwright

from steel_onslaught.v2.rules import Order, State
from steel_onslaught.v2.server import make_server

pytestmark = pytest.mark.integration


class ObservedPilots:
    """Pause the first pair of decisions until the spectator has connected."""

    def __init__(self) -> None:
        self.release = Event()
        self._lock = Lock()
        self.calls: Counter[tuple[int, str]] = Counter()

    def __call__(self, number: int, state: State, seat: str) -> Order:
        with self._lock:
            self.calls[number, seat] += 1
        if number == 1 and not self.release.wait(timeout=20):
            raise TimeoutError("The spectator never reached the live board.")
        return Order(path=(), action="Hold")


@pytest.fixture
def game(tmp_path: Path) -> Iterator[tuple[Page, ObservedPilots]]:
    pilots = ObservedPilots()
    server = make_server(
        tmp_path, port=0, luna_pilot=pilots, has_luna=lambda: True, round_delay=0.2
    )
    worker = Thread(target=server.serve_forever)
    worker.start()
    try:
        with sync_playwright() as playwright, playwright.chromium.launch() as browser:
            url = f"http://127.0.0.1:{server.server_port}"
            page = browser.new_page(
                base_url=url,
                reduced_motion="reduce",
                has_touch=True,
                viewport={"width": 1440, "height": 900},
            )
            faults: list[str] = []
            page.on("pageerror", lambda error: faults.append(str(error)))
            page.goto("/")
            yield page, pilots
            assert not faults
    finally:
        pilots.release.set()
        server.shutdown()
        worker.join(timeout=5)
        server.server_close()


def test_human_preview_move_and_finish_a_match(game: tuple[Page, ObservedPilots]) -> None:
    page, pilots = game
    page.get_by_role("button", name="Play a match").click()
    match = page.locator("#match")
    expect(match).to_have_attribute("data-status", "playing")
    identity = match.get_attribute("data-id")
    assert identity
    page.reload()
    expect(match).to_have_attribute("data-id", identity)
    route = page.get_by_role("combobox", name="Choose destination")
    route.select_option("3,6")
    expect(page.locator("#forecast-text")).to_contain_text(re.compile(r"cover|wall|block", re.I))
    page.reload()
    board = page.locator("#board")
    board.press("ArrowUp")
    board.press("Enter")
    page.locator('input[value="Hold"]').press("ArrowRight")
    expect(page.locator("#forecast-deltas")).to_contain_text(re.compile(r"hull|damage", re.I))
    lock = page.get_by_role("button", name="Lock order")
    for number in range(1, 13):
        expect(lock).to_be_enabled(timeout=15_000)
        expect(page.locator("#round-no")).to_have_text(re.compile(rf"^0?{number}$"))
        with page.expect_response(
            lambda r: r.request.method == "POST" and r.url.endswith("/order")
        ) as locked:
            lock.press("Enter")
        assert locked.value.ok
        page.wait_for_function(
            """n => document.querySelector('#match').dataset.status === 'finished' ||
                 Number(document.querySelector('#round-no').textContent) > n""",
            arg=number,
            timeout=15_000,
        )
        if match.get_attribute("data-status") == "finished":
            break

    expect(match).to_have_attribute("data-status", "finished")
    expect(page.get_by_role("button", name="Replay match")).to_be_visible()
    view = page.request.get(f"/api/matches/{identity}").json()
    assert view["rounds"][0]["orders"]["red"] == {"path": [[5, 7]], "action": "Attack"}
    assert view["rounds"][-1]["result"] == view["result"]
    assert not pilots.calls


def test_fresh_spectator_match_and_archived_replay(game: tuple[Page, ObservedPilots]) -> None:
    page, pilots = game
    watch = page.get_by_role("button", name="Watch Luna vs Luna")
    watch.click()
    match = page.locator("#match")
    expect(match).to_have_attribute("data-status", "playing")
    identity = match.get_attribute("data-id")
    assert identity
    expect(page.locator("#order-panel")).to_be_hidden()
    expect(page.locator("#mode-label")).to_contain_text("Luna")
    page.reload()
    expect(match).to_have_attribute("data-id", identity)
    pilots.release.set()
    expect(match).to_have_attribute("data-status", "finished", timeout=20_000)
    view = page.request.get(f"/api/matches/{identity}").json()
    assert "Red wins" in view["result"]
    assert len(view["rounds"]) == 5
    calls = Counter({(n, seat): 1 for n in range(1, 6) for seat in ("red", "blue")})
    assert pilots.calls == calls

    page.get_by_role("button", name="Steel Onslaught home").click()
    page.get_by_role("button", name="Match archive").click()
    page.locator(f'#match-list button[data-id="{identity}"]').click()
    expect(match).to_have_attribute("data-id", identity)
    expect(page.locator("#transport")).to_be_visible()
    page.get_by_role("slider", name="Replay round").focus()
    page.keyboard.press("End")
    expect(page.locator("#timeline")).to_have_value("5")
    page.get_by_role("button", name="Previous round").click()
    expect(page.locator("#timeline")).to_have_value("4")
    expect(page.locator("#report")).to_be_visible()
    assert page.request.get(f"/api/matches/{identity}").json()["rounds"] == view["rounds"]
    assert pilots.calls == calls

    page.get_by_role("button", name="Steel Onslaught home").click()
    watch.click()
    expect(match).to_be_visible()
    expect(match).not_to_have_attribute("data-id", identity)
    expect(match).to_have_attribute("data-status", "finished", timeout=20_000)
    assert pilots.calls == calls + calls
    assert len(page.request.get("/api/matches").json()["matches"]) == 2


def test_touch_draw_undo_and_lock_alternate_route(game: tuple[Page, ObservedPilots]) -> None:
    page, _ = game
    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("button", name="Play a match").tap()
    match = page.locator("#match")
    expect(match).to_have_attribute("data-status", "playing")
    identity = match.get_attribute("data-id")
    page.get_by_role("button", name="Draw path").tap()
    arena = page.locator("#board")
    # On this viewport E9 and E8 are one column west of the red spawn at F9.
    # The suggested route travels north first. The touch order takes the other turn.
    arena.tap(position={"x": 128, "y": 179})
    expect(page.locator("#route-path")).to_contain_text("F9 → E9")
    arena.tap(position={"x": 128, "y": 155})
    expect(page.locator("#route-path")).to_contain_text("F9 → E9 → E8")
    page.get_by_role("button", name="Undo step").tap()
    expect(page.locator("#route-path")).not_to_contain_text("E8")
    arena.tap(position={"x": 128, "y": 155})
    lock = page.get_by_role("button", name="Lock order")
    expect(lock).to_be_enabled()
    with page.expect_response(lambda r: r.url.endswith("/order")) as locked:
        lock.tap()
    assert locked.value.ok
    expect(page.locator("#round-no")).to_have_text(re.compile(r"^0?2$"), timeout=15_000)
    view = page.request.get(f"/api/matches/{identity}").json()
    assert view["rounds"][0]["orders"]["red"]["path"] == [[4, 8], [4, 7]]
