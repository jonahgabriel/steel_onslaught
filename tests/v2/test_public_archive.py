"""The public theatre publishes only the reviewed games and their verified event chains."""

from __future__ import annotations

import hashlib
import importlib
import json
from graphlib import TopologicalSorter
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.integration
EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "replay-explorer"


@pytest.fixture
def builder(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(EXAMPLES))
    return importlib.import_module("build_public")


def test_static_site_contains_only_public_games_and_assets(
    builder: ModuleType, tmp_path: Path
) -> None:
    site = tmp_path / "public"
    site.mkdir()
    builder.build(site)
    games = json.loads((site / "season.json").read_bytes())["games"]
    assert [(g["id"], g["rounds"], g["orders"], g["events"], g["winner"]) for g in games] == [
        ("luna", 11, 35, 83, "blue"),
        ("opening", 6, 24, 61, "draw"),
        ("rematch", 6, 24, 62, "red"),
    ]
    assets = {
        "index.html",
        ".nojekyll",
        "steel-onslaught.jpg",
        "season.json",
        "theatre-board.js",
        "replay.html",
        "replay-focus.js",
        *(
            f"{base}.{ext}"
            for base in (
                "squad-flow",
                "theatre",
                "replay",
                "replay-events",
                "replay-charts",
                "replay-trace",
            )
            for ext in ("css", "js")
        ),
    }
    for game in games:
        for path in ("record", "trace"):
            assets.add(game[path])
        raw = (site / game["record"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == game["recordSha256"]
        wrapper = json.loads(raw)
        assert set(wrapper) == {"result", "experiment_id", "result_sha256", "case_id"}
        result = wrapper["result"]
        assert set(result) == {"board", "initial", "rounds", "winner", "reason"}
        digest = hashlib.sha256(
            json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        trace = json.loads((site / game["trace"]).read_bytes())
        assert digest == wrapper["result_sha256"] == game["resultSha256"] == trace["resultSha256"]
        assert digest == wrapper["case_id"] == game["caseId"] == trace["caseId"]
        assert game["id"] == trace["fixtureId"] == wrapper["experiment_id"]
        assert game["relay"] == result["rounds"][-1]["state"]["scores"]
        nodes = {n["id"]: n for n in trace["nodes"]}
        graph: TopologicalSorter[str] = TopologicalSorter()
        for edge in trace["edges"]:
            graph.add(edge["to"], edge["from"])
        assert set(graph.static_order()) == set(nodes)
        assert not any(n["kind"] in {"context", "briefing"} for n in nodes.values())
        for turn in result["rounds"]:
            prefix = f"r{turn['number']}:"
            for side in ("red", "blue"):
                plan = nodes[prefix + "plan:" + side]
                assert set(plan["detail"]) == {"model", "tanks"}
                assert plan["detail"]["model"] == game[side]
            assert {
                nodes[prefix + "lock:" + tank]["detail"]["eventId"] for tank in turn["orders"]
            } == set(nodes[prefix + "resolve"]["detail"]["causedBy"])
            for index, event in enumerate(turn["events"]):
                node = nodes[prefix + f"e{index}"]
                assert node["eventIndex"] == index
                assert all(node["detail"][k] == v for k, v in event.items())
            assert nodes[prefix + "state"]["detail"] == turn["state"]
    assert {str(f.relative_to(site)) for f in site.rglob("*") if f.is_file()} == assets
    with pytest.raises(ValueError, match="empty"):
        builder.build(site)


def test_unreviewed_nested_content_cannot_be_published(
    builder: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    filename = "freight-exchange-luna-control.json"
    recording = json.loads((builder.WEB / filename).read_bytes())
    recording["rounds"][0]["private"] = "must stay local"
    (tmp_path / filename).write_text(json.dumps(recording))
    monkeypatch.setattr(builder, "WEB", tmp_path)
    output = tmp_path / "public"
    with pytest.raises(ValueError, match="Unexpected public recording for luna"):
        builder.build(output)
    assert not output.exists()


def test_public_demo_rejects_model_seats_before_play(
    builder: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = (EXAMPLES / "demo.yaml").read_text()
    (tmp_path / "demo.yaml").write_text(
        source.replace("kind: scripted", "kind: codex, model: gpt-6-luna", 1)
    )
    monkeypatch.setattr(builder, "HERE", tmp_path)
    with pytest.raises(ValueError, match="scripted pilots"):
        builder.recording("opening")


def test_matching_digest_cannot_substitute_for_replaying_the_orders(
    builder: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    filename = "freight-exchange-luna-control.json"
    recording = json.loads((builder.WEB / filename).read_bytes())
    recording["rounds"][0]["events"].pop()
    data = json.dumps(recording, sort_keys=True, separators=(",", ":")).encode()
    (tmp_path / filename).write_bytes(data)
    monkeypatch.setattr(builder, "WEB", tmp_path)
    monkeypatch.setitem(builder.RECORDINGS, "luna", hashlib.sha256(data).hexdigest())
    output = tmp_path / "public"
    with pytest.raises(ValueError, match="Replay mismatch in round 1"):
        builder.build(output)
    assert not output.exists()
