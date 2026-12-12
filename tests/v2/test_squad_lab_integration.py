"""Run the batch CLI from editable experiment inputs through verified public case artifacts."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from threading import Barrier, Lock
from typing import Any

import pytest
from click.testing import CliRunner

from steel_onslaught.cli import main
from steel_onslaught.v2 import transfer_match
from steel_onslaught.v2.transfer_runner import PreparedCase, run_lab

pytestmark = pytest.mark.integration
_EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "squad-lab"


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_bytes())
    assert isinstance(value, dict)
    return value


def _run(source: Path, target: Path, jobs: int) -> dict[str, Any]:
    result = CliRunner().invoke(
        main,
        ["squad-lab", "run", str(source), "--output-dir", str(target), "--jobs", str(jobs)],
    )
    assert result.exit_code == 0, result.output or repr(result.exception)
    return _read(target / "report.json")


def test_offline_example_batch_is_identical_at_one_and_sixteen_jobs(tmp_path: Path) -> None:
    serial = tmp_path / "serial"
    parallel = tmp_path / "parallel"
    for target, jobs in ((serial, 1), (parallel, 16)):
        report = _run(_EXAMPLES / "offline", target, jobs)
        rows = report["cases"]
        assert len(rows) == 8
        assert len({row["experiment_id"] for row in rows}) == 2
        assert len({row["case_id"] for row in rows}) == len(rows)
        for experiment in {row["experiment_id"] for row in rows}:
            assert {
                (row["arm"], row["receiver_seat"])
                for row in rows
                if row["experiment_id"] == experiment
            } == {("control", "red"), ("control", "blue"), ("briefed", "red"), ("briefed", "blue")}
        assert all(row["status"] == "complete" for row in rows)
    assert _read(serial / "report.json")["cases"] == _read(parallel / "report.json")["cases"]
    for row in report["cases"]:
        first = _read(serial / row["file"])
        assert first == _read(parallel / row["file"])
        game = first["result"]
        opposite = "red" if row["receiver_seat"] == "blue" else "blue"
        assert game["seats"][row["receiver_seat"]]["role"] == "receiver"
        assert game["seats"][opposite]["role"] == "opponent"
        assert all(seat["modelPromptCalls"] == 0 for seat in game["seats"].values())
        context = game["context"]
        assert len(context["text"].encode()) == context["bytes"]
        assert (context["bytes"] > 0) == (row["arm"] == "briefed")
        assert (game["initial"].get("size", 20) == 40) == bool(game["initial"].get("guilds"))


def test_parallel_cases_retry_only_the_failed_or_corrupted_case(tmp_path: Path) -> None:
    manifest = tmp_path / "independent.yaml"
    manifest.write_text(
        "version: squad-lab.v1\nid: isolated\nevaluation: {id: reference}\n"
        "receiver: {kind: scripted}\nopponent: {kind: scripted}\n"
        "repeats: 2\nseat_swaps: true\narms: [{id: control}]\n"
    )
    target = tmp_path / "results"
    ready = Barrier(4, timeout=20)
    lock = Lock()
    failed: list[str] = []

    def fail_one(case: PreparedCase) -> dict[str, Any]:
        # No case can complete until four distinct matches have entered execution.
        ready.wait()
        with lock:
            if not failed and case.receiver_seat == "blue":
                failed.append(case.case_id)
                raise RuntimeError("interrupted test case")
        return case.play()

    first = run_lab([manifest], target, jobs=4, model_jobs=1, execute=fail_one)
    assert len(failed) == 1
    assert {row["case_id"] for row in first["cases"] if row["status"] == "failed"} == set(failed)
    finished = [row for row in first["cases"] if row["status"] == "complete"]
    assert len(finished) == 3
    saved = {row["file"]: (target / row["file"]).stat().st_mtime_ns for row in finished}

    rerun: list[str] = []

    def retry(case: PreparedCase) -> dict[str, Any]:
        rerun.append(case.case_id)
        return case.play()

    resumed = run_lab([manifest], target, jobs=4, model_jobs=1, execute=retry)
    assert rerun == failed
    assert all(row["status"] == "complete" for row in resumed["cases"])
    assert all((target / name).stat().st_mtime_ns == stamp for name, stamp in saved.items())

    row = finished[0]
    artifact = target / row["file"]
    original = artifact.read_bytes()
    artifact.write_bytes(b"{truncated")
    rerun.clear()
    repaired = run_lab([manifest], target, jobs=4, execute=retry)
    assert rerun == [row["case_id"]]
    assert repaired["cases"] == resumed["cases"]
    assert artifact.read_bytes() == original
    assert any(p.read_bytes() == b"{truncated" for p in (target / "invalid").rglob("*.json"))

    # A valid recording cannot be relabelled as another provider's demonstration.
    false_source = _read(artifact)
    false_source["result"]["pilots"]["red"] = "different-source"
    false_source["result"]["seats"]["red"]["model"] = "different-source"
    payload = json.dumps(
        false_source["result"], sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()
    false_source["result_sha256"] = sha256(payload).hexdigest()
    artifact.write_text(json.dumps(false_source))
    rerun.clear()
    run_lab([manifest], target, jobs=4, execute=retry)
    assert rerun == [row["case_id"]]
    assert artifact.read_bytes() == original


def test_missing_or_replaced_corpus_cannot_reuse_an_old_treatment(tmp_path: Path) -> None:
    root = tmp_path / "study"
    teaching = root / "corpora" / "scripted-practice.json"
    teaching.parent.mkdir(parents=True)
    opening = root / "offline" / "standard.yaml"
    opening.parent.mkdir()
    opening.write_bytes((_EXAMPLES / "offline" / opening.name).read_bytes())
    teaching.write_bytes((_EXAMPLES / "corpora" / teaching.name).read_bytes())
    target = tmp_path / "run"
    before = _run(opening, target, 2)
    saved = {row["case_id"]: (target / row["file"]).read_bytes() for row in before["cases"]}

    # A prior successful match cannot hide a missing source on a later invocation.
    teaching.unlink()
    command = ["squad-lab", "run", str(opening), "--output-dir", str(target), "--jobs", "2"]
    failed = CliRunner().invoke(main, command)
    assert failed.exit_code != 0
    assert _read(target / "report.json") == before
    for row in before["cases"]:
        assert (target / row["file"]).read_bytes() == saved[row["case_id"]]

    # Get different legitimate evidence from the Blue seat of the same practice game.
    teacher_root = tmp_path / "practice"
    teacher = _run(_EXAMPLES / "teachers" / "scripted.yaml", teacher_root, 1)
    [practice] = teacher["cases"]
    exported = CliRunner().invoke(
        main,
        [
            "squad-lab",
            "corpus",
            "--source",
            str(teacher_root / practice["file"]),
            "--seat",
            "blue",
            "--group-id",
            "blue-practice",
            "--output",
            str(teaching),
        ],
    )
    assert exported.exit_code == 0, exported.output or repr(exported.exception)
    after = _run(opening, target, 2)
    old_treatments = {r["case_id"] for r in before["cases"] if r["arm"] == "briefed"}
    new_treatments = {r["case_id"] for r in after["cases"] if r["arm"] == "briefed"}
    assert len(new_treatments) == len(old_treatments) == 2
    assert old_treatments.isdisjoint(new_treatments)
    for row in before["cases"]:
        assert (target / row["file"]).read_bytes() == saved[row["case_id"]]


def test_strategy_only_arm_pairs_with_control_and_rechecks_frozen_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = tmp_path / "strategy.yaml"
    output = tmp_path / "results"
    executed: list[str] = []

    def write_prompt(prompt: str) -> None:
        manifest.write_text(
            "version: squad-lab.v1\nid: strategy\nevaluation: {id: freight}\n"
            "receiver: {kind: local, model: model-receiver, endpoint_env: TEST_ENDPOINT}\n"
            "opponent: {kind: scripted}\nseat_swaps: true\narms:\n"
            "  - id: control\n  - id: tactics\n"
            f"    strategy_prompt: {json.dumps(prompt, ensure_ascii=False)}\n",
            encoding="utf-8",
        )

    def choose(prompt: str, schema: dict[str, object]) -> str:
        observation = json.loads(prompt.splitlines()[-1])
        return json.dumps(
            {
                tank: f"{routes[0]['end'][0]},{routes[0]['end'][1]} Hold"
                for tank, routes in observation["routes"].items()
            }
        )

    def play(case: PreparedCase) -> dict[str, Any]:
        executed.append(case.case_id)
        return case.play()

    def run() -> list[dict[str, Any]]:
        report = run_lab(
            [manifest],
            output,
            endpoint_values={"TEST_ENDPOINT": "http://localhost/v1"},
            execute=play,
        )
        assert report["complete"]
        return list(report["cases"])

    monkeypatch.setattr(transfer_match, "local_requester", lambda *args, **kwargs: choose)
    prompt = "Stay near the relay →"
    write_prompt(prompt)
    first = run()
    assert set(executed) == {row["case_id"] for row in first}
    [stratum] = _read(output / "analysis.json")["strata"]
    treatment = next(arm for arm in stratum["arms"] if arm["id"] == "tactics")
    assert treatment["versus_control"]["control_arm"] == "control"
    assert treatment["versus_control"]["complete_pairs"] == 2
    red = next(row for row in first if (row["arm"], row["receiver_seat"]) == ("tactics", "red"))
    assert red["inputs"]["variant"]["strategy_prompt"] == prompt
    artifact = output / red["file"]
    original = artifact.read_bytes()
    changed = _read(artifact)
    changed["result"]["seats"]["red"]["planningReceipts"][0]["strategyPromptSha256"] = "0" * 64
    payload = json.dumps(
        changed["result"], sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    changed["result_sha256"] = sha256(payload.encode()).hexdigest()
    artifact.write_text(json.dumps(changed))

    executed.clear()
    assert run() == first
    assert executed == [red["case_id"]]
    assert artifact.read_bytes() == original
    executed.clear()
    assert run() == first
    assert executed == []

    write_prompt(prompt + " ")
    edited = run()
    before = {row["case_id"] for row in first if row["arm"] == "tactics"}
    after = {row["case_id"] for row in edited if row["arm"] == "tactics"}
    assert len(after) == 2 and before.isdisjoint(after)
    assert after.issubset(executed)
    assert artifact.read_bytes() == original
