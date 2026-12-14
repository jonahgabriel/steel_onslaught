"""Freight Exchange, ten pilots. Public views are built before the two locks."""

import json

import cover
from draft import CFG, SIDES, fields, other, shuffle

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import SquadTuning


def dist(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def unit(draw, k):
    return draw["teams"][rules.team_of(k)]["units"][k]


def opening(draw, kits):
    if set(kits) != set(SIDES) or any(v not in CFG["kits"] for v in kits.values()):
        raise ValueError("Invalid equipment")
    terrain = {"relay_anchor": CFG["relayAnchor"]}
    if draw.get("terrain", "classic") != "classic":
        terrain.update(
            wall_grid=CFG["size"],
            west_walls=cover.walls(
                draw["terrain"],
                draw["mapSeed"],
                size=CFG["size"],
                relay_anchor=tuple(CFG["relayAnchor"]),
            ),
        )
    base = SquadTuning.model_validate(dict(score_target=CFG["target"], terrain=terrain))
    tuning = base.evolve(update={"max_hull": base.max_hull + CFG["armor"]})
    guilds = {
        side: rules.GuildOverlay(version="squad-guild.v1", guild=t["guild"], tier=t["tier"])
        for side, t in draw["teams"].items()
    }
    options = dict(size=CFG["size"], squad_size=5, tuning=tuning, round_limit=CFG["roundLimit"])
    roster = {k: unit(draw, k)["loadout"] for k in rules.tank_ids(5)}
    state = rules.initial_state(roster, guilds=guilds, **options)
    board = rules.board(**options)
    raw = state.model_dump(mode="json")
    starts = cover.starts(state.size)
    for k, t in raw["tanks"].items():
        role = unit(draw, k)["role"]
        side = rules.team_of(k)
        start = starts[role]
        t["position"] = start if side == "red" else rules.rotate(start, size=state.size)
        if kits[side] != "Plating":
            t["hull"] -= CFG["armor"]
        if role == "Scout":
            t["hull"] -= CFG["scoutCost"]
        if t["hull"] < 1:
            raise ValueError("Build leaves no hull")
    state = rules.State.model_validate(raw)
    board["starts"] = {k: list(t.position) for k, t in state.tanks.items()}
    return board, state


def veiled(state, draw, previous):
    return [
        k
        for k in state.living
        if unit(draw, k)["cloak"] and (not previous or previous["orders"][k]["action"] != "Attack")
    ]


def view(state, draw, kits, side, hidden, prev=None, *, visibility=None):
    vision = CFG if visibility is None else visibility
    observers = [k for k in state.living if rules.team_of(k) == side]
    contacts = {}
    memory = {} if prev is None else dict(prev["memory"])
    radar = []
    for k, t in state.tanks.items():
        if rules.team_of(k) == side:
            continue
        regular = False
        scanned = False
        for observer in observers:
            a = state.tanks[observer].position
            d = dist(a, t.position)
            limit = vision["sight"] + (
                vision["scoutExtra"] if unit(draw, observer)["role"] == "Scout" else 0
            )
            line = (
                not state.tuning.walls_block_sight
                or rules.first_blocker(a, t.position, size=state.size, terrain=state.tuning.terrain)
                is None
            )
            if line and d <= limit and (k not in hidden or d <= vision["breakRange"]):
                regular = True
            if kits[side] == "Radar" and d <= vision["radarRadius"]:
                scanned = True
        if regular or scanned:
            memory.pop(k, None)
            if t.hull:
                contacts[k] = dict(position=list(t.position), hull=t.hull, loadout=t.loadout)
                if not regular:
                    radar.append(k)
        elif prev and k in prev["contacts"]:
            memory[k] = dict(position=prev["contacts"][k]["position"], round=state.number - 1)
    return dict(visible=list(contacts), radar=radar, contacts=contacts, memory=memory)


def options(state, draw, side, obs):
    """Publish one approach per relay cell, flanks, wait, and legal shot routes."""
    allies = [k for k in state.living if rules.team_of(k) == side]
    foes = obs["contacts"]
    occupied = {state.tanks[k].position for k in allies} | {
        tuple(v["position"]) for v in foes.values()
    }
    return {k: _menu(state, draw, side, obs, occupied, k) for k in allies}


def _menu(state, draw, side, obs, occupied, k):
    forward = 1 if side == "red" else -1
    foes = obs["contacts"]
    t = state.tanks[k]
    stats = rules.stats_for(state, k)
    gun = rules.weapon_for(t.loadout, state.tuning)
    routes = {
        end: path
        for end, path in rules.reachable(state, k).items()
        if not occupied.intersection(path)
    }
    menu = {}

    def add(end, tag, target=None):
        order = rules.Order(path=routes[end], action="Attack" if target else "Hold", target=target)
        if order not in menu.values():
            label = f"{tag} {end[0]},{end[1]}" + (f" hit {target}" if target else "")
            menu[label] = order

    def nearest(goal):
        return min(routes, key=lambda end: (dist(end, goal), len(routes[end])))

    add(t.position, "Wait")
    enemy = rules.enemy_relay(state, k)
    home = rules.enemy_relay(state, other(side) + "-1")
    for tag, goals in (("Press", enemy), ("Guard", home)):
        for g in sorted(
            goals,
            key=lambda z: (dist(z, t.position), forward * z[1], forward * z[0]),
        ):
            add(nearest(g), tag)
    for offset in (-4, 4):
        add(nearest((t.position[0] + forward * 2, t.position[1] + offset)), "Flank")
    for target, info in foes.items():
        pos = tuple(info["position"])
        hits = [
            end
            for end, path in routes.items()
            if len(path) * state.tuning.step_cost + stats.attack_cost <= t.pressure
            and gun.reaches(dist(end, pos))
            and rules.shot_blocker(state, end, pos) is None
        ]
        if hits:
            add(min(hits, key=lambda z: len(routes[z])), "Aim", target)
            end = min(hits, key=lambda z: (min(dist(z, g) for g in enemy), len(routes[z])))
            add(end, "Aim", target)
        else:
            add(nearest(pos), "Close")
    for entry in obs["memory"].values():
        add(nearest(entry["position"]), "Check")
    return {code: menu[code] for code in shuffle(draw["seed"], f"turn-{state.number}-{k}", menu)}


def brief(state, draw, kits, side, obs, hidden, menus, *, config=None):
    league = CFG if config is None else config
    allies = {}
    for k in menus:
        t = state.tanks[k]
        allies[k] = dict(
            role=unit(draw, k)["role"],
            loadout=t.loadout,
            position=t.position,
            hull=t.hull,
            pressure=t.pressure,
            cloaked=k in hidden,
        )
    enemy = {
        k: dict(
            v,
            role=unit(draw, k)["role"],
            source="Radar" if k in obs["radar"] else "sight",
        )
        for k, v in obs["contacts"].items()
    }
    body = dict(
        turn=state.number,
        score=dict(state.scores),
        own=allies,
        contacts=enemy,
        lastSeen=obs["memory"],
        choices={k: list(v) for k, v in menus.items()},
    )
    atk = sorted(rules.enemy_relay(state, side + "-1"))
    home = sorted(rules.enemy_relay(state, other(side) + "-1"))
    rivals = draw["teams"][other(side)]["units"]
    equipment = {k: ("Cloak" if v["cloak"] else "standard") for k, v in rivals.items()}
    msg = (
        f"You captain {side} in a simultaneous 5v5 abstract grid game. Win the match. Lock "
        f"one listed order per living ally. You own {kits[side]}. Opposing equipment "
        f"{equipment}. "
        f"Occupy any enemy relay square {atk} for one point each round unless a defender "
        f"shares that relay. Your home relay is {home}. First to {league['target']} or "
        f"elimination wins. At round {state.round_limit}, compare points then total "
        "surviving hull. "
        "Coordinates are x,y. Distances use horizontal + vertical steps. Press, Guard, "
        "Flank, Check, Close or Wait move without attacking. Aim moves then attempts the "
        "named attack if still in range and unobstructed. Menus account for terrain and "
        "pressure. Conflicting moves can stop. All attacks resolve together before "
        "scoring. Brawler deals 3 at 1-3 steps, sniper 2 at 4-8. "
        f"Squad sight {league['sight']}, scout +{league['scoutExtra']}, walls block sight. Cloak "
        f"hides past {league['breakRange']} steps unless the unit attacked last round. Radar "
        f"sees all within {league['radarRadius']}. Plating adds {league['armor']} starting hull, "
        f"Capacitor adds {league['capacitor']} recovery. Support not attacking gives nearby "
        f"allies +{league['supportRegen']} pressure within {league['supportRadius']} steps. Last "
        "seen positions may be stale. "
        "Select from the exact options.\n" + json.dumps(body, separators=(",", ":"))
    )
    if state.tuning.combat is not None:
        msg = state.tuning.combat.brief() + " " + msg
    return msg, fields(body["choices"])


def prepare(state, draw, kits, previous, *, visibility=None):
    hidden = veiled(state, draw, previous)
    views = {
        s: view(
            state,
            draw,
            kits,
            s,
            hidden,
            previous["views"][s] if previous else None,
            visibility=visibility,
        )
        for s in SIDES
    }
    choices = {s: options(state, draw, s, views[s]) for s in SIDES}
    return hidden, views, choices


def advance(state, draw, kits, prepared, answers):
    from collections.abc import Mapping

    hidden, views, menus = prepared
    if not isinstance(answers, Mapping) or set(answers) != set(SIDES):
        raise ValueError("Need two locks")
    if set(views) != set(SIDES) or set(menus) != set(SIDES):
        raise ValueError("Need both prepared sides")
    # Recheck the board-derived data. Only the previous frame can authenticate
    # prior attacks and last-seen positions, which the replay verifier rebuilds.
    eligible = veiled(state, draw, None)
    if not set(hidden) <= set(eligible) or (state.number == 1 and hidden != eligible):
        raise ValueError("Invalid cloak state")
    labels = {}
    orders = {}
    for side in SIDES:
        memory = views[side]["memory"]
        if any(
            k not in state.tanks
            or rules.team_of(k) == side
            or not 1 <= entry["round"] < state.number
            for k, entry in memory.items()
        ):
            raise ValueError("Invalid contact history")
        current = view(state, draw, kits, side, hidden, {"memory": memory, "contacts": {}})
        if current != views[side]:
            raise ValueError("Prepared view does not match the board")
        canonical = options(state, draw, side, current)
        if not isinstance(answers[side], Mapping) or set(answers[side]) != set(canonical):
            raise ValueError("Wrong roster")
        if menus[side] != canonical:
            raise ValueError("Prepared menu does not match the pilot view")
        for k, label in answers[side].items():
            if not isinstance(label, str) or label not in canonical[k]:
                raise ValueError("Order outside menu")
            order = canonical[k][label]
            if order.target is not None and order.target not in current["visible"]:
                raise ValueError("Target outside pilot view")
            orders[k] = order
            labels[k] = label
    resolved = rules.resolve_round(state, orders)
    raw = resolved.model_dump(mode="json")
    nxt = raw.pop("state")
    if resolved.winner is None:
        for k in resolved.state.living:
            side = rules.team_of(k)
            tank = nxt["tanks"][k]
            nearby = [
                a
                for a in resolved.state.living
                if a != k
                and rules.team_of(a) == side
                and unit(draw, a)["role"] == "Support"
                and orders[a].action == "Hold"
                and dist(tank["position"], nxt["tanks"][a]["position"]) <= CFG["supportRadius"]
            ]
            bonuses = []
            if kits[side] == "Capacitor":
                bonuses.append(("capacitor", k, CFG["capacitor"]))
            if nearby:
                bonuses.append(("support", nearby[0], CFG["supportRegen"]))
            for reason, src, amount in bonuses:
                delta = min(state.tuning.max_pressure - tank["pressure"], amount)
                if delta:
                    tank["pressure"] += delta
                    raw["events"].append(
                        dict(
                            kind=reason,
                            tank_id=src,
                            target=k,
                            amount=delta,
                            reason="pressure",
                        )
                    )
    following = rules.State.model_validate(nxt)
    return following, dict(
        turn=state.number,
        before=state.model_dump(mode="json"),
        after=nxt,
        events=raw["events"],
        paths=raw["paths"],
        orders=raw["orders"],
        choices=labels,
        views=views,
        cloaked=hidden,
    )
