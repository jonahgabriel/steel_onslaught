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
