"""`so run --overlay` — frontier provider matrix W-C (§2: the overlay flag).

The repeatable ``--overlay`` flag is the correctly-scoped replacement for the
too-narrow ``--llm-provider`` choice: an overlay ref names a minimal pure-data
YAML (``{target, parameters}``) composed onto its base pilot spec at load
time. Seat binding is positional: the first ref binds seat A (``mech.a.01``),
the second seat B (``mech.b.01``).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]
from click.testing import CliRunner

from steel_onslaught.cli.main import main
from steel_onslaught.contracts.pilot_overlay import (
    load_overlay,
    overlay_content_hash,
    spec_content_hash,
)
from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry
from steel_onslaught.events.envelope import SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger

LOADOUT_A = "contracts_data/loadouts/example_aggressive_light.yaml"
LOADOUT_B = "contracts_data/loadouts/example_predictive_heavy.yaml"


def _write_overlay(tmp_path: Path, name: str, *, target: str, provider: str) -> Path:
    path = tmp_path / f"{name}.yaml"
    path.write_text(
        yaml.safe_dump({"target": target, "parameters": {"provider": provider}}),
        encoding="utf-8",
    )
    return path


def _run_args(*, ledger: Path, extra: list[str]) -> list[str]:
    return [
        "run",
        "--loadout-a",
        LOADOUT_A,
        "--loadout-b",
        LOADOUT_B,
        "--seed",
        "12345",
        "--max-ticks",
        "3",
        "--ledger-path",
        str(ledger),
        *extra,
    ]


def _match_started_payload(ledger_path: Path, stderr: str) -> dict[str, Any]:
    match = re.search(r"^match_id: (\S+)$", stderr, flags=re.MULTILINE)
    assert match is not None, f"match_id line missing from stderr: {stderr!r}"
    ledger = SQLiteLedger(ledger_path)
    events = list(ledger.read_all(match.group(1)))
    first = events[0]
    assert first.event_type is SOEventType.MATCH_STARTED
    return first.payload


@pytest.mark.integration
def test_overlay_binds_seat_a_and_records_provenance(tmp_path: Path) -> None:
    """One --overlay ref → seat A runs the composed spec; MATCH_STARTED records
    the composed spec hash + the applied overlay id/hash for that seat."""
    overlay_path = _write_overlay(
        tmp_path, "stub_berserker", target="pilot.llm.berserker", provider="stub"
    )
    ledger = tmp_path / "ledger.sqlite"
    result = CliRunner().invoke(
        main,
        _run_args(ledger=ledger, extra=["--overlay", str(overlay_path)]),
        catch_exceptions=False,
    )
    assert result.exit_code == 0
    payload = _match_started_payload(ledger, result.stderr)
    pilots = payload["pilots"]
    assert [record["mech_id"] for record in pilots] == ["mech.a.01", "mech.b.01"]

    overlay = load_overlay(overlay_path)
    registry = PilotSpecRegistry.load()
    composed = registry.resolve_overlay(overlay)
    seat_a = pilots[0]
    assert seat_a["pilot_spec_id"] == "pilot.llm.berserker"
    assert seat_a["pilot_spec_hash"] == spec_content_hash(composed)
    assert seat_a["overlays"] == [
        {"overlay_id": "stub_berserker", "overlay_hash": overlay_content_hash(overlay)}
    ]
    # Seat B stays loadout-resolved: no overlays applied.
    assert pilots[1]["overlays"] == []


@pytest.mark.integration
def test_two_overlays_bind_seats_a_then_b(tmp_path: Path) -> None:
    overlay_a = _write_overlay(
        tmp_path, "berserker_stub", target="pilot.llm.berserker", provider="stub"
    )
    overlay_b = _write_overlay(tmp_path, "sniper_stub", target="pilot.llm.sniper", provider="stub")
    ledger = tmp_path / "ledger.sqlite"
    result = CliRunner().invoke(
        main,
        _run_args(
            ledger=ledger,
            extra=["--overlay", str(overlay_a), "--overlay", str(overlay_b)],
        ),
        catch_exceptions=False,
    )
    assert result.exit_code == 0
    payload = _match_started_payload(ledger, result.stderr)
    pilots = payload["pilots"]
    assert pilots[0]["pilot_spec_id"] == "pilot.llm.berserker"
    assert pilots[0]["overlays"][0]["overlay_id"] == "berserker_stub"
    assert pilots[1]["pilot_spec_id"] == "pilot.llm.sniper"
    assert pilots[1]["overlays"][0]["overlay_id"] == "sniper_stub"


@pytest.mark.integration
def test_more_than_two_overlays_rejected(tmp_path: Path) -> None:
    overlay = _write_overlay(tmp_path, "x", target="pilot.llm.berserker", provider="stub")
    result = CliRunner().invoke(
        main,
        _run_args(
            ledger=tmp_path / "ledger.sqlite",
            extra=["--overlay", str(overlay)] * 3,
        ),
    )
    assert result.exit_code != 0
    assert "at most twice" in result.output


@pytest.mark.integration
def test_overlay_conflicts_with_llm_persona_flag_on_same_seat(tmp_path: Path) -> None:
    overlay = _write_overlay(tmp_path, "x", target="pilot.llm.berserker", provider="stub")
    result = CliRunner().invoke(
        main,
        _run_args(
            ledger=tmp_path / "ledger.sqlite",
            extra=["--overlay", str(overlay), "--llm-persona-a", "berserker"],
        ),
    )
    assert result.exit_code != 0
    assert "seat A" in result.output


@pytest.mark.integration
def test_unknown_overlay_ref_fails_with_clear_error(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        main,
        _run_args(
            ledger=tmp_path / "ledger.sqlite",
            extra=["--overlay", "no_such_overlay"],
        ),
    )
    assert result.exit_code != 0
    assert "no_such_overlay" in result.output
