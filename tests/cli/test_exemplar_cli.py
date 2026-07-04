"""`so run --exemplar-a/-b` + `so exemplar-curate` — exemplar Phase 0 E2E.

The committed end-to-end proof (stub client, no network): an exemplar-fed
match records the pack id + content hash on MATCH_STARTED AND the prompt
actually carried the exemplar — asserted from the ``llm_completion_requested``
payload in the ledger (pack ids + a system-prompt sha256 recomputed
independently from the pack content). Curation is the explicit promotion step:
refusal of undeclared lineage and the sanctioned ancestry path are both
proven against genuinely recorded ledgers.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]
from click.testing import CliRunner

from steel_onslaught.cli.main import main
from steel_onslaught.contracts.exemplar import (
    ModelSOExemplarPack,
    ModelSOExemplarProvenance,
    ModelSOExemplarSliceRef,
    exemplar_content_hash,
    load_exemplar_pack,
)
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.llm.exemplars import format_exemplar_addendum, verify_pack_against_ledger
from steel_onslaught.llm.personas import get_persona

LOADOUT_A = "contracts_data/loadouts/example_aggressive_light.yaml"
LOADOUT_B = "contracts_data/loadouts/example_predictive_heavy.yaml"

_PACK_CONTENT = (
    "match match.test.0004:\n"
    "tick 1: move(direction=toward_enemy) confidence=0.9 :: Charge and close range.\n"
    "outcome: winner=player.a (last_mech_standing)"
)


def _write_pack(tmp_path: Path, name: str = "cli_test_pack") -> tuple[Path, ModelSOExemplarPack]:
    pack = ModelSOExemplarPack(
        pack_id="pack.test.cli_v1",
        display_name="CLI Test Pack",
        provenance=ModelSOExemplarProvenance(
            pilot_kind="llm", model_id="glm-5.2", persona_id="berserker"
        ),
        slices=(ModelSOExemplarSliceRef(match_id="match.test.0004", event_ids=("01EVENTAAAA",)),),
        content=_PACK_CONTENT,
        content_hash=exemplar_content_hash(_PACK_CONTENT),
    )
    path = tmp_path / f"{name}.yaml"
    path.write_text(yaml.safe_dump(pack.model_dump(mode="json")), encoding="utf-8")
    return path, pack


def _write_stub_overlay(tmp_path: Path) -> Path:
    path = tmp_path / "stub_berserker.yaml"
    path.write_text(
        yaml.safe_dump({"target": "pilot.llm.berserker", "parameters": {"provider": "stub"}}),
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
        "4",
        "--ledger-path",
        str(ledger),
        *extra,
    ]


def _recorded_events(ledger_path: Path, stderr: str) -> list[ModelSOEventEnvelope]:
    match = re.search(r"^match_id: (\S+)$", stderr, flags=re.MULTILINE)
    assert match is not None, f"match_id line missing from stderr: {stderr!r}"
    return list(SQLiteLedger(ledger_path).read_all(match.group(1)))


def _record_exemplar_fed_match(tmp_path: Path) -> tuple[Path, list[ModelSOEventEnvelope], Any]:
    """Run one stub-client exemplar-fed match through the REAL CLI into a real
    SQLite ledger; return (ledger path, events, pack)."""
    overlay_path = _write_stub_overlay(tmp_path)
    pack_path, pack = _write_pack(tmp_path)
    ledger = tmp_path / "ledger.sqlite"
    result = CliRunner().invoke(
        main,
        _run_args(
            ledger=ledger,
            extra=["--overlay", str(overlay_path), "--exemplar-a", str(pack_path)],
        ),
        catch_exceptions=False,
    )
    assert result.exit_code == 0
    return ledger, _recorded_events(ledger, result.stderr), pack


# ---------------------------------------------------------------------------
# so run --exemplar-a — the end-to-end injection proof (stub client)
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_exemplar_fed_run_records_pack_hash_and_carries_prompt(tmp_path: Path) -> None:
    """THE smoke assertion (exemplar doc §4.1 + dispatch item 6): the pack
    hash lands in MATCH_STARTED and the prompt actually carried the exemplar,
    proven FROM THE LEDGER's llm_completion_requested payload."""
    _, events, pack = _record_exemplar_fed_match(tmp_path)

    started = events[0]
    assert started.event_type is SOEventType.MATCH_STARTED
    seat_a = next(r for r in started.payload["pilots"] if r["mech_id"] == "mech.a.01")
    assert seat_a["exemplar_packs"] == [
        {
            "pack_id": "pack.test.cli_v1",
            "content_hash": pack.content_hash,
            "source_pilot_kind": "llm",
            "source_model_id": "glm-5.2",
            "source_persona_id": "berserker",
        }
    ]

    requests = [
        e
        for e in events
        if e.event_type is SOEventType.LLM_COMPLETION_REQUESTED and e.subject.mech_id == "mech.a.01"
    ]
    assert requests, "the exemplar-fed seat made no LLM calls"
    # Recompute the expected prompt INDEPENDENTLY from the pack contract: the
    # recorded sha256 matching proves the wire prompt contained the exemplar.
    expected_prompt = get_persona("berserker").system_prompt + format_exemplar_addendum((pack,))
    expected_sha = hashlib.sha256(expected_prompt.encode("utf-8")).hexdigest()
    for request in requests:
        assert request.payload["exemplar_pack_ids"] == ["pack.test.cli_v1"]
        assert request.payload["system_prompt_sha256"] == expected_sha
        assert request.payload["system_prompt_len"] == len(expected_prompt)


@pytest.mark.integration
def test_exemplar_flag_requires_overlay_bound_seat(tmp_path: Path) -> None:
    pack_path, _ = _write_pack(tmp_path)
    result = CliRunner().invoke(
        main,
        _run_args(ledger=tmp_path / "ledger.sqlite", extra=["--exemplar-a", str(pack_path)]),
    )
    assert result.exit_code != 0
    assert "--overlay-bound" in result.output


@pytest.mark.integration
def test_unknown_exemplar_ref_fails_with_clear_error(tmp_path: Path) -> None:
    overlay_path = _write_stub_overlay(tmp_path)
    result = CliRunner().invoke(
        main,
        _run_args(
            ledger=tmp_path / "ledger.sqlite",
            extra=["--overlay", str(overlay_path), "--exemplar-a", "no_such_pack"],
        ),
    )
    assert result.exit_code != 0
    assert "no_such_pack" in result.output


# ---------------------------------------------------------------------------
# so exemplar-curate — the explicit promotion step
# ---------------------------------------------------------------------------


def _record_clean_match(tmp_path: Path) -> tuple[Path, str]:
    """One clean (no exemplar) stub-LLM match via the CLI; returns
    (ledger path, match id)."""
    overlay_path = _write_stub_overlay(tmp_path)
    ledger = tmp_path / "clean_ledger.sqlite"
    result = CliRunner().invoke(
        main,
        _run_args(ledger=ledger, extra=["--overlay", str(overlay_path)]),
        catch_exceptions=False,
    )
    assert result.exit_code == 0
    match = re.search(r"^match_id: (\S+)$", result.stderr, flags=re.MULTILINE)
    assert match is not None
    return ledger, match.group(1)


def _curate_args(
    *, ledger: Path, match_id: str, out: Path, lineage: list[str] | None = None
) -> list[str]:
    args = [
        "exemplar-curate",
        "--ledger",
        str(ledger),
        "--match-id",
        match_id,
        "--mech-id",
        "mech.a.01",
        "--pack-id",
        "pack.stub.curated_v1",
        "--display-name",
        "Curated Stub Trace",
        "--limit",
        "4",
        "--out",
        str(out),
    ]
    for pack_id in lineage or []:
        args.extend(["--lineage", pack_id])
    return args


@pytest.mark.integration
def test_curate_builds_a_verifiable_pack_from_a_clean_match(tmp_path: Path) -> None:
    ledger, match_id = _record_clean_match(tmp_path)
    out = tmp_path / "curated.yaml"
    result = CliRunner().invoke(
        main,
        _curate_args(ledger=ledger, match_id=match_id, out=out),
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    pack = load_exemplar_pack(out)  # content-hash self-check on load
    assert pack.pack_id == "pack.stub.curated_v1"
    # Provenance derived from the ledger's own LLM evidence, never asserted.
    assert pack.provenance.pilot_kind == "llm"
    assert pack.provenance.model_id == "stub"
    assert pack.provenance.persona_id == "berserker"
    assert pack.lineage == ()
    assert len(pack.slices) == 1
    assert pack.slices[0].match_id == match_id
    # Full re-verification against the source ledger (extraction + lineage).
    events = list(SQLiteLedger(ledger).read_all(match_id))
    verify_pack_against_ledger(pack, events)
    # The content is a real decision trace: rationale text made it through.
    assert "tick " in pack.content


@pytest.mark.integration
def test_curate_refuses_exemplar_fed_match_without_lineage(tmp_path: Path) -> None:
    """No silent feedback loops: slices from an exemplar-fed match never enter
    a pack unless the ancestry is declared."""
    ledger, events, _ = _record_exemplar_fed_match(tmp_path)
    match_id = events[0].match_id
    result = CliRunner().invoke(
        main,
        _curate_args(ledger=ledger, match_id=match_id, out=tmp_path / "refused.yaml"),
    )
    assert result.exit_code != 0
    assert "undeclared_exemplar_lineage" in result.output
    assert "pack.test.cli_v1" in result.output
    assert not (tmp_path / "refused.yaml").exists()


@pytest.mark.integration
def test_curate_accepts_exemplar_fed_match_with_declared_lineage(tmp_path: Path) -> None:
    """The sanctioned path: declaring the ancestry makes the same slice
    curatable, and the lineage lands on the new pack's contract."""
    ledger, events, _ = _record_exemplar_fed_match(tmp_path)
    match_id = events[0].match_id
    out = tmp_path / "second_gen.yaml"
    result = CliRunner().invoke(
        main,
        _curate_args(ledger=ledger, match_id=match_id, out=out, lineage=["pack.test.cli_v1"]),
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    pack = load_exemplar_pack(out)
    assert pack.lineage == ("pack.test.cli_v1",)
    verify_pack_against_ledger(pack, list(SQLiteLedger(ledger).read_all(match_id)))


@pytest.mark.integration
def test_curate_fails_on_seat_without_llm_evidence(tmp_path: Path) -> None:
    """Seat B is a heuristic pilot — no LLM evidence, no derivable provenance
    (Phase 0 is model-to-model only)."""
    ledger, match_id = _record_clean_match(tmp_path)
    args = _curate_args(ledger=ledger, match_id=match_id, out=tmp_path / "nope.yaml")
    args[args.index("mech.a.01")] = "mech.b.01"
    result = CliRunner().invoke(main, args)
    assert result.exit_code != 0
    assert "no llm_decision" in result.output or "ambiguous_or_missing_provenance" in result.output
