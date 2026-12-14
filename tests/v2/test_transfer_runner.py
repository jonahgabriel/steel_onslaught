"""Bound the live worker pool and prove frozen endpoint identity without contacting a model."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Lock
from typing import Any

import pytest

from steel_onslaught.v2.pilots import PilotError
from steel_onslaught.v2.transfer_runner import PreparedCase, run_lab

pytestmark = pytest.mark.unit


def _manifest(path: Path, name: str = "budget") -> Path:
    path.write_text(
        f"version: squad-lab.v1\nid: {name}\nevaluation: {{id: {name}-eval}}\n"
        "receiver: {kind: local, model: lab-one, endpoint_env: LAB_MODEL}\n"
        "opponent: {kind: scripted}\nrepeats: 2\narms: [{id: control}]\n"
    )
    return path


def test_bounded_model_workers_exclude_a_second_writer_and_redact_failures(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path / "experiment.yaml")
    output = tmp_path / "run"
    configured = {"LAB_MODEL": "http://internal-model.test/v1/chat/completions"}
    entered = Barrier(3, timeout=10)
    leave = Barrier(3, timeout=10)
    lock = Lock()
    calls = active = peak = 0

    def fail(case: PreparedCase) -> dict[str, Any]:
        nonlocal calls, active, peak
        with lock:
            calls += 1
            active += 1
            peak = max(peak, active)
            starting = calls <= 2
        if starting:
            entered.wait()
            leave.wait()
        with lock:
            active -= 1
        raise PilotError("Test input and credentials must stay private: http 429 response detail")

    with ThreadPoolExecutor(max_workers=1) as other:
        first = other.submit(
            run_lab,
            [manifest],
            output,
            jobs=4,
            model_jobs=2,
            endpoint_values=configured,
            execute=fail,
        )
        entered.wait()
        try:
            with pytest.raises(ValueError, match="Another transfer runner"):
                run_lab([manifest], output, endpoint_values=configured, execute=fail)
        finally:
            leave.wait()
        report = first.result(timeout=10)
    assert (peak, calls) == (2, 4)
    assert not report["complete"]
    for row in report["cases"]:
        assert row["status"] == "failed"
        failure = json.loads((output / row["file"]).read_bytes())
        assert failure["category"] == "capacity"
        assert failure["error"] == "PilotError"
    written = b"\n".join(p.read_bytes() for p in output.rglob("*.json"))
    assert b"internal-model.test" not in written
    assert b"credentials must stay private" not in written

    changed = {"LAB_MODEL": "http://different-model.test/v1/chat/completions"}
    second = run_lab(
        [manifest], output, jobs=1, model_jobs=1, endpoint_values=changed, execute=fail
    )
    assert {r["case_id"] for r in report["cases"]}.isdisjoint(r["case_id"] for r in second["cases"])


def test_invalid_endpoint_fails_batch_preflight_without_echoing_credentials(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path / "b.yaml")
    (tmp_path / "a.yaml").write_text(
        "version: squad-lab.v1\nid: early\nevaluation: {id: early-eval}\n"
        "receiver: {kind: scripted}\nopponent: {kind: scripted}\narms: [{id: control}]\n"
    )
    with pytest.raises(ValueError, match="Invalid") as error:
        run_lab(
            [manifest.parent],
            tmp_path / "run",
            jobs=4,
            endpoint_values={"LAB_MODEL": "http://private-password@model.test/completions"},
            execute=lambda _: pytest.fail("case dispatched before complete preflight"),
        )
    assert "private-password" not in str(error.value)
    assert not (tmp_path / "run" / "report.json").exists()
