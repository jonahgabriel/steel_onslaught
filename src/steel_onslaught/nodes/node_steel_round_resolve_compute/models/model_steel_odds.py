"""A preview contains only public arithmetic, with no draw values."""

from typing import Annotated, Literal

from pydantic import ConfigDict, Field

from steel_onslaught.immutable import ModelFrozenValidated

from .model_steel_skill import Percent, Points


class ModelSteelOdds(ModelFrozenValidated):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    distance: Annotated[int, Field(ge=1)]
    attacker_steps: Annotated[int, Field(ge=0)]
    target_steps: Annotated[int, Field(ge=0)]
    skill: Literal["ranged", "melee"]
    base_skill: Percent
    movement_accuracy: int
    base_evasion: Percent
    movement_evasion: Annotated[int, Field(ge=0)]
    hit_chance: Percent
    critical_chance: Percent
    base_damage: Points
    movement_damage: int
    movement_reduction: Annotated[int, Field(ge=0)]
