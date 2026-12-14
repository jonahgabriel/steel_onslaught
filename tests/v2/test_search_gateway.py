"""Exercise the search arena's human entry point against its real local HTTP server."""

from __future__ import annotations

import importlib
import json
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

import pytest

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow import AdmissionResult, OrderCommand, SquadWorkflow

type Json = dict[str, Any]


@pytest.fixture
def arena(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    examples = Path(__file__).resolve().parents[2] / "examples" / "search-arena"
    monkeypatch.syspath_prepend(str(examples))
    serve = importlib.import_module("serve")
    (tmp_path / "play.html").write_text("Play")
    with serve.make_server(tmp_path) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def call(
    port: int,
    path: str,
    *,
    data: Json | None = None,
    cookie: str = "",
    headers: dict[str, str] | None = None,
) -> tuple[int, Json, str]:
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(
            "GET" if data is None else "POST",
            path,
            body=None if data is None else json.dumps(data),
            headers={"Cookie": cookie, "Content-Type": "application/json", **(headers or {})},
        )
        response = conn.getresponse()
        session_cookie = (response.getheader("Set-Cookie") or "").split(";")[0]
        return response.status, json.loads(response.read()), session_cookie
    finally:
        conn.close()


@pytest.mark.unit
def test_only_owner_can_lock_visible_choices_and_retry_once(arena: int) -> None:
    endpoint = "/api/matches"
    assert call(arena, endpoint, data={"size": True})[0] == 400
    assert call(arena, endpoint, data={"sight": None})[0] == 400
    assert call(arena, endpoint, data={"roundLimit": 25})[0] == 400
    assert call(arena, endpoint, data={"roundLimit": 12.0})[0] == 400
    assert call(arena, endpoint, data={}, headers={"Origin": "https://example.org"})[0] == 403
    assert call(arena, endpoint, data={}, headers={"Content-Type": "text/plain"})[0] == 415
    status, opening, cookie = call(arena, endpoint, data={})
    assert status == 201
    match = f"{endpoint}/{opening['id']}"
    assert call(arena, match)[0] == 404
    assert call(arena, match + "/replay", cookie=cookie)[0] == 409
    assert opening["observation"]["contacts"] == {}
    assert opening["observation"]["board"]["size"] == 48
    assert opening["observation"]["board"]["roundLimit"] == 24
    assert set(opening["options"]) == {"red-1", "red-2"}
    assert all("Attack" not in order for menu in opening["options"].values() for order in menu)
    choices = {unit: menu[0] for unit, menu in opening["options"].items()}
    bad = {**choices, "red-1": "0,0 Attack blue-1"}
    assert (
        call(arena, match + "/orders", data={"round": 1, "choices": bad}, cookie=cookie)[0] == 400
    )
    assert call(arena, match, cookie=cookie)[1] == opening
    data = {"round": 1, "choices": choices}
    assert call(arena, match + "/orders", data=data)[0] == 404
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(
            pool.map(lambda _: call(arena, match + "/orders", data=data, cookie=cookie), range(2))
        )
    assert replies[0] == replies[1]
    assert replies[0][0] == 200 and replies[0][1]["round"] == 2
    assert (
        call(arena, match + "/orders", data={"round": 1, "choices": bad}, cookie=cookie)[0] == 409
    )


@pytest.mark.unit
def test_human_orders_finish_and_unlock_canonical_replay(arena: int) -> None:
    choose = importlib.import_module("scenario").choose
    _, view, cookie = call(arena, "/api/matches", data={"size": 24, "sight": 5, "roundLimit": 12})
    assert view["observation"]["board"]["roundLimit"] == 12
    path = f"/api/matches/{view['id']}/orders"
    previous = []
    for _round in range(rules.ROUND_LIMIT):
        previous.append(view["observation"])
        data = {"round": view["round"], "choices": choose(view["observation"])}
        status, view, _ = call(arena, path, data=data, cookie=cookie)
        assert status == 200
        if view["finished"]:
            break
    assert view["finished"] and view["options"] == {} and view["observation"] is None
    assert call(arena, path, data=data, cookie=cookie)[1] == view
    assert call(arena, view["replay"])[0] == 404
    status, case, _ = call(arena, view["replay"], cookie=cookie)
    assert status == 200 and case["version"] == "search-arena-case.v1"
    assert case["views"]["red"] == previous
    assert case["result"]["sight"] == 5 and case["result"]["boardSize"] == 24
    assert case["result"]["winner"] == view["winner"]
    assert len(case["result"]["rounds"]) == len(previous)
    assert case["result"]["rounds"][-1]["state"]["scores"] == view["scores"]


@pytest.mark.unit
def test_partial_workflow_failure_keeps_the_same_turn_retryable(
    arena: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, view, cookie = call(arena, "/api/matches", data={})
    path = f"/api/matches/{view['id']}"
    data = {"round": 1, "choices": {k: v[0] for k, v in view["options"].items()}}
    submit = SquadWorkflow.submit
    commands = []

    def fail_second_command(workflow: SquadWorkflow, command: OrderCommand) -> AdmissionResult:
        commands.append(command.tank_id)
        if len(commands) == 2:
            raise RuntimeError("interrupted compute")
        return submit(workflow, command)

    with monkeypatch.context() as patch:
        patch.setattr(SquadWorkflow, "submit", fail_second_command)
        status, error, _ = call(arena, path + "/orders", data=data, cookie=cookie)
        assert status == 500 and "interrupted compute" not in str(error)
    assert len(commands) == 2
    assert call(arena, path, cookie=cookie)[1] == view
    assert call(arena, path + "/orders", data=data, cookie=cookie)[1]["round"] == 2


@pytest.mark.unit
def test_long_match_accepts_orders_after_round_twelve_and_expires_at_twenty_four(
    arena: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def stay_put(observation: Json) -> dict[str, str]:
        choices = {}
        for tank, info in observation["own"].items():
            x, y = info["position"]
            choices[tank] = f"{x},{y} Hold"
        return choices

    monkeypatch.setattr(importlib.import_module("serve"), "choose", stay_put)
    _, view, cookie = call(arena, "/api/matches", data={"roundLimit": 24})
    path = f"/api/matches/{view['id']}/orders"
    for number in range(1, 25):
        assert not view["finished"] and view["round"] == number
        assert view["observation"]["board"]["roundLimit"] == 24
        data = {"round": number, "choices": stay_put(view["observation"])}
        status, view, _ = call(arena, path, data=data, cookie=cookie)
        assert status == 200
    assert view["finished"] and view["round"] == 24
    _, case, _ = call(arena, view["replay"], cookie=cookie)
    assert len(case["result"]["rounds"]) == 24
    assert case["result"]["board"]["roundLimit"] == 24
