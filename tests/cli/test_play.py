"""`so play` — scripted human matches record completely normal ledgers.

Drives the interactive path NON-interactively (CliRunner piped stdin): a
scripted 'human' plays a few ticks of a card match, and the recorded ledger
proves (a) pilot kind ``human`` in the MATCH_STARTED spec/provenance record,
(b) honestly-labelled ``human_decision`` rows with real card plays feeding the
CARDS_DISCARDED lifecycle, and (c) replay validity — both the scoring
reducer's recorded gate and an independent ReplayEngine reconstruction over
the recorded events.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from click.testing import CliRunner

from steel_onslaught.cli.main import main
from steel_onslaught.contracts.pilot_overlay import spec_content_hash
from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.match.state import SOMatchStatus
from steel_onslaught.replay.engine import ReplayEngine

LOADOUT_A = "contracts_data/loadouts/example_aggressive_light.yaml"
LOADOUT_B = "contracts_data/loadouts/example_predictive_heavy.yaml"

# One prompt-answer per line. Cycling hand slots means every tick lands on a
# playable card within a few re-prompts (movement/vent cards are always
# playable); leftover lines are simply never read, and if the script ran short
# the EOF fallback would still terminate the match honestly.
SCRIPT = "\n".join(["1", "2", "3", "4", "5"] * 8) + "\n"


def _play(
    tmp_path: Path, *, seat: str, max_ticks: int = 8
) -> tuple[str, list[ModelSOEventEnvelope]]:
    ledger_path = tmp_path / "ledger.sqlite"
    result = CliRunner().invoke(
        main,
        [
            "play",
            "--loadout-a",
            LOADOUT_A,
            "--loadout-b",
            LOADOUT_B,
            "--seed",
            "20260703",
            "--seat",
            seat,
            "--max-ticks",
            str(max_ticks),
            "--ledger-path",
            str(ledger_path),
            "--cards",
            "--no-color",
        ],
        input=SCRIPT,
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    match = re.search(r"^match_id: (\S+)$", result.stderr, flags=re.MULTILINE)
    assert match is not None, f"match_id line missing from stderr: {result.stderr!r}"
    match_id = match.group(1)
    return match_id, list(SQLiteLedger(ledger_path).read_all(match_id))


@pytest.mark.integration
def test_play_records_human_provenance_and_decisions(tmp_path: Path) -> None:
    _match_id, events = _play(tmp_path, seat="a")

    # (a) Pilot kind human in the spec/provenance chain: the seat's record pins
    # the committed pilot.template.human contract by id + content hash.
    started = events[0]
    assert started.event_type is SOEventType.MATCH_STARTED
    records = {record["mech_id"]: record for record in started.payload["pilots"]}
    human_record = records["mech.a.01"]
    assert human_record["pilot_spec_id"] == "pilot.template.human"
    spec = PilotSpecRegistry.load().get("pilot.template.human")
    assert spec is not None
    assert human_record["pilot_spec_hash"] == spec_content_hash(spec)
    # The opponent seat stays loadout-resolved (not human).
    assert records["mech.b.01"]["pilot_spec_id"] != "pilot.template.human"

    # (b) The scripted human made real, honestly-labelled decisions, including
    # at least one card PLAY that drove the discard lifecycle.
    human_decisions = [
        event
        for event in events
        if event.event_type is SOEventType.PILOT_DECISION_MADE
        and event.subject.mech_id == "mech.a.01"
        and event.payload["reason_code"] == "human_decision"
    ]
    assert human_decisions, "no human_decision rows recorded"
    assert any(event.payload["card_id"] is not None for event in human_decisions)
    played = [
        event
        for event in events
        if event.event_type is SOEventType.CARDS_DISCARDED
        and event.subject.mech_id == "mech.a.01"
        and event.payload["reason"] == "played"
    ]
    assert played, "human card plays must publish CARDS_DISCARDED (reason=played)"


@pytest.mark.integration
def test_play_ledger_replays_cleanly(tmp_path: Path) -> None:
    match_id, events = _play(tmp_path, seat="a")
    ledger = SQLiteLedger(tmp_path / "ledger.sqlite")

    # The scoring reducer's replay-validity hard gate passed at record time.
    scored = [
        event
        for event in events
        if event.event_type is SOEventType.MATCH_SCORED
        and event.payload.get("kind") == "steel_onslaught.match_scored"
    ]
    assert len(scored) == 1
    player_scores = scored[0].payload["scores"]
    assert player_scores, "MATCH_SCORED must carry per-player score blocks"
    assert all(block["replay_validity"] == 1 for block in player_scores.values())

    # Independent proof: a fresh replay over the recorded events reconstructs a
    # terminated match at the recorded final tick (human input is recorded
    # state, never re-solicited on replay).
    final_tick = max(event.tick for event in events)
    state = ReplayEngine(ledger, match_id).reconstruct_at_tick(final_tick)
    assert state.status is SOMatchStatus.ENDED
    assert state.tick == final_tick


# One card pick per line; every plan phase consumes register_count picks. '1'
# always names the first card still in the (shrinking) hand, so a long run of
# ones programs each round cleanly and any leftover lines are never read.
REGISTER_SCRIPT = "1\n" * 60


def _play_registers(
    tmp_path: Path, *, seat: str, max_ticks: int = 12, round_length: int = 5
) -> tuple[str, list[ModelSOEventEnvelope]]:
    ledger_path = tmp_path / "reg_ledger.sqlite"
    result = CliRunner().invoke(
        main,
        [
            "play",
            "--loadout-a",
            LOADOUT_A,
            "--loadout-b",
            LOADOUT_B,
            "--seed",
            "20260704",
            "--seat",
            seat,
            "--max-ticks",
            str(max_ticks),
            "--round-length",
            str(round_length),
            "--ledger-path",
            str(ledger_path),
            "--registers",
            "--no-color",
        ],
        input=REGISTER_SCRIPT,
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    match = re.search(r"^match_id: (\S+)$", result.stderr, flags=re.MULTILINE)
    assert match is not None, f"match_id line missing from stderr: {result.stderr!r}"
    return match.group(1), list(SQLiteLedger(ledger_path).read_all(match.group(1)))


@pytest.mark.integration
def test_play_registers_records_human_plan_committed(tmp_path: Path) -> None:
    # W-F2: `so play --registers` surfaces the Phase-2 register mode with the
    # human on one seat. The human's whole-round program is recorded as
    # PLAN_COMMITTED — the human-exemplar axis source.
    _match_id, events = _play_registers(tmp_path, seat="a")

    human_plans = [
        event
        for event in events
        if event.event_type is SOEventType.PLAN_COMMITTED and event.subject.mech_id == "mech.a.01"
    ]
    assert human_plans, "no human PLAN_COMMITTED rows recorded in register mode"
    # At least the first round is fully human-chosen (fresh input): confidence 1
    # and the honest "human programmed" rationale — not a fallback fill.
    assert any(
        event.payload["confidence"] == 1.0
        and (event.payload["rationale"] or "").startswith("human programmed")
        for event in human_plans
    )
    # Every free register in a committed plan carries a real card (REMAIN is
    # never programmed into a free register).
    for event in human_plans:
        registers = event.payload["registers"]
        assert registers, "a committed plan must program at least one register"
        assert all(reg["card_id"] for reg in registers)

    # The opponent seat also programs (heuristic default_program), so both plans
    # resolve each round.
    opponent_plans = [
        event
        for event in events
        if event.event_type is SOEventType.PLAN_COMMITTED and event.subject.mech_id == "mech.b.01"
    ]
    assert opponent_plans


@pytest.mark.integration
def test_play_registers_ledger_replays_cleanly(tmp_path: Path) -> None:
    match_id, events = _play_registers(tmp_path, seat="a")

    # Register resolution actually drove the match (blind priority-order execute).
    assert [e for e in events if e.event_type is SOEventType.REGISTER_RESOLVED]

    # The scoring reducer's replay-validity hard gate passed at record time, on a
    # register-mode ledger with recorded human plans.
    scored = [
        event
        for event in events
        if event.event_type is SOEventType.MATCH_SCORED
        and event.payload.get("kind") == "steel_onslaught.match_scored"
    ]
    assert len(scored) == 1
    player_scores = scored[0].payload["scores"]
    assert all(block["replay_validity"] == 1 for block in player_scores.values())

    # Independent replay: recorded human plans are replayed, never re-solicited.
    final_tick = max(event.tick for event in events)
    state = ReplayEngine(
        SQLiteLedger(tmp_path / "reg_ledger.sqlite"), match_id
    ).reconstruct_at_tick(final_tick)
    assert state.status is SOMatchStatus.ENDED
    assert state.tick == final_tick


@pytest.mark.integration
def test_play_cards_and_registers_are_mutually_exclusive(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        main,
        [
            "play",
            "--loadout-a",
            LOADOUT_A,
            "--loadout-b",
            LOADOUT_B,
            "--seed",
            "1",
            "--cards",
            "--registers",
        ],
        input="",
        catch_exceptions=False,
    )
    assert result.exit_code != 0
    assert "mutually exclusive" in result.output


@pytest.mark.integration
def test_play_seat_b_puts_human_on_seat_b(tmp_path: Path) -> None:
    _match_id, events = _play(tmp_path, seat="b")
    started = events[0]
    records = {record["mech_id"]: record for record in started.payload["pilots"]}
    assert records["mech.b.01"]["pilot_spec_id"] == "pilot.template.human"
    assert records["mech.a.01"]["pilot_spec_id"] != "pilot.template.human"
    human_decisions = [
        event
        for event in events
        if event.event_type is SOEventType.PILOT_DECISION_MADE
        and event.subject.mech_id == "mech.b.01"
        and event.payload["reason_code"] == "human_decision"
    ]
    assert human_decisions
