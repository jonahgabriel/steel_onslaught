"""Inputs for rebuilding the captain's menu from the previous projected turn."""

from typing import Annotated

from pydantic import Field, StrictBool

from steel_onslaught.immutable import FrozenMapping
from steel_onslaught.v2.squad_tuning import Budget, Contract


class ModelSteelVisibility(Contract):
    seed: Annotated[int, Field(strict=True, ge=0, lt=2**32)]
    cloak: FrozenMapping[StrictBool]
    sight: Budget
    scout_extra: Budget
    break_range: Budget
    radar_radius: Budget
