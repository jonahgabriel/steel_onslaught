"""One durable match position. Only the orchestrator interprets its payload."""

from typing import Literal, Self

from pydantic import ConfigDict, Field, model_validator

from steel_onslaught.immutable import ModelFrozenValidated


class ModelSteelLedgerEntry(ModelFrozenValidated):
    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", revalidate_instances="always"
    )

    match_id: str = Field(min_length=1)
    sequence: int = Field(ge=0)
    round: int = Field(ge=0)
    kind: Literal["start", "red", "blue", "outcome"]
    command_id: str = Field(min_length=1)
    payload: str

    @model_validator(mode="after")
    def _opening(self) -> Self:
        if (self.kind == "start") != (self.round == 0):
            raise ValueError("Only the match opening belongs to round zero.")
        return self
