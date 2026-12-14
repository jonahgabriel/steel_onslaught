"""The v1 game policy uses inclusive d100 checks and integer damage throughout."""

import hmac
from typing import Literal

from ..models.model_steel_combat import ModelSteelCombat
from ..models.model_steel_odds import ModelSteelOdds
from ..models.model_steel_roll import ModelSteelRoll
from ..models.model_steel_skill import ModelSteelSkill

type Loadout = Literal["brawler", "sniper"]


def _skill(profile: ModelSteelCombat, loadout: Loadout) -> ModelSteelSkill:
    return {"brawler": profile.brawler, "sniper": profile.sniper}[loadout]


def _draw(
    profile: ModelSteelCombat, turn: int, actor: str, target: str, domain: str, count: int
) -> int:
    """A repeated opportunity after rewind reuses its draw, independent of submission order."""
    key = profile.seed.to_bytes(32, "big")
    # IDs are canonical seat names. Distinct domains keep each draw independent.
    prefix = f"{profile.version}|{turn}|{actor}|{target}|{domain}|"
    limit = 2**256 - (2**256 % count)
    attempt = 0
    while True:
        raw = hmac.digest(key, f"{prefix}{attempt}".encode(), "sha256")
        value = int.from_bytes(raw, "big")
        if value < limit:
            return value % count
        attempt += 1


def preview(
    profile: ModelSteelCombat,
    *,
    attacker: Loadout,
    defender: Loadout,
    distance: int,
    attacker_steps: int,
    target_steps: int,
    base_damage: int,
) -> ModelSteelOdds:
    """Caller checks legality, range and cover. Use the post-collision positions."""
    acting = _skill(profile, attacker)
    defending = _skill(profile, defender)
    melee = profile.melee_distance is not None and distance <= profile.melee_distance
    base = acting.melee_skill if melee else acting.ranged_skill
    accuracy = attacker_steps * acting.accuracy_per_step
    evasion = target_steps * defending.evasion_per_step
    chance = base + accuracy - defending.evasion - evasion
    return ModelSteelOdds(
        distance=distance,
        attacker_steps=attacker_steps,
        target_steps=target_steps,
        skill="melee" if melee else "ranged",
        base_skill=base,
        movement_accuracy=accuracy,
        base_evasion=defending.evasion,
        movement_evasion=evasion,
        hit_chance=max(profile.min_chance, min(chance, profile.max_chance)),
        critical_chance=acting.critical_chance,
        base_damage=base_damage,
        movement_damage=attacker_steps * acting.damage_per_step,
        movement_reduction=target_steps * defending.reduction_per_step,
    )


def resolve(
    profile: ModelSteelCombat,
    *,
    turn: int,
    actor: str,
    target: str,
    attacker: Loadout,
    defender: Loadout,
    distance: int,
    attacker_steps: int,
    target_steps: int,
    base_damage: int,
) -> ModelSteelRoll:
    odds = preview(
        profile,
        attacker=attacker,
        defender=defender,
        distance=distance,
        attacker_steps=attacker_steps,
        target_steps=target_steps,
        base_damage=base_damage,
    )
    skill = _skill(profile, attacker)
    hit_roll = 1 + _draw(profile, turn, actor, target, "hit", 100)
    critical_roll = variation = None
    critical = False
    bonus = damage = 0
    if hit_roll <= odds.hit_chance:
        critical_roll = 1 + _draw(profile, turn, actor, target, "critical", 100)
        critical = critical_roll <= odds.critical_chance
        bonus = skill.critical_bonus if critical else 0
        radius = skill.variance
        variation = _draw(profile, turn, actor, target, "variation", 2 * radius + 1) - radius
        total = base_damage + odds.movement_damage - odds.movement_reduction + bonus + variation
        damage = max(profile.min_damage, min(total, profile.max_damage))
    return ModelSteelRoll(
        **odds.model_dump(),
        hit_roll=hit_roll,
        critical_roll=critical_roll,
        critical=critical,
        critical_bonus=bonus,
        variation=variation,
        damage=damage,
    )
