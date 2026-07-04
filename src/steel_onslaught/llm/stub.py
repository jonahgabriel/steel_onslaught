"""Deterministic stub LLM client for offline development and tests.

Table-driven: map a persona id → a decision function that inspects the
serialized observation and returns a canned JSON response. No network.

This lets the entire LLM pilot + tuner be developed and tested offline, with
full determinism. The fail-fast convention (KeyError on unscripted input)
mirrors the repo's ``FakeEvaluator`` stub — a missing persona entry surfaces
loudly rather than silently returning REMAIN.

Each persona is an honest, observation-driven embodiment of its doctrine — a
small rule table over the *parsed* observation, not a canned constant. The only
inputs are the fields the observation surfaces (distance, sensor confidence,
weapon readiness/range, cover, heat, hp); there is no randomness beyond
what the observation itself provides, so replay stays byte-identical.

Terrain Rev 2 (cover, not walls): obstacles are enterable at a clamber cost
and grade shots/locks down rather than auto-missing them, so the doctrine
split is about how each persona *uses* cover:

  - berserker: IGNORES cover — closes Chebyshev distance every tick, clambers
    straight through anything in the way (the +1 cost is the enemy's problem
    too), and fires the instant a ready weapon is in range, spraying through
    cover at whatever penalty the terrain charges. It never vents.
  - sniper: HUGS cover — holds the standoff band, vents proactively before
    heat bites, kites when the enemy crowds inside the band, fires only a
    clean high-confidence shot through at most light cover, and when the shot
    isn't there it holds a covered firing position (adjacent cover) or pushes
    toward the cover-dense midfield to find one instead of camping the open
    standoff line.
  - opportunist: waits out an undetected enemy, presses in and strikes when the
    enemy is overheating, flanks toward a clean angle when the lane is fouled,
    and disengages + vents when the attrition trade turns against it.

The JSON shape returned matches what the real client parses: the pilot's
expected response schema ``{"action": ..., "action_params": {...},
"confidence": ..., "rationale": "..."}``. The pilot's ``_parse_response`` fills
in the concrete ``weapon_id`` for a ``fire_weapon`` and validates availability,
so a persona need only name the *intent*.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from steel_onslaught.llm.schemas import LlmResponse, LlmUsage

# A stub decision function: given the user-prompt text (the serialized
# observation), return the JSON string the pilot will parse.
_StubDecisionFn = Callable[[str], str]

# ---------------------------------------------------------------------------
# Doctrine constants (deterministic; no magic scattered through the rules).
# ---------------------------------------------------------------------------

# Point-blank band (Chebyshev cells): the berserker keeps charging while it has
# a clean lane at longer range, and only stops to trade fire once this close —
# so it clambers *through* the terrain, spraying through cover at whatever
# graduated penalty the lane charges whenever cover fouls it mid-charge.
_BERSERKER_POINT_BLANK_DISTANCE = 3.0
# Minimum sensor confidence the sniper demands before committing a shot.
# 0.6 (not 0.7): a target dug into one cover cell reads at
# precision 0.9 x (1 - 0.25 cover penalty) = 0.675 — a shot the sniper must
# still be willing to take, or cover-hugging targets become unshootable.
_SNIPER_MIN_CONFIDENCE = 0.6
# Deepest cover (covered cells on the firing line) the sniper will still shoot
# through — its own hugged cover often adds one cell; deeper than this the
# measured shot isn't worth the penalty.
_SNIPER_MAX_FIRE_COVER_CELLS = 1
# Sniper standoff band, as a fraction of the longest weapon's reach. The sniper
# holds the *outer* edge (weapon range): it advances to the line when the enemy
# is beyond it and kites back once the enemy pushes inside ``* _INNER``. Meeting
# the charge at the standoff line drags the fight into the cover-dense midfield
# instead of the naked corner — which is where line-of-sight actually breaks.
_SNIPER_BAND_INNER = 0.6
# Proactive-vent trigger: fraction of the rupture ceiling at which the sniper /
# opportunist bleed heat rather than risk losing the boiler.
_PROACTIVE_VENT_HEAT_FRACTION = 0.6
# Opportunist disengage trigger: below this hp% the attrition trade is lost.
_OPPORTUNIST_DISENGAGE_HP = 30.0
# Opportunist "the enemy is glowing" trigger, as a fraction of the *observer's*
# rupture ceiling applied to the estimated enemy heat (the sensor reports a raw
# heat estimate; the ceiling is the only scale the observation gives us).
_OPPORTUNIST_ENEMY_OVERHEAT_FRACTION = 0.6
# W-R rebalance dial (2026-07-04, experiment persona_balance_rev2_v1): passive-
# persona ENGAGEMENT FLOOR. sniper-vs-opportunist stalemated at 200/200 zero-
# fire draws because both doctrines held an overwatch that waited for a
# detection that never came (spawn separation exceeds sensor range). After this
# many ticks with NO contact, a passive persona stops camping overwatch and
# advances to force contact — a forcing function so two passive doctrines can
# no longer stand forever. Kept low so contact is guaranteed well inside the
# tick cap, but non-zero so the opening overwatch beat still reads.
_ENGAGEMENT_FLOOR_TICK = 4


# ---------------------------------------------------------------------------
# Observation parsing (over the serialized prompt — the stub's only input).
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _WeaponView:
    weapon_id: str
    range: float
    pressure_cost: int
    cooldown: int


@dataclass(frozen=True)
class _ParsedObservation:
    """The decision-relevant fields lifted out of the serialized prompt."""

    detected: bool
    nearest_distance: float
    best_confidence: float
    enemy_heat: float | None
    has_los: bool
    cover_cells: int
    cover_adjacent: bool
    heat_current: int
    heat_rupture: int
    redline: bool
    pressure_current: int
    hp_percent: float
    elapsed_tick: int
    weapons: tuple[_WeaponView, ...]


_TICK_RE = re.compile(r"YOUR MECH \(tick (\d+)\)")
_HEAT_RE = re.compile(r"heat (\d+)/(\d+)")
_PRESSURE_RE = re.compile(r"pressure (\d+)/(\d+)")
_HP_RE = re.compile(r"hp:\s*(\d+(?:\.\d+)?)%")
_DISTANCE_RE = re.compile(r"distance_estimate=(\d+(?:\.\d+)?)")
_CONFIDENCE_RE = re.compile(r"confidence=(\d+(?:\.\d+)?)")
_ENEMY_HEAT_RE = re.compile(r"heat_estimate=(\d+(?:\.\d+)?)")
_COVER_CELLS_RE = re.compile(r"cover_cells_to_enemy: (\d+)")
_COVER_DIRECTIONS_RE = re.compile(r"cover_directions: \[([^\]]*)\]")
_WEAPON_RE = re.compile(
    r"^\s*-\s*(?P<wid>\S+):\s*damage=\d+\s+range=(?P<range>\d+(?:\.\d+)?)\s+"
    r"pressure_cost=(?P<pc>\d+)\s+heat_generated=\d+\s+"
    r"cooldown_remaining_ticks:\s*(?P<cd>\d+)"
)


def _parse_observation(user_prompt: str) -> _ParsedObservation:
    """Lift the decision-relevant fields out of the serialized observation.

    Fully deterministic: every field is a direct read of the prompt text with
    fail-safe defaults (an absent field never raises — it degrades to the
    "cannot act on this" value so a persona simply moves on to the next rule).
    """
    distances = [float(m) for m in _DISTANCE_RE.findall(user_prompt)]
    confidences = [float(m) for m in _CONFIDENCE_RE.findall(user_prompt)]
    enemy_heats = [float(m) for m in _ENEMY_HEAT_RE.findall(user_prompt)]

    heat_match = _HEAT_RE.search(user_prompt)
    heat_current = int(heat_match.group(1)) if heat_match else 0
    heat_rupture = int(heat_match.group(2)) if heat_match else 0

    pressure_match = _PRESSURE_RE.search(user_prompt)
    pressure_current = int(pressure_match.group(1)) if pressure_match else 0

    hp_match = _HP_RE.search(user_prompt)
    hp_percent = float(hp_match.group(1)) if hp_match else 100.0

    tick_match = _TICK_RE.search(user_prompt)
    elapsed_tick = int(tick_match.group(1)) if tick_match else 0

    weapons = tuple(
        _WeaponView(
            weapon_id=m.group("wid"),
            range=float(m.group("range")),
            pressure_cost=int(m.group("pc")),
            cooldown=int(m.group("cd")),
        )
        for line in user_prompt.splitlines()
        if (m := _WEAPON_RE.match(line)) is not None
    )

    cover_match = _COVER_CELLS_RE.search(user_prompt)
    cover_cells = int(cover_match.group(1)) if cover_match else 0
    cover_dirs_match = _COVER_DIRECTIONS_RE.search(user_prompt)
    cover_adjacent = bool(cover_dirs_match and cover_dirs_match.group(1).strip())

    return _ParsedObservation(
        detected=bool(distances),
        nearest_distance=min(distances) if distances else float("inf"),
        best_confidence=max(confidences) if confidences else 0.0,
        enemy_heat=max(enemy_heats) if enemy_heats else None,
        has_los="line_of_sight_to_enemy: True" in user_prompt,
        cover_cells=cover_cells,
        cover_adjacent=cover_adjacent,
        heat_current=heat_current,
        heat_rupture=heat_rupture,
        redline="redline: True" in user_prompt,
        pressure_current=pressure_current,
        hp_percent=hp_percent,
        elapsed_tick=elapsed_tick,
        weapons=weapons,
    )


def _has_ready_weapon_in_range(obs: _ParsedObservation) -> bool:
    """True iff some weapon is off cooldown, affordable, and reaches the enemy."""
    return any(
        w.cooldown == 0
        and obs.pressure_current >= w.pressure_cost
        and w.range >= obs.nearest_distance
        for w in obs.weapons
    )


def _heat_pressing(obs: _ParsedObservation) -> bool:
    """True when heat warrants a proactive vent (redline, or past the fraction)."""
    if obs.redline:
        return True
    return (
        obs.heat_rupture > 0
        and obs.heat_current >= _PROACTIVE_VENT_HEAT_FRACTION * obs.heat_rupture
    )


def _decision(
    action: str, *, confidence: float, rationale: str, params: dict[str, Any] | None = None
) -> str:
    return json.dumps(
        {
            "action": action,
            "action_params": params if params is not None else {},
            "confidence": confidence,
            "rationale": rationale,
        }
    )


# ---------------------------------------------------------------------------
# Persona decision tables
# ---------------------------------------------------------------------------


def _berserker_decision(user_prompt: str) -> str:
    """Reckless brawler: close the gap, then fire the instant a weapon bites.

    Doctrine: ignore heat, never vent, IGNORE COVER — charge straight through
    it (the clamber cost is an acceptable toll) and fire the moment a ready
    weapon is in range, spraying through whatever terrain fouls the lane at
    the graduated penalty rather than hesitating for a clean angle.
    """
    obs = _parse_observation(user_prompt)
    if not obs.detected:
        return _decision(
            "move",
            confidence=0.7,
            rationale="No lock yet — charge straight at the enemy's last bearing.",
            params={"direction": "toward_enemy"},
        )
    if _has_ready_weapon_in_range(obs):
        if obs.nearest_distance <= _BERSERKER_POINT_BLANK_DISTANCE:
            # Fire at point-blank whether or not cover fouls the last cells of
            # the lane — a berserker sprays through it rather than give the
            # target a breath. The covered shot eats the graduated penalty
            # (worse odds, never an auto-miss); it does NOT stop the charge at
            # range to plink through walls — closing is always the doctrine.
            if not obs.has_los:
                return _decision(
                    "fire_weapon",
                    confidence=0.8,
                    rationale="Cover's in my face — don't care, spray through it point-blank.",
                )
            return _decision(
                "fire_weapon",
                confidence=0.9,
                rationale="Point-blank and a weapon is hot — burn it down now.",
            )
        return _decision(
            "move",
            confidence=0.8,
            rationale="In reach but not in its face yet — bull straight in, clamber the cover.",
            params={"direction": "toward_enemy"},
        )
    return _decision(
        "move",
        confidence=0.75,
        rationale="Out of reach — close the distance and get a weapon on target.",
        params={"direction": "toward_enemy"},
    )


def _max_weapon_range(obs: _ParsedObservation) -> float:
    """The reach of the longest-ranged weapon (0.0 when unarmed)."""
    return max((w.range for w in obs.weapons), default=0.0)


def _sniper_decision(user_prompt: str) -> str:
    """Methodical marksman: shoot the clean shot, hug the cover, vent early.

    Priority: vent proactively before heat bites → TAKE THE SHOT whenever a
    ready weapon reaches with a high-confidence lock through at most light
    cover (a marksman with a loaded gun does not run from a shot it can make)
    → otherwise manage the ground: advance to the standoff line when the
    enemy is beyond reach, kite back out when it crowds inside the band, and
    when the lane is fouled SEEK COVER (terrain Rev 2) — hold an
    adjacent-cover firing position, or push toward the cover-dense midfield
    to find one instead of camping the open standoff line.
    """
    obs = _parse_observation(user_prompt)
    if not obs.detected:
        if obs.cover_adjacent and obs.elapsed_tick < _ENGAGEMENT_FLOOR_TICK:
            # Beside cover with no contact, still in the opening beat: this IS
            # the forward overwatch — hold the covered position briefly and make
            # the brawler cross the open ground (cover-seek doctrine, Rev 2).
            return _decision(
                "remain",
                confidence=0.6,
                rationale="No contact — holding overwatch beside cover; let them come to me.",
            )
        # Engagement floor (W-R rebalance): no lock yet — either caught in the
        # open, or the overwatch beat has elapsed with no contact. Either way,
        # close in to FORCE contact rather than camp a detection that may never
        # come (two passive doctrines stalemated 200/200 at zero fire before
        # this floor). The forcing function beats the stalemate.
        return _decision(
            "move",
            confidence=0.55,
            rationale="No contact — close in to force the fight rather than wait forever.",
            params={"direction": "toward_enemy"},
        )
    if _heat_pressing(obs):
        return _decision(
            "vent",
            confidence=0.6,
            rationale="Bleed heat now — a cold boiler lands the next shot.",
        )
    if (
        _has_ready_weapon_in_range(obs)
        and obs.cover_cells <= _SNIPER_MAX_FIRE_COVER_CELLS
        and obs.best_confidence >= _SNIPER_MIN_CONFIDENCE
    ):
        return _decision(
            "fire_weapon",
            confidence=0.85,
            rationale="Clean lock and a ready weapon — take the measured shot through the gap.",
        )
    # No shot worth taking this tick (weapon cycling, deep cover on the lane,
    # or a soft lock). SHOOT-AND-SCOOT (W-R rebalance): rather than camp an
    # adjacent-cover firing position and wait — which let the sniper win by
    # never moving (movement 34 -> 11/match, matches decided by standing-and-
    # spraying-through-cover) — reposition every tick it cannot fire, flanking
    # to open a clean lane (cover_cells -> 0 is full accuracy, a materially
    # bigger reward than a penalised covered shot). The band logic below IS the
    # maneuver policy: advance to the standoff line, kite when crowded, or slip
    # toward the cover-dense midfield to find a clean angle. It only holds still
    # to take an actual shot (handled above).
    max_range = _max_weapon_range(obs)
    band_inner = max_range * _SNIPER_BAND_INNER
    if obs.nearest_distance > max_range:
        return _decision(
            "move",
            confidence=0.65,
            rationale="Enemy beyond the band — advance to the standoff line and hold.",
            params={"direction": "toward_enemy"},
        )
    if obs.nearest_distance < band_inner:
        return _decision(
            "move",
            confidence=0.7,
            rationale="Enemy crowding inside the band — kite back to the standoff line.",
            params={"direction": "defensive"},
        )
    # In the band, in the open, no shot — push toward the cover-dense
    # midfield to find a covered firing position rather than camping the
    # naked line.
    return _decision(
        "move",
        confidence=0.55,
        rationale="Caught in the open with no clean shot — slip into the nearest cover.",
        params={"direction": "toward_enemy"},
    )


def _opportunist_decision(user_prompt: str) -> str:
    """Patient exploiter: wait, punish overheat, flank for the angle, cut losses.

    Priority: disengage + vent when losing the attrition trade → strike (or
    press in) when the enemy is overheating → take a clean in-range shot →
    flank toward a firing angle when the shot is blocked → otherwise bide time.
    """
    obs = _parse_observation(user_prompt)
    if not obs.detected:
        if obs.elapsed_tick < _ENGAGEMENT_FLOOR_TICK:
            return _decision(
                "remain",
                confidence=0.6,
                rationale="Watch and wait — let them overextend before committing.",
            )
        # Engagement floor (W-R rebalance): the patience beat has elapsed with
        # no contact — advance to find the enemy rather than bide time forever
        # (opportunist-vs-sniper stalemated 200/200 at zero fire before this).
        return _decision(
            "move",
            confidence=0.55,
            rationale="No contact after biding time — move up to find the fight.",
            params={"direction": "toward_enemy"},
        )
    if obs.hp_percent < _OPPORTUNIST_DISENGAGE_HP:
        if _heat_pressing(obs):
            return _decision(
                "vent",
                confidence=0.6,
                rationale="Trade's lost and I'm running hot — vent before breaking off.",
            )
        return _decision(
            "move",
            confidence=0.7,
            rationale="Attrition's against me — disengage and reset the fight.",
            params={"direction": "defensive"},
        )
    enemy_overheating = (
        obs.enemy_heat is not None
        and obs.heat_rupture > 0
        and obs.enemy_heat >= _OPPORTUNIST_ENEMY_OVERHEAT_FRACTION * obs.heat_rupture
    )
    in_range = _has_ready_weapon_in_range(obs)
    if enemy_overheating and in_range and obs.has_los:
        return _decision(
            "fire_weapon",
            confidence=0.9,
            rationale="Enemy's boiler is glowing — punish the overheat while it lasts.",
        )
    if enemy_overheating:
        return _decision(
            "move",
            confidence=0.75,
            rationale="They're overheating — press in for the decisive strike.",
            params={"direction": "toward_enemy"},
        )
    if in_range and obs.has_los and obs.best_confidence >= _SNIPER_MIN_CONFIDENCE:
        return _decision(
            "fire_weapon",
            confidence=0.8,
            rationale="Clean opening — take the shot before it closes.",
        )
    if not obs.has_los:
        return _decision(
            "move",
            confidence=0.65,
            rationale="No clean angle — flank toward line of sight.",
            params={"direction": "toward_enemy"},
        )
    return _decision(
        "remain",
        confidence=0.5,
        rationale="Bide time and wait for the larger opening.",
    )


def _tuner_decision(user_prompt: str) -> str:
    """Tuner stub: propose parameter sets that differ from the parent.

    Parses the parent params from the prompt and returns 2 proposals with
    slightly different values (within the declared bounds). This gives the
    tuner a working offline path.
    """

    # Extract parent params from the "Current parent parameters:" line.
    # The format is: "Current parent parameters: k=v, k=v, ..."
    p1: dict[str, object] = {}
    p2: dict[str, object] = {}
    for line in user_prompt.splitlines():
        if "Current parent parameters:" not in line:
            continue
        params_str = line.split("Current parent parameters:")[1].strip()
        for pair in params_str.split(","):
            pair = pair.strip()
            if "=" not in pair:
                continue
            name, val = pair.split("=", 1)
            name, val = name.strip(), val.strip().strip("'\"")
            try:
                v: object = float(val) if "." in val else int(val)
            except ValueError:
                v = val
            p1[name] = v
            p2[name] = v
        break
    # Modify one numeric param in each proposal
    for pname in list(p1):
        pval = p1[pname]
        if isinstance(pval, (int, float)) and pval != 0:
            p1[pname] = max(0, pval - 1)  # small step down
            break
    for pname in list(p2):
        pval = p2[pname]
        if isinstance(pval, (int, float)):
            p2[pname] = pval + 1  # small step up
            break
    proposals = [p1, p2]
    return json.dumps(proposals)


_PERSONA_STUBS: dict[str, _StubDecisionFn] = {
    "berserker": _berserker_decision,
    "sniper": _sniper_decision,
    "opportunist": _opportunist_decision,
    "tuner": _tuner_decision,
}


class StubLlmClient:
    """Deterministic, no-network LLM client keyed on persona id.

    The persona id is passed via ``opts["persona"]`` (the pilot threads it
    through). An unscripted persona raises ``KeyError`` — fail-fast, no silent
    REMAIN fallback masquerading as a real decision.
    """

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        **opts: Any,
    ) -> LlmResponse:
        persona = opts.get("persona", "berserker")
        decision_fn = _PERSONA_STUBS[persona]  # KeyError on unscripted persona
        text = decision_fn(user_prompt)
        return LlmResponse(
            text=text,
            usage=LlmUsage(prompt_tokens=len(user_prompt) // 4, completion_tokens=20),
            model="stub",
            finish_reason="stop",
        )


__all__ = ["StubLlmClient"]
