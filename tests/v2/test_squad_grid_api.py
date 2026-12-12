"""Exercise the stateless, local Freight Exchange grid endpoint over HTTP."""

from __future__ import annotations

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
