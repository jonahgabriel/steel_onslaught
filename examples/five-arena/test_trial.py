"""Experiment invariants independent of a live inference lane."""

import json
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from subprocess import CompletedProcess
from uuid import uuid4

import arena
import draft
import pilot
import pytest
import survey
import trial
from test_pilot import make_decision, raw_record

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def reset_configuration(monkeypatch):
    original = draft.CFG.copy()
    monkeypatch.setattr(pilot, "ROOT", pilot.ROOT)
    yield
    draft.CFG.clear()
    draft.CFG.update(original)


def test_replay_cannot_dispatch(monkeypatch, tmp_path):
    def reject(*args, **kwargs):
        pytest.fail("unexpected dispatch")

    monkeypatch.setattr(pilot.subprocess, "run", reject)
    with pytest.raises(FileNotFoundError):
        trial.run(tmp_path)
    assert not list(tmp_path.iterdir())
    trial.prepare(tmp_path, [40, 41], True)
    with pytest.raises(FileNotFoundError):
        trial.run(tmp_path)
    assert not (tmp_path / "replay").exists()


@pytest.mark.parametrize("seeds", [[12, 12], [2**32], [-1], [], [True]])
def test_bad_seed_list(tmp_path, seeds):
    with pytest.raises(ValueError):
        trial.prepare(tmp_path, seeds, True)
    assert not list(tmp_path.iterdir())


def test_matched_draws_freeze_across_restart(tmp_path):
    trial.prepare(tmp_path, [10, 11], True)
    assert [(d["id"], s) for d, s in draft.jobs()] == [
        ("s10-veil", "red"),
        ("s10-veil", "blue"),
        ("s10-plain", "red"),
        ("s10-plain", "blue"),
        ("s11-plain", "blue"),
        ("s11-plain", "red"),
        ("s11-veil", "blue"),
        ("s11-veil", "red"),
    ]
    with pytest.raises(ValueError, match="League changed"):
        trial.prepare(tmp_path, [11, 10], True)
    trial.prepare(tmp_path, None, False)
    assert draft.CFG["matchSeeds"] == [10, 11]


def test_json_cannot_terminate_inline_script():
    injected = "</script><script>alert(1)</script>"
    html = trial.render({"text": injected})
    assert injected not in html and "/*REPORT*/" not in html


def make_delegate(tmp_path, monkeypatch):
    _, fixture, *_ = make_decision(tmp_path, monkeypatch)
    monkeypatch.setenv("ONEX_CLI", "fixture")

    def delegate(args, **kwargs):
        assert args[:2] == ["fixture", "delegate"]
        schema = pilot.read(Path(args[args.index("--response-contract") + 1]))
        raw = json.dumps(
            {
                k: next((v for v in prop["enum"] if v.startswith("Wait ")), prop["enum"][0])
                for k, prop in schema["properties"].items()
            }
        )
        ids = {"run_id": str(uuid4()), "correlation_id": str(uuid4())}
        native = deepcopy(fixture)
        native.update(ids)
        native["receipt"].update(ids)
        terminal = native["receipt"]["result"]["terminal_payload"]
        terminal["correlation_id"] = ids["correlation_id"]
        payload = terminal["payload"]
        payload.update(prompt_text=kwargs["input"], response=raw)
        payload["metrics"]["latency_ms"] = 1
        native["response_contract_evidence"].update(
            contract_sha256=pilot.contract_digest(schema), raw_response=raw_record(raw)
        )
        run = Path(args[args.index("--state-root") + 1]) / "runs" / ids["run_id"]
        run.mkdir(parents=True)
        pilot.write(run / "receipt.json", native)
        (run / "result.txt").write_text(raw)
        return CompletedProcess(args, 0, json.dumps(dict(ids, status="success")))

    return delegate


def test_both_locks_replay_from_native_envelopes(tmp_path, monkeypatch):
    delegate = make_delegate(tmp_path, monkeypatch)
    destination = tmp_path / "trial"
    with monkeypatch.context() as setup:
        setup.setattr(pilot.subprocess, "run", delegate)
        first = trial.run(destination, [42], True)
    assert len(first["receipts"]) == 4 + 4 * draft.CFG["roundLimit"]
    assert first == trial.run(destination)
    first_game = first["games"][0]
    record = destination / "private" / first_game["draw"]["id"] / "progress.json"
    pilot.write(record, dict(first_game, rounds=first_game["rounds"][:1]))
    snapshot = trial.run(destination, snapshot=True)
    assert len(snapshot["games"][0]["rounds"]) == 1
    assert (destination / "snapshot/index.html").exists()
    assert len(snapshot["receipts"]) == len(first["receipts"]) - 2 * (draft.CFG["roundLimit"] - 1)
    page = destination / "replay/index.html"
    assert page.exists() and "terminal_payload" not in page.read_text()
    assert all(g["rounds"][-1]["after"]["winner"] for g in first["games"])
    rematch = tmp_path / "rematch"
    with monkeypatch.context() as setup:
        setup.setattr(pilot.subprocess, "run", delegate)
        second = trial.run(
            rematch, [42], True, terrain="scatter", map_seed=18, reuse_shops=destination
        )
    assert second["heldPurchases"]
    assert second == trial.run(rematch)
    assert [s["runId"] for s in second["shops"]] == [s["runId"] for s in first["shops"]]
    original_calls = {r["runId"] for r in first["receipts"]}
    assert all(
        r["runId"] not in original_calls
        for r in second["receipts"]
        if r["stage"].startswith("round-")
    )
    compared = survey.from_runs([destination, rematch], 42)
    assert compared["source"] == "ONEX" and len(compared["games"]) == 4
    assert compared["maps"][1]["id"] == "scatter-18"
    with pytest.raises(ValueError, match="classic run"):
        survey.from_runs([destination, destination], 42)
    for key in ("runId", "correlationId"):
        altered = deepcopy(second)
        old = next(r for r in first["receipts"] if r["stage"].startswith("round-"))
        duplicate = next(r for r in altered["receipts"] if r["stage"].startswith("round-"))
        duplicate[key] = old[key]
        with monkeypatch.context() as setup:
            reports = iter((first, altered))
            setup.setattr(
                survey.matches, "run", lambda *_, reports=reports, request=None: next(reports)
            )
            with pytest.raises(ValueError, match=f"Reused turn {key}"):
                survey.from_runs([destination, rematch], 42)
    pilot.write(destination / "private/s42-veil/terminal.json", {})
    with pytest.raises(ValueError, match="Saved match differs"):
        trial.run(destination)


def test_board_and_map_seed_frozen_for_offline_and_resumed_runs(tmp_path):
    trial.prepare(tmp_path, [14], True, "screens", 18)
    assert {d["terrain"] for d, _ in draft.jobs()} == {"screens"}
    assert {d["mapSeed"] for d, _ in draft.jobs()} == {18}
    trial.prepare(tmp_path, None, False)
    assert draft.CFG["mapSeed"] == 18
    for style, n in [
        ("scatter", 18),
        ("screens", 19),
        ("classic", None),
        (None, 17),
        ("screens", None),
    ]:
        with pytest.raises(ValueError):
            trial.prepare(tmp_path, [14], True, style, n)


@pytest.mark.parametrize(
    ("seed", "map_seed", "fingerprint"),
    [
        (15714, 44794, "826ebf516d28e292c3155d19"),
        (46369, 93043, "6f566fff7ad801f8f46ff3b3"),
    ],
)
def test_wide_scatter_openings_and_turn_limit(tmp_path, seed, map_seed, fingerprint):
    trial.prepare(tmp_path, None, True, wide=True)
    league = draft.CFG.copy()
    trial.prepare(tmp_path / "default", None, True)
    assert (draft.CFG["size"], draft.CFG["roundLimit"]) == (48, 12)
    trial.prepare(tmp_path, None, False)
    assert draft.CFG == league
    assert len(list(draft.jobs())) == 8
    kits = dict.fromkeys(draft.SIDES, "Radar")
    for veil in (True, False):
        draw = draft.league_draw(seed, veil)
        assert draw == draft.spec(seed, veil, "scatter", map_seed)
        board, state = arena.opening(draw, kits)
        assert state.size == 64 and state.round_limit == 40
        assert len(board["walls"]) == 248
        # Each archived Radar pair shares an exact board and starting state.
        data = json.dumps([board, state.model_dump(mode="json")], sort_keys=True)
        assert sha256(data.encode()).hexdigest().startswith(fingerprint)
    hold = {k: arena.rules.Order(path=(), action="Hold") for k in state.living}
    for turn in range(1, 41):
        assert state.number == turn and state.winner is None
        state = arena.rules.resolve_round(state, hold).state
    assert state.reason in ("round_limit_tie", "round_limit_hull")


def test_wide_protocol_is_frozen(tmp_path):
    for override in ({"seeds": [123]}, {"terrain": "scatter", "map_seed": 12}):
        with pytest.raises(ValueError, match="wide preset"):
            trial.prepare(tmp_path, live=True, wide=True, **{"seeds": None, **override})
    trial.prepare(tmp_path, None, True, wide=True)
    path = tmp_path / "league.json"
    saved = pilot.read(path)
    saved["mapSeeds"]["15714"] = 9
    pilot.write(path, saved)
    with pytest.raises(ValueError, match="League changed"):
        trial.prepare(tmp_path, None, False)
