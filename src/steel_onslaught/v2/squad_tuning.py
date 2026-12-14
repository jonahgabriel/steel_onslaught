"""Immutable rules shared by the squad referee, pilots, replay and experiment runner."""

from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, StrictBool, StrictInt, model_validator

from steel_onslaught.immutable import ModelFrozenValidated
from steel_onslaught.v2 import rules as duel

from ..nodes.node_steel_round_resolve_compute.models.model_steel_combat import ModelSteelCombat

type Positive = Annotated[int, Field(strict=True, ge=1, le=128)]
type Budget = Annotated[int, Field(strict=True, ge=0, le=128)]
type TemplateCell = tuple[
    Annotated[int, Field(strict=True, ge=0, lt=10)],
    Annotated[int, Field(strict=True, ge=0, lt=20)],
]


class Contract(ModelFrozenValidated):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)


class Terrain(Contract):
    # Coordinates on the west half only. Rotate them to form the east half.
    # Native grids express individual blockers on the 5v5 boards.
    # The relay and start anchors always retain the original 20-cell scale.
    wall_grid: StrictInt = Field(default=20, exclude_if=lambda n: n == 20)
    west_walls: tuple[tuple[Budget, Budget], ...] = (
        (5, 5),
        (5, 6),
        (6, 6),
        (7, 7),
        (7, 8),
        (8, 8),
        (4, 14),
        (5, 14),
        (7, 12),
        (7, 13),
        (8, 13),
        (9, 5),
    )
    relay_anchor: TemplateCell = (4, 10)
    relay_width: Annotated[int, Field(strict=True, ge=1, le=4)] = 2
    starts: tuple[TemplateCell, TemplateCell] = ((4, 7), (4, 12))

    @model_validator(mode="after")
    def unique_cells(self) -> Self:
        if self.wall_grid not in (20, 48, 64):
            raise ValueError("Choose a 20-cell template or native walls on 48 or 64 cells.")
        if any(x >= self.wall_grid // 2 or y >= self.wall_grid for x, y in self.west_walls):
            raise ValueError("Each wall must be in the west half of its grid.")
        if len(set(self.west_walls)) != len(self.west_walls) or self.starts[0] == self.starts[1]:
            raise ValueError("Walls and squad starting cells must each be distinct.")
        return self


class Weapon(duel.Weapon):
    minimum: Budget
    maximum: Positive
    damage: Positive

    @model_validator(mode="after")
    def ordered_band(self) -> Self:
        if self.minimum > self.maximum:
            raise ValueError("Weapon minimum range exceeds maximum range.")
        return self


class SquadTuning(Contract):
    score_target: Positive = 3
    relay_points: Budget = 1
    contested_blocks_scoring: StrictBool = True
    tiebreak: Literal["points_then_hull", "hull_then_points", "points_then_draw"] = (
        "points_then_hull"
    )
    max_steps: Positive = duel.MAX_STEPS
    step_cost: Positive = 1
    max_hull: Positive = duel.MAX_HULL
    max_pressure: Positive = duel.MAX_PRESSURE
    regeneration: Budget = duel.REGEN
    attack_cost: Budget = duel.ATTACK_COST
    walls_block_shots: StrictBool = True
    walls_block_sight: StrictBool = True
    allow_swaps: StrictBool = False
    terrain: Terrain = Terrain()
    brawler: Weapon = Weapon.model_validate(duel.weapon("brawler-v-sniper", "red").model_dump())
    sniper: Weapon = Weapon.model_validate(duel.weapon("brawler-v-sniper", "blue").model_dump())
    courier_steps_per_tier: Budget = 1
    courier_hull_cost_per_tier: Budget = 1
    foundry_attack_discount_per_tier: Budget = 1
    foundry_hull_cost_per_tier: Budget = 1
    combat: ModelSteelCombat | None = Field(default=None, exclude_if=lambda value: value is None)

    def brief(self, round_limit: int) -> str:
        cover = "Walls block shots." if self.walls_block_shots else "Shots can cross walls."
        contest = (
            "Defenders block scoring."
            if self.contested_blocks_scoring
            else "Attackers can score on a defended relay."
        )
        vision = (
            "Walls block limited sight."
            if self.walls_block_sight
            else "Limited sight crosses walls."
        )
        tie = self.tiebreak.replace("_", " ")
        return (
            f"{cover} {vision} Each completed step costs {self.step_cost} pressure. "
            f"Gain {self.regeneration} pressure next round, up to {self.max_pressure}. "
            f"An occupied enemy relay pays {self.relay_points} per round. {contest} "
            f"First to {self.score_target}, elimination, or after round {round_limit} "
            f"{tie} decide the winner." + (f" {self.combat.brief()}" if self.combat else "")
        )


STANDARD = SquadTuning()
