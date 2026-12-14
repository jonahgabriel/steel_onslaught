"""Compare two rule stacks on one draw, or rebuild the finished replay solely from the ledger."""

import argparse
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from typing import Literal

import controllers
import cover
import draft
import human
import opening
import trial
from pydantic import Field, model_validator
from session import FiveSession

from steel_onslaught.nodes.node_steel_match_manifest_compute.models import model_steel_overlay
from steel_onslaught.nodes.node_steel_round_resolve_compute.models.model_steel_combat import (
    ModelSteelCombat,
)
from steel_onslaught.v2.squad_tuning import Contract

ROOT = Path(__file__).parent


class Arm(Contract):
    title: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9 -]{0,31}$")
    overlays: tuple[model_steel_overlay.ModelSteelOverlay, ...] = ()
    combat: dict | None = None

    def resolve(self, seed):
        if self.combat is None:
            return None
        if "seed" in self.combat:
            raise ValueError("Combat seeds belong to the private draw, outside the rules file.")
        return ModelSteelCombat.model_validate(dict(self.combat, seed=seed))


class Experiment(Contract):
    version: Literal["five-experiment.v1"]
    arms: tuple[Arm, Arm]

    @model_validator(mode="after")
    def distinct_titles(self):
        if self.arms[0].title == self.arms[1].title:
            raise ValueError("Each arm needs its own title.")
        return self


def simulate(directory, experiment, draw, config, *, seed, policy, mode):
    """Validate both arms before dispatch. Never reuse or silently reset a previous run."""
    if policy not in human.PILOTS or mode not in ("captains", "pilots"):
        raise ValueError("Unknown controller.")
    kits = {side: draw["teams"][side]["kits"][0] for side in draft.SIDES}
    profiles = [arm.resolve(seed) for arm in experiment.arms]
    for arm, profile in zip(experiment.arms, profiles, strict=True):
        opening.resolve_opening(draw, kits, config=config, overlays=arm.overlays, combat=profile)
    private = directory / "private"
    private.mkdir(parents=True, mode=0o700, exist_ok=False)
    with ThreadPoolExecutor(max_workers=10) as pool:
        for slot, (arm, profile) in enumerate(zip(experiment.arms, profiles, strict=True)):
            context = dict(title=arm.title, version=experiment.version, policy=policy, mode=mode)
            with closing(
                FiveSession.create(
                    draw,
                    kits,
                    match_id=f"arm-{slot}",
                    path=private / "matches.sqlite3",
                    config=config,
                    context=context,
                    overlays=arm.overlays,
                    combat=profile,
                )
            ) as match:
                while match.state.winner is None:
                    match.play(
                        controllers.scripted_orders(
                            match, policy=policy, per_pilot=mode == "pilots", pool=pool
                        )
                    )


def _public(state):
    # Completed play reveals both squads and recorded rolls. The draw key remains private.
    combat = state.get("tuning", {}).get("combat")
    if combat is not None:
        combat.pop("seed", None)
    return state


def _game(match):
    if not match.state.winner or not match.rounds:
        raise ValueError("The experiment did not finish.")
    manifest = match.manifest
    initial = manifest.initial
    rounds = deepcopy(match.rounds)
    for frame in rounds:
        _public(frame["before"])
        _public(frame["after"])
    profile = initial.tuning.combat
    description = profile.brief() if profile else "Classic. Every clear, in-range attack hits."
    priority = " then ".join(manifest.recovery)
    description += (
        f" Recovery for each survivor applies {priority}."
        f" Capacitor grants up to {manifest.capacitor} pressure."
        f" Support grants up to {manifest.support_regen} within {manifest.support_radius} steps."
    )
    return dict(
        title=match.context["title"],
        draw=dict(match.draw, id=match.match_id),
        board=match.board,
        kits=match.kits,
        initial=_public(initial.model_dump(mode="json")),
        rounds=rounds,
        behavior=manifest.behavior_hash,
        source=manifest.source_hash,
        rules=description,
    )


def report(directory, *, verify=False):
    """Projection reads never need a controller. Verification also re-runs pure resolution."""
    games = []
    for slot in range(2):
        with closing(
            FiveSession.resume(
                f"arm-{slot}", path=directory / "private/matches.sqlite3", recover=False
            )
        ) as match:
            if verify:
                match.verify()
            settings = {k: match.context[k] for k in ("version", "policy", "mode")}
            if not games:
                experiment, config, draw = settings, match.config, match.draw
            elif (settings, match.config, match.draw) != (experiment, config, draw):
                raise ValueError("Arms do not describe the same experiment.")
            games.append(_game(match))
    return dict(experiment=experiment, protocol=config, games=games, analysis={"contacts": []})


def summary(game):
    turns = game["rounds"]
    events = [event for frame in turns for event in frame["events"]]
    rolls = [e["roll"] for e in events if "roll" in e]
    end = turns[-1]["after"]
    return dict(
        profile=game["title"],
        turns=len(turns),
        winner=end["winner"],
        score=end["scores"],
        first_damage=next(
            (
                r["turn"]
                for r in turns
                if any(e["kind"] == "shot" and e["amount"] for e in r["events"])
            ),
            None,
        ),
        attempts=sum(e["kind"] == "shot" for e in events),
        rolls=len(rolls),
        misses=sum(r["hit_roll"] > r["hit_chance"] for r in rolls),
        critical=sum(r["critical"] for r in rolls),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--replay", action="store_true", help="Rebuild only from a completed private journal"
    )
    parser.add_argument(
        "--verify", action="store_true", help="Also independently verify every committed outcome"
    )
    parser.add_argument("--rules", type=Path, default=ROOT / "movement.json")
    parser.add_argument("--seed", type=int, default=283463311, help="Public roster seed")
    parser.add_argument("--terrain", choices=cover.STYLES, default="classic")
    parser.add_argument("--map-seed", type=int, default=0)
    parser.add_argument("--wide", action="store_true")
    parser.add_argument("--policy", choices=tuple(human.PILOTS), default="mobile")
    parser.add_argument("--mode", choices=("captains", "pilots"), default="captains")
    args = parser.parse_args()
    if not args.replay:
        if args.wide and args.terrain not in ("classic", "scatter"):
            parser.error(
                "Use classic or scatter on a wide board. Omit --wide for screens or pockets."
            )
        experiment = Experiment.model_validate_json(args.rules.read_bytes())
        config = json.loads((ROOT / "league.json").read_bytes())
        if args.wide:
            config.update(json.loads((ROOT / "wide.json").read_bytes()))
        draw = draft.spec(args.seed, True, args.terrain, args.map_seed)
        simulate(
            args.directory,
            experiment,
            draw,
            config,
            seed=secrets.randbits(256),
            policy=args.policy,
            mode=args.mode,
        )
    results = report(args.directory, verify=args.verify)
    path = args.directory / "replay.html"
    path.write_text(trial.render(results), encoding="utf-8")
    print(json.dumps([summary(g) for g in results["games"]], indent=2))
    print(path.resolve().as_uri())


if __name__ == "__main__":
    main()
