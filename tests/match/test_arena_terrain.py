"""Obstacle-terrain integration tests.

Covers the terrain feature end to end: movement blocking (runner walk-around +
the reducer occupancy invariant), weapon line-of-sight blocking as an honest
typed miss, the MATCH_STARTED arena wire round-trip, terrain-aware observation
fields, determinism with obstacles, and replay validity on a terrain ledger.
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
from steel_onslaught.reducers.movement import ReducerMovement
from steel_onslaught.reducers.pilot_tick import _build_observation
from steel_onslaught.reducers.weapons import SOWeaponMissReason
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


# ---------------------------------------------------------------------------
# Movement blocking
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_reducer_movement_rejects_obstacle_destination() -> None:
    """A MOVEMENT_RESOLVED landing on an obstacle raises obstacle_blocked.

    Defense-in-depth invariant mirroring the other MOVEMENT_RESOLVED gates —
    a mech can never occupy terrain even from a malformed ledger.
    """
    state = _two_mech_state()
    obstacles = frozenset({(6, 5)})
    reducer = ReducerMovement("match.terrain.unit", state, obstacles)
    event = make_event(
        match_id="match.terrain.unit",
        tick=1,
        sequence_in_tick=0,
        event_type=SOEventType.MOVEMENT_RESOLVED,
        producer_node="node.test",
        subject=ModelSOEventSubject(mech_id="mech.a.01", player_id="player.a"),
        payload={
            "from": {"x": 5, "y": 5},
            "to": {"x": 6, "y": 5},
            "ticks_consumed": 1,
            "pressure_consumed": 1,
        },
        correlation_id=uuid4(),
    )
    with pytest.raises(ReducerError, match="obstacle_blocked"):
        reducer.apply(event)


@pytest.mark.integration
def test_runner_never_places_a_mech_on_an_obstacle() -> None:
    """Over a full Foundry match, no mech ever occupies a terrain cell."""
    arena = load_arena("foundry")
    obstacles = arena.obstacle_cells
    bus = InProcessEventBus()
    moves: list[tuple[int, int]] = []
    bus.subscribe(
        lambda e: moves.append((e.payload["to"]["x"], e.payload["to"]["y"])),
        event_types=[SOEventType.MOVEMENT_RESOLVED],
    )
    runner = MatchRunner(
        match_id="match.foundry.occupancy",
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
    final = runner.run()
    # No resolved move ever targets an obstacle cell...
    assert moves, "no movement occurred — occupancy check never exercised"
    assert all(m not in obstacles for m in moves), [m for m in moves if m in obstacles]
    # ...and the final positions are clear too.
    final_positions = [(m.position.x, m.position.y) for m in final.mech_states.values()]
    assert all(p not in obstacles for p in final_positions), final_positions


# ---------------------------------------------------------------------------
# Weapon line-of-sight
# ---------------------------------------------------------------------------


def _los_probe_arena() -> ModelSOArena:
    """Two mechs 4 cells apart with an impassable wall on the line between."""
    return ModelSOArena.model_validate(
        {
            "arena_id": "los_probe",
            "display_name": "LOS Probe",
            "size": 40,
            "spawn_a": {"x": 18, "y": 20},
            "spawn_b": {"x": 22, "y": 20},
            "rects": [{"x0": 20, "y0": 16, "x1": 20, "y1": 24}],
        }
    )


@pytest.mark.integration
def test_weapon_blocked_by_terrain_is_an_honest_typed_miss() -> None:
    """A shot with an obstacle between shooter and target fires but cannot hit.

    The wall pins both aggressive mechs on opposite sides; every shot is a
    guaranteed miss carrying ``miss_reason=blocked_by_terrain`` — WEAPON_FIRED
    is still emitted (heat/cooldown spent) but no HIT_RESOLVED / DAMAGE_APPLIED
    ever follows.
    """
    bus = InProcessEventBus()
    events: list[ModelSOEventEnvelope] = []
    bus.subscribe(events.append)
    runner = MatchRunner(
        match_id="match.los.probe",
        seed=7,
        loadout_a=load_loadout(_AGGRO),
        loadout_b=load_loadout(_AGGRO),
        bus=bus,
        max_ticks=10,
        arena=_los_probe_arena(),
        loadout_dir_a=_LOADOUTS,
        loadout_dir_b=_LOADOUTS,
        side_a="a",
        side_b="b",
    )
    runner.run()

    fired = [e for e in events if e.event_type is SOEventType.WEAPON_FIRED]
    blocked = [
        e
        for e in fired
        if e.payload.get("miss_reason") == SOWeaponMissReason.BLOCKED_BY_TERRAIN.value
    ]
    assert fired, "no weapons fired — LOS-block scenario never exercised the path"
    assert blocked, "expected at least one blocked_by_terrain WEAPON_FIRED"
    for e in blocked:
        assert e.payload["hit_probability"] == 0.0
    # Every shot was wall-blocked, so nothing resolved to a hit.
    assert not [e for e in events if e.event_type is SOEventType.HIT_RESOLVED]
    assert not [e for e in events if e.event_type is SOEventType.DAMAGE_APPLIED]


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
    assert parsed.arena.obstacle_cells == arena.obstacle_cells


# ---------------------------------------------------------------------------
# Determinism + replay validity with terrain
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
# Observation terrain awareness
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_observation_reports_line_of_sight_and_blocked_directions() -> None:
    state = _two_mech_state()
    mech_a = state.mech_states["mech.a.01"]  # at (5,5), enemy at (9,5)

    # Clear line: LOS true, an obstacle due-east blocks exactly the E step.
    clear = _build_observation(mech_a, state, [], {}, frozenset({(6, 4)}), 40)
    assert clear.has_line_of_sight_to_enemy is True
    assert SOCompassDirection.NE in clear.blocked_directions
    assert SOCompassDirection.E not in clear.blocked_directions

    # Wall between (5,5) and (9,5): LOS false.
    blocked = _build_observation(mech_a, state, [], {}, frozenset({(7, 5)}), 40)
    assert blocked.has_line_of_sight_to_enemy is False
    assert SOCompassDirection.E not in blocked.blocked_directions  # (6,5) is open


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


# ---------------------------------------------------------------------------
# Movement pathing: the runner skirts terrain instead of butting against it
#
# The greedy-sidestep unit behaviour is pinned in tests/match/test_geometry.py;
# its end-to-end effect (mechs route around the Foundry's obstacles without ever
# occupying terrain) is covered by test_runner_never_places_a_mech_on_an_obstacle
# above, which now exercises many more resolved moves per match.
# ---------------------------------------------------------------------------
