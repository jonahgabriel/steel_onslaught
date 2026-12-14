"""Exercise the local match authority over the same HTTP boundary as the browser."""

from __future__ import annotations

import errno
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import import_module
from importlib.resources import files
from pathlib import Path
from threading import Event, Thread
from typing import Any, cast
from uuid import uuid4

import httpx
import pytest
import yaml  # type: ignore[import-untyped]
from click.testing import CliRunner

from steel_onslaught.cli.v2 import v2_command
from steel_onslaught.v2 import rules
from steel_onslaught.v2.pilots import PilotedOrder, PilotIntent
from steel_onslaught.v2.server import Pilot, make_server

pytestmark = pytest.mark.integration

type Snapshot = dict[str, Any]


def _hold(number: int, state: rules.State, seat: str) -> rules.Order:
    return rules.Order(path=(), action="Hold")


@contextmanager
def _playing(
    data: Path, pilot: Pilot = _hold, *, luna_available: bool = True
) -> Iterator[httpx.Client]:
    server = make_server(data, luna_pilot=pilot, has_luna=lambda: luna_available, round_delay=0.01)
    worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    worker.start()
    try:
        origin = f"http://127.0.0.1:{server.server_port}"
        with httpx.Client(base_url=origin, trust_env=False, headers={"Origin": origin}) as client:
            bootstrap = client.get("/api/bootstrap")
            bootstrap.raise_for_status()
            client.headers["X-SO-Token"] = bootstrap.json()["token"]
            yield client
    finally:
        server.shutdown()
        server.server_close()
        worker.join(5)


def _post(client: httpx.Client, url: str, body: dict[str, Any]) -> Snapshot:
    response = client.post(url, json=body)
    response.raise_for_status()
    return cast(Snapshot, response.json())


def _until(client: httpx.Client, url: str, condition: Callable[[Snapshot], bool]) -> Snapshot:
    end = time.monotonic() + 10
    while True:
        response = client.get(url)
        response.raise_for_status()
        snapshot = cast(Snapshot, response.json())
        if condition(snapshot):
            return snapshot
        if time.monotonic() >= end:
            pytest.fail(f"Match failed to reach expected state: {snapshot}")
        time.sleep(0.025)


def test_human_round_matches_declared_handler_and_receipt_survives_restart(tmp_path: Path) -> None:
    with _playing(tmp_path) as client:
        match = _post(client, "/api/matches", {"mode": "human"})
        url = "/api/matches/" + match["id"]
        waiting = _until(client, url, lambda view: view["ready"]["blue"])
        assert waiting["ready"] == {"red": False, "blue": True}
        assert waiting["rounds"] == []
        assert "orders" not in waiting
        assert "command_id" not in str(waiting)
        assert waiting["current"] == waiting["start"]
        assert waiting["options"]

        draft = {"round": 1, "path": [[4, 8]], "action": "Hold"}
        forecast = _post(client, url + "/preview", draft)
        assert forecast["end"] == [4, 8]
        assert forecast["cost"] == 1
        assert _post(client, url + "/preview", draft) == forecast
        assert client.get(url).json()["ready"] == waiting["ready"]
        submission = {**draft, "commandId": str(uuid4())}
        for forged in ("intent", "pilotIntents"):
            response = client.post(url + "/order", json={**submission, forged: "Use cover"})
            assert response.status_code == 400
        receipt = _post(client, url + "/order", submission)
        outcome = _until(client, url, lambda view: len(view["rounds"]) == 1)["rounds"][0]
        assert outcome["orders"]["red"] == {"path": [[4, 8]], "action": "Hold"}
        assert not client.post(url + "/preview", json=draft).is_success

        # Resolve through the packaged contract's actual in-process handler and
        # compare the whole projected canonical round, including both actions.
        contract = yaml.safe_load(files(rules.__package__).joinpath("contract.yaml").read_text())
        handler = contract["handler"]
        declared = getattr(import_module(handler["module"]), handler["class"])
        request = rules.RoundRequest.model_validate(
            {
                "number": 1,
                "start": waiting["current"],
                "orders": outcome["orders"],
            }
        )
        assert declared().handle(request).model_dump(mode="json") == outcome

    with _playing(tmp_path) as reconnected:
        assert _post(reconnected, url + "/order", submission) == receipt
        assert reconnected.get(url).json()["rounds"] == [outcome]
        assert not reconnected.post(
            url + "/order", json={**submission, "action": "Attack"}
        ).is_success


def test_luna_retry_keeps_committed_order_private_and_aborts_inflight_round(tmp_path: Path) -> None:
    release_red = Event()
    blue_first_attempt = Event()
    next_round_started = Event()
    release_next_round = Event()

    def pilot(number: int, state: rules.State, seat: str) -> rules.Order:
        if number == 1 and seat == "blue" and not blue_first_attempt.is_set():
            blue_first_attempt.set()
            # Keep the blue call pending until Red has locked its choice.
            if not release_red.wait(10):
                raise RuntimeError("Test did not observe the first lock")
            raise RuntimeError("Luna temporarily unavailable")
        if number >= 2:
            next_round_started.set()
            if not release_next_round.wait(10):
                raise RuntimeError("Test did not release the late call")
        return _hold(number, state, seat)

    try:
        with _playing(tmp_path, pilot) as client:
            match = _post(client, "/api/matches", {"mode": "luna"})
            url = "/api/matches/" + match["id"]
            red_ready = _until(client, url, lambda view: view["ready"]["red"])
            assert red_ready["ready"] == {"red": True, "blue": False}
            assert red_ready["rounds"] == []
            assert not red_ready.get("options")
            assert "orders" not in red_ready
            assert "command_id" not in str(red_ready)
            draft = {"round": 1, "path": [], "action": "Hold"}
            assert not client.post(url + "/preview", json=draft).is_success
            assert not client.post(
                url + "/order", json={**draft, "commandId": str(uuid4())}
            ).is_success

            release_red.set()
            paused = _until(client, url, lambda view: bool(view["pilotError"]))
            assert paused["rounds"] == []
            assert paused["ready"] == red_ready["ready"]
            _post(client, url + "/retry", {})
            assert next_round_started.wait(10)
            aborted = _post(client, url + "/abort", {})
            assert aborted["status"] == "aborted"
            assert len(aborted["rounds"]) == 1
            release_next_round.set()
    finally:
        release_red.set()
        release_next_round.set()

    with _playing(tmp_path) as reconnected:
        restored = reconnected.get(url).json()
        assert restored["status"] == "aborted"
        assert restored["rounds"] == aborted["rounds"]


def test_local_actor_must_supply_bootstrap_token_to_create_match(tmp_path: Path) -> None:
    with _playing(tmp_path, luna_available=False) as client:
        assert client.post("/api/matches", json={"mode": "luna"}).status_code == 503
        del client.headers["X-SO-Token"]
        assert client.post("/api/matches", json={"mode": "human"}).status_code == 403
        assert client.get("/api/matches").json() == {"matches": []}


def test_only_one_dispatcher_owns_a_save_directory_and_failed_bind_releases_it(
    tmp_path: Path,
) -> None:
    first, other = tmp_path / "first", tmp_path / "other"
    with _playing(first) as active:
        with pytest.raises(OSError, match="Another game server"):
            make_server(first)
        occupied_port = active.base_url.port
        assert occupied_port is not None
        with pytest.raises(OSError) as occupied:
            make_server(other, port=occupied_port)
        assert occupied.value.errno == errno.EADDRINUSE
        # An unsuccessful bind releases the independent directory's lease.
        with _playing(other) as independent:
            assert independent.get("/api/matches").json() == {"matches": []}
            assert independent.base_url != active.base_url

    with _playing(first) as reopened:
        assert reopened.get("/api/matches").is_success


def test_saved_pilot_failure_waits_for_retry_after_server_restart(tmp_path: Path) -> None:
    def fail_blue(number: int, state: rules.State, seat: str) -> PilotedOrder:
        if seat == "blue":
            raise RuntimeError("Provider unavailable")
        return PilotedOrder(_hold(number, state, seat), PilotIntent.COVER)

    with _playing(tmp_path, fail_blue) as first:
        match = _post(first, "/api/matches", {"mode": "luna"})
        url = "/api/matches/" + match["id"]
        paused = _until(first, url, lambda view: bool(view["pilotError"] and view["ready"]["red"]))

    called = Event()
    first_round_calls: list[str] = []

    def resumed_pilot(number: int, state: rules.State, seat: str) -> PilotedOrder:
        called.set()
        if number == 1:
            first_round_calls.append(seat)
        return PilotedOrder(_hold(number, state, seat), PilotIntent.CONSERVE)

    with _playing(tmp_path, resumed_pilot) as restarted:
        recovered = restarted.get(url).json()
        assert recovered["pilotError"] == paused["pilotError"]
        assert recovered["ready"] == {"red": True, "blue": False}
        assert recovered["rounds"] == []
        assert PilotIntent.COVER.value not in str(recovered)
        assert not called.wait(0.1)
        _post(restarted, url + "/retry", {})
        resumed = _until(restarted, url, lambda view: bool(view["rounds"]))
        assert resumed["pilotError"] is None
        assert first_round_calls == ["blue"]
        assert resumed["rounds"][0]["number"] == 1
        assert resumed["rounds"][0]["pilotIntents"] == {
            "red": "Use cover",
            "blue": "Conserve pressure",
        }


def test_launcher_opens_existing_game_at_its_assigned_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    with _playing(tmp_path) as active:
        runner = CliRunner()
        args = ["--data-dir", str(tmp_path)]
        result = runner.invoke(v2_command, args)
        url = str(active.base_url.join("/"))
        assert result.exit_code == 0, result.output
        assert opened == [url]
        assert url in result.output
        assert (tmp_path / "operator.port").read_text() == str(active.base_url.port)
        assert (tmp_path / "operator.port").stat().st_mode & 0o077 == 0
        headless = runner.invoke(v2_command, [*args, "--no-browser"])
        assert headless.exit_code == 0, headless.output
        assert headless.output == result.output
        assert opened == [url]


def test_launcher_declines_stale_port_of_different_save_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    first, other = tmp_path / "first", tmp_path / "other"
    with _playing(first), _playing(other) as unrelated:
        (first / "operator.port").write_text(str(unrelated.base_url.port))
        result = CliRunner().invoke(v2_command, ["--data-dir", str(first)])
        assert result.exit_code == 1
        assert "not responding" in result.output
        assert opened == []
