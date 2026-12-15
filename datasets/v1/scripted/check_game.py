"""Recount scripted goalie choices and replay the exported 5v5 endgames offline."""

import csv
import json
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
RULES = ("Contested", "Survival")
SIDES = ("red", "blue")
CELLS = list(product(RULES, SIDES))
SEEDS = range(706000, 706096)
UNITS = {f"{s}-{n}" for s in SIDES for n in range(1, 6)}
HOME = {
    "red": set(product([11, 12], [31, 32])),
    "blue": set(product([51, 52], [31, 32])),
}
POLICIES = ("original", "pooled", "flat", "graph")


def check(condition, detail):
    if not condition:
        raise ValueError(f"Check failed: {detail}")


def read_csv(name):
    with (HERE / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, strict=True))


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), "Duplicate JSON key")
    return obj


def practice():
    """Make policy choices using practice rows alone."""
    records = {}
    links = defaultdict(set)
    positions = set()
    for row in read_csv("practice.csv"):
        pair, pos = row["pair"], int(row["position"])
        league, team = row["league"], row["side"]
        slot = CELLS.index((league, team))
        check(pair not in records and 1 <= pos <= 96, pair)
        check(pair == f"pair_{4 * (pos - 1) + slot:03}", pair)
        positions.add(pos)
        ranks = int(row["original_rank"]), int(row["guard_rank"])
        check(set(ranks) <= {-1, 0, 1}, pair)
        records[pair] = (league, team, *ranks)
        tags = row["Enola links"].split(", ")
        check(sorted(tags) == ["rule_" + league.lower(), "side_" + team], pair)
        for tag in tags:
            links[tag].add(pair)
    check((len(records), len(positions)) == (202, 73), "Practice count")
    check(sum(map(len, links.values())) == 404, "Link count")
    print("202 practice pairs, 73 represented positions, 404 links.")
    guard = {}
    for rule, side in CELLS:
        pooled = {k for k, r in records.items() if r[1] == side}
        flat = {k for k in pooled if records[k][0] == rule}
        graph = links["side_" + side] & links["rule_" + rule.lower()]
        check(graph == flat and graph, (rule, side, "IDs"))
        for arm, ids in (("pooled", pooled), ("flat", flat), ("graph", graph)):
            base, alt = (sum(records[k][i] == 1 for k in ids) for i in (2, 3))
            guard[rule, side, arm] = alt > base
            if arm != "graph":
                print(
                    f"  {rule} {side} {arm}: {len(ids)} pairs, "
                    f"{base} original wins, {alt} Guard wins"
                )
    return guard


def openings():
    states = defaultdict(dict)
    for row in read_csv("openings.csv"):
        seed, unit = int(row["seed"]), row["unit"]
        x, y, health = (int(row[field]) for field in ("x", "y", "hull"))
        check(0 <= x < 64 and 0 <= y < 64 and health > 0, (seed, unit))
        check(unit not in states[seed], (seed, unit))
        states[seed][unit] = ((x, y), health)
    check(set(states) == set(SEEDS), "Seed coverage")
    for seed, state in states.items():
        check(set(state) == UNITS and len({p for p, _ in state.values()}) == 10, seed)
    return states


def finish(points, health):
    # Every exported branch reaches turn 40. First check for elimination.
    if min(health.values()) == 0:
        check(max(health.values()) > 0, "Unexpected mutual elimination")
        return max(SIDES, key=health.get), "elimination"
    if points["red"] != points["blue"]:
        lead = max(SIDES, key=points.get)
        return lead, "enemy_relay" if points[lead] >= 3 else "round_limit_points"
    if points["red"] >= 3:
        return "draw", "simultaneous_relay_target"
    if health["red"] != health["blue"]:
        return max(SIDES, key=health.get), "round_limit_hull"
    return "draw", "round_limit_tie"


def replay(key, rule, start, turns):
    """Advance only from recorded movement and health deductions."""
    pos = {u: p for u, (p, _) in start.items()}
    hp = {u: h for u, (_, h) in start.items()}
    points = dict.fromkeys(SIDES, 0)
    for n, turn in zip(range(38, 41), turns, strict=True):
        at = f"{key} turn {n}"
        living = {u for u in hp if hp[u] > 0}
        check(turn["turn"] == n and set(turn["orders"]) == living, at)
        damage = Counter()
        destroyed = []
        relays = []
        reasons = []
        for event in turn["events"]:
            kind = event["kind"]
            u = event.get("tank_id")
            if u is not None:
                check(u in living, at)
            if "amount" in event:
                check(type(event["amount"]) is int and event["amount"] >= 0, at)
            if kind == "move":
                x, y = event["cell"]
                a, b = pos[u]
                check(0 <= x < 64 and 0 <= y < 64 and abs(x - a) + abs(y - b) == 1, at)
                pos[u] = (x, y)
            elif kind == "shot":
                target = event["target"]
                check(target in living and turn["orders"][u].endswith("hit " + target), at)
                check((event["amount"] > 0) == (event["reason"] == "hit"), at)
                damage[target] += event["amount"]
            elif kind == "destroyed":
                check(tuple(event["cell"]) == pos[u], at)
                destroyed.append(u)
            elif kind in {"score", "contested"}:
                relays.append((kind, event["team"], event.get("amount", 0)))
            elif kind == "result":
                reasons.append(event["reason"])
            else:
                # Blocked movement and support carry no direct position or hull changes.
                check(kind in {"stop", "support"}, at)
        check(len({pos[u] for u in living}) == len(living), at + " positions")
        for u in living:
            hp[u] = max(0, hp[u] - damage[u])
        check(
            sorted(destroyed) == sorted(u for u in living if hp[u] == 0),
            at + " casualties",
        )
        health = {s: sum(hp[u] for u in hp if u.startswith(s + "-")) for s in SIDES}
        expected = []
        if rule == "Contested" and min(health.values()) > 0:
            for side, opponent in (SIDES, SIDES[::-1]):
                inside = {u.split("-")[0] for u in hp if hp[u] and pos[u] in HOME[opponent]}
                if side in inside:
                    if opponent in inside:
                        expected.append(("contested", side, 0))
                    else:
                        points[side] += 1
                        expected.append(("score", side, 1))
        check(relays == expected, at + " relay events")
        if n < 40:
            check(
                not reasons and min(health.values()) > 0 and max(points.values()) < 3,
                at,
            )
        else:
            winner, reason = finish(points, health)
            check(reasons == [reason], at + " result")
    return winner


def branches():
    state = openings()
    games = {}
    with (HERE / "branches.jsonl").open(encoding="utf-8") as f:
        for line in f:
            obj = json.loads(line, object_pairs_hook=unique)
            key, turns = obj["record"], obj["turns"]
            seed, rule, branch = key.split("-")
            check(
                key not in games and rule in RULES and branch in (*SIDES, "original"),
                key,
            )
            victor = replay(key, rule, state[int(seed)], turns)
            games[key] = (turns[0]["orders"], victor)
    check(len(games) == 396, "Replay count")
    return games


def outcome(winner, side):
    if winner == "draw":
        return "draw"
    return "win" if side == winner else "loss"


def evaluate(policy, games):
    pending = set(product(SEEDS, RULES, SIDES))
    used = set()
    results = []
    eligible = 0
    for r in read_csv("decisions.csv"):
        seed, rule, side = int(r["seed"]), r["league"], r["side"]
        key = (seed, rule, side)
        check(key in pending and int(r["map"]) == seed + 100000, key)
        pending.remove(key)
        keeper = r["keeper"]
        check(keeper.startswith(side + "-") and r["eligible"] in {"True", "False"}, key)
        can_guard = r["eligible"] == "True"
        eligible += can_guard
        prefix = f"{seed}-{rule}-"
        base = prefix + "original"
        used.add(base)
        orders, winner = games[base]
        check(orders[keeper] == r["base_order"] and r["original_turns"] == "3", key)
        options = {"original": outcome(winner, side)}
        if can_guard:
            alt = prefix + side
            used.add(alt)
            changed, victor = games[alt]
            candidate = r["candidate_order"]
            check(candidate.startswith("Guard ") and candidate != orders[keeper], key)
            check(changed == {**orders, keeper: candidate}, (key, "Other orders changed"))
            options[side] = outcome(victor, side)
            check(options[side] == r["alternative"] and r["alternative_turns"] == "3", key)
        else:
            check(
                r["candidate_order"] == r["alternative"] == "" and r["alternative_turns"] == "0",
                key,
            )
        scores = {}
        for arm in POLICIES:
            switch = arm != "original" and can_guard and policy[rule, side, arm]
            branch = side if switch else "original"
            if arm != "original":
                check(r[arm + "_branch"] == branch, (key, arm, "policy"))
            scores[arm] = options[branch]
            check(scores[arm] == r[arm], (key, arm, "outcome"))
        results.append((rule, scores))
    check(not pending and used == set(games) and eligible == 204, "Decision coverage")
    print(
        "396 branches, 1,188 turns, 384 decisions on 96 maps. "
        "204 eligible, 180 unchanged by design."
    )
    return results


def report(results):
    print("Wins / draws / losses from the team making the decision")
    expected = {
        # (wins, draws, losses) for original, pooled and filtered. The two filters agree.
        "Contested": ((50, 92, 50), (83, 64, 45), (83, 64, 45)),
        "Survival": ((91, 10, 91), (80, 12, 100), (91, 10, 91)),
        "All": ((141, 102, 141), (163, 76, 145), (174, 74, 136)),
    }
    changes = {
        "Contested": {"original": (36, 3), "pooled": (0, 0)},
        "Survival": {"original": (0, 0), "pooled": (16, 5)},
        "All": {"original": (36, 3), "pooled": (16, 5)},
    }
    for rule, totals in expected.items():
        rows = [scores for league, scores in results if league == rule or rule == "All"]
        print(rule)
        for arm, total in zip(POLICIES, (*totals, totals[-1]), strict=True):
            w = Counter(row[arm] for row in rows)
            check((w["win"], w["draw"], w["loss"]) == total, (rule, arm))
            print(f"  {arm}: {w['win']}/{w['draw']}/{w['loss']}")
        for ref in ("original", "pooled"):
            delta = Counter(int(row["graph"] == "win") - int(row[ref] == "win") for row in rows)
            check((delta[1], delta[-1]) == changes[rule][ref], (rule, ref))
            print(
                f"  filtered vs {ref}: {delta[1]} wins gained, {delta[-1]} lost, "
                f"net {delta[1] - delta[-1]:+d}"
            )


if __name__ == "__main__":
    report(evaluate(practice(), branches()))
    print("PASS. Recounted scripted policies and exported 5v5 events.")
