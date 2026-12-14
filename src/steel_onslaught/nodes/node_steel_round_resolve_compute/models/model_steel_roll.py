"""Evidence for a single eligible game action. A miss consumes only the hit draw."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from .model_steel_odds import ModelSteelOdds
from .model_steel_skill import Points

type Die = Annotated[int, Field(ge=1, le=100)]


class ModelSteelRoll(ModelSteelOdds):
    hit_roll: Die
    critical_roll: Die | None
    critical: bool
    critical_bonus: Points
    variation: Annotated[int, Field(ge=-128, le=128)] | None
    damage: Points

    @property
    def hit(self) -> bool:
        return self.hit_roll <= self.hit_chance

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.hit != (self.critical_roll is not None) or self.hit != (self.variation is not None):
            raise ValueError("Only hits have a critical draw and damage variation.")
        if self.critical != (
            self.critical_roll is not None and self.critical_roll <= self.critical_chance
        ):
            raise ValueError("The critical result disagrees with its draw.")
        if (not self.hit and self.damage) or (not self.critical and self.critical_bonus):
            raise ValueError("Unqualified damage or critical bonus.")
        return self
