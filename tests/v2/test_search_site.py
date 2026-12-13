"""Exercise the normal arena launch, human match, archived replay and Luna adapter."""

import importlib
import json
import runpy
import subprocess
import sys
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
from playwright.sync_api import expect, sync_playwright

from steel_onslaught.v2 import pilots

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "search-arena"
pytestmark = pytest.mark.integration


def test_build_and_play_a_complete_match(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    site = tmp_path / "site"
    subprocess.run(
        [sys.executable, str(EXAMPLE / "build_site.py"), "--demo", "--output", str(site)],
        check=True,
        timeout=60,
    )
    monkeypatch.syspath_prepend(EXAMPLE)
    gateway = importlib.import_module("serve")
    with gateway.make_server(site) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with sync_playwright() as engine, engine.chromium.launch() as browser:
                page = browser.new_page(base_url=f"http://127.0.0.1:{server.server_port}")
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto("/")
                expect(page.locator("#replay")).to_be_visible()
                page.locator("#first-contact").click()
                assert int(page.locator("#round").input_value()) > 1
                page.locator("#perspective").select_option("observer")
                page.get_by_role("link", name="Play a match").click()
                page.get_by_role("button", name="New match").click()
                for number in range(1, 25):
                    expect(page.locator("#state-label")).to_have_text(f"Round {number} of 24")
                    with page.expect_response(
                        lambda response: response.url.endswith("/orders")
                    ) as reply:
                        page.get_by_role("button", name="Lock orders").click()
                    assert reply.value.ok
                    if reply.value.json()["finished"]:
                        break
                expect(page.locator("#state-label")).to_have_text("Match complete")
                href = page.locator("#download-replay").get_attribute("href")
                assert href
                archived = page.request.get(href).json()["result"]
                assert archived["winner"] in {"red", "blue", "draw"}
                assert archived["board"]["roundLimit"] == 24
                page.get_by_role("link", name="Replay this match").click()
                expect(page.locator("#replay")).to_be_visible()
                expect(page.locator("#round")).to_be_enabled()
                assert not errors
        finally:
            server.shutdown()
            worker.join(5)


def test_both_luna_pilots_receive_independent_frames_before_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, list[dict[str, Any]]] = {"red": [], "blue": []}

    def select(prompt: str, schema: dict[str, Any], codex_home: Path | None) -> str:
        view = json.loads(prompt.split("\n", 1)[1])
        seat = view["seat"]
        assert all(tank.startswith(seat + "-") for tank in schema["required"])
        if not seen[seat]:
            assert not view["contacts"]
        seen[seat].append(view)
        return json.dumps(
            {tank: options["enum"][0] for tank, options in schema["properties"].items()}
        )

    monkeypatch.syspath_prepend(EXAMPLE)
    monkeypatch.setattr(pilots, "request_luna_json", select)
    build = runpy.run_path(str(EXAMPLE / "build_site.py"))["build"]
    site = tmp_path / "site"
    build(site, size=48, sight=8, luna=True, round_limit=12)
    record = site / "case.json"
    case = json.loads(record.read_bytes())
    assert case["views"] == seen
    assert case["result"]["board"]["roundLimit"] == 12
    assert case["result"]["pilots"] == dict.fromkeys(seen, pilots.LUNA_MODEL)
    with pytest.raises(ValueError, match="empty output directory"):
        build(site, size=48, sight=8, luna=True)
    assert json.loads(record.read_bytes()) == case


def test_luna_handoff_cli_edits_only_named_recipient_and_displays_instruction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(EXAMPLE)
    scenario = importlib.import_module("scenario")
    projection = importlib.import_module("search_rules")
    author = importlib.import_module("handoff")
    predecessor = scenario.run_demo(24, 8, pilot_name=pilots.LUNA_MODEL, match_id="predecessor")
    source = tmp_path / "predecessor.json"
    source.write_text(json.dumps(predecessor))
    site = tmp_path / "successor"
    note = "Keep the squad in mutual support."
    granted: list[str] = []

    def debrief(prompt: str, schema: dict[str, Any], codex_home: Path | None) -> str:
        assert schema["required"] == ["instruction"]
        assert json.loads(prompt.split("\n", 1)[1])["side"] == "red"
        return json.dumps({"instruction": note})

    def select(prompt: str, schema: dict[str, Any], codex_home: Path | None) -> str:
        view = json.loads(prompt.rsplit("\n", 1)[1])
        base, expected_schema = projection.model_prompt(view)
        header, state = base.rsplit("\n", 1)
        expected = (
            f"{header}\nOptional tactics instruction from your predecessor: {note}\n{state}"
            if view["seat"] == "blue"
            else base
        )
        assert prompt == expected and schema == expected_schema
        granted.append(view["seat"])
        return json.dumps(scenario.choose(view))

    monkeypatch.setattr(author, "request_luna_json", debrief)
    monkeypatch.setattr(pilots, "request_luna_json", select)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "build_site.py",
            "--luna",
            "--size",
            "24",
            "--inherit-from",
            str(source),
            "--mentor-seat",
            "red",
            "--recipient-seat",
            "blue",
            "--output",
            str(site),
        ],
    )
    runpy.run_path(str(EXAMPLE / "build_site.py"), run_name="__main__")
    case = json.loads((site / "case.json").read_bytes())
    handoff = case["result"]["handoff"]
    assert granted.count("red") == granted.count("blue") == len(case["result"]["rounds"])
    assert handoff["sourceResultSha256"] == predecessor["resultSha256"]
    assert handoff["recipientSeat"] == "blue"
    assert handoff["instruction"] == note
    gateway = importlib.import_module("serve")
    with gateway.make_server(site) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with sync_playwright() as engine, engine.chromium.launch() as browser:
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                expect(page.locator("#handoff-instruction")).to_have_text(note)
                expect(page.locator("#handoff-seats")).to_have_text(
                    "Red in predecessor wrote this for Blue."
                )
        finally:
            server.shutdown()
            worker.join(5)
