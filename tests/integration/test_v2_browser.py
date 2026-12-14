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
from steel_onslaught.v2.pilots import PilotIntent
from steel_onslaught.v2.rules import Matchup, Order, State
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
    expect(page.locator("#stats .red .score-line strong")).to_have_text("0 / 3")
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
    expect(page.locator("#mode-label")).to_contain_text("First relay · East")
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
    expect(page.locator("#mode-label")).to_contain_text("First relay · East")
    # Reopen via the archive with a fresh Red-side lobby. Rematch derives setup from the record.
    page.goto("/")
    expect(page.get_by_role("combobox", name="First relay")).to_have_value("red")
    page.get_by_role("button", name="Match archive").click()
    archived = page.locator(f'#match-list button[data-id="{first}"]')
    expect(archived).to_contain_text("First relay · East")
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


def test_smoke_draft_survives_reload_and_spends_one_card(
    game: tuple[Page, ObservedPilots], tmp_path: Path
) -> None:
    page, pilots = game
    store = MatchStore(tmp_path / "relay.sqlite3", event_factory=build_event_factory())
    historical = store.create("human")
    assert "cards" not in store.view(historical)["board"]
    page.goto(f"/?cards=smoke#match={historical}")
    expect(page.locator("#match")).to_have_attribute("data-id", historical)
    expect(page.get_by_role("radio", name=re.compile("Smoke"))).to_have_count(0)

    page.goto("/?cards=smoke")
    expect(page.get_by_role("combobox", name="Cards", exact=True)).to_have_value("smoke")
    page.get_by_role("button", name="Play a match").click()
    page.get_by_role("combobox", name="Choose destination").select_option("5,7")
    page.get_by_role("radio", name="Attack").check()
    forecast = page.locator("#forecast-text")
    expect(forecast).to_contain_text("Blue can spend Smoke")
    smoke = page.get_by_role("radio", name=re.compile("Smoke"))
    smoke.check()
    expect(page.locator("#smoke-help")).to_contain_text("zero pressure")
    expect(forecast).to_contain_text("If Blue holds")
    expect(forecast).to_contain_text("Red spends its Smoke card")
    page.reload()
    expect(smoke).to_be_checked()
    expect(forecast).to_contain_text("If Blue holds")
    page.get_by_role("button", name="Lock order").click()
    expect(page.locator("#round-no")).to_have_text("02", timeout=15_000)
    expect(page.locator("#order-panel")).to_be_visible(timeout=15_000)
    identity = page.locator("#match").get_attribute("data-id")
    view = page.request.get(f"/api/matches/{identity}").json()
    assert view["board"]["cards"] == "smoke"
    assert view["rounds"][0]["orders"]["red"] == {"action": "Smoke", "path": [[5, 7]]}
    assert view["current"]["redSmoke"] is False
    assert view["current"]["blueSmoke"] is True
    expect(smoke).to_be_disabled()
    assert not pilots.calls


@pytest.mark.parametrize("red_shoots", [True, False], ids=["red-sniper", "blue-standard"])
def test_smoke_replay_identifies_the_prevented_shot_and_rematches_with_fresh_cards(
    game: tuple[Page, ObservedPilots], tmp_path: Path, red_shoots: bool
) -> None:
    page, pilots = game
    store = MatchStore(tmp_path / "relay.sqlite3", event_factory=build_event_factory())
    setup: Matchup = "sniper-v-brawler" if red_shoots else "standard"
    identity = store.create("human", setup, cards="smoke")
    shooter, protected = ("Red", "Blue") if red_shoots else ("Blue", "Red")
    for number in range(1, 6):
        # The shooter wastes Smoke first. The other tank saves it for a clear shot.
        for seat in ("red", "blue"):
            if number == 1:
                order = Order(
                    path=((5, 7),) if seat == "red" else (),
                    action="Smoke" if seat == shooter.lower() else "Hold",
                )
            elif number == 2:
                order = Order(
                    path=((9, 7),) if seat == "blue" else (),
                    action="Attack" if seat == shooter.lower() else "Smoke",
                )
            else:
                order = Order(path=(), action="Hold")
            store.lock(identity, seat, number, f"{seat}-{number}", order)
    view = store.view(identity)
    assert view["status"] == "finished"
    assert "smokeStops" not in view["rounds"][0]
    assert view["rounds"][1]["smokeStops"][shooter.lower()]
    assert view["rounds"][1]["sight"]["blocker"] is None

    page.get_by_role("button", name="Match archive").click()
    page.locator(f'#match-list button[data-id="{identity}"]').click()
    expect(page.get_by_role("button", name="Smoke save · R1")).to_have_count(0)
    expect(page.get_by_role("button", name=re.compile("Blocked shot"))).to_have_count(0)
    page.get_by_role("button", name="Smoke save · R2").click()
    for area in ("#map-caption", "#events"):
        text = page.locator(area)
        expect(text).to_contain_text(re.compile(rf"{shooter}['\u2019]s shot", re.I))
        expect(text).to_contain_text(re.compile(rf"{protected}['\u2019]s Smoke", re.I))
        expect(text).not_to_contain_text(re.compile(r"blocked by (?:the |a )?wall", re.I))

    # Replay the same round from its start. Sample each caption in its own render frame.
    slider = page.get_by_role("slider", name="Replay round")
    slider.press("ArrowLeft")
    slider.press("ArrowRight")
    page.get_by_role("button", name="Play round", exact=True).click()
    read_phase = """name => document.querySelector('#phase-label').textContent === name &&
                            document.querySelector('#map-caption').textContent"""
    movement = page.wait_for_function(read_phase, arg="Movement").json_value()
    assert not re.search("Smoke|shot", movement, re.I)
    fire = page.wait_for_function(read_phase, arg="Fire").json_value()
    assert re.search(rf"{shooter}['\u2019]s shot", fire, re.I)
    assert re.search(rf"{protected}['\u2019]s Smoke", fire, re.I)

    page.get_by_role("button", name="Start rematch").click()
    match = page.locator("#match")
    expect(match).not_to_have_attribute("data-id", identity)
    expect(match).to_have_attribute("data-status", "playing")
    again = page.request.get(f"/api/matches/{match.get_attribute('data-id')}").json()
    assert again["board"]["cards"] == "smoke"
    assert again["current"]["redSmoke"] is True
    assert again["current"]["blueSmoke"] is True
    expect(page.get_by_role("radio", name=re.compile("Smoke"))).to_be_enabled()
    assert not pilots.calls


def test_wall_prevents_shot_before_smoke_in_archive(
    game: tuple[Page, ObservedPilots], tmp_path: Path
) -> None:
    page, _ = game
    store = MatchStore(tmp_path / "relay.sqlite3", event_factory=build_event_factory())
    identity = store.create("human", cards="smoke")
    store.lock(identity, "red", 1, "red-1", Order(path=((5, 7), (4, 7), (4, 6)), action="Smoke"))
    store.lock(identity, "blue", 1, "blue-1", Order(path=((9, 7), (8, 7), (7, 7)), action="Attack"))
    hold = Order(path=(), action="Hold")
    for number in range(2, 6):
        for seat in ("red", "blue"):
            store.lock(identity, seat, number, f"{seat}-{number}", hold)
    record = store.view(identity)["rounds"][0]
    assert record["sight"]["blocker"] == [5, 6]
    assert "smokeStops" not in record
    page.goto(f"/#match={identity}")
    page.get_by_role("button", name="Blocked shot · R1").click()
    expect(page.locator("#map-caption")).to_contain_text("Cover at F7 stopped Blue")
    expect(page.get_by_role("button", name=re.compile("Smoke save"))).to_have_count(0)


def test_pilot_intents_reveal_with_orders_and_effects_follow_the_replay_clock(
    game: tuple[Page, ObservedPilots], tmp_path: Path
) -> None:
    page, pilots = game
    store = MatchStore(tmp_path / "relay.sqlite3", event_factory=build_event_factory())
    identity = store.create("luna")
    unlocked_view = page.request.get(f"/api/matches/{identity}").json()
    store.lock(
        identity,
        "red",
        1,
        "red-1",
        Order(path=((5, 7), (4, 7)), action="Hold"),
        pilot_intent=PilotIntent.CAPTURE,
    )
    page.goto(f"/#match={identity}")
    expect(page.locator("#ready-list")).to_contain_text("Red locked")
    expect(page.locator("#report")).to_be_hidden()
    public = page.request.get(f"/api/matches/{identity}")
    assert public.json() == {**unlocked_view, "ready": {"red": True, "blue": False}}

    store.lock(
        identity,
        "blue",
        1,
        "blue-1",
        Order(path=((9, 7),), action="Attack"),
        pilot_intent=PilotIntent.ATTACK,
    )
    store.lock(
        identity,
        "red",
        2,
        "red-2",
        Order(path=((5, 7), (6, 7), (7, 7)), action="Hold"),
        pilot_intent=PilotIntent.CONTEST,
    )
    # Reconnect to a live game while one pilot has already committed its next order.
    page.reload()
    red = page.locator('#decisions [data-seat="red"]')
    blue = page.locator('#decisions [data-seat="blue"]')
    expect(page.locator("#report-no")).to_have_text("R01")
    expect(red.locator(".pilot-objective")).to_contain_text(PilotIntent.CAPTURE.value)
    expect(blue.locator(".pilot-objective")).to_contain_text(PilotIntent.ATTACK.value)
    assert PilotIntent.CONTEST.value not in page.request.get(f"/api/matches/{identity}").text()

    store.lock(
        identity,
        "blue",
        2,
        "blue-2",
        Order(path=((8, 7), (7, 7), (6, 7)), action="Hold"),
        pilot_intent=PilotIntent.COVER,
    )
    hold = Order(path=(), action="Hold")
    for number in range(3, 7):
        red_order = Order(path=((5, 7),), action="Hold") if number == 3 else hold
        store.lock(identity, "red", number, f"red-{number}", red_order)
        store.lock(identity, "blue", number, f"blue-{number}", hold)
    assert store.view(identity)["status"] == "finished"

    # Freeze at the opening frame so even the brief order reveal is inspected deterministically.
    page.clock.install(time="2030-01-01T00:00:00Z")
    page.clock.pause_at("2030-01-01T00:00:01Z")
    page.goto(f"/?archive=1#match={identity}&round=1")
    phase = page.locator("#phase-label")
    events = page.locator("#events")
    details = page.locator("#round-detail")
    points = page.locator("#stats .red .score-line strong")
    expect(phase).to_have_text("Orders")
    expect(red.locator(".order-path")).to_contain_text("Hold fire · F9 → F8 → E8")
    expect(blue.locator(".order-path")).to_contain_text("Attack · K8 → J8")
    expect(red.locator(".pilot-objective")).to_contain_text(PilotIntent.CAPTURE.value)
    expect(blue.locator(".pilot-objective")).to_contain_text(PilotIntent.ATTACK.value)
    for current, advance in (("Orders", 700), ("Movement", 1100)):
        expect(phase).to_have_text(current)
        assert not re.search(
            r"hits for 2|holds the objective alone and scores", events.inner_text()
        )
        expect(points).to_have_text("0 / 3")
        expect(details).to_be_hidden()
        page.clock.run_for(advance)
    expect(phase).to_have_text("Fire")
    expect(page.locator("#effects-title")).to_have_text("Fire result")
    expect(events).to_contain_text("Blue hits for 2 hull")
    expect(events).not_to_contain_text("holds the objective alone and scores")
    expect(points).to_have_text("0 / 3")
    expect(details).to_be_hidden()
    page.clock.run_for(1000)
    expect(phase).to_have_text("Outcome")
    expect(page.locator("#effects-title")).to_have_text("Observed result")
    expect(events).to_contain_text("Red holds the objective alone and scores")
    expect(points).to_have_text("1 / 3")
    expect(details).to_be_visible()

    slider = page.get_by_role("slider", name="Replay round")
    slider.press("ArrowRight")
    expect(page.locator("#report-no")).to_have_text("R02")
    expect(red.locator(".pilot-objective")).to_contain_text(PilotIntent.CONTEST.value)
    expect(blue.locator(".pilot-objective")).to_contain_text(PilotIntent.COVER.value)
    expect(red.locator(".order-path")).to_contain_text("E8 → F8 → G8 → H8")
    expect(blue.locator(".order-path")).to_contain_text("J8 → I8 → H8 → G8")
    expect(events).to_contain_text("swap", ignore_case=True)
    expect(events).to_contain_text("Red stopped at G8, short of the ordered H8")
    expect(events).to_contain_text("Blue stopped at H8, short of the ordered G8")
    slider.press("Home")
    expect(red.locator(".pilot-objective")).to_contain_text(PilotIntent.CAPTURE.value)
    expect(events).not_to_contain_text("swap", ignore_case=True)
    details.locator("summary").press("Enter")
    expect(page.locator("#round-json")).to_contain_text(PilotIntent.CAPTURE.value)
    page.get_by_role("button", name="Play round", exact=True).press("Enter")
    expect(phase).to_have_text("Orders")
    expect(details).to_be_hidden()
    expect(page.locator("#round-json")).to_have_text("")
    assert not pilots.calls


@pytest.mark.parametrize(
    ("mode", "red_intent", "blue_intent"),
    [
        ("luna", None, None),
        ("luna", PilotIntent.CONSERVE, None),
        ("luna", None, PilotIntent.SET_UP),
        ("human", None, None),
    ],
    ids=["legacy-luna", "red-only", "blue-only", "human-and-scripted"],
)
def test_archived_objectives_only_attribute_recorded_seats(
    game: tuple[Page, ObservedPilots],
    tmp_path: Path,
    mode: str,
    red_intent: PilotIntent | None,
    blue_intent: PilotIntent | None,
) -> None:
    page, pilots = game
    store = MatchStore(tmp_path / "relay.sqlite3", event_factory=build_event_factory())
    identity = store.create(mode)
    hold = Order(path=(), action="Hold")
    for seat, intent in (("red", red_intent), ("blue", blue_intent)):
        store.lock(identity, seat, 1, f"{seat}-1", hold, pilot_intent=intent)
    store.abort(identity)
    page.goto(f"/#match={identity}&round=1")
    report = page.locator("#report")
    expect(report).to_be_visible()
    note = page.locator("#intent-note")
    missing = re.compile(r"^Objective not recorded\.?$")
    expect(report.locator(".order-path")).to_have_count(2)
    if mode == "human":
        expect(report.locator(".pilot-objective:visible")).to_have_count(0)
        expect(note).to_be_hidden()
    elif not red_intent and not blue_intent:
        expect(note).to_have_text("Pilot objectives were not recorded for this round.")
        expect(report.get_by_text(missing)).to_have_count(0)
    else:
        expect(note).to_be_hidden()
        for seat, intent in (("red", red_intent), ("blue", blue_intent)):
            row = report.locator(f'[data-seat="{seat}"]')
            if intent:
                expect(row.locator(".pilot-objective")).to_contain_text(intent.value)
            else:
                expect(row.get_by_text(missing)).to_be_visible()
    assert not pilots.calls
