"""Compare the optional guild selection, recorded caps, and displayed tank stats."""

from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import Page, expect

from tests.integration.test_v2_browser import ObservedPilots
from tests.integration.test_v2_browser import game as game

pytestmark = pytest.mark.integration


def _expect_roster(page: Page, stats: dict[str, dict[str, int]]) -> None:
    for tank_id, values in stats.items():
        row = page.locator(f'#roster [data-id="{tank_id}"]')
        expect(row).to_contain_text(f"{values['max_steps']} steps")
        expect(row).to_contain_text(f"{values['attack_cost']} pressure/shot")
        expect(row).to_contain_text(f"{values['max_hull']} max hull")


def test_guild_stats_and_history_follow_the_selected_team(
    game: tuple[Page, ObservedPilots],
) -> None:
    page, pilots = game
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/squad-grid")
    summary_toggle = page.locator("summary").filter(has_text="Guilds")
    expect(summary_toggle).to_be_visible()
    summary_toggle.tap()
    red = page.get_by_role("combobox", name="Red guild", exact=True)
    blue = page.get_by_role("combobox", name="Blue guild", exact=True)
    expect(red).to_be_visible()
    expect(blue).to_be_visible()
    options = [("courier-p2", "foundry-m1"), ("foundry-m1", "courier-p2")]
    runs: list[dict[str, dict[str, int]]] = []
    for red_choice, blue_choice in options:
        red.select_option(red_choice)
        blue.select_option(blue_choice)
        with page.expect_response(lambda r: urlsplit(r.url).path == "/api/squad-grid") as reply:
            page.get_by_role("button", name="Run trial").tap()
        assert reply.value.ok
        query = {"size": ["20"], "redGuild": [red_choice], "blueGuild": [blue_choice]}
        assert parse_qs(urlsplit(reply.value.url).query) == query
        data = reply.value.json()
        for seat, choice in (("red", red_choice), ("blue", blue_choice)):
            guild = data["guilds"][seat]
            assert guild["guild"] == choice.split("-")[0]
            assert guild["tier"] == (2 if choice == "courier-p2" else -1)
            signed_tier = f"{guild['tier']:+d}".replace("-", "\N{MINUS SIGN}")
            expect(page.locator("#active-guilds")).to_contain_text(
                f"{seat.title()} · {guild['guild'].title()} {signed_tier}"
            )
        stats = data["effectiveStats"]
        assert set(stats) == {"red-1", "red-2", "blue-1", "blue-2"}
        _expect_roster(page, stats)
        expect(page.locator("#movement-note")).to_have_text("Neutral tanks move up to 4 cells")
        expect(page.locator("#relay-goals")).to_contain_text("from 4 to 6 cells per round")
        expect(page.locator("#relay-goals")).not_to_contain_text("up to 4 cells")
        assert parse_qs(urlsplit(page.url).query) == query
        for tank_id, caps in stats.items():
            hull = data["initial"]["tanks"][tank_id]["hull"]
            assert hull == caps["max_hull"]
            expect(page.locator(f'#roster [data-id="{tank_id}"]')).to_contain_text(f"{hull} hull")
        assert page.evaluate("document.documentElement.scrollWidth") == 390
        if red_choice == "courier-p2":
            first_route = data["rounds"][0]["paths"]["red-1"]
            assert len(first_route) == 6
            page.get_by_role("button", name="Next round").tap()
            page.get_by_text("Resolved routes", exact=True).tap()
            x, y = first_route[-1]
            route = page.locator("#feed details li").filter(has_text="Red 1 ·")
            expect(route).to_contain_text(f"({x}, {y})")
            expect(page.locator('#roster [data-id="red-1"]')).to_contain_text(f"({x}, {y})")
        runs.append(stats)

    assert runs[0]["red-1"]["max_steps"] == 6
    assert runs[0]["red-1"]["max_hull"] == 4
    assert runs[0]["blue-2"]["attack_cost"] == 4
    assert runs[0]["blue-2"]["max_hull"] == 7
    page.go_back()
    expect(red).to_have_value(options[0][0])
    expect(blue).to_have_value(options[0][1])
    _expect_roster(page, runs[0])
    page.go_forward()
    expect(red).to_have_value(options[1][0])
    expect(blue).to_have_value(options[1][1])
    _expect_roster(page, runs[1])
    page.reload()
    _expect_roster(page, runs[1])
    assert not pilots.calls


@pytest.mark.parametrize(
    ("route", "endpoint"),
    [
        ("/squad-grid?size=20", "/api/squad-grid"),
        ("/squad-replay?size=20&redGuild=courier-p2&blueGuild=foundry-m1", "/api/squad-replay"),
    ],
)
def test_neutral_trial_and_recorded_luna_keep_original_stats(
    game: tuple[Page, ObservedPilots], route: str, endpoint: str
) -> None:
    page, pilots = game
    with page.expect_response(lambda r: urlsplit(r.url).path == endpoint) as reply:
        page.goto(route)
    assert reply.value.ok
    data = reply.value.json()
    assert "guilds" not in data and "effectiveStats" not in data
    expect(page.locator("#round-label")).to_have_text("Deployment")
    expect(page.locator("#active-guilds")).to_be_hidden()
    expect(page.locator("#roster")).not_to_contain_text("max hull")
    expect(page.locator("#relay-goals")).to_contain_text(
        "A route can cover up to 4 cells per round."
    )
    for tank_id, tank in data["initial"]["tanks"].items():
        row = page.locator(f'#roster [data-id="{tank_id}"]')
        expect(row).to_contain_text(tank["loadout"], ignore_case=True)
        expect(row).to_contain_text(f"{tank['hull']} hull")
    if endpoint == "/api/squad-replay":
        assert not urlsplit(reply.value.url).query
        expect(page.get_by_text("Guilds", exact=True)).to_be_hidden()
        expect(page.get_by_role("button", name="Run trial")).to_be_hidden()
    assert not pilots.calls
