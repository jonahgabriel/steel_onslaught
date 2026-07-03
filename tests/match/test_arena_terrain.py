"""Cover-terrain integration tests (terrain Rev 2: cover, not walls).

Covers the cover mechanic end to end: clamber-through movement (the runner
pays the surcharge, the reducer invariants recompute it from the ledger),
graduated weapon cover penalties folded into the normal probability roll (the
pre-Rev2 BLOCKED_BY_TERRAIN auto-miss is retired), sensor-lock degradation
through cover, the MATCH_STARTED arena wire round-trip, terrain-aware
observation fields, determinism with cover, and replay validity on a cover
ledger.
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.contracts.arena import ModelSOArena, load_arena
from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.events.envelope import (
    ModelSOEventEnvelope,
    ModelSOEventSubject,
    SOEventType,
    make_event,
)
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.match.runner import MatchRunner, load_loadout, run_match
from steel_onslaught.match.state import (
    ModelSOMatchState,
    ModelSOMechRuntimeState,
    SOMatchStatus,
)
from steel_onslaught.pilots.schemas import ModelSOPosition, SOCompassDirection
from steel_onslaught.reducers.errors import ReducerError
from steel_onslaught.reducers.lifecycle import ModelSOMatchStartedPayload
from steel_onslaught.reducers.movement import ReducerMovement, clamber_cells
from steel_onslaught.reducers.pilot_tick import _build_observation
from steel_onslaught.replay.engine import ReplayEngine

_LOADOUTS = Path("contracts_data/loadouts")
_AGGRO = _LOADOUTS / "example_aggressive_light.yaml"
_PROOF_RED = _LOADOUTS / "proof_red_predictive_ironclad.yaml"
_PROOF_BLUE = _LOADOUTS / "proof_blue_aggressive_hunter.yaml"


def _boiler(match_id: str, mech_id: str) -> ModelSOBoilerState:
    return ModelSOBoilerState(
        match_id=match_id,
        mech_id=mech_id,
        tick=0,
        pressure_current=45,
        pressure_maximum=90,
        regeneration_per_tick=5,
        heat_current=0,
        heat_redline_threshold=70,
        heat_rupture_threshold=100,
        heat_vent_rate=8,
        status_redline=False,
        status_rupture_warning=False,
        status_disabled=False,
        status_ruptured=False,
        modifier_heat_weapon_pressure=1.0,
        modifier_venting_penalty=0.0,
        modifier_mode_switch_heat_delta=0,
    )


def _mech(match_id: str, mech_id: str, player_id: str, x: int, y: int) -> ModelSOMechRuntimeState:
    return ModelSOMechRuntimeState(
        mech_id=mech_id,
        player_id=player_id,
        loadout_id="loadout.test",
        pilot_id="pilot.test",
        chassis_id="chassis.light_scout_mk1",
        chassis_class="light",
        base_speed=3,
        position=ModelSOPosition(x=x, y=y),
        facing=90,
        speed=3,
        hp=100,
        hp_max=100,
        armor_value=10,
        armor_max=10,
        current_mode="recon",
        weapon_cooldowns={"module.weapon.machine_gun": 0},
        boiler=_boiler(match_id, mech_id),
    )


def _two_mech_state() -> ModelSOMatchState:
    mid = "match.terrain.unit"
    a = _mech(mid, "mech.a.01", "player.a", 5, 5)
    b = _mech(mid, "mech.b.01", "player.b", 9, 5)
    return ModelSOMatchState(
        match_id=mid,
        tick=1,
        status=SOMatchStatus.RUNNING,
        seed=1,
        max_ticks=50,
        mech_states={a.mech_id: a, b.mech_id: b},
    )


def _movement_event(
    to_x: int, to_y: int, pressure_consumed: int, ticks_consumed: int = 1
) -> ModelSOEventEnvelope:
    return make_event(
        match_id="match.terrain.unit",
        tick=1,
        sequence_in_tick=0,
        event_type=SOEventType.MOVEMENT_RESOLVED,
        producer_node="node.test",
        subject=ModelSOEventSubject(mech_id="mech.a.01", player_id="player.a"),
        payload={
            "from": {"x": 5, "y": 5},
            "to": {"x": to_x, "y": to_y},
            "ticks_consumed": ticks_consumed,
            "pressure_consumed": pressure_consumed,
        },
        correlation_id=uuid4(),
    )


# ---------------------------------------------------------------------------
# Movement: cover is enterable at a clamber surcharge (never a hard stop)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_reducer_movement_allows_cover_destination_at_clamber_cost() -> None:
    """Landing on a cover cell is LEGAL when the clamber surcharge is paid."""
    state = _two_mech_state()
    obstacles = frozenset({(6, 5)})
    reducer = ReducerMovement("match.terrain.unit", state, obstacles)
    # 1 cell of distance + 1 clamber for entering the cover cell = 2 pressure.
    new_state = reducer.apply(_movement_event(6, 5, pressure_consumed=2))
    mech = new_state.mech_states["mech.a.01"]
    assert mech.position == ModelSOPosition(x=6, y=5)
    assert mech.boiler.pressure_current == 43  # 45 - 2


@pytest.mark.unit
def test_reducer_movement_rejects_unpaid_clamber() -> None:
    """A move ONTO cover that only pays the open-ground cost fails loud."""
    state = _two_mech_state()
    obstacles = frozenset({(6, 5)})
    reducer = ReducerMovement("match.terrain.unit", state, obstacles)
    with pytest.raises(ReducerError, match="pressure_cost_mismatch"):
        reducer.apply(_movement_event(6, 5, pressure_consumed=1))


@pytest.mark.unit
def test_reducer_movement_clamber_counts_against_speed_budget() -> None:
    """Clamber consumes the per-move budget: 3 cells + 1 cover cell > speed 3."""
    state = _two_mech_state()
    obstacles = frozenset({(7, 5)})  # mid-path cover cell
    reducer = ReducerMovement("match.terrain.unit", state, obstacles)
    # Distance 3 (5,5)->(8,5) + 1 clamber = cost 4 > effective_speed 3 * 1 tick.
    with pytest.raises(ReducerError, match="speed_exceeded"):
        reducer.apply(_movement_event(8, 5, pressure_consumed=4))


@pytest.mark.unit
def test_clamber_cells_counts_entered_cover_only() -> None:
    """clamber_cells counts path cells entered (excludes the start cell)."""
    obstacles = frozenset({(5, 5), (6, 5), (8, 5)})
    # Path (5,5)->(8,5) enters (6,5),(7,5),(8,5): two are cover; (5,5) is not
    # counted even though it is a cover cell (the mech already stands there).
    assert clamber_cells(ModelSOPosition(x=5, y=5), ModelSOPosition(x=8, y=5), obstacles) == 2
    assert clamber_cells(ModelSOPosition(x=5, y=5), ModelSOPosition(x=5, y=5), obstacles) == 0


@pytest.mark.integration
def test_runner_pays_clamber_surcharge_on_every_resolved_move() -> None:
    """Over a full Foundry match every MOVEMENT_RESOLVED pays distance+clamber.

    The end-to-end proof that the runner and the reducer agree on the cost
    model: replaying each move's from/to against the arena's obstacle set
    reproduces the pressure the runner paid, and moves may legally end ON
    cover cells (no sidestep routing survives).
    """
    arena = load_arena("foundry")
    obstacles = arena.obstacle_cells
    bus = InProcessEventBus()
    moves: list[dict[str, object]] = []
    bus.subscribe(
        lambda e: moves.append(dict(e.payload)),
        event_types=[SOEventType.MOVEMENT_RESOLVED],
    )
    runner = MatchRunner(
        match_id="match.foundry.clamber",
        seed=42,
        loadout_a=load_loadout(_PROOF_RED),
        loadout_b=load_loadout(_PROOF_BLUE),
        bus=bus,
        max_ticks=60,
        arena=arena,
        loadout_dir_a=_LOADOUTS,
        loadout_dir_b=_LOADOUTS,
        side_a="red",
        side_b="blue",
    )
    runner.run()
    assert moves, "no movement occurred — clamber accounting never exercised"
    for payload in moves:
        from_raw = payload["from"]
        to_raw = payload["to"]
        assert isinstance(from_raw, dict) and isinstance(to_raw, dict)
        from_pos = ModelSOPosition(x=int(from_raw["x"]), y=int(from_raw["y"]))
        to_pos = ModelSOPosition(x=int(to_raw["x"]), y=int(to_raw["y"]))
        distance = max(abs(to_pos.x - from_pos.x), abs(to_pos.y - from_pos.y))
        expected = distance + clamber_cells(from_pos, to_pos, obstacles)
        assert payload["pressure_consumed"] == expected, payload


# ---------------------------------------------------------------------------
# Weapons: graduated cover penalty (the auto-miss wall is retired)
# ---------------------------------------------------------------------------


def _cover_probe_arena() -> ModelSOArena:
    """Two mechs 4 cells apart with a cover column on the line between."""
    return ModelSOArena.model_validate(
        {
            "arena_id": "cover_probe",
            "display_name": "Cover Probe",
            "size": 40,
            "spawn_a": {"x": 18, "y": 20},
            "spawn_b": {"x": 22, "y": 20},
            "rects": [{"x0": 20, "y0": 16, "x1": 20, "y1": 24}],
        }
    )


@pytest.mark.integration
def test_weapon_fire_through_cover_takes_graduated_penalty() -> None:
    """Shots through cover carry cover_penalty > 0 and a REDUCED (not zeroed)
    hit probability — the pre-Rev2 guaranteed miss is gone, so covered shots
    can still land and the ledger records exactly how much the terrain cost.
    """
    bus = InProcessEventBus()
    events: list[ModelSOEventEnvelope] = []
    bus.subscribe(events.append)
    runner = MatchRunner(
        match_id="match.cover.probe",
        seed=7,
        loadout_a=load_loadout(_AGGRO),
        loadout_b=load_loadout(_AGGRO),
        bus=bus,
        max_ticks=10,
        arena=_cover_probe_arena(),
        loadout_dir_a=_LOADOUTS,
        loadout_dir_b=_LOADOUTS,
        side_a="a",
        side_b="b",
    )
    runner.run()

    fired = [e for e in events if e.event_type is SOEventType.WEAPON_FIRED]
    assert fired, "no weapons fired — cover-penalty path never exercised"
    covered = [e for e in fired if float(e.payload["cover_penalty"]) > 0.0]
    assert covered, "expected at least one WEAPON_FIRED through cover"
    for e in covered:
        # Graduated, not binary: the covered shot keeps a real hit chance.
        assert 0.0 < float(e.payload["cover_penalty"]) <= 1.0
        assert float(e.payload["hit_probability"]) > 0.0
        # The retired hard-miss reason must not resurface.
        assert "miss_reason" not in e.payload


@pytest.mark.integration
def test_sensor_confidence_degrades_through_cover() -> None:
    """SENSOR_OBSERVATION through cover carries cover_cells > 0 and lower
    confidence than a clean-lane reading from the same sensor (one signal,
    two consumers)."""
    bus = InProcessEventBus()
    observations: list[ModelSOEventEnvelope] = []
    bus.subscribe(observations.append, event_types=[SOEventType.SENSOR_OBSERVATION])
    runner = MatchRunner(
        match_id="match.cover.sensors",
        seed=7,
        loadout_a=load_loadout(_AGGRO),
        loadout_b=load_loadout(_AGGRO),
        bus=bus,
        max_ticks=10,
        arena=_cover_probe_arena(),
        loadout_dir_a=_LOADOUTS,
        loadout_dir_b=_LOADOUTS,
        side_a="a",
        side_b="b",
    )
    runner.run()

    assert observations, "no sensor observations — cover degradation never exercised"
    covered = [o for o in observations if int(o.payload["cover_cells"]) > 0]
    clean = [o for o in observations if int(o.payload["cover_cells"]) == 0]
    assert covered, "expected covered readings on the cover-probe arena"
    if clean:
        assert max(float(o.payload["confidence"]) for o in covered) < max(
            float(o.payload["confidence"]) for o in clean
        )


# ---------------------------------------------------------------------------
# MATCH_STARTED arena wire round-trip
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_match_started_arena_payload_round_trips(tmp_path: Path) -> None:
    arena = load_arena("foundry")
    ledger_path = tmp_path / "m.sqlite"
    bus = InProcessEventBus()
    ledger = SQLiteLedger(ledger_path)
    bus.subscribe(ledger.append)
    runner = MatchRunner(
        match_id="match.foundry.wire",
        seed=1,
        loadout_a=load_loadout(_PROOF_RED),
        loadout_b=load_loadout(_PROOF_BLUE),
        bus=bus,
        max_ticks=5,
        arena=arena,
        loadout_dir_a=_LOADOUTS,
        loadout_dir_b=_LOADOUTS,
        side_a="red",
        side_b="blue",
    )
    runner.run()
    started = next(
        e
        for e in ledger.read_all("match.foundry.wire")
        if e.event_type is SOEventType.MATCH_STARTED
    )
    parsed = ModelSOMatchStartedPayload.model_validate(started.payload)
    assert parsed.arena is not None
    assert parsed.arena.arena_id == "foundry"
    assert parsed.arena.size == 60
    assert parsed.arena.obstacle_cells == arena.obstacle_cells


# ---------------------------------------------------------------------------
# Determinism + replay validity with cover terrain
# ---------------------------------------------------------------------------


def _run_foundry(match_id: str) -> ModelSOMatchState:
    bus = InProcessEventBus()
    runner = MatchRunner(
        match_id=match_id,
        seed=2026,
        loadout_a=load_loadout(_PROOF_RED),
        loadout_b=load_loadout(_PROOF_BLUE),
        bus=bus,
        max_ticks=80,
        arena=load_arena("foundry"),
        loadout_dir_a=_LOADOUTS,
        loadout_dir_b=_LOADOUTS,
        side_a="red",
        side_b="blue",
    )
    return runner.run()


@pytest.mark.integration
def test_same_seed_same_arena_is_byte_identical() -> None:
    a = _run_foundry("match.determinism.fixed")
    b = _run_foundry("match.determinism.fixed")
    assert a == b


@pytest.mark.integration
def test_replay_validity_holds_on_terrain_ledger(tmp_path: Path) -> None:
    ledger_path = tmp_path / "m.sqlite"
    live = run_match(
        red_loadout=_PROOF_RED,
        blue_loadout=_PROOF_BLUE,
        seed=2026,
        max_ticks=80,
        ledger_path=ledger_path,
        leaderboard_path=tmp_path / "lb.sqlite",
        arena=load_arena("foundry"),
    )
    replay = ReplayEngine(SQLiteLedger(ledger_path), match_id=live.match_id)
    assert replay.reconstruct_at_tick(live.tick) == live


# ---------------------------------------------------------------------------
# Observation terrain awareness (terrain Rev 2 fields)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_observation_reports_cover_count_and_directions() -> None:
    state = _two_mech_state()
    mech_a = state.mech_states["mech.a.01"]  # at (5,5), enemy at (9,5)

    # Clear line: LOS true, cover count 0; the cover cell due-east shows up in
    # cover_directions (enterable, +clamber) and NOT in blocked_directions.
    clear = _build_observation(mech_a, state, [], {}, frozenset({(6, 4)}), 40)
    assert clear.has_line_of_sight_to_enemy is True
    assert clear.cover_cells_to_enemy == 0
    assert SOCompassDirection.NE in clear.cover_directions
    assert clear.blocked_directions == ()

    # Cover between (5,5) and (9,5): LOS false, count reflects the lane.
    covered = _build_observation(mech_a, state, [], {}, frozenset({(7, 5)}), 40)
    assert covered.has_line_of_sight_to_enemy is False
    assert covered.cover_cells_to_enemy == 1
    assert SOCompassDirection.E not in covered.cover_directions  # (6,5) is open


@pytest.mark.unit
def test_observation_blocked_directions_are_arena_edges_only() -> None:
    mid = "match.corner"
    a = _mech(mid, "mech.a.01", "player.a", 0, 0)
    state = ModelSOMatchState(
        match_id=mid,
        tick=1,
        status=SOMatchStatus.RUNNING,
        seed=1,
        max_ticks=50,
        mech_states={a.mech_id: a},
    )
    obs = _build_observation(a, state, [], {}, frozenset({(1, 0)}), 40)
    # Min corner: every direction with dx<0 or dy<0 leaves the grid; the cover
    # cell due-east is NOT blocked (it is enterable) — it is cover.
    assert set(obs.blocked_directions) == {
        SOCompassDirection.N,
        SOCompassDirection.NE,
        SOCompassDirection.NW,
        SOCompassDirection.W,
        SOCompassDirection.SW,
    }
    assert obs.cover_directions == (SOCompassDirection.E,)


@pytest.mark.unit
def test_observation_no_enemy_has_no_line_of_sight() -> None:
    mid = "match.solo"
    a = _mech(mid, "mech.a.01", "player.a", 5, 5)
    state = ModelSOMatchState(
        match_id=mid,
        tick=1,
        status=SOMatchStatus.RUNNING,
        seed=1,
        max_ticks=50,
        mech_states={a.mech_id: a},
    )
    obs = _build_observation(a, state, [], {}, frozenset(), 40)
    assert obs.has_line_of_sight_to_enemy is False
    assert obs.cover_cells_to_enemy == 0
    assert obs.estimated_hit_probability is None
