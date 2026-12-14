"""The declared roster, including offers and the inputs for visibility."""

from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, StrictBool, model_validator

from steel_onslaught.immutable import FrozenMapping
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import Contract

from .model_steel_opening_profile import Kit

type Seed = Annotated[int, Field(strict=True, ge=0, lt=2**32)]


class ModelSteelOpeningUnit(Contract):
    role: str
    loadout: rules.Loadout
    cloak: StrictBool


class ModelSteelOpeningTeam(Contract):
    guild: Literal["courier", "foundry"]
    tier: Annotated[int, Field(strict=True, ge=1, le=rules.MAX_GUILD_TIER)]
    units: FrozenMapping[ModelSteelOpeningUnit]
    kits: tuple[Kit, ...]


class ModelSteelOpeningDraw(Contract):
    model_config = ConfigDict(validate_by_name=True)

    id: str
    seed: Seed
    veil: StrictBool
    tested: rules.Team
    teams: FrozenMapping[ModelSteelOpeningTeam]
    terrain: Literal["classic", "scatter", "screens", "pockets"] = "classic"
    map_seed: Seed | None = Field(default=None, validation_alias="mapSeed")

    @model_validator(mode="after")
    def _consistent_draw(self) -> Self:
        name = f"s{self.seed}-" + ("veil" if self.veil else "plain")
        if self.terrain != "classic":
            if self.map_seed is None:
                raise ValueError("Generated terrain requires its map seed.")
            name += f"-{self.terrain}-{self.map_seed}"
        elif self.map_seed is not None:
            raise ValueError("Classic terrain does not take a map seed.")
        if self.id != name or self.tested != rules.TEAMS[self.seed % 2]:
            raise ValueError("Draw identity differs from its seed and terrain.")
        if set(self.teams) != set(rules.TEAMS):
            raise ValueError("The league requires two squads.")
        for side, team in self.teams.items():
            expected = {k for k in rules.tank_ids(5) if rules.team_of(k) == side}
            if set(team.units) != expected:
                raise ValueError("Each squad must declare exactly its five units.")
            for unit in team.units.values():
                if unit.cloak != (side != self.tested and self.veil and unit.role == "Hunter"):
                    raise ValueError("Cloak assignment differs from the declared draw.")
        return self
