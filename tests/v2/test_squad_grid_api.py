"""Exercise the stateless, local Freight Exchange grid endpoint over HTTP."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from threading import Thread

import httpx
import pytest

from steel_onslaught.v2 import squad_rules
from steel_onslaught.v2.server import make_server
from steel_onslaught.v2.squad_experiment import scripted_grid_battle

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def local_grid(tmp_path_factory: pytest.TempPathFactory) -> Iterator[httpx.Client]:
    server = make_server(tmp_path_factory.mktemp("grid-api"), has_luna=lambda: False)
    worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    worker.start()
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False, timeout=15.0
        ) as client:
            yield client
    finally:
        server.shutdown()
        worker.join(5)
        server.server_close()


@pytest.mark.parametrize("size", [20, 37, 64])
def test_grid_api_returns_an_independent_scripted_match(
    local_grid: httpx.Client, size: int
) -> None:
    response = local_grid.get("/api/squad-grid", params={"size": size})
    response.raise_for_status()
    # Public bytes captured from the pre-guild grid trial (693a819).
    original = {
        20: "6a0c8e1f837c9d4eefd6e67672b80a0cab92422a29951d1b09e3979d2cf21ba8",
        37: "d70529f906656ed37bd01b47274fe3d8fbc9398b535e2f9f106056c3edbd6cde",
        64: "9b4f5066a5a4d68192984c5ce1dd04f0306fa87296a00112abe6c37d5faf5925",
    }
    assert hashlib.sha256(response.content).hexdigest() == original[size]
    explicit = local_grid.get(
        "/api/squad-grid", params={"blueGuild": "neutral", "redGuild": "neutral", "size": size}
    )
    assert explicit.content == response.content
    data = response.json()
    assert set(data) == {"board", "initial", "rounds", "winner", "reason"}
    assert data["board"]["size"] == size
    assert squad_rules.State.model_validate(data["initial"]) == squad_rules.initial_state(size=size)
    final = squad_rules.Round.model_validate(data["rounds"][-1]).state
    assert final.size == size and final.winner is not None
    assert (data["winner"], data["reason"]) == (final.winner, final.reason)
    if size == 37:
        # The web trial must keep every move and score from the same canonical headless match.
        headless = json.loads(json.dumps(scripted_grid_battle(size)))
        assert data == {key: headless[key] for key in data}
        assert response.content == local_grid.get("/api/squad-grid?size=37").content
    assert local_grid.get("/api/matches").json() == {"matches": []}


@pytest.mark.parametrize(
    ("red", "blue"),
    [
        ("courier-p2", "foundry-m2"),
        ("foundry-m1", "courier-p1"),
        ("courier-m2", "foundry-p2"),
        ("foundry-p1", "courier-m1"),
        (None, "courier-p2"),
        ("foundry-p2", None),
    ],
)
def test_grid_api_snapshots_each_selected_guild(
    local_grid: httpx.Client, red: str | None, blue: str | None
) -> None:
    params = {"size": "40"}
    if red is not None:
        params["redGuild"] = red
    if blue is not None:
        params["blueGuild"] = blue
    response = local_grid.get("/api/squad-grid", params=params)
    response.raise_for_status()
    data = response.json()
    assert set(data) == {
        "board",
        "initial",
        "rounds",
        "winner",
        "reason",
        "guilds",
        "effectiveStats",
    }
    state = squad_rules.State.model_validate(data["initial"])
    for team, selected in (("red", red), ("blue", blue)):
        overlay = squad_rules.guild_preset(selected or "neutral")
        assert data["guilds"][team] == (overlay.model_dump(mode="json") if overlay else None)
    assert set(data["effectiveStats"]) == set(state.tanks)
    for tank_id, tank in state.tanks.items():
        stats = squad_rules.stats_for(state, tank_id)
        assert data["effectiveStats"][tank_id] == {
            "max_hull": stats.max_hull,
            "max_steps": stats.max_steps,
            "attack_cost": stats.attack_cost,
        }
        assert tank.hull == stats.max_hull
    assert all(row["state"]["guilds"] == data["initial"]["guilds"] for row in data["rounds"])
    assert data["rounds"][-1]["state"]["winner"] == data["winner"]
    assert local_grid.get("/api/matches").json() == {"matches": []}


@pytest.mark.parametrize(
    "query",
    [
        "redGuild=courier-p3",
        "blueGuild=foundry-m3",
        "redGuild=courier-p0",
        "blueGuild=",
        "redGuild=courier",
        "redGuild=Courier-p1",
        "redGuild=courier%2B2",
        "redGuild=courier-p1&redGuild=neutral",
        "blueGuild=neutral&blueGuild=neutral",
        "guild=foundry-p1",
        "redGuild=courier-m1&blueGuild=neutral&other=1",
    ],
)
def test_grid_api_rejects_invalid_guild_query(local_grid: httpx.Client, query: str) -> None:
    reply = local_grid.get("/api/squad-grid?size=40&" + query)
    assert reply.status_code == 400 and "error" in reply.json()


@pytest.mark.parametrize(
    "query",
    [
        "",
        "size=",
        "size=19",
        "size=65",
        "size=20.0",
        "size=true",
        "size=-20",
        "size=020",
        "size=30&size=30",
        "size=20&seed=1",
        "size=%2B22",
        "other=40",
        "size=%EF%BC%92%EF%BC%90",
    ],
)
def test_grid_api_rejects_noncanonical_size(local_grid: httpx.Client, query: str) -> None:
    response = local_grid.get("/api/squad-grid?" + query)
    assert response.status_code == 400
    assert "20" in response.json()["error"] and "64" in response.json()["error"]


def test_grid_viewer_assets_are_available_without_a_session(local_grid: httpx.Client) -> None:
    for path, mime in (
        ("/squad-grid", "text/html"),
        ("/squad-grid.js", "text/javascript"),
        ("/squad-grid.css", "text/css"),
    ):
        response = local_grid.get(path)
        response.raise_for_status()
        assert response.headers["Content-Type"].startswith(mime)
        assert len(response.content) > 0


def test_featured_luna_replays_its_original_public_frames(
    local_grid: httpx.Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Original-rules recording at ae63fae, with gpt-6-luna piloting both teams.
    # The digest covers the source archive's five public fields, including every event.
    expected = "a2f7f7475672d199ced6f3cddbb704621b61d627b74f1ec8531a727cd056734e"
    assert local_grid.get("/squad-replay").content == local_grid.get("/squad-grid").content

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("A recorded match attempted to run a referee or a pilot")

    with monkeypatch.context() as frozen:
        frozen.setattr(squad_rules, "resolve_round", unexpected)
        frozen.setattr("steel_onslaught.v2.server._grid_replay", unexpected)
        frozen.setattr("steel_onslaught.v2.pilots.request_luna_json", unexpected)
        response = local_grid.get("/api/squad-replay")
    response.raise_for_status()
    assert response.headers["Content-Type"].startswith("application/json")
    public = response.json()
    assert set(public) == {"board", "initial", "rounds", "winner", "reason"}
    canonical = json.dumps(public, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(canonical).hexdigest() == expected
    assert local_grid.get("/api/matches").json() == {"matches": []}

    state = squad_rules.State.model_validate(public["initial"])
    assert state.size == 40 and len(public["rounds"]) == 11
    assert public["board"] == json.loads(json.dumps(squad_rules.board(state.mirrored, size=40)))
    for recorded in public["rounds"]:
        round_ = squad_rules.Round.model_validate(recorded)
        computed = squad_rules.resolve_round(state, round_.orders)
        assert computed.model_dump(mode="json") == recorded
        state = computed.state
    assert (
        (public["winner"], public["reason"])
        == (state.winner, state.reason)
        == ("blue", "elimination")
    )
    assert state.living == ("blue-2",) and state.tanks["blue-2"].hull == 3
