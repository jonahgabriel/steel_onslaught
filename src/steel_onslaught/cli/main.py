"""`so` command line — Task 28.

Commands:
  - ``so run``         drive a live match through the minimal runner stack
  - ``so replay``      re-emit ledger events through a fresh bus + renderer
  - ``so leaderboard`` query the leaderboard projection (materialised by
    the Task 30 handler into the same SQLite file as the event ledger)

All match output is rendered by ``CliTextRenderer`` on stdout; bookkeeping
(`match_id`) goes to stderr so that same-seed runs stay byte-identical on
stdout.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import click
import ulid
import yaml  # type: ignore[import-untyped]

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.cli.adaptation import adaptation_command
from steel_onslaught.cli.balance import balance_command
from steel_onslaught.cli.battery import battery_command
from steel_onslaught.cli.experiment import learn_experiment_command
from steel_onslaught.cli.learn import learn_command
from steel_onslaught.cli.play import play_command
from steel_onslaught.cli.play_web import play_web_command
from steel_onslaught.cli.serve import serve_command
from steel_onslaught.contracts.arena import load_arena
from steel_onslaught.contracts.exemplar import (
    ExemplarLineageError,
    ExemplarProjection,
    ExemplarResolutionError,
    ModelSOExemplarPack,
    ModelSOExemplarProvenance,
    ModelSOExemplarSliceRef,
    exemplar_content_hash,
    load_exemplar_pack,
    resolve_exemplar_ref,
)
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOAppliedOverlay,
    ModelSOPilotOverlay,
    ModelSOResolvedPilotRecord,
    overlay_content_hash,
    spec_content_hash,
)
from steel_onslaught.contracts.pilot_registry import (
    PilotResolutionError,
    PilotSpecRegistry,
    resolve_overlay_ref,
)
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.match.runner import MatchRunner, load_loadout, pilot_from_spec
from steel_onslaught.pilots.schemas import PilotProtocol
from steel_onslaught.projections.cli.renderer import CliTextRenderer
from steel_onslaught.projections.leaderboard.handler import LeaderboardHandler
from steel_onslaught.reducers.scoring import ReducerScoring, verify_replay_validity

_LOADOUT_PATH = click.Path(exists=True, dir_okay=False, path_type=Path)
_LEDGER_PATH_EXISTING = click.Path(exists=True, dir_okay=False, path_type=Path)

_LEADERBOARD_TOP_SQL = """
SELECT match_id, winner_player_id, winner_loadout_id, winner_score, duration_ticks
  FROM leaderboard_entries
 WHERE is_draw = 0
 ORDER BY winner_score DESC, match_id ASC
 LIMIT ?
"""


def _resolve_overlay_ref(ref: str) -> tuple[str, ModelSOPilotOverlay]:
    """Resolve one ``--overlay`` ref via the shared contract-level resolver.

    Thin ClickException wrapper over ``pilot_registry.resolve_overlay_ref``
    (also used by the battery runner, so ``so run --overlay`` and arm
    ``overlay_refs`` resolve identically).
    """
    try:
        return resolve_overlay_ref(ref)
    except PilotResolutionError as exc:
        raise click.ClickException(str(exc)) from exc


@click.group()
def main() -> None:
    """Steel Onslaught — steampunk tactical mech duels."""


main.add_command(serve_command)
main.add_command(play_command)
main.add_command(play_web_command)
main.add_command(battery_command)
main.add_command(balance_command)
main.add_command(learn_command)
main.add_command(learn_experiment_command)
main.add_command(adaptation_command)


@main.command(name="run")
@click.option("--loadout-a", "loadout_a_path", type=_LOADOUT_PATH, required=True)
@click.option("--loadout-b", "loadout_b_path", type=_LOADOUT_PATH, required=True)
@click.option("--seed", type=click.IntRange(min=0), required=True)
@click.option(
    "--ledger-path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Append every event to this SQLite ledger (created if missing).",
)
@click.option("--max-ticks", type=click.IntRange(min=1), default=200, show_default=True)
@click.option(
    "--arena",
    "arena_ref",
    default="open_field",
    show_default=True,
    help="Arena id (open_field | foundry) or path to an arena contract YAML.",
)
@click.option("--no-color", is_flag=True, default=False, help="Disable ANSI colors.")
@click.option(
    "--llm-persona-a",
    default=None,
    help="Override side A with an LLM persona: berserker|sniper|opportunist.",
)
@click.option(
    "--llm-persona-b",
    default=None,
    help="Override side B's pilot with an LLM persona (berserker|sniper|opportunist).",
)
@click.option(
    "--llm-provider",
    type=click.Choice(["stub", "openai-compat"]),
    default="stub",
    help="LLM provider: stub (deterministic, offline) or openai-compat (real HTTP).",
)
@click.option(
    "--llm-base-url",
    default=None,
    help="OpenAI-compatible base URL (default: http://localhost:11434/v1 for Ollama).",
)
@click.option(
    "--overlay",
    "overlay_refs",
    multiple=True,
    help=(
        "Pilot-spec overlay ref: a YAML file path, or a name resolved to "
        "contracts_data/pilots/overlays/<name>.yaml. Repeatable, at most twice; "
        "seat binding is POSITIONAL — the first ref binds seat A (mech.a.01), the "
        "second binds seat B (mech.b.01). An overlay is minimal pure data "
        "({target, parameters}, e.g. parameters.provider) composed onto its base "
        "pilot spec at load time; the composed spec replaces that seat's "
        "loadout-resolved pilot and MATCH_STARTED records the resolved spec + "
        "overlay content hashes. Supersedes --llm-provider for provider selection."
    ),
)
@click.option(
    "--exemplar-a",
    "exemplar_refs_a",
    multiple=True,
    help=(
        "Exemplar pack ref for seat A: a YAML file path, or a name resolved to "
        "contracts_data/exemplars/<name>.yaml. Repeatable. The pack's formatted "
        "content is appended to seat A's persona prompt and MATCH_STARTED records "
        "the pack id + content hash on that seat's provenance record. Requires "
        "seat A to be --overlay-bound (a spec-resolved LLM pilot) so the "
        "injection is recordable."
    ),
)
@click.option(
    "--exemplar-b",
    "exemplar_refs_b",
    multiple=True,
    help="Exemplar pack ref for seat B (see --exemplar-a).",
)
@click.option(
    "--cards/--no-cards",
    "cards_enabled",
    default=False,
    show_default=True,
    help="Card system Phase 1: deal hands; pilots become hand-constrained "
    "(REMAIN always legal). Mutually exclusive with --registers.",
)
@click.option(
    "--registers/--no-registers",
    "registers_enabled",
    default=False,
    show_default=True,
    help="Card system Phase 2 (RoboRally programmed registers): the match runs "
    "in ROUNDS — at each plan phase every seat programs its free registers up "
    "front, then the execution ticks resolve all plans blind in priority order. "
    "Mutually exclusive with --cards.",
)
@click.option(
    "--round-length",
    type=click.IntRange(min=1),
    default=5,
    show_default=True,
    help="Register-round cadence (design's canonical R): ticks per round. Only "
    "meaningful with --registers.",
)
def run_command(
    loadout_a_path: Path,
    loadout_b_path: Path,
    seed: int,
    ledger_path: Path | None,
    max_ticks: int,
    arena_ref: str,
    no_color: bool,
    llm_persona_a: str | None,
    llm_persona_b: str | None,
    llm_provider: str,
    llm_base_url: str | None,
    overlay_refs: tuple[str, ...],
    exemplar_refs_a: tuple[str, ...],
    exemplar_refs_b: tuple[str, ...],
    cards_enabled: bool,
    registers_enabled: bool,
    round_length: int,
) -> None:
    """Run a live match between two loadouts (heuristic or LLM pilots)."""
    if cards_enabled and registers_enabled:
        raise click.UsageError(
            "--cards (Phase 1) and --registers (Phase 2) are mutually exclusive "
            "card modes; pick one"
        )
    bus = InProcessEventBus()
    renderer = CliTextRenderer(out=click.get_text_stream("stdout"), color=not no_color)
    renderer.attach(bus)
    # The ledger effect subscribes BEFORE the runner's fold so every event lands
    # in the append-only record in canonical order (a fold that emits derived
    # events mid-handling must not front-run the record — see composition.py).
    ledger: SQLiteLedger | None = None
    if ledger_path is not None:
        ledger = SQLiteLedger(ledger_path)
        bus.subscribe(ledger.append)

    # Overlay-bound pilots (frontier-provider-matrix §2): each --overlay ref is
    # composed onto its base spec at load time, drives that seat's pilot, and
    # records resolved-contract provenance on MATCH_STARTED. Seat binding is
    # positional: first ref -> seat A, second -> seat B.
    if len(overlay_refs) > 2:
        raise click.UsageError(
            f"--overlay may be given at most twice (seat A, then seat B); got "
            f"{len(overlay_refs)} refs"
        )
    persona_flag_of_seat = {"a": llm_persona_a, "b": llm_persona_b}
    overlay_pilots: dict[str, PilotProtocol] = {}
    pilot_records_override: dict[str, ModelSOResolvedPilotRecord] = {}

    # Exemplar packs per seat (exemplar cross-pollination Phase 0). WHICH packs
    # a pilot sees is experiment config — these flags — never code. A pack ref
    # requires its seat to be overlay-bound: only a spec-resolved LLM pilot can
    # both carry the injection AND record it on MATCH_STARTED (replay honesty).
    exemplar_packs_override: dict[str, tuple[ModelSOExemplarPack, ...]] = {}
    overlay_seats = {f"mech.{seat}.01" for seat, _ in zip(("a", "b"), overlay_refs, strict=False)}
    for seat, refs in (("a", exemplar_refs_a), ("b", exemplar_refs_b)):
        if not refs:
            continue
        mech_id = f"mech.{seat}.01"
        if mech_id not in overlay_seats:
            raise click.UsageError(
                f"--exemplar-{seat} requires seat {seat.upper()} to be --overlay-bound "
                f"(a spec-resolved LLM pilot); exemplar injection on an unrecordable "
                f"seat would break MATCH_STARTED provenance"
            )
        try:
            exemplar_packs_override[mech_id] = tuple(resolve_exemplar_ref(ref) for ref in refs)
        except ExemplarResolutionError as exc:
            raise click.ClickException(str(exc)) from exc

    if overlay_refs:
        registry = PilotSpecRegistry.load()
        for seat, ref in zip(("a", "b"), overlay_refs, strict=False):
            if persona_flag_of_seat[seat] is not None:
                raise click.UsageError(
                    f"seat {seat.upper()} is bound by BOTH --overlay and "
                    f"--llm-persona-{seat}; pick one binding per seat"
                )
            overlay_id, overlay = _resolve_overlay_ref(ref)
            composed = registry.resolve_overlay(overlay)
            mech_id = f"mech.{seat}.01"
            overlay_pilots[mech_id] = pilot_from_spec(
                composed, exemplar_packs=exemplar_packs_override.get(mech_id, ())
            )
            pilot_records_override[mech_id] = ModelSOResolvedPilotRecord(
                mech_id=mech_id,
                pilot_spec_id=composed.id,
                pilot_spec_hash=spec_content_hash(composed),
                overlays=(
                    ModelSOAppliedOverlay(
                        overlay_id=overlay_id, overlay_hash=overlay_content_hash(overlay)
                    ),
                ),
            )

    # Build LLM pilot overrides if requested.
    pilots_override: dict[str, PilotProtocol] | None = None
    if llm_persona_a is not None or llm_persona_b is not None:
        from steel_onslaught.llm.pilot import LLMPilot
        from steel_onslaught.llm.schemas import ProtocolLlmClient

        client: ProtocolLlmClient
        if llm_provider == "stub":
            from steel_onslaught.llm.stub import StubLlmClient

            client = StubLlmClient()
        else:
            from steel_onslaught.llm.client_http import OpenAICompatibleClient

            client = OpenAICompatibleClient(base_url=llm_base_url or "http://localhost:11434/v1")
        # The mech_ids are deterministic: f"mech.{side_a}.01" / f"mech.{side_b}.01"
        # (set in MatchRunner.run via _build_mech). Side A = "a", Side B = "b" by default.
        pilots_override = {}
        if llm_persona_a is not None:
            pilots_override["mech.a.01"] = LLMPilot.from_persona_id(
                client=client, persona_id=llm_persona_a
            )
        if llm_persona_b is not None:
            pilots_override["mech.b.01"] = LLMPilot.from_persona_id(
                client=client, persona_id=llm_persona_b
            )

    if overlay_pilots:
        pilots_override = {**(pilots_override or {}), **overlay_pilots}

    match_id = f"match.{ulid.new().str}"
    runner = MatchRunner(
        match_id=match_id,
        seed=seed,
        loadout_a=load_loadout(loadout_a_path),
        loadout_b=load_loadout(loadout_b_path),
        bus=bus,
        max_ticks=max_ticks,
        arena=load_arena(arena_ref),
        pilots_override=pilots_override,
        pilot_records_override=pilot_records_override or None,
        exemplar_packs_override=exemplar_packs_override or None,
        cards_enabled=cards_enabled,
        registers_enabled=registers_enabled,
        round_length=round_length,
    )

    # Wire the scoring reducer + leaderboard projection onto the same bus so
    # every recorded match materialises a leaderboard_entries row — mirroring
    # the ONEX-faithful reducer-wiring in match/composition.py (steps 3-4).
    # Subscriber order stays ledger -> fold -> scoring -> leaderboard. The
    # leaderboard is written into the ledger file itself, so
    # `so leaderboard --ledger <path>` reads it straight back. Only a recorded
    # run is scored: both scoring's replay-validity gate and the projection
    # need the durable event record.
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
            # Only the scoring reducer's fully-typed (kind-tagged) payload feeds
            # the projection.
            if event.payload.get("kind") == "steel_onslaught.match_scored":
                leaderboard.on_match_scored(event.payload)

        bus.subscribe(_on_match_scored, event_types=[SOEventType.MATCH_SCORED])

    runner.run()
    click.echo(f"match_id: {match_id}", err=True)


@main.command(name="replay")
@click.option("--ledger", "ledger_path", type=_LEDGER_PATH_EXISTING, required=True)
@click.option("--match", "match_id", required=True)
@click.option("--from", "from_tick", type=click.IntRange(min=0), default=None)
@click.option("--to", "to_tick", type=click.IntRange(min=0), default=None)
@click.option("--no-color", is_flag=True, default=False, help="Disable ANSI colors.")
def replay_command(
    ledger_path: Path,
    match_id: str,
    from_tick: int | None,
    to_tick: int | None,
    no_color: bool,
) -> None:
    """Re-emit a recorded match's events through a fresh bus + renderer."""
    ledger = SQLiteLedger(ledger_path)
    bus = InProcessEventBus()
    renderer = CliTextRenderer(out=click.get_text_stream("stdout"), color=not no_color)
    renderer.attach(bus)

    published = 0
    for event in ledger.read_all(match_id):
        if from_tick is not None and event.tick < from_tick:
            continue
        if to_tick is not None and event.tick > to_tick:
            continue
        bus.publish(event)
        published += 1

    if published == 0:
        raise click.ClickException(
            f"no events found for match {match_id!r} in {ledger_path}"
            + (
                f" within tick window [{from_tick}, {to_tick}]"
                if from_tick is not None or to_tick is not None
                else ""
            )
        )


@main.command(name="exemplar-curate")
@click.option("--ledger", "ledger_path", type=_LEDGER_PATH_EXISTING, required=True)
@click.option("--match-id", required=True, help="Source match to extract from.")
@click.option("--mech-id", required=True, help="Source seat (e.g. mech.a.01).")
@click.option("--pack-id", required=True, help="Pack id (pack.<group>.<name>).")
@click.option("--display-name", required=True)
@click.option(
    "--limit",
    type=click.IntRange(min=1),
    default=16,
    show_default=True,
    help="Max decision events in the slice (evenly spaced over the match; deterministic).",
)
@click.option(
    "--lineage",
    "lineage_ids",
    multiple=True,
    help=(
        "Declared ancestry pack id (repeatable). REQUIRED when the source match "
        "was itself exemplar-fed: curation refuses a slice from a match whose "
        "MATCH_STARTED records active packs unless every one is declared here "
        "(no silent feedback loops)."
    ),
)
@click.option(
    "--projection",
    type=click.Choice([p.value for p in ExemplarProjection]),
    default=ExemplarProjection.FULL.value,
    show_default=True,
    help=(
        "Which decision channel the pack materializes (Phase-1 ablation): "
        "full (action + rationale), action_only (action distribution, no "
        "prose), or rationale_only (doctrine prose, no action distribution). "
        "The projection is re-applied at re-extraction so the pack still "
        "self-checks against its ledger — it is not a hand-edit."
    ),
)
@click.option(
    "--out",
    "out_path",
    type=click.Path(dir_okay=False, path_type=Path),
    required=True,
    help="Output pack YAML (commit under contracts_data/exemplars/).",
)
def exemplar_curate_command(
    ledger_path: Path,
    match_id: str,
    mech_id: str,
    pack_id: str,
    display_name: str,
    limit: int,
    lineage_ids: tuple[str, ...],
    projection: str,
    out_path: Path,
) -> None:
    """Curate an exemplar pack from one seat's recorded decision trace.

    THE explicit promotion step (exemplar doc §4.2): a match's slice enters the
    exemplar pool only through this command, never automatically. Selects the
    seat's real LLM decisions (reason_code=llm_decision), derives source
    provenance from the ledger's own LLM evidence events, extracts the
    formatted content via the pure extraction compute, enforces the lineage
    guard, writes the pack YAML, and proves the file round-trips (reload +
    re-verify against the ledger) before reporting success.
    """
    from steel_onslaught.llm.exemplars import (
        extract_exemplar_text,
        verify_pack_against_ledger,
    )

    events = list(SQLiteLedger(ledger_path).read_all(match_id))
    if not events:
        raise click.ClickException(f"no events found for match {match_id!r} in {ledger_path}")

    decisions = [
        event
        for event in events
        if event.event_type is SOEventType.PILOT_DECISION_MADE
        and event.subject.mech_id == mech_id
        and event.payload.get("reason_code") == "llm_decision"
    ]
    if not decisions:
        raise click.ClickException(
            f"no llm_decision PILOT_DECISION_MADE events for mech {mech_id!r} in match "
            f"{match_id!r} — exemplar curation needs a real LLM decision trace"
        )

    # Deterministic even-spaced downsample over the whole match (first and last
    # decision always included), preserving ledger order.
    if len(decisions) > limit:
        if limit == 1:
            indices = [0]
        else:
            indices = [round(i * (len(decisions) - 1) / (limit - 1)) for i in range(limit)]
        selected = [decisions[i] for i in dict.fromkeys(indices)]
    else:
        selected = decisions

    # The match outcome rides the slice (the exemplar declares whether its
    # source's strategy WON — §6's imitation-vs-improvement question needs it).
    victories = [e for e in events if e.event_type is SOEventType.VICTORY_DECLARED]
    if victories:
        selected = [*selected, victories[0]]

    # Source provenance derived from the ledger's own LLM evidence — never
    # caller-asserted. Phase 0 is model-to-model only: a seat without exactly
    # one recorded model + persona cannot be curated.
    models = sorted(
        {
            str(e.payload.get("model"))
            for e in events
            if e.event_type is SOEventType.LLM_COMPLETION_RESOLVED and e.subject.mech_id == mech_id
        }
    )
    personas = sorted(
        {
            str(e.payload.get("persona"))
            for e in events
            if e.event_type is SOEventType.LLM_COMPLETION_REQUESTED and e.subject.mech_id == mech_id
        }
    )
    if len(models) != 1 or len(personas) != 1:
        raise click.ClickException(
            f"ambiguous_or_missing_provenance: mech {mech_id!r} in match {match_id!r} "
            f"records models={models} personas={personas}; exemplar provenance needs "
            f"exactly one of each (Phase 0 is model-to-model only)"
        )

    projection_enum = ExemplarProjection(projection)
    slice_ref = ModelSOExemplarSliceRef(
        match_id=match_id, event_ids=tuple(e.event_id for e in selected)
    )
    content = extract_exemplar_text(events, [slice_ref], projection=projection_enum)
    pack = ModelSOExemplarPack(
        pack_id=pack_id,
        display_name=display_name,
        provenance=ModelSOExemplarProvenance(
            pilot_kind="llm", model_id=models[0], persona_id=personas[0]
        ),
        projection=projection_enum,
        slices=(slice_ref,),
        lineage=lineage_ids,
        content=content,
        content_hash=exemplar_content_hash(content),
    )
    try:
        verify_pack_against_ledger(pack, events)
    except ExemplarLineageError as exc:
        raise click.ClickException(str(exc)) from exc

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        yaml.dump(
            pack.model_dump(mode="json"),
            Dumper=_LiteralBlockDumper,
            sort_keys=False,
            allow_unicode=True,
            width=4096,
        ),
        encoding="utf-8",
    )

    # Round-trip proof: the committed file must reload (content-hash self-check)
    # and re-verify against the source ledger before this command claims success.
    reloaded = load_exemplar_pack(out_path)
    verify_pack_against_ledger(reloaded, events)

    click.echo(f"pack_id: {pack.pack_id}", err=True)
    click.echo(f"content_hash: {pack.content_hash}", err=True)
    click.echo(
        f"slice: {len(selected)} events from match {match_id} "
        f"(decisions={len(selected) - len(victories[:1])}, outcome={bool(victories)})",
        err=True,
    )
    click.echo(f"wrote: {out_path}", err=True)


class _LiteralBlockDumper(yaml.SafeDumper):  # type: ignore[misc]  # yaml is untyped
    """SafeDumper that renders multi-line strings as literal blocks (readable
    committed pack content). Single-line strings dump unchanged."""


def _multiline_str_representer(dumper: yaml.SafeDumper, data: str) -> object:
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


_LiteralBlockDumper.add_representer(str, _multiline_str_representer)


@main.command(name="leaderboard")
@click.option("--ledger", "ledger_path", type=_LEDGER_PATH_EXISTING, required=True)
@click.option("--top", "top_n", type=click.IntRange(min=1), default=10, show_default=True)
def leaderboard_command(ledger_path: Path, top_n: int) -> None:
    """Show the top-N leaderboard entries (draws excluded)."""
    conn = sqlite3.connect(ledger_path)
    try:
        table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='leaderboard_entries'"
        ).fetchone()
        if table is None:
            raise click.ClickException(
                "no leaderboard data: leaderboard_entries table not found "
                "(score a match first — Task 30 handler materialises it)"
            )
        rows = conn.execute(_LEADERBOARD_TOP_SQL, (top_n,)).fetchall()
    finally:
        conn.close()

    if not rows:
        click.echo("leaderboard is empty")
        return

    click.echo(f"{'#':>3}  {'player':<20} {'score':>8}  {'loadout':<36} {'ticks':>5}  match")
    for rank, (match_id, player, loadout, score, ticks) in enumerate(rows, start=1):
        click.echo(f"{rank:>3}  {player:<20} {score:>8}  {loadout:<36} {ticks:>5}  {match_id}")
