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
weapon readiness/range, line-of-sight, heat, hp); there is no randomness beyond
what the observation itself provides, so replay stays byte-identical.

  - berserker: closes Chebyshev distance every tick until a weapon is ready and
    in range, then fires the instant it can — recklessly, line-of-sight be
    damned (a blind shot slams into cover as an honest ``blocked_by_terrain``
    miss). It never vents; heat is the enemy's problem.
  - sniper: holds the standoff band, vents proactively before heat bites, kites
    away when the enemy crowds inside the band, and fires only with a clean
    high-confidence lock in range. It never closes willingly.
  - opportunist: waits out an undetected enemy, presses in and strikes when the
    enemy is overheating, flanks toward a firing angle when the shot is blocked,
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
# so it drives *through* the terrain, spraying blind (an honest
# ``blocked_by_terrain`` miss) whenever cover cuts the lane mid-charge.
_BERSERKER_POINT_BLANK_DISTANCE = 3.0
# Minimum sensor confidence the sniper demands before committing a shot.
_SNIPER_MIN_CONFIDENCE = 0.7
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
    heat_current: int
    heat_rupture: int
    redline: bool
    pressure_current: int
    hp_percent: float
    weapons: tuple[_WeaponView, ...]


_HEAT_RE = re.compile(r"heat (\d+)/(\d+)")
_PRESSURE_RE = re.compile(r"pressure (\d+)/(\d+)")
_HP_RE = re.compile(r"hp:\s*(\d+(?:\.\d+)?)%")
_DISTANCE_RE = re.compile(r"distance_estimate=(\d+(?:\.\d+)?)")
_CONFIDENCE_RE = re.compile(r"confidence=(\d+(?:\.\d+)?)")
_ENEMY_HEAT_RE = re.compile(r"heat_estimate=(\d+(?:\.\d+)?)")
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

    return _ParsedObservation(
        detected=bool(distances),
        nearest_distance=min(distances) if distances else float("inf"),
        best_confidence=max(confidences) if confidences else 0.0,
        enemy_heat=max(enemy_heats) if enemy_heats else None,
        has_los="line_of_sight_to_enemy: True" in user_prompt,
        heat_current=heat_current,
        heat_rupture=heat_rupture,
        redline="redline: True" in user_prompt,
        pressure_current=pressure_current,
        hp_percent=hp_percent,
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

    Doctrine: ignore heat, never vent, fire the moment a ready weapon is in
    range — line-of-sight be damned. The blind shot resolves as an honest
    ``blocked_by_terrain`` miss when cover is between, which reads true to a
    berserker who would rather spray the wall than hesitate.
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
        if not obs.has_los:
            # Cover in the lane — a berserker sprays through it rather than give
            # the target a breath. The round eats the wall as an honest
            # blocked_by_terrain miss; meanwhile the kiting enemy keeps moving,
            # so the block clears within a tick or two (no perpetual stall).
            return _decision(
                "fire_weapon",
                confidence=0.8,
                rationale="Cover's in the lane — don't care, spray through it and keep pressing.",
            )
        if obs.nearest_distance <= _BERSERKER_POINT_BLANK_DISTANCE:
            return _decision(
                "fire_weapon",
                confidence=0.9,
                rationale="Point-blank and a weapon is hot — burn it down now.",
            )
        return _decision(
            "move",
            confidence=0.8,
            rationale="In reach but not in its face yet — bull straight in to point-blank.",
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
    """Methodical marksman: hold the standoff band, vent early, shoot clean.

    Priority: vent proactively before heat bites → hold the band by closing to
    the standoff line when the enemy is beyond weapon reach and kiting back when
    it crowds inside the band → take the shot only on a clean, in-range,
    high-confidence lock at the band.

    Maintaining the band — rather than camping the spawn corner — walks the
    sniper out to meet the charge at the standoff line, which lands the duel in
    the cover-dense midfield where line-of-sight actually breaks against terrain
    (the corner is naked open ground).
    """
    obs = _parse_observation(user_prompt)
    if not obs.detected:
        # No lock yet — pull off the spawn corner and push out to a forward
        # overwatch in the cover, rather than let the brawler dictate the ground.
        return _decision(
            "move",
            confidence=0.55,
            rationale="No contact — advance off the corner to a forward overwatch line.",
            params={"direction": "toward_enemy"},
        )
    if _heat_pressing(obs):
        return _decision(
            "vent",
            confidence=0.6,
            rationale="Bleed heat now — a cold boiler lands the next shot.",
        )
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
    if (
        _has_ready_weapon_in_range(obs)
        and obs.has_los
        and obs.best_confidence >= _SNIPER_MIN_CONFIDENCE
    ):
        return _decision(
            "fire_weapon",
            confidence=0.85,
            rationale="Clean lock at the standoff band — take the measured shot.",
        )
    # In the band but the lane is fouled (no LOS) or the lock is soft — give
    # ground and break contact rather than trade blind. Kiting keeps the sniper
    # mobile through cover instead of freezing into a stalemate.
    return _decision(
        "move",
        confidence=0.55,
        rationale="No clean lock at the band — kite back and break the enemy's line.",
        params={"direction": "defensive"},
    )


def _opportunist_decision(user_prompt: str) -> str:
    """Patient exploiter: wait, punish overheat, flank for the angle, cut losses.

    Priority: disengage + vent when losing the attrition trade → strike (or
    press in) when the enemy is overheating → take a clean in-range shot →
    flank toward a firing angle when the shot is blocked → otherwise bide time.
    """
    obs = _parse_observation(user_prompt)
    if not obs.detected:
        return _decision(
            "remain",
            confidence=0.6,
            rationale="Watch and wait — let them overextend before committing.",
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
