"""Reproducible player builds and a matched shop. Each pilot sees a single listing."""

import hashlib
import json
from pathlib import Path

import cover

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "league.json").read_bytes())
SIDES = ("red", "blue")


def other(side):
    return {"red": "blue", "blue": "red"}[side]


def shuffle(seed, key, items):
    return sorted(items, key=lambda it: hashlib.sha256(f"{seed}|{key}|{it}".encode()).digest())


def spec(seed, veil, terrain="classic", map_seed=0):
    if terrain not in cover.STYLES or type(map_seed) is not int or not 0 <= map_seed < 2**32:
        raise ValueError("Invalid terrain")
    if type(seed) is not int or not 0 <= seed < 2**32 or type(veil) is not bool:
        raise ValueError("Invalid draw")
    tested = SIDES[seed % 2]
    opponent = other(tested)
    teams = {}
    for seat in SIDES:
        roles = shuffle(seed, seat + "-slots", CFG["roles"])
        guild = shuffle(seed, seat + "-guild", ["courier", "foundry"])[0]
        tier = shuffle(seed, seat + "-tier", [1, 2])[0]
        units = {}
        for num, role in enumerate(roles, 1):
            build = {"Brawler": "brawler", "Keeper": "sniper"}.get(role) or shuffle(
                seed, seat + role, ["brawler", "sniper"]
            )[0]
            units[f"{seat}-{num}"] = dict(
                role=role,
                loadout=build,
                cloak=bool(seat == opponent and veil and role == "Hunter"),
            )
        teams[seat] = dict(
            guild=guild,
            tier=tier,
            units=units,
            kits=shuffle(seed, seat + "-store", CFG["kits"]),
        )
    draw = dict(
        id=f"s{seed}-" + ("veil" if veil else "plain"),
        seed=seed,
        veil=veil,
        tested=tested,
        teams=teams,
    )

    if terrain != "classic":
        draw.update(terrain=terrain, mapSeed=map_seed)
        draw["id"] += f"-{terrain}-{map_seed}"
    return draw


def league_draw(seed, veil):
    if "mapSeeds" in CFG:
        return spec(seed, veil, "scatter", CFG["mapSeeds"][str(seed)])
    return spec(seed, veil, CFG.get("terrain", "classic"), CFG.get("mapSeed", 0))


def fields(options):
    return dict(
        type="object",
        properties={k: dict(type="string", enum=v) for k, v in options.items()},
        required=list(options),
        additionalProperties=False,
    )


def shop(draw, side):
    cfg = CFG

    def card(seat):
        squad = draw["teams"][seat]
        return dict(
            guild=squad["guild"],
            tier=squad["tier"],
            roster={
                k: f"{v['role']} {v['loadout']} " + ("Cloak" if v["cloak"] else "standard")
                for k, v in squad["units"].items()
            },
        )

    kits = draw["teams"][side]["kits"]
    descriptions = {
        "Plating": f"Each friendly unit starts with {cfg['armor']} extra hull.",
        "Capacitor": (
            f"Each friendly unit regenerates {cfg['capacitor']} extra pressure per round up to 6."
        ),
        "Radar": (
            f"Your team sees every living opponent within {cfg['radarRadius']} steps of a "
            "friendly unit, regardless of visibility or walls."
        ),
    }
    text = (
        f"You captain {side} in Steel Onslaught, a 5v5 grid game. Buy one team upgrade "
        "before round 1. Each costs one credit. You have one credit. Maximize your chance "
        "of winning. Both teams shop independently. "
        f"On a {cfg['size']}x{cfg['size']} board, occupy the enemy relay without a defender "
        f"for a point per turn. First to {cfg['target']} or team elimination wins. At turn "
        f"{cfg['roundLimit']} compare points then hull. "
        "Both sides choose moves in secret, then resolve movement, attacks and scoring "
        "together. Units start with 6 hull and 6 pressure, move up to 4 cells, spend 1 "
        "pressure per step and 3 to attack, recover 3 each turn. Brawler deals 3 at range "
        "1-3. Sniper deals 2 at 4-8. Courier trades one hull per tier for +1 movement on "
        "brawlers. Foundry trades one hull per tier for -1 attack cost on snipers. "
        f"Squads share vision within {cfg['sight']} clear steps of a teammate. Scouts get "
        f"+{cfg['scoutExtra']} sight and -{cfg['scoutCost']} hull. Support holding fire "
        f"restores {cfg['supportRegen']} extra pressure to friends within "
        f"{cfg['supportRadius']} steps. "
        f"Units equipped with Cloak disappear from normal sight beyond {cfg['breakRange']} "
        "steps unless they attacked last turn. Only visible opponents can be selected for "
        "attack. Keeper, Brawler and Hunter are flexible assignments."
        "\nYour roster "
        + json.dumps(card(side), separators=(",", ":"))
        + "\nOpponent roster "
        + json.dumps(card(other(side)), separators=(",", ":"))
        + "\nAvailable upgrades "
        + json.dumps({k: descriptions[k] for k in kits}, separators=(",", ":"))
        + "\nChoose one upgrade from the response contract."
    )
    return text, fields({"kit": kits})


def buy(draw, side, live, request=None):
    if request is None:
        from pilot import request

    return request(draw["id"], "shop-" + side, *shop(draw, side), live=live)


def jobs():
    for seed in CFG["seeds"]:
        tested = spec(seed, True)["tested"]
        for veil in (seed % 2 == 0, seed % 2 != 0):
            offer = league_draw(seed, veil)
            yield offer, tested
            if seed in CFG["matchSeeds"]:
                yield offer, other(tested)
