"""Frozen optional combat profile. Keep the seed inside the operator journal."""

from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from steel_onslaught.immutable import ModelFrozenValidated

from .model_steel_skill import ModelSteelSkill, Percent, Points


class ModelSteelCombat(ModelFrozenValidated):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    version: Literal["squad-combat.v1"]
    seed: Annotated[int, Field(ge=0, lt=2**256, repr=False)]
    brawler: ModelSteelSkill
    sniper: ModelSteelSkill
    # This optional band only selects a skill. It never grants a new action.
    melee_distance: Annotated[int, Field(ge=1, le=128)] | None = None
    min_chance: Percent = 0
    max_chance: Percent = 100
    min_damage: Points = 1
    max_damage: Points = 128

    @model_validator(mode="after")
    def _clamps(self) -> Self:
        if self.max_chance < self.min_chance or self.max_damage < self.min_damage:
            raise ValueError("Combat ceilings cannot be below their floors.")
        return self

    def brief(self) -> str:
        """Describe the effective profile without publishing the random stream."""
        band = (
            f"Use melee skill through distance {self.melee_distance}, otherwise ranged."
            if self.melee_distance is not None
            else "Always use ranged skill."
        )
        details = []
        for name, skill in (("Brawler", self.brawler), ("Sniper", self.sniper)):
            details.append(
                f"{name} ranged {skill.ranged_skill}%, melee {skill.melee_skill}%, "
                f"accuracy {skill.accuracy_per_step:+d} per step, "
                f"evasion {skill.evasion}% + {skill.evasion_per_step} per step, "
                f"damage {skill.damage_per_step:+d} per step, "
                f"incoming reduction {skill.reduction_per_step} per step, "
                f"critical {skill.critical_chance}% for +{skill.critical_bonus}, "
                f"variation ±{skill.variance}."
            )
        return (
            f"{band} Count completed steps only. Hit chance is skill plus accuracy "
            f"change minus evasion (range {self.min_chance}% to {self.max_chance}%). "
            f"Apply movement, critical bonus and variation to base damage on a hit, "
            f"then clamp between {self.min_damage} and {self.max_damage}. " + " ".join(details)
        )
