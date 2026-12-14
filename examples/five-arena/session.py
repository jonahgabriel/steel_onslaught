"""Composition root for the durable, operator-only 5v5 workflow."""

import opening
from projections import projected_menus

from steel_onslaught.v2.squad_workflow.durable import DurableSquad


class FiveSession(DurableSquad):
    @classmethod
    def create(
        cls,
        draw,
        kits,
        *,
        match_id,
        path=":memory:",
        context=None,
        config=None,
        overlays=(),
        combat=None,
    ):
        config = opening.profile(config).model_dump(mode="json", by_alias=True)
        _, request = opening.resolve_opening(
            draw, kits, config=config, overlays=overlays, combat=combat
        )
        metadata = dict(draw=draw, config=config, context={} if context is None else context)
        return cls.start(match_id, path, request, projected_menus, metadata)

    @classmethod
    def resume(cls, match_id, *, path, recover=True, defer_resolution=False):
        return cls.load(
            match_id, path, projected_menus, recover=recover, defer_resolution=defer_resolution
        )

    @property
    def board(self):
        return opening.board_for(self.manifest.initial)

    @property
    def kits(self):
        return dict(self.manifest.kits)

    @property
    def draw(self):
        return self.metadata["draw"]

    @property
    def context(self):
        return self.metadata["context"]

    @property
    def config(self):
        return self.metadata["config"]
