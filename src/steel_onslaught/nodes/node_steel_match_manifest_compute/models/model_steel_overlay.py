"""One ordered match-rule edit. An omitted knob retains its preceding value."""

from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from steel_onslaught.v2.squad_tuning import Budget, Contract

type Recovery = Literal["capacitor", "support"]
DEFAULT_RECOVERY: tuple[Recovery, ...] = ("capacitor", "support")


def _complete(order: tuple[Recovery, ...]) -> tuple[Recovery, ...]:
    if sorted(order) != sorted(DEFAULT_RECOVERY):
        raise ValueError("Recovery must order each operation exactly once.")
    return order


type RecoveryOrder = Annotated[tuple[Recovery, ...], AfterValidator(_complete)]


class ModelSteelOverlay(Contract):
    id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
    version: Literal["1"] = "1"
    recovery: RecoveryOrder | None = None
    capacitor: Budget | None = None
    support_radius: Budget | None = None
    support_regen: Budget | None = None
