"""Private projection, derived solely from the manifest and committed facts."""

from __future__ import annotations

from dataclasses import dataclass, field

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow.models import (
    REWIND_CARRIER,
    Journal,
    OrderLocked,
    Prior,
    RewindSpent,
    identity,
    observation_id,
)


@dataclass
class ModelSteelProjection:
    match_id: str
    state: rules.State
    behavior_hash: str | None = None
    pending: dict[str, OrderLocked] = field(default_factory=dict)
    prior: dict[str, Prior] = field(default_factory=dict)
    rounds: tuple[rules.Round, ...] = ()

    heads: tuple[str, ...] = ()
    fork: RewindSpent | None = None
    discarded: tuple[rules.Round, ...] = ()

    def observation(self) -> str:
        base = observation_id(self.match_id, self.state)
        if self.behavior_hash is not None:
            return identity(
                "observation", self.match_id, {"base": base, "behavior_hash": self.behavior_hash}
            )
        if self.fork is None:
            return base
        return identity("observation", self.match_id, {"base": base}, (self.fork.event_id,))

    def rewind_parents(self, number: int, journal: Journal) -> tuple[str, str]:
        if self.fork or self.pending or not 1 <= number <= len(self.rounds):
            raise ValueError("This round is unavailable for a rewind.")
        if len(self.rounds) - number >= journal.rewind_window_rounds:
            raise ValueError("This round is outside the rewind window.")
        if REWIND_CARRIER not in self.rounds[number - 1].orders:
            raise ValueError("The equipped tank was already destroyed at that checkpoint.")
        checkpoint = (
            self.heads[number - 2] if number > 1 else observation_id(self.match_id, journal.initial)
        )
        return self.heads[-1], checkpoint
