"""Card contract model — card system Phase 1 (docs/plans/2026-07-03-card-system-design.md).

A card is a **power-neutral verb** the pilot may play from its hand: move,
rotate, fire a weapon slot, vent, or switch mode. All damage/heat balance lives
in the weapon + chassis contracts (design "Compensation channel" decision), so
cards never carry per-chassis effect strength — only the verb and its typed,
power-neutral parameters. Cards map 1:1 onto actions the engine already
resolves (``steel_onslaught.cards.actions.action_for_category``). REMAIN is
always legal and is deliberately NOT a card.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_CARD_ID_PATTERN = re.compile(r"^card\.[a-z0-9_]+(\.[a-z0-9_]+)*$")


class SOCardCategory(StrEnum):
    """Card category — the design's five verbs.

    Each category maps to exactly one resolving pilot action (see
    ``steel_onslaught.cards.actions``). ROTATE is declared for Phase 2 forward
    compatibility; Phase 1 ships no rotate cards because the engine has no
    dedicated rotate action distinct from MOVE.
    """

    MOVEMENT = "movement"
    ROTATE = "rotate"
    ATTACK = "attack"
    VENT = "vent"
    SPECIAL = "special"


class ModelSOCardEffect(BaseModel):
    """Typed, power-neutral effect parameters for a card verb.

    Only the fields relevant to the card's category are set; the rest stay
    ``None``.  ``ModelSOCard`` validates that the set fields match the category.
    These mirror the existing intent payloads (MOVE_INTENT ``direction``/
    ``speed``, MODE_SWITCH_INTENT ``target_mode``) and stay power-neutral —
    e.g. attack cards carry a ``weapon_slot`` index into the loadout's weapons,
    never a weapon id or a damage number.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    direction: str | None = Field(
        default=None, description="Movement/rotate direction, e.g. 'toward_enemy'."
    )
    speed: str | None = Field(default=None, description="Movement speed, e.g. 'full'.")
    weapon_slot: int | None = Field(
        default=None, ge=0, description="Attack: index into the loadout's weapons list."
    )
    target_mode: str | None = Field(
        default=None, description="Special: bare mode name to switch to, e.g. 'assault'."
    )


class ModelSOCard(BaseModel):
    """Contract spec for one card (``contracts_data/cards/*.yaml``)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["0.1.0"] = "0.1.0"
    kind: Literal["steel_onslaught.card"] = "steel_onslaught.card"

    id: str = Field(description="Unique card id, e.g. card.attack.fire_primary")
    display_name: str
    category: SOCardCategory
    priority: int = Field(
        ge=0,
        description=(
            "Register-resolution priority (RoboRally-style): higher resolves first when "
            "multiple registers fire simultaneously; unique per card type. Used in Phase 2."
        ),
    )
    heat_cost: int = Field(
        ge=0,
        description=(
            "Intrinsic heat added when the card is played. Phase 1 ships 0 for every card — "
            "heat is owned by the weapon/mode/vent resolution (power-neutral cards); the field "
            "exists for Phase 2 cards that carry intrinsic heat."
        ),
    )
    effect: ModelSOCardEffect = Field(default_factory=ModelSOCardEffect)

    @field_validator("id")
    @classmethod
    def _validate_id_pattern(cls, v: str) -> str:
        if not _CARD_ID_PATTERN.match(v):
            raise ValueError(
                f"card id {v!r} does not match required pattern "
                r"^card.[a-z0-9_]+(.[a-z0-9_]+)*$"
            )
        return v

    @model_validator(mode="after")
    def _effect_matches_category(self) -> ModelSOCard:
        """Enforce that the effect carries exactly the fields the category needs."""
        e = self.effect

        def _require(*fields: str) -> None:
            missing = [f for f in fields if getattr(e, f) is None]
            if missing:
                raise ValueError(
                    f"{self.category.value} card {self.id!r} requires effect field(s) {missing}"
                )

        def _forbid(*fields: str) -> None:
            present = [f for f in fields if getattr(e, f) is not None]
            if present:
                raise ValueError(
                    f"{self.category.value} card {self.id!r} must not set effect field(s) {present}"
                )

        match self.category:
            case SOCardCategory.MOVEMENT:
                _require("direction", "speed")
                _forbid("weapon_slot", "target_mode")
            case SOCardCategory.ROTATE:
                _require("direction")
                _forbid("speed", "weapon_slot", "target_mode")
            case SOCardCategory.ATTACK:
                _require("weapon_slot")
                _forbid("direction", "speed", "target_mode")
            case SOCardCategory.VENT:
                _forbid("direction", "speed", "weapon_slot", "target_mode")
            case SOCardCategory.SPECIAL:
                _require("target_mode")
                _forbid("direction", "speed", "weapon_slot")
        return self
