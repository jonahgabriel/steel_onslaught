"""A batch is validated in isolation before replacing the current projection."""

from dataclasses import dataclass

from steel_onslaught.v2.squad_workflow.models import Fact, Journal

from .model_steel_projection import ModelSteelProjection


@dataclass(frozen=True)
class ModelSteelProjectionRequest:
    previous: ModelSteelProjection
    facts: tuple[Fact, ...]
    journal: Journal
