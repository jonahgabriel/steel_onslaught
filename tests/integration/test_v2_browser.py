"""Drive the playable, spectator, and archive flows through a real Chromium page."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from threading import Event, Lock, Thread

import pytest
from playwright.sync_api import Page, expect, sync_playwright

from steel_onslaught.match.composition import build_event_factory
from steel_onslaught.v2.rules import Order, State
from steel_onslaught.v2.server import make_server
from steel_onslaught.v2.store import MatchStore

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
    expect(page.locator("#highlights button")).to_have_count(0)
    page.get_by_role("slider", name="Replay round").focus()
    page.keyboard.press("End")
    expect(page.locator("#timeline")).to_have_value("5")
    page.get_by_role("button", name="Previous round").click()
    expect(page.locator("#timeline")).to_have_value("4")
    expect(page.locator("#report")).to_be_visible()
    assert page.request.get(f"/api/matches/{identity}").json()["rounds"] == view["rounds"]
    assert pilots.calls == calls

    # A link to one tactical choice plays just that round and keeps the result in view.
    page.goto(f"/#match={identity}&round=3")
    expect(page.locator("#timeline")).to_have_value("3")
    page.locator("#speed").select_option("4")
    expect(page.locator("#pause")).to_have_text("Play round")
    expect(page.locator("#timeline")).to_have_value("3")
    page.locator("#pause").click()
    expect(page.locator("#pause")).to_have_text("Play round")
    expect(page.locator("#timeline")).to_have_value("3")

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


def test_finished_highlights_seek_and_release_the_timeline(
    game: tuple[Page, ObservedPilots],
) -> None:
    page, _ = game
    page.get_by_role("button", name="Play a match").click()
    page.locator("#destination").select_option("4,6")
    for number in range(1, 13):
        page.get_by_role("button", name="Lock order").click()
        page.wait_for_function(
            """n => document.querySelector('#match').dataset.status === 'finished' ||
                 Number(document.querySelector('#round-no').textContent) > n""",
            arg=number,
        )
        if page.locator("#match").get_attribute("data-status") == "finished":
            break
    page.get_by_role("button", name="Blocked shot · R1").click()
    expect(page.locator("#phase-label")).to_have_text("Fire")
    expect(page.locator("#map-caption")).to_contain_text("shot at range 4")
    expect(page.locator("#stats .red .fleet-name")).to_contain_text("E7")
    expect(page.locator("#stats .red .score-line strong")).to_have_text("1 / 3")
    expect(page.locator("#pause")).to_have_text("Play")
    page.get_by_role("button", name="Relay denial · R2").click()
    expect(page.locator("#map-caption")).to_contain_text("Both tanks occupied it")
    page.get_by_role("slider", name="Replay round").press("Home")
    expect(page.locator("#timeline")).to_have_value("1")
    expect(page.locator("#map-caption")).not_to_contain_text("Both tanks occupied it")


def test_role_archive_uses_each_weapons_range(
    game: tuple[Page, ObservedPilots], tmp_path: Path
) -> None:
    page, _ = game
    store = MatchStore(tmp_path / "relay.sqlite3", event_factory=build_event_factory())
    identity = store.create("human", "brawler-v-sniper")
    hold = Order(path=(), action="Hold")
    attack = Order(path=(), action="Attack")
    rounds = [
        (
            Order(path=((5, 7), (4, 7), (4, 6)), action="Hold"),
            Order(path=((9, 7), (8, 7), (7, 7)), action="Hold"),
        ),
        (hold, Order(path=((6, 7), (5, 7)), action="Attack")),
        (hold, Order(path=((6, 7), (7, 7)), action="Hold")),
        (hold, attack),
        (Order(path=((4, 7),), action="Attack"), attack),
        (hold, hold),
    ]
    for n, orders in enumerate(rounds, 1):
        for seat, order in zip(("red", "blue"), orders, strict=True):
            store.lock(identity, seat, n, f"{seat}-{n}", order)
    assert store.view(identity)["status"] == "finished"
    page.goto(f"/#match={identity}")
    page.get_by_role("button", name="Blocked shot · R4").click()
    expect(page.locator("#map-caption")).to_contain_text("shot at range 4")
    page.get_by_role("button", name="Next round").click()
    expect(page.locator("#events")).to_contain_text("Red Brawler hit for 3 damage.")
    expect(page.locator("#events")).to_contain_text("Blue Sniper missed at range 3 (minimum 4).")
    page.get_by_role("button", name="Play round", exact=True).click()
    expect(page.locator("#phase-label")).to_have_text("Fire")
    expect(page.locator("#map-caption")).to_contain_text("Blue Sniper missed at range 3")


def test_human_can_choose_blue_opening_and_preview_its_score(
    game: tuple[Page, ObservedPilots],
) -> None:
    page, _ = game
    page.set_viewport_size({"width": 390, "height": 844})
    opening = page.get_by_role("combobox", name="First relay")
    expect(opening).to_have_value("red")
    opening.select_option("blue")
    page.get_by_role("button", name="Play a match").tap()
    expect(page.locator("#mode-label")).to_contain_text("First relay · Blue side")
    expect(page.locator("#board-mode")).to_contain_text("K8")
    expect(page.locator("#forecast-deltas")).to_contain_text("Blue · Hull 6 → 6 · Points 0 → 1")


def test_siding_trial_keeps_opening_and_loadouts_on_rematch(
    game: tuple[Page, ObservedPilots],
) -> None:
    page, pilots = game
    page.goto("/?arena=siding&matchup=brawler-v-sniper&opening=blue")
    expect(page.get_by_role("combobox", name="First relay")).to_have_value("blue")
    expect(page.locator("#arena")).to_have_value("siding")
    expect(page.locator("#matchup")).to_have_value("brawler-v-sniper")
    page.get_by_role("button", name="Watch Luna vs Luna").click()
    pilots.release.set()
    match = page.locator("#match")
    expect(match).to_have_attribute("data-status", "finished", timeout=20_000)
    first = match.get_attribute("data-id")
    expect(page.locator("#mode-label")).to_contain_text("First relay · Blue side")
    # Reopen via the archive with a fresh Red-side lobby. Rematch derives setup from the record.
    page.goto("/")
    expect(page.get_by_role("combobox", name="First relay")).to_have_value("red")
    page.get_by_role("button", name="Match archive").click()
    archived = page.locator(f'#match-list button[data-id="{first}"]')
    expect(archived).to_contain_text("First relay · Blue side")
    archived.click()
    page.get_by_role("button", name="Start rematch").click()
    expect(match).not_to_have_attribute("data-id", str(first))
    for identity in (first, match.get_attribute("data-id")):
        board = page.request.get(f"/api/matches/{identity}").json()["board"]
        assert board["arena"] == "siding"
        assert board["matchup"] == "brawler-v-sniper"
        assert board["opening"] == "blue"


def test_sniper_preview_explains_minimum_before_cover(
    game: tuple[Page, ObservedPilots], tmp_path: Path
) -> None:
    page, _ = game
    store = MatchStore(tmp_path / "relay.sqlite3", event_factory=build_event_factory())
    identity = store.create("human", "sniper-v-brawler")
    hold = Order(path=(), action="Hold")
    store.lock(identity, "red", 1, "red-1", Order(path=((5, 7), (4, 7), (4, 6)), action="Hold"))
    store.lock(identity, "blue", 1, "blue-1", Order(path=((9, 7), (8, 7), (7, 7)), action="Hold"))
    store.lock(identity, "red", 2, "red-2", hold)
    store.lock(identity, "blue", 2, "blue-2", Order(path=((6, 7), (5, 7)), action="Hold"))
    page.goto(f"/#match={identity}")
    expect(page.locator("#forecast-text")).to_contain_text("Sniper cannot hit at range 2")
    expect(page.locator("#forecast-text")).not_to_contain_text("blocks the shot")
