"""Counterfactual visibility at order lock. Never dispatch or replay a different AI choice."""

import arena
import draft


def _pairs(shops):
    purchases = {}
    for row in shops:
        if not row["tested"]:
            continue
        seed, side, draw = row["seed"], row["side"], row["draw"]
        if draw != draft.league_draw(seed, draw["veil"]) or side != draw["tested"]:
            raise ValueError("Mismatched shop draw")
        pair = purchases.setdefault(seed, dict(seed=seed, side=side))
        key = "veil" if draw["veil"] else "plain"
        if key in pair:
            raise ValueError("Duplicate shop decision")
        pair[key] = row["kit"]
    if any("plain" not in p or "veil" not in p for p in purchases.values()):
        raise ValueError("Missing paired shop decision")
    return list(purchases.values())


def _in_sight_range(state, draw, side, target):
    for k in state.living:
        if arena.rules.team_of(k) != side:
            continue
        scout = arena.unit(draw, k)["role"] == "Scout"
        radius = draft.CFG["sight"] + (draft.CFG["scoutExtra"] if scout else 0)
        if arena.dist(state.tanks[k].position, state.tanks[target].position) <= radius:
            return True
    return False


def _contacts(game):
    draw = game["draw"]
    side = draw["tested"]
    # Change only the visibility check. Keep the original hull, positions and pressure.
    unassisted = game["kits"] | {side: "Plating"}
    for frame in game["rounds"]:
        obs = frame["views"][side]
        if not obs["radar"]:
            continue
        state = arena.rules.State.model_validate(frame["before"])
        hidden = frame["cloaked"]
        ordinary = arena.view(state, draw, unassisted, side, hidden)["contacts"]
        clear = arena.view(state, draw, unassisted, side, [])["contacts"]
        menus = arena.options(state, draw, side, obs)
        for target in obs["radar"]:
            if game["kits"][side] != "Radar" or target in ordinary:
                raise ValueError("Radar-only contact inconsistent with ordinary visibility")
            # A wall can independently block sight of an actively cloaked Hunter.
            if target in clear:
                cause = "cloak"
            elif _in_sight_range(state, draw, side, target):
                cause = "wall"
            else:
                cause = "range"
            eligible = [
                k for k, menu in menus.items() if any(o.target == target for o in menu.values())
            ]
            ordered = [k for k, order in frame["orders"].items() if order["target"] == target]
            shots = [e for e in frame["events"] if e["kind"] == "shot" and e["target"] == target]
            yield dict(
                case=draw["id"],
                turn=frame["turn"],
                side=side,
                target=target,
                cloaked=target in hidden,
                cause=cause,
                eligible=eligible,
                ordered=ordered,
                shots=len(shots),
                hits=sum(e["reason"] == "hit" for e in shots),
                damage=state.tanks[target].hull - frame["after"]["tanks"][target]["hull"],
            )


def summarize(report):
    """Count paired purchases separately from observed Radar-only targets and hits."""
    pairs = _pairs(report["shops"])
    contacts = [c for game in report["games"] for c in _contacts(game)]
    totals = {}
    for cause in ("cloak", "wall", "range"):
        rows = [c for c in contacts if c["cause"] == cause]
        totals[cause] = dict(
            contacts=len(rows),
            targetable=sum(bool(c["eligible"]) for c in rows),
            targeted=sum(bool(c["ordered"]) for c in rows),
            eligible=sum(len(c["eligible"]) for c in rows),
            orders=sum(len(c["ordered"]) for c in rows),
            shots=sum(c["shots"] for c in rows),
            hits=sum(c["hits"] for c in rows),
            damage=sum(c["damage"] for c in rows),
        )
    return dict(
        pairs=pairs,
        plainRadar=sum(p["plain"] == "Radar" for p in pairs),
        veilRadar=sum(p["veil"] == "Radar" for p in pairs),
        switchedToRadar=sum(p["plain"] != "Radar" and p["veil"] == "Radar" for p in pairs),
        switchedFromRadar=sum(p["plain"] == "Radar" and p["veil"] != "Radar" for p in pairs),
        contacts=contacts,
        totals=totals,
    )
