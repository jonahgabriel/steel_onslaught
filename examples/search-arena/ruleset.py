"""Resolve composable Freight Exchange match rules and identify the exact experiment."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import Field, model_validator

from steel_onslaught.immutable import FrozenMapping
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.transfer_contract import Evaluation, Identifier
from steel_onslaught.v2.transfer_runner import _digest


class SearchRuleset(Evaluation):
    schema_version: Literal["freight-exchange.ruleset.v1"] = "freight-exchange.ruleset.v1"
    id: Identifier = "freight-exchange"
    size: rules.GridSize = 48
    round_limit: rules.RoundLimit = 24
    sight: Annotated[int, Field(strict=True, ge=1)] | None = 8
    rewind_window_rounds: Annotated[int, Field(strict=True, ge=0)] = 0
    roster: FrozenMapping[rules.Loadout] = Field(
        default_factory=lambda: {
            "red-1": "sniper",
            "red-2": "brawler",
            "blue-1": "sniper",
            "blue-2": "sniper",
        }
    )
    guilds: FrozenMapping[rules.GuildOverlay] = Field(
        default_factory=lambda: {
            "red": rules.GuildOverlay(version="squad-guild.v1", guild="courier", tier=2),
            "blue": rules.GuildOverlay(version="squad-guild.v1", guild="foundry", tier=2),
        }
    )

    @model_validator(mode="after")
    def coherent_match(self) -> Self:
        if self.sight is not None and self.sight > 2 * (self.size - 1):
            raise ValueError("Sight exceeds the match grid.")
        if self.rewind_window_rounds > self.round_limit:
            raise ValueError("Rewind window exceeds the round limit.")
        self.initial_state()  # Validate scaled geometry and the combined roster/guild budgets.
        return self

    @classmethod
    def from_opening(cls, start: rules.State, sight: int | None, rewind: int) -> Self:
        return cls(
            size=start.size,
            round_limit=start.round_limit,
            sight=sight,
            mirrored=start.mirrored,
            roster={k: t.loadout for k, t in start.tanks.items()},
            guilds=start.guilds,
            tuning=start.tuning,
            rewind_window_rounds=rewind,
        )

    def document(self) -> dict[str, Any]:
        return {
            **self.model_dump(mode="json"),
            "round_limit": self.round_limit,
            "tuning": self.tuning.model_dump(mode="json"),
        }

    def fingerprint(self) -> str:
        return _digest(self.document())


def _merge(base: dict[str, Any], overlay: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for k, v in overlay.items():
        old = base.get(k)
        result[k] = _merge(old, v) if isinstance(old, dict) and isinstance(v, dict) else v
    return result


def resolve(*overlays: Mapping[str, Any]) -> SearchRuleset:
    data = SearchRuleset().document()
    for overlay in overlays:
        # An exported contract specifies exactly which sides have guilds. A small
        # patch can edit one tier, or clear both assignments with an empty map.
        if "guilds" in overlay and ("schema_version" in overlay or overlay["guilds"] == {}):
            data["guilds"] = {}
        data = _merge(data, overlay)
    return SearchRuleset.model_validate(data)


def read_overlay(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("A ruleset overlay must be a JSON object.")
    return value
