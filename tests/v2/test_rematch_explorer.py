"""Verify rematch projections and order links against two real scripted replays."""

from __future__ import annotations

import hashlib
import importlib
import json
import subprocess
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

pytestmark = pytest.mark.integration
BUILDER = Path(__file__).resolve().parents[2] / "examples" / "replay-explorer" / "build_site.py"


def build(output: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(BUILDER), "--output", str(output), *args],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.fixture(scope="module")
def rematches(tmp_path_factory: pytest.TempPathFactory) -> Path:
    site = tmp_path_factory.mktemp("rematch") / "site"
    result = build(site, "--rematch-demo")
    assert result.returncode == 0, result.stderr
    return site


def test_cross_season_comparison_uses_competitors_and_seat_relative_orders(rematches: Path) -> None:
    first, second = json.loads((rematches / "rematches.json").read_bytes())["games"]
    assert first["season"] != second["season"]
    assert first["teams"]["red"]["id"] == second["teams"]["blue"]["id"]
    assert first["teams"]["blue"]["id"] == second["teams"]["red"]["id"]
    assert (
        first["teams"]["red"]["rounds"][0]["stateKey"]
        != second["teams"]["blue"]["rounds"][0]["stateKey"]
    )
    for game in (first, second):
        archive = json.loads((rematches / "records" / f"{game['caseId']}.json").read_bytes())[
            "result"
        ]
        board = archive["board"]
        for seat, team in game["teams"].items():
            for comparison, recorded in zip(team["rounds"], archive["rounds"], strict=True):
                expected_tanks = {
                    tank for tank in recorded["orders"] if tank.startswith(seat + "-")
                }
                assert {item["tank"] for item in comparison["orders"]} == expected_tanks
                for item in comparison["orders"]:
                    source = recorded["orders"][item["tank"]]
                    path = source["path"]
                    if board["enemyRelays"][seat] == "west":
                        path = [[board["size"] - 1 - x, board["size"] - 1 - y] for x, y in path]
                    target = int(source["target"].split("-")[1]) if source["target"] else None
                    assert json.loads(item["signature"]) == [path, source["action"], target]
                    assert item["node"] == f"r{recorded['number']}:order:{item['tank']}"


def test_manifest_preserves_existing_output_on_invalid_mapping(
    rematches: Path, tmp_path: Path
) -> None:
    games = json.loads((rematches / "rematches.json").read_bytes())["games"]
    cases = [
        argument
        for game in games
        for argument in ("--case", str(rematches / "records" / f"{game['caseId']}.json"))
    ]
    matches = [
        {
            "game": game["id"],
            "season": game["season"],
            "red": game["teams"]["red"]["id"],
            "blue": game["teams"]["blue"]["id"],
        }
        for game in games
    ]
    manifest = tmp_path / "meetings.json"
    manifest.write_text(json.dumps({"version": 1, "matches": matches}))
    rebuilt = tmp_path / "rebuilt"
    result = build(rebuilt, "--rematch-manifest", str(manifest), *cases)
    assert result.returncode == 0, result.stderr
    assert (rebuilt / "rematches.json").read_bytes() == (rematches / "rematches.json").read_bytes()
    for bad_match in (
        {**matches[0], "game": "absent"},
        {**matches[0], "red": matches[0]["blue"]},
        {**matches[0], "red": "fern", "blue": "sage"},
    ):
        manifest.write_text(json.dumps({"version": 1, "matches": [bad_match, matches[1]]}))
        destination = tmp_path / "unpublished"
        destination.mkdir(exist_ok=True)
        result = build(destination, "--rematch-manifest", str(manifest), *cases)
        assert result.returncode != 0
        assert list(destination.iterdir()) == []


@pytest.mark.parametrize(
    ("selected", "blocks", "valid"),
    [
        ([], (b"", b""), True),
        ([], (b"game", b"game"), False),
        (["old"], (b"game A", b"game B"), False),
        (["old"], (b"game A", b"both games"), False),
    ],
)
def test_declared_archives_require_consistent_delivery_receipts(
    monkeypatch: pytest.MonkeyPatch, selected: list[str], blocks: tuple[bytes, bytes], valid: bool
) -> None:
    monkeypatch.syspath_prepend(str(BUILDER.parent))
    project = importlib.import_module("rematch").return_scouting
    receipts = [
        {
            "round": number,
            "sourceIds": selected,
            "promptSha256": "1" * 64,
            "archiveSha256": hashlib.sha256(block).hexdigest(),
            "archiveBytes": len(block),
        }
        for number, block in enumerate(blocks, 1)
    ]
    seat = {"selected": selected, "selectionPromptSha256": "2" * 64, "deliveries": receipts}
    study = {"version": "return-scouting.v1", "eligible": ["old"], "seats": {"red": seat}}
    if valid:
        assert project(study, "red", 2, {})["history"] is None
    else:
        with pytest.raises(ValueError, match="Invalid delivered archive receipt"):
            project(study, "red", 2, {})


def test_rematch_links_select_the_physical_tank_order_on_both_boards(rematches: Path) -> None:
    games = json.loads((rematches / "rematches.json").read_bytes())["games"]
    competitor = games[0]["teams"]["red"]["id"]
    handler = partial(SimpleHTTPRequestHandler, directory=str(rematches))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            with sync_playwright() as playwright, playwright.chromium.launch() as browser:
                page = browser.new_page(base_url=f"http://127.0.0.1:{server.server_port}")
                page.goto("/")
                page.get_by_role("link", name="Compare rematches", exact=True).click()
                page.locator("#team").select_option(competitor)
                # The openings align after rotation. In round two, Rook's new sniper
                # attacks where its brawler previously held fire.
                page.locator("#round").select_option("1")
                page.locator("#first-change").click()
                expect(page.locator("#round")).to_have_value("2")
                page.reload()
                expect(page.locator("#team")).to_have_value(competitor)
                expect(page.locator("#round")).to_have_value("2")
                for game in games:
                    seat = next(
                        side for side, team in game["teams"].items() if team["id"] == competitor
                    )
                    link = page.locator(f'.encounter[data-game="{game["id"]}"] a[data-slot="1"]')
                    href = link.get_attribute("href")
                    assert href is not None
                    node = f"r2:order:{seat}-1"
                    assert parse_qs(urlsplit(href).query) == {
                        "game": [game["id"]],
                        "round": ["2"],
                        "node": [node],
                    }
                    link.click()
                    expect(page.locator("#trial")).to_have_attribute("data-selected-node", node)
                    page.go_back()
                    expect(page.locator("#round")).to_have_value("2")
        finally:
            server.shutdown()
            worker.join(timeout=5)
