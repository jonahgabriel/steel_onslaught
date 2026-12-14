"""Drive the search launcher through ONEX's public receipt and answer artifacts."""

from __future__ import annotations

import importlib
import json
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest

from steel_onslaught.v2.pilots import PilotError
from steel_onslaught.v2.transfer_runner import _digest

pytestmark = pytest.mark.integration
_EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "search-arena"


@pytest.fixture
def modules(monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, ModuleType]:
    monkeypatch.syspath_prepend(_EXAMPLE)
    return importlib.import_module("onex_pilot"), importlib.import_module("build_site")


def fake_cli(
    args: list[str],
    *,
    input: str,
    receipt_override: dict[str, Any] | None = None,
    answer_override: str | None = None,
    **_: Any,
) -> subprocess.CompletedProcess[str]:
    schema = json.loads(Path(args[args.index("--response-contract") + 1]).read_bytes())
    assert args[:2] == ["onex", "delegate"]
    assert args[args.index("--source") + 1] == "external-client"
    assert args[args.index("--traffic-class") + 1] == "synthetic"
    assert args[args.index("--prompt-file") + 1] == "-"
    if list(schema["properties"]) == ["instruction"]:
        answer = {"instruction": "Use allied sightings."}
    else:
        view = json.loads(input.splitlines()[-1])
        seat = view["seat"]
        assert all(tank.startswith(seat) for tank in view["own"])
        if view["round"] == 1:
            assert view["contacts"] == {}
        answer = {tank: v["enum"][0] for tank, v in schema["properties"].items()}
    ids = {"run_id": str(uuid4()), "correlation_id": str(uuid4())}
    status = "success"
    receipt = {
        **ids,
        "status": status,
        "model": "test-router-model",
        "backend_id": "unit-backend",
        "locus": args[args.index("--locus") + 1],
        "lane": args[args.index("--lane") + 1] if "--lane" in args else None,
        "response_contract_evidence": {"conveyed": True, "validated": True},
        **(receipt_override or {}),
    }
    path = Path(args[args.index("--state-root") + 1]) / "runs" / ids["run_id"]
    path.mkdir(parents=True)
    (path / "receipt.json").write_text(json.dumps(receipt))
    (path / "result.txt").write_text(answer_override or json.dumps(answer))
    return subprocess.CompletedProcess(args, 0, json.dumps({**ids, "status": status}), "")


def test_arena_delegates_both_seats_and_successor(
    modules: tuple[ModuleType, ModuleType], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    onex, site = modules
    monkeypatch.setattr(onex.subprocess, "run", fake_cli)
    for name in ("build_site", "handoff"):
        monkeypatch.setattr(
            importlib.import_module(name),
            "request_luna_json",
            Mock(side_effect=AssertionError("direct vendor call")),
        )
    first = tmp_path / "first"
    second = tmp_path / "second"
    site.build(
        first,
        size=20,
        sight=1,
        luna=False,
        round_limit=12,
        onex=onex.OnexPilot("test-lane", tmp_path / "state"),
    )
    site.build(
        second,
        size=20,
        sight=1,
        luna=False,
        round_limit=12,
        inherit_from=first / "case.json",
        mentor_seat="red",
        recipient_seat="blue",
        onex=onex.OnexPilot(None, tmp_path / "state"),
    )
    case = json.loads((second / "case.json").read_bytes())
    result = case["result"]
    calls = result["delegations"]
    assert result["pilots"] == {"red": "test-router-model", "blue": "test-router-model"}
    assert result["handoff"]["model"] == calls[0]["model"]
    assert result["handoff"]["delegationRunId"] == calls[0]["runId"]
    assert calls[0]["round"] is None and calls[0]["seat"] == "red"
    assert set((c["round"], c["seat"]) for c in calls[1:]) == {
        (r["number"], seat) for r in result["rounds"] for seat in ("red", "blue")
    }
    assert len({c["runId"] for c in calls}) == len(calls)
    assert case["resultSha256"] == _digest(result)
    assert "test-router-model" in (second / "search-index.json").read_text()


@pytest.mark.parametrize(
    "override",
    [
        {"status": "failed", "terminal_failure_cause": "refused_before_dispatch"},
        {"model": None},
        {"locus": "in-process"},
        {"correlation_id": "wrong"},
        {"response_contract_evidence": {"conveyed": True, "validated": False}},
    ],
)
def test_failed_or_unattributed_call_is_never_an_order(
    modules: tuple[ModuleType, ModuleType],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    override: dict[str, Any],
) -> None:
    onex, site = modules

    def run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return fake_cli(*args, **kwargs, receipt_override=override)

    monkeypatch.setattr(onex.subprocess, "run", run)
    pilot = onex.OnexPilot("test-lane", tmp_path / "state")
    with pytest.raises(PilotError):
        site.build(tmp_path / "site", size=20, sight=1, luna=False, onex=pilot)
    assert not (tmp_path / "site").exists()
    assert pilot.calls == []


def test_platform_success_cannot_bypass_the_referees_legal_menu(
    modules: tuple[ModuleType, ModuleType], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    onex, site = modules

    def run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return fake_cli(
            *args, **kwargs, answer_override='{"red-1":"0,0 Attack blue-1","red-2":"0,0 Hold"}'
        )

    monkeypatch.setattr(onex.subprocess, "run", run)
    with pytest.raises(ValueError):
        site.build(
            tmp_path / "site",
            size=20,
            sight=1,
            luna=False,
            onex=onex.OnexPilot("dev", tmp_path / "state"),
        )
    assert not (tmp_path / "site").exists()
