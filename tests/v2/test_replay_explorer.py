"""Exercise the portable workflow explorer with an offline match and a real browser."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from functools import partial
from graphlib import TopologicalSorter
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlencode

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
def demo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    site = tmp_path_factory.mktemp("replay-explorer") / "site"
    process = build(site, "--demo")
    assert process.returncode == 0, process.stderr
    return site


def test_trace_reproduces_all_events_and_joins_every_locked_order(demo: Path) -> None:
    (fixture,) = json.loads((demo / "season.json").read_bytes())["games"]
    wrapper = json.loads((demo / fixture["record"]).read_bytes())
    trace = json.loads((demo / "traces" / f"{fixture['id']}.json").read_bytes())
    assert (trace["fixtureId"], trace["caseId"], trace["resultSha256"]) == (
        fixture["id"],
        wrapper["case_id"],
        wrapper["result_sha256"],
    )
    rounds = wrapper["result"]["rounds"]
    assert trace["roundCount"] == len(rounds) > 0
    nodes = {node["id"]: node for node in trace["nodes"]}
    assert len(nodes) == len(trace["nodes"])
    dependencies: TopologicalSorter[str] = TopologicalSorter()
    for edge in trace["edges"]:
        assert edge["from"] in nodes and edge["to"] in nodes
        dependencies.add(edge["to"], edge["from"])
    assert set(dependencies.static_order()) == set(nodes)
    assert sum(node["kind"] == "event" for node in nodes.values()) == sum(
        len(turn["events"]) for turn in rounds
    )
    for turn in rounds:
        prefix = f"r{turn['number']}:"
        resolved = nodes[prefix + "resolve"]
        locks = {
            edge["from"]
            for edge in trace["edges"]
            if edge["to"] == resolved["id"] and edge["kind"] == "cause"
        }
        assert locks == {prefix + "lock:" + tank for tank in turn["orders"]}
        assert {nodes[lock]["detail"]["eventId"] for lock in locks} == set(
            resolved["detail"]["causedBy"]
        )
        for idx, event in enumerate(turn["events"]):
            node = nodes[f"{prefix}e{idx}"]
            assert node["eventIndex"] == idx
            assert all(node["detail"][key] == value for key, value in event.items())


@pytest.mark.parametrize("field", ["result_sha256", "experiment_id", "board"])
def test_rejects_tampered_record_and_preserves_existing_site(
    demo: Path, tmp_path: Path, field: str
) -> None:
    (fixture,) = json.loads((demo / "season.json").read_bytes())["games"]
    wrapper = json.loads((demo / fixture["record"]).read_bytes())
    if field == "board":
        wrapper["result"]["board"]["walls"] = []
        raw = json.dumps(
            wrapper["result"], sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        wrapper["result_sha256"] = hashlib.sha256(raw.encode()).hexdigest()
    else:
        wrapper[field] = "0" * 64
    corrupt = tmp_path / "case.json"
    corrupt.write_text(json.dumps(wrapper), encoding="utf-8")
    output = tmp_path / "unpublished"
    assert build(output, "--case", str(corrupt)).returncode != 0
    assert not (output / "index.html").exists()
    occupied = tmp_path / "existing"
    occupied.mkdir()
    (occupied / "index.html").write_text("Previous site", encoding="utf-8")
    assert build(occupied, "--demo").returncode != 0
    assert (occupied / "index.html").read_text(encoding="utf-8") == "Previous site"


def test_event_deep_link_and_planning_selection_control_the_board(demo: Path) -> None:
    (fixture,) = json.loads((demo / "season.json").read_bytes())["games"]
    trace = json.loads((demo / "traces" / f"{fixture['id']}.json").read_bytes())
    event = next(node for node in trace["nodes"] if node["kind"] == "event")
    query = urlencode(
        {"game": fixture["id"], "round": event["round"], "event": event["eventIndex"]}
    )
    handler = partial(SimpleHTTPRequestHandler, directory=str(demo))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            with sync_playwright() as playwright, playwright.chromium.launch() as browser:
                page = browser.new_page(base_url=f"http://127.0.0.1:{server.server_port}")
                faults: list[str] = []
                page.on("pageerror", lambda error: faults.append(str(error)))
                page.goto("/replay.html?" + query)
                trial = page.locator("#trial")
                expect(trial).to_have_attribute("data-selected-node", event["id"])
                expect(page.locator("#timeline")).to_have_value(str(event["round"]))
                expect(page.locator("#selection-note")).to_be_visible()
                resolve = f"r{event['round']}:resolve"
                page.locator(f'[data-trace-expand="{resolve}"]').click()
                nested_lock = page.locator('[data-trace-expand*=":lock:"]').first
                nested_lock.click()
                expect(nested_lock).to_have_attribute("aria-expanded", "true")
                expect(trial).to_have_attribute("data-selected-node", event["id"])
                plan = f"r{event['round']}:plan:red"
                page.locator(f'button[data-trace-node="{plan}"]').click()
                expect(trial).to_have_attribute("data-selected-event", "")
                expect(trial).to_have_attribute("data-selected-node", plan)
                page.reload()
                expect(trial).to_have_attribute("data-selected-node", plan)
                expect(page.locator("#squad-board")).to_be_visible()
                assert not faults
        finally:
            server.shutdown()
            worker.join(timeout=5)
