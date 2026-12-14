"""The painted and announced relay windows agree in live play and archived rounds."""

from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from steel_onslaught.match.composition import build_event_factory
from steel_onslaught.v2.rules import Order, Seat
from steel_onslaught.v2.store import MatchStore
from tests.integration.test_v2_browser import ObservedPilots
from tests.integration.test_v2_browser import game as game

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(("opening", "width"), [("red", 1440), ("blue", 390)])
def test_relay_window_in_planning_and_recorded_rounds(
    game: tuple[Page, ObservedPilots], tmp_path: Path, opening: Seat, width: int
) -> None:
    page, _ = game
    page.set_viewport_size({"width": width, "height": 900})
    store = MatchStore(tmp_path / "relay.sqlite3", event_factory=build_event_factory())
    identity = store.create("human", arena="siding", opening=opening)
    first, second = ("West", "East") if opening == "red" else ("East", "West")
    active = page.locator("#relay-active")
    upcoming = page.locator("#relay-next")

    # Capture letters actually painted into the cached terrain, including the first
    # replay round, whose recorded nextGoals still names the *same* scoring cells.
    page.add_init_script("""
        const original = CanvasRenderingContext2D.prototype.fillText;
        CanvasRenderingContext2D.prototype.fillText = function(text,x,y,...args) {
          if (x===0 && y===0 && (text==="W" || text==="E")) {
            (window.relayMarks ||= new Set()).add(text);
          }
          return original.call(this,text,x,y,...args);
        };
    """)
    page.goto(f"/?planning#match={identity}")
    expect(active).to_have_text(f"{first} scores · R1\u20132")
    expect(upcoming).to_have_text(f"{second} opens R3")
    assert page.evaluate("Array.from(window.relayMarks).sort()") == ["E", "W"]

    hold = Order(path=(), action="Hold")
    for number in (1, 2):
        for seat in ("red", "blue"):
            store.lock(identity, seat, number, f"{seat}-{number}", hold)
        expect(page.locator("#round-no")).to_have_text(f"0{number + 1}", timeout=12_000)
        expect(page.locator("#order-panel")).to_be_visible()
        if number == 1:
            expect(active).to_have_text(f"{first} scores · R1\u20132")
            expect(upcoming).to_have_text(f"{second} opens R3")
    expect(active).to_have_text(f"{second} now scores · R3\u20134")
    expect(upcoming).to_have_text(f"{first} opens R5")

    # Both spawns sit on their nearest relay. Holding ends this fixture in R5.
    for number in (3, 4, 5):
        for seat in ("red", "blue"):
            store.lock(identity, seat, number, f"{seat}-{number}", hold)
    assert store.view(identity)["status"] == "finished"
    page.goto(f"/?archive#match={identity}&round=1")
    expect(active).to_have_text(f"{first} scores · R1\u20132")
    expect(upcoming).to_have_text(f"{second} opens R3")
    assert page.evaluate("Array.from(window.relayMarks).sort()") == ["E", "W"]
    page.get_by_role("button", name="Next round").click()
    expect(page.locator("#phase-label")).to_have_text("Outcome")
    expect(active).to_have_text(f"{first} scores · R1\u20132")
    page.get_by_role("button", name="Next round").click()
    expect(active).to_have_text(f"{second} now scores · R3\u20134")
    page.get_by_role("slider", name="Replay round").press("End")
    expect(active).to_contain_text(f"{first} now scores · R5")
    expect(upcoming).to_have_text("Closed R5")
    expect(page.locator("#next-relay-key")).to_be_hidden()


def test_aborted_planning_does_not_close_the_preceding_record(
    game: tuple[Page, ObservedPilots], tmp_path: Path
) -> None:
    page, _ = game
    store = MatchStore(tmp_path / "relay.sqlite3", event_factory=build_event_factory())
    identity = store.create("human", arena="siding", opening="blue")
    hold = Order(path=(), action="Hold")
    for number in (1, 2):
        for seat in ("red", "blue"):
            store.lock(identity, seat, number, f"{seat}-{number}", hold)
    page.goto(f"/#match={identity}")
    expect(page.locator("#round-no")).to_have_text("03")
    store.abort(identity)
    expect(page.locator("#relay-next")).to_have_text("Closed R3")
    page.goto(f"/?archive#match={identity}&round=2")
    expect(page.locator("#phase-label")).to_have_text("Outcome", timeout=10_000)
    expect(page.locator("#relay-active")).to_have_text("East scores · R1\u20132")
    expect(page.locator("#relay-next")).to_have_text("West opens R3")
    expect(page.locator("#spectator-title")).to_have_text("Aborted during round 3 planning")
    expect(page.locator("#spectator-text")).to_have_text("Round 2 was the last resolved round.")
    expect(page.get_by_role("button", name="Replay match")).to_be_enabled()
    expect(page.get_by_role("button", name="Start rematch")).to_be_enabled()


def test_last_scheduled_window_has_no_following_relay(
    game: tuple[Page, ObservedPilots], tmp_path: Path
) -> None:
    page, _ = game
    store = MatchStore(tmp_path / "relay.sqlite3", event_factory=build_event_factory())
    identity = store.create("human", arena="siding")
    for number in range(1, 13):
        for seat, step in (("red", (4, 8)), ("blue", (10, 6))):
            order = Order(path=(step,) if number == 1 else (), action="Hold")
            store.lock(identity, seat, number, f"{seat}-{number}", order)
    assert store.view(identity)["round"] == 12
    page.goto(f"/#match={identity}&round=11")
    expect(page.locator("#relay-active")).to_have_text("East now scores · R11\u201312")
    expect(page.locator("#relay-next")).to_have_text("Final window")
    expect(page.locator("#next-relay-key")).to_be_hidden()
    page.get_by_role("button", name="Next round").click()
    expect(page.locator("#relay-active")).to_have_text("East scores · R11\u201312")
    expect(page.locator("#relay-next")).to_have_text("Closed R12")
