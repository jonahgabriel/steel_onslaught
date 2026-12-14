"""Check theme changes on a standalone replay, optional terrain study and local game."""

import argparse
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Page, Request, sync_playwright

# Track player-visible state independently of the presentation parameters in the URL.
CONTROLS = {
    "replay": "#game,#seek,#score,#orders,#inspect,[data-view][aria-pressed=true]",
    "maps": "#map,#seed,#kit,#seek,#score0,#score1,#turn",
    "play": "#seed,#mapSeed,#policy,#score,#units,#ready,#who",
}


def prepare(page: Page, client: str) -> None:
    if client == "play":
        page.locator("#kits button").first.click()
        page.click("#start")
        page.click("#wait")
        assert page.is_enabled("#lock")
    elif client == "replay":
        page.click("#restart")
        page.click("[data-view=blue]")
        page.click("#next")
        page.locator("#orders [data-focus]").first.click()
    else:
        page.locator("#seek").evaluate(
            "el => { el.value = 1; el.dispatchEvent(new Event('input')); }"
        )
    page.click("#zoom")


def state(page: Page, client: str) -> list[str]:
    values: list[str] = page.locator(CONTROLS[client]).evaluate_all(
        "els => els.map(el => el.value || el.textContent)"
    )
    return values


def selection(page: Page) -> tuple[str, str]:
    theme = page.input_value("#steel-theme")
    assert page.get_attribute("html", "data-onex-theme") == f"steel.theme.{theme}"
    assert page.evaluate(
        """() => {
          const root = document.documentElement, css = getComputedStyle(root);
          return ['id','digest','revision'].every(k => {
            const expected = root.getAttribute('data-onex-theme' + (k==='id'?'':'-'+k));
            return expected && css.getPropertyValue('--onex-theme-' + k).trim() === expected;
          });
        }"""
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    return theme, page.input_value("#steel-markers")


def check(page: Page, client: str, url: str) -> None:
    page.goto(url)
    prepare(page, client)
    before = state(page, client)
    zoom = page.inner_text("#zoom")
    requests: list[str] = []

    def record(request: Request) -> None:
        requests.append(request.url)

    page.on("request", record)
    board = page.locator("#variant" if client == "maps" else "#board")
    page.select_option("#steel-markers", "classic")
    paintings = set()
    for theme in ("field", "blueprint", "foundry"):
        page.select_option("#steel-theme", theme)
        assert selection(page) == (theme, "classic")
        assert state(page, client) == before
        paintings.add(board.screenshot())
    assert len(paintings) == 3, "Palette must reach the board"
    page.select_option("#steel-markers", "crests")
    assert selection(page) == ("foundry", "crests")
    assert board.screenshot() not in paintings, "Marker geometry must change"
    assert state(page, client) == before

    page.click("#steel-roll")
    rolled = selection(page)
    assert rolled != ("foundry", "crests")
    assert state(page, client) == before
    params = parse_qs(urlsplit(page.url).fragment)
    assert 0 <= int(params["themeSeed"][0]) < 2**32
    assert (params["theme"][0], params["markers"][0]) == rolled
    if client == "replay":
        assert page.get_attribute("#permalink", "href") == "#" + urlsplit(page.url).fragment
        assert "zoom" in (page.get_attribute("#board", "class") or "")
    if client == "maps":
        original = page.url
        page.click("#compare-layouts")
        assert page.url == original
        if page.is_visible("#launch"):
            link = page.get_attribute("#launch", "href")
            assert link and parse_qs(urlsplit(link).fragment)["theme"] == [rolled[0]]
    assert page.inner_text("#zoom") == zoom
    # An agent can supply just the seed. It must resolve to the bookmarked choice.
    page.evaluate("window.SteelTheme.choose({theme: 'foundry', markers: 'crests'})")
    assert selection(page) == ("foundry", "crests")
    page.evaluate(
        "seed => window.SteelTheme.choose({themeSeed: seed})", int(params["themeSeed"][0])
    )
    assert selection(page) == rolled
    assert page.evaluate(
        """() => {
          const invalid = [{theme:'unknown', markers:'classic'}, {themeSeed:-1},
            {themeSeed:2**32}, {theme:'field',markers:'classic',seed:1}, {themeSeed:1.5}];
          return invalid.every(value => {
            try { window.SteelTheme.choose(value); return false; }
            catch (e) { return e instanceof TypeError; }
          });
        }"""
    )
    assert selection(page) == rolled
    assert state(page, client) == before
    page.remove_listener("request", record)
    assert not requests, f"Theme switch sent requests: {requests}"

    page.reload()
    assert selection(page) == rolled
    assert parse_qs(urlsplit(page.url).fragment) == params
    # Camera zoom and unsubmitted human orders are local, outside a phase link.
    if client != "play":
        assert state(page, client) == before


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Rendered replay URL")
    parser.add_argument("--maps", help="Terrain study URL")
    parser.add_argument("--play", help="Local human game lobby URL")
    args = parser.parse_args()
    errors: list[str] = []
    with sync_playwright() as runner:
        browser = runner.chromium.launch()
        for client, url in (("replay", args.url), ("maps", args.maps), ("play", args.play)):
            if not url:
                continue
            for width, height in ((1376, 880), (320, 700)):
                page = browser.new_page(viewport={"width": width, "height": height})
                page.set_default_timeout(6000)
                page.on("pageerror", lambda error: errors.append(str(error)))
                check(page, client, url)
                assert not errors, errors
                page.close()
                print(f"{client} · {width}x{height} · palettes, markers, state and bookmark passed")
        browser.close()


if __name__ == "__main__":
    main()
