"""Versioned gameplay fields from the league document."""

from typing import Literal, Self

from pydantic import ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

from steel_onslaught.v2.squad_rules import GridSize, RoundLimit
from steel_onslaught.v2.squad_tuning import Budget, Contract, Positive, TemplateCell

type Kit = Literal["Plating", "Radar", "Capacitor"]


class ModelSteelOpeningProfile(Contract):
    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True)

    version: Literal["five-trial.v1", "five-wide.v1"]
    size: GridSize
    relay_anchor: TemplateCell
    round_limit: RoundLimit
    target: Positive
    sight: Budget
    scout_extra: Budget
    scout_cost: Budget
    radar_radius: Budget
    break_range: Budget
    armor: Budget
    capacitor: Budget
    support_radius: Budget
    support_regen: Budget
    roles: tuple[str, ...] = Field(min_length=5, max_length=5)
    kits: tuple[Kit, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _preset(self) -> Self:
        if self.size != {"five-trial.v1": 48, "five-wide.v1": 64}[self.version]:
            raise ValueError("Unsupported grid size for this league version.")
        if len(set(self.roles)) != len(self.roles) or len(set(self.kits)) != len(self.kits):
            raise ValueError("Roles and equipment must be unique.")
        return self
