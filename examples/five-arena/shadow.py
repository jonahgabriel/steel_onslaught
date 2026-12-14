"""Run a scripted match offline and check each arena frame against the 5v5 workflow."""

import argparse
import json

import arena
import cover
import draft
import human

from steel_onslaught.nodes.node_steel_match_manifest_compute.models import (
    model_steel_manifest_request,
    model_steel_visibility,
)
from steel_onslaught.v2.squad_workflow import OrderCommand, SquadWorkflow


class RoundShadow:
    """Observe accepted frames only. Nothing here supplies the arena's next state."""

    def __init__(self, draw, kits, initial):
        self.previous = None
        request = model_steel_manifest_request.ModelSteelManifestRequest(
            initial=initial,
            roles={k: arena.unit(draw, k)["role"] for k in initial.tank_ids},
            kits=kits,
            visibility=model_steel_visibility.ModelSteelVisibility(
                seed=draw["seed"],
                cloak={k: arena.unit(draw, k)["cloak"] for k in initial.tank_ids},
                sight=draft.CFG["sight"],
                scout_extra=draft.CFG["scoutExtra"],
                break_range=draft.CFG["breakRange"],
                radar_radius=draft.CFG["radarRadius"],
            ),
            capacitor=draft.CFG["capacitor"],
            support_radius=draft.CFG["supportRadius"],
            support_regen=draft.CFG["supportRegen"],
        )
        self.workflow = SquadWorkflow.create_five(draw["id"], request)

    def compare(self, frame):
        view = self.workflow.view()
        state = arena.rules.State.model_validate(view["current"])
        turn = state.number

        def check(key, actual):
            # Python equality treats True, 1 and 1.0 as equal. Replays must preserve types.
            if key not in frame:
                raise ValueError(f"Missing field on turn {turn} in {key}")
            if json.dumps(frame[key], sort_keys=True, allow_nan=False) != json.dumps(
                actual, sort_keys=True, allow_nan=False
            ):
                raise ValueError(f"Shadow mismatch on turn {turn} in {key}")

        check("turn", turn)
        check("before", view["current"])
        hidden, views, menus = projected_menus(state, self.workflow.manifest, self.previous)
        check("cloaked", hidden)
        check("views", views)
        choices = frame["choices"]
        if not isinstance(choices, dict) or set(choices) != set(state.living):
            raise ValueError(f"Wrong shadow roster on turn {turn}")
        # Select from rebuilt fog-limited menus. A legal board order alone does
        # not prove this captain could have selected it from their observation.
        orders = {}
        for tank in state.living:
            menu = menus[arena.rules.team_of(tank)][tank]
            if not isinstance(choices[tank], str) or choices[tank] not in menu:
                raise ValueError(f"Unknown shadow choice on turn {turn} for {tank}")
            orders[tank] = menu[choices[tank]]
        check("orders", {k: order.model_dump(mode="json") for k, order in orders.items()})

        for index, (tank, order) in enumerate(orders.items(), 1):
            receipt = self.workflow.submit(
                OrderCommand(
                    match_id=view["match_id"],
                    command_id=f"{turn}-{tank}",
                    observation_id=view["observation_id"],
                    round=turn,
                    tank_id=tank,
                    order=order,
                )
            )
            if receipt.status != "accepted" or receipt.resolved != (index == len(orders)):
                raise ValueError(f"Unexpected shadow receipt on turn {turn} for {tank}")
        projected = self.workflow.view()
        outcome = projected["rounds"][-1]
        check("turn", outcome["number"])
        for key in ("orders", "paths", "events"):
            check(key, outcome[key])
        check("after", outcome["state"])
        check("after", projected["current"])
        self.previous = dict(orders=outcome["orders"], views=views)

    def verify(self, *, require_finished=True):
        """Rebuild the projection from the private journal, then recompute the rounds."""
        restored = SquadWorkflow.restore(self.workflow.dump_journal())
        if restored.view() != self.workflow.view():
            raise ValueError("Shadow projection changed on restore")
        if require_finished and restored.view()["status"] != "finished":
            raise ValueError("Shadow match is incomplete")
        restored.verify()


def projected_menus(state, manifest, previous):
    """Rebuild fog and menu order from the sealed inputs, even if league defaults change."""
    vision = manifest.request.visibility
    if vision is None:
        raise ValueError("The match has no captain view configuration")
    teams = {
        side: {
            "units": {
                k: {"role": manifest.roles[k], "cloak": vision.cloak[k]}
                for k in state.tank_ids
                if arena.rules.team_of(k) == side
            }
        }
        for side in draft.SIDES
    }
    return arena.prepare(
        state,
        {"seed": vision.seed, "teams": teams},
        manifest.kits,
        previous,
        visibility={
            "sight": vision.sight,
            "scoutExtra": vision.scout_extra,
            "breakRange": vision.break_range,
            "radarRadius": vision.radar_radius,
        },
    )


def scripted_frames(draw, kits, state, policy):
    previous = None
    while state.winner is None:
        prepared = arena.prepare(state, draw, kits, previous)
        _, views, menus = prepared
        answers = {
            side: human.scripted(state, draw, side, views[side], menus[side], policy=policy)
            for side in draft.SIDES
        }
        state, previous = arena.advance(state, draw, kits, prepared, answers)
        yield previous


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", required=True, type=int)
    parser.add_argument("--terrain", choices=cover.STYLES, default="classic")
    parser.add_argument("--map-seed", default=0, type=int)
    parser.add_argument("--policy", choices=human.PILOTS, default="mobile")
    parser.add_argument("--wide", action="store_true", help="Use the wide board and turn limit")
    args = parser.parse_args()
    if args.wide:
        draft.CFG.update(json.loads((draft.ROOT / "wide.json").read_bytes()))
    draw = draft.spec(args.seed, True, args.terrain, args.map_seed)
    kits = {side: draw["teams"][side]["kits"][0] for side in draft.SIDES}
    _, initial = arena.opening(draw, kits)
    shadow = RoundShadow(draw, kits, initial)
    for frame in scripted_frames(draw, kits, initial, args.policy):
        shadow.compare(frame)
    shadow.verify()
    final = shadow.workflow.view()
    print(
        json.dumps(
            dict(
                match=draw["id"],
                size=initial.size,
                policy=args.policy,
                kits=kits,
                turns=len(final["rounds"]),
                score=final["current"]["scores"],
                winner=final["result"],
                verified=True,
            )
        )
    )


if __name__ == "__main__":
    main()
