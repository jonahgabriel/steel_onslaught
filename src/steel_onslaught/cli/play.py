"""`so play` — the CLI human pilot (card doc: "Person vs AI", quick path).

Runs one live match with a HUMAN on one seat, prompted at the terminal per
tick, against the other seat's configured (loadout-resolved) pilot. The
synchronous match loop blocks on ``HumanPilot.decide`` exactly like any other
pilot, so the recorded ledger is completely normal: same event types, same
fold, same scoring replay-validity gate — no bridge, no special-case lane.

Provenance: the human seat is flagged ``human`` in the spec/provenance chain —
the seat's ``MATCH_STARTED`` pilot record pins ``pilot.template.human``
(archetype ``human``, ``contracts_data/pilots/template_human.yaml``) by id +
content hash, exactly the way overlay-bound LLM seats are pinned. Batteries
mechanically refuse arms that resolve to this archetype (battery/runner.py) —
human play never enters pre-registered experiments.

Prompts and menus go to stderr; the CLI renderer owns stdout (same-seed
stdout byte-identity). Piped stdin works: each line answers one prompt, and
EOF degrades every remaining tick to an honestly-labelled HUMAN_FALLBACK
REMAIN so a scripted session still terminates and scores normally.
"""

from __future__ import annotations

from pathlib import Path

import click
import ulid

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.contracts.arena import load_arena
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOResolvedPilotRecord,
    spec_content_hash,
)
from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.match.runner import MatchRunner, load_loadout
from steel_onslaught.pilots.human import HumanPilot
from steel_onslaught.pilots.schemas import PilotProtocol
from steel_onslaught.projections.cli.renderer import CliTextRenderer
from steel_onslaught.projections.leaderboard.handler import LeaderboardHandler
from steel_onslaught.reducers.scoring import ReducerScoring, verify_replay_validity

_LOADOUT_PATH = click.Path(exists=True, dir_okay=False, path_type=Path)

# The committed human pilot spec contract (archetype: human). `so play` is the
# ONLY construction site for the interactive pilot; spec resolution refuses it
# everywhere else (match.runner.pilot_from_spec, battery/runner.py).
HUMAN_SPEC_ID = "pilot.template.human"


@click.command(name="play")
@click.option("--loadout-a", "loadout_a_path", type=_LOADOUT_PATH, required=True)
@click.option("--loadout-b", "loadout_b_path", type=_LOADOUT_PATH, required=True)
@click.option("--seed", type=click.IntRange(min=0), required=True)
@click.option(
    "--seat",
    type=click.Choice(["a", "b"]),
    default="a",
    show_default=True,
    help="Which seat the human pilots; the other seat runs its loadout-resolved "
    "pilot (heuristic or LLM spec — the configured opponent).",
)
@click.option(
    "--ledger-path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Append every event to this SQLite ledger (created if missing).",
)
@click.option("--max-ticks", type=click.IntRange(min=1), default=60, show_default=True)
@click.option(
    "--arena",
    "arena_ref",
    default="open_field",
    show_default=True,
    help="Arena id (open_field | foundry) or path to an arena contract YAML.",
)
@click.option(
    "--cards/--no-cards",
    "cards_enabled",
    default=False,
    show_default=True,
    help="Deal hands (card system Phase 1): the human plays cards from hand "
    "under the same in-hand legality the LLM pilot gets.",
)
@click.option(
    "--registers/--no-registers",
    "registers_enabled",
    default=False,
    show_default=True,
    help="Card system Phase 2 (RoboRally programmed registers): the match runs "
    "in ROUNDS — at each plan phase you program your free registers up front "
    "(one card each), then the execution ticks resolve both seats' plans blind "
    "in priority order. Person-vs-AI is turn-based here (the engine waits at "
    "the plan phase). Mutually exclusive with --cards.",
)
@click.option(
    "--round-length",
    type=click.IntRange(min=1),
    default=5,
    show_default=True,
    help="Register-round cadence (design's canonical R): ticks per round, i.e. "
    "one plan phase every N ticks. Only meaningful with --registers.",
)
@click.option("--no-color", is_flag=True, default=False, help="Disable ANSI colors.")
def play_command(
    loadout_a_path: Path,
    loadout_b_path: Path,
    seed: int,
    seat: str,
    ledger_path: Path | None,
    max_ticks: int,
    arena_ref: str,
    cards_enabled: bool,
    registers_enabled: bool,
    round_length: int,
    no_color: bool,
) -> None:
    """Play one seat yourself at the terminal (vs the configured opponent)."""
    if cards_enabled and registers_enabled:
        raise click.UsageError(
            "--cards (Phase 1) and --registers (Phase 2) are mutually exclusive "
            "card modes; pick one"
        )
    bus = InProcessEventBus()
    renderer = CliTextRenderer(out=click.get_text_stream("stdout"), color=not no_color)
    renderer.attach(bus)
    # Ledger subscribes BEFORE the runner's fold — identical to `so run`
    # (cli/main.py): the append-only record never trails derived events.
    ledger: SQLiteLedger | None = None
    if ledger_path is not None:
        ledger = SQLiteLedger(ledger_path)
        bus.subscribe(ledger.append)

    # The human seat: inject the interactive pilot AND pin its provenance —
    # the same override+record pairing the overlay path uses, so MATCH_STARTED
    # records pilot kind `human` (spec id + content hash) for this seat.
    registry = PilotSpecRegistry.load()
    human_spec = registry.get(HUMAN_SPEC_ID)
    if human_spec is None:
        raise click.ClickException(
            f"human pilot spec {HUMAN_SPEC_ID!r} is not registered under "
            f"contracts_data/pilots/ — the committed contract is missing"
        )
    mech_id = f"mech.{seat}.01"
    pilots_override: dict[str, PilotProtocol] = {mech_id: HumanPilot()}
    pilot_records_override = {
        mech_id: ModelSOResolvedPilotRecord(
            mech_id=mech_id,
            pilot_spec_id=human_spec.id,
            pilot_spec_hash=spec_content_hash(human_spec),
            overlays=(),
        )
    }

    match_id = f"match.{ulid.new().str}"
    click.echo(f"you pilot seat {seat.upper()} ({mech_id}) — prompts follow below", err=True)
    runner = MatchRunner(
        match_id=match_id,
        seed=seed,
        loadout_a=load_loadout(loadout_a_path),
        loadout_b=load_loadout(loadout_b_path),
        bus=bus,
        max_ticks=max_ticks,
        arena=load_arena(arena_ref),
        pilots_override=pilots_override,
        pilot_records_override=pilot_records_override,
        cards_enabled=cards_enabled,
        registers_enabled=registers_enabled,
        round_length=round_length,
    )

    # Scoring + leaderboard on recorded runs — the exact `so run` subscriber
    # order (ledger -> fold -> scoring -> leaderboard), replay-validity gate
    # included: a human match is scored like any other.
    if ledger_path is not None:
        assert ledger is not None  # created above whenever ledger_path is set
        recorded_ledger = ledger
        scoring = ReducerScoring(
            match_id,
            runner._correlation_id,
            emit=bus.publish,
            replay_validity_check=lambda: verify_replay_validity(
                recorded_ledger, match_id, runner.fold.state
            ),
        )
        bus.subscribe(scoring.handle)

        leaderboard = LeaderboardHandler(ledger_path)

        def _on_match_scored(event: ModelSOEventEnvelope) -> None:
            if event.payload.get("kind") == "steel_onslaught.match_scored":
                leaderboard.on_match_scored(event.payload)

        bus.subscribe(_on_match_scored, event_types=[SOEventType.MATCH_SCORED])

    runner.run()
    click.echo(f"match_id: {match_id}", err=True)


__all__ = ["play_command"]
