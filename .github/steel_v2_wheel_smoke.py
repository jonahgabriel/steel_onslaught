"""Exercise a packaged game through its installed CLI and public loopback API."""

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import Any
from urllib.request import Request, urlopen
from uuid import uuid4
from zipfile import ZipFile

from playwright.sync_api import Page, expect, sync_playwright


@contextmanager
def launched(executable: Path, data: Path) -> Iterator[str]:
    log = data.parent / "console.log"
    probe_dir = data.parent / "pilot-probe"
    probe_dir.mkdir(exist_ok=True)
    probe = probe_dir / "codex"
    probe.write_text('#!/bin/sh\n: > "$0.called"\nexit 78\n', encoding="utf-8")
    probe.chmod(0o700)
    with log.open("w") as output:
        process = subprocess.Popen(
            [str(executable), "v2", "--no-browser", "--port", "0", "--data-dir", str(data)],
            cwd=data.parent,
            env={**os.environ, "PATH": str(probe_dir) + os.pathsep + os.defpath},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    try:
        deadline = monotonic() + 30
        while monotonic() < deadline and process.poll() is None:
            match = re.search(r"http://127\.0\.0\.1:\d+/", log.read_text())
            if match:
                yield match[0].rstrip("/")
                assert not probe.with_suffix(".called").exists(), "Replay ran a pilot subprocess"
                return
            sleep(0.1)
        raise RuntimeError(f"Game failed to launch: {log.read_text()}")
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def api(
    origin: str, route: str, payload: dict[str, Any] | None = None, token: str = ""
) -> dict[str, Any]:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json", "X-SO-Token": token, "Origin": origin}
    with urlopen(Request(origin + route, data=data, headers=headers), timeout=8) as response:
        body = json.load(response)
    if not isinstance(body, dict):
        raise ValueError(f"Expected an object from {route}")
    return body


def check_relay_labels(page: Page, origin: str, game: dict[str, Any]) -> None:
    page.goto(f"{origin}/#match={game['id']}")
    number = game["round"]
    interval = game["board"]["goalInterval"]
    first = number - (number - 1) % interval
    last = first + interval - 1
    center = (game["board"]["size"] - 1) / 2
    side = (
        "West"
        if sum(x for x, _ in game["phaseGoals"]) / len(game["phaseGoals"]) < center
        else "East"
    )
    other = "East" if side == "West" else "West"
    active = page.locator("#relay-active")
    next_zone = page.locator("#relay-next")
    expect(active).to_be_visible()
    expect(next_zone).to_be_visible()
    change = " now" if number == first and number > 1 else ""
    expect(active).to_have_text(f"{side}{change} scores · R{first}\u2013{last}")
    expect(next_zone).to_have_text(f"{other} opens R{last + 1}")
    print(f"Installed UI at R{number}: {active.inner_text()} / {next_zone.inner_text()}.")


def play(origin: str, page: Page) -> dict[str, Any]:
    token = api(origin, "/api/bootstrap")["token"]
    selection = {
        "mode": "human",
        "arena": "siding",
        "matchup": "brawler-v-sniper",
        "cards": "smoke",
    }
    game = api(origin, "/api/matches", selection, token)
    assert game["board"]["arena"] == "siding" and game["board"]["matchup"] == "brawler-v-sniper"
    assert game["board"]["cards"] == "smoke" and game["current"]["redSmoke"] is True
    route = f"/api/matches/{game['id']}"
    deadline = monotonic() + 45
    submitted = set()
    while monotonic() < deadline:
        game = api(origin, route)
        if game["status"] == "finished":
            assert game["result"] and game["rounds"]
            assert game["rounds"][-1]["result"] == game["result"]
            first = game["rounds"][0]
            assert first["orders"]["red"]["action"] == "Smoke" and first["end"]["redSmoke"] is False
            return game
        assert game["status"] == "playing" and not game["pilotError"], game
        number = game["round"]
        if number not in submitted:
            if number in (1, 3):
                check_relay_labels(page, origin, game)
            goals = game["phaseGoals"]
            choice = min(
                game["options"],
                key=lambda option: (
                    min(abs(option["end"][0] - x) + abs(option["end"][1] - y) for x, y in goals),
                    len(option["path"]),
                ),
            )
            action = "Smoke" if number == 1 else "Hold"
            order = {"round": number, "path": choice["path"], "action": action}
            preview = api(origin, route + "/preview", order, token)
            expected = choice["path"]
            opponent = game["current"]["blue"]
            if opponent in expected:
                expected = expected[: expected.index(opponent)]
                assert preview["contested"] and preview["stop"]
            assert preview["path"] == expected
            assert preview["end"] == (expected[-1] if expected else game["current"]["red"])
            api(origin, route + "/order", {**order, "commandId": str(uuid4())}, token)
            submitted.add(number)
        sleep(0.1)
    raise RuntimeError(f"Game did not finish within 45s: {game['id']}, round {game['round']}")


def check_squad_grid(origin: str, page: Page) -> None:
    page.goto(origin + "/squad-grid?size=20&size=40")
    expect(page.get_by_role("status")).to_contain_text("20 through 64")
    page.locator("#run").click()
    expect(page.locator("#geometry")).to_contain_text("20 \u00d7 20")
    expect(page).to_have_url(origin + "/squad-grid?size=20")
    page.reload()
    expect(page.locator("#geometry")).to_contain_text("20 \u00d7 20")
    print("Repaired a duplicated size query with the visible 20-cell option and reloaded its URL.")
    for size in (40, 31):
        page.locator("#size").fill(str(size))
        with page.expect_response(
            re.compile(re.escape(f"{origin}/api/squad-grid?size={size}") + "$")
        ) as retrieved:
            page.locator("#run").click()
        assert retrieved.value.ok
        trial = retrieved.value.json()
        assert trial["board"]["size"] == size
        assert trial["initial"].get("size", 20) == size
        expect(page.locator("#geometry")).to_contain_text(f"{size} \u00d7 {size}")
        expect(page.locator("#round-label")).to_contain_text("Deployment")
        page.locator("#next").click()
        recorded = trial["rounds"][0]
        expect(page.locator("#round-label")).to_contain_text(f"Round {recorded['number']}")
        for tank, status in recorded["state"]["tanks"].items():
            x, y = status["position"]
            expect(page.locator(f"#roster [data-id='{tank}']")).to_contain_text(
                re.compile(rf"\(\s*{x},\s*{y}\s*\)")
            )
        page.locator("#timeline").focus()
        page.locator("#timeline").press("End")
        expect(page.locator("#round-label")).to_contain_text(
            f"Round {trial['rounds'][-1]['number']}"
        )
        expect(page.locator("#outcome")).to_contain_text(
            re.compile(re.escape(trial["winner"]), re.IGNORECASE)
        )
        print(
            f"Installed {size}x{size} grid: all four round-one tank positions matched. "
            f"{len(trial['rounds'])} public rounds."
        )


def check_squad_guilds(origin: str, page: Page, report: dict[str, Any]) -> None:
    page.goto(origin + "/squad-grid")
    page.locator("#size").fill("40")
    page.locator("#guild-setup summary").click()
    page.get_by_label("Red guild", exact=True).select_option("courier-p2")
    page.get_by_label("Blue guild", exact=True).select_option("foundry-p2")
    with page.expect_response(re.compile(re.escape(origin + "/api/squad-grid?") + ".*")) as read:
        page.get_by_role("button", name="Run trial").click()
    response = read.value
    assert response.ok
    trial = response.json()
    assert trial["board"]["size"] == 40
    for key in ("guilds", "effectiveStats", "initial", "rounds", "winner", "reason"):
        assert trial[key] == report[key], f"CLI and browser API differ on {key}"
    for label in ("Courier +2", "Foundry +2"):
        expect(page.locator("#active-guilds")).to_contain_text(label)
    for tank, stats in trial["effectiveStats"].items():
        roster = page.locator(f'#roster [data-id="{tank}"]')
        expect(roster).to_contain_text(f"{stats['max_steps']} steps")
        expect(roster).to_contain_text(f"{stats['attack_cost']} pressure/shot")
        expect(roster).to_contain_text(f"{stats['max_hull']} max hull")
    page.locator("#timeline").press("End")
    expect(page.locator("#outcome")).to_have_attribute("data-winner", trial["winner"])
    expect(page.locator("#outcome")).to_have_attribute("data-reason", trial["reason"])
    print(
        "Installed guild selectors matched every public CLI round with Courier +2 and Foundry +2."
    )


def check_featured_replay(origin: str, page: Page, recording: dict[str, Any]) -> None:
    page.goto(origin)
    play_recording = page.get_by_role("link", name="Watch 2v2 Luna replay")
    expect(play_recording).to_have_attribute("href", "/squad-replay")
    with page.expect_response(
        re.compile(re.escape(origin + "/api/squad-replay") + "$")
    ) as received:
        play_recording.click()
    assert received.value.ok
    trial = received.value.json()
    assert trial == recording
    digest = hashlib.sha256(
        json.dumps(trial, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert digest == "a2f7f7475672d199ced6f3cddbb704621b61d627b74f1ec8531a727cd056734e"
    assert trial["board"]["size"] == 40 and len(trial["rounds"]) == 11
    final = trial["rounds"][-1]
    assert final["number"] == 11 and final["state"]["scores"] == {"red": 0, "blue": 0}
    assert trial["winner"] == "blue" and trial["reason"] == "elimination"
    assert all(final["state"]["tanks"][tank]["hull"] == 0 for tank in ("red-1", "red-2"))
    expect(page.locator("#match-intro")).to_contain_text(
        "Red and Blue were both piloted by gpt-6-luna"
    )
    expect(page.locator("#geometry")).to_contain_text("40 \u00d7 40")
    page.get_by_label("Speed").select_option("4")
    page.get_by_role("button", name="Play", exact=True).click()
    expect(page.locator("#outcome")).to_have_attribute("data-winner", "blue", timeout=45_000)
    expect(page.locator("#outcome")).to_have_attribute("data-reason", "elimination")
    expect(page.locator("#round-label")).to_have_text("Round 11")
    expect(page.locator("#score")).to_have_text("Red 0 · Blue 0")
    page.get_by_role("link", name="2v2 grid trial").click()
    expect(page.get_by_role("button", name="Run trial")).to_be_visible()
    print(f"Featured 2v2 Luna recording: 40x40, R11 Blue elimination, 0-0. {digest}")


def main() -> None:
    wheel, executable, guild_report = (
        Path(argument).resolve(strict=True) for argument in sys.argv[1:]
    )
    assets = {
        "/": "index.html",
        "/style.css": "style.css",
        "/app.js": "app.js",
        "/squad-grid": "squad-grid.html",
        "/squad-grid.js": "squad-grid.js",
        "/squad-grid.css": "squad-grid.css",
        "/api/squad-replay": "freight-exchange-luna-control.json",
    }
    with ZipFile(wheel) as archive:
        content = {
            endpoint: archive.read(f"steel_onslaught/v2/web/{name}")
            for endpoint, name in assets.items()
        }
        assert all(content.values())
        recording = json.loads(content["/api/squad-replay"])
    with TemporaryDirectory() as temporary:
        data = Path(temporary) / "saved"
        with launched(executable, data) as origin:
            for endpoint, expected in content.items():
                with urlopen(origin + endpoint, timeout=5) as response:
                    assert response.read() == expected
            with sync_playwright() as browser_driver:
                browser = browser_driver.chromium.launch()
                try:
                    game = play(origin, browser.new_page())
                    check_squad_grid(origin, browser.new_page())
                    check_squad_guilds(
                        origin, browser.new_page(), json.loads(guild_report.read_bytes())
                    )
                    check_featured_replay(origin, browser.new_page(), recording)
                finally:
                    browser.close()
        with launched(executable, data) as origin:
            matches = api(origin, "/api/matches")["matches"]
            assert any(m["id"] == game["id"] and m["status"] == "finished" for m in matches)
            replay = api(origin, f"/api/matches/{game['id']}")
            assert replay["board"] == game["board"]
            assert replay["rounds"] == game["rounds"] and replay["result"] == game["result"]
        print(f"{wheel.name}: {len(content)} packaged web assets served. No pilot process started.")
        print(
            f"Siding brawler-v-sniper with Smoke finished {len(game['rounds'])} rounds. "
            f"{game['result']} Replay survived restart."
        )


if __name__ == "__main__":
    main()
