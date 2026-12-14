"""Integer modifiers for one game loadout. Chances use percentage points."""

from typing import Annotated

from pydantic import ConfigDict, Field

from steel_onslaught.immutable import ModelFrozenValidated

type Percent = Annotated[int, Field(ge=0, le=100)]
type Points = Annotated[int, Field(ge=0, le=128)]


class ModelSteelSkill(ModelFrozenValidated):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    ranged_skill: Percent = 100
    melee_skill: Percent = 100
    accuracy_per_step: Annotated[int, Field(ge=-100, le=100)] = 0
    evasion: Percent = 0
    evasion_per_step: Percent = 0
    damage_per_step: Annotated[int, Field(ge=-128, le=128)] = 0
    reduction_per_step: Points = 0
    critical_chance: Percent = 0
    critical_bonus: Points = 0
    variance: Points = 0
