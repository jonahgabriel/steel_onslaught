"""Personal five-on-five game. Only the current captain's view leaves the referee."""

import argparse
import json
import secrets
import threading
import webbrowser
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import arena
import presentation
from draft import CFG, SIDES, other, shop, spec

from steel_onslaught.v2 import squad_rules as rules

PAGE = Path(__file__).with_name("human.in")
PILOTS = json.loads(PAGE.with_name("pilots.json").read_bytes())


def draw_for(data):
    seed = data.get("seed")
    if seed is None:
        seed = secrets.randbits(32)
    side = data["side"]
    if side not in SIDES:
        raise ValueError("Choose Red or Blue")
    terrain = data.get("terrain", "classic")
    map_seed = data.get("mapSeed", 0)
    if type(map_seed) is not int or not 0 <= map_seed < 2**32:
        raise ValueError("Invalid map seed")
    return spec(seed, data["veil"], terrain, map_seed), side


def offer(draw, side):
    # The opponent roster and guilds are public in the league's shop contract.
    _, schema = shop(draw, side)
    teams = {
        seat: {k: squad[k] for k in ("guild", "tier", "units")}
        for seat, squad in draw["teams"].items()
    }
    return dict(
        seed=draw["seed"],
        side=side,
        veil=draw["veil"],
        terrain=draw.get("terrain", "classic"),
        mapSeed=draw.get("mapSeed", 0),
        teams=teams,
        options=schema["properties"]["kit"]["enum"],
        rules=CFG,
        releaseTurns={name: cfg["releaseTurn"] for name, cfg in PILOTS.items()},
    )


def conflict(route, other, *, allow_swaps=False):
    """Include starting cells and hold the final cell for the rest of the turn."""
    a, b = route[0], other[0]
    for step in range(1, max(len(route), len(other))):
        prev_a, prev_b = a, b
        if step < len(route):
            a = route[step]
        if step < len(other):
            b = other[step]
        if a == b or (not allow_swaps and (a, b) == (prev_b, prev_a)):
            return True
    return False


def scripted(state, draw, side, public, menus, *, policy="mobile", orders=None):
    """Reserve manual orders first. Never read the rival's menu or sealed choices."""
    config = PILOTS[policy]
    home = rules.enemy_relay(state, other(side) + "-1")
    away = rules.enemy_relay(state, side + "-1")
    release = config["releaseTurn"]
    push = (
        release is not None
        and state.number >= release
        and state.scores[side] <= state.scores[other(side)]
    )
    labels = {} if orders is None else dict(orders)
    if any(
        k not in menus or not isinstance(label, str) or label not in menus[k]
        for k, label in labels.items()
    ):
        raise ValueError("Pick only listed orders for living allies")

    def route(k, label):
        return (state.tanks[k].position, *menus[k][label].path)

    reserved = [route(k, label) for k, label in labels.items()]

    def overlaps(path):
        if not config["reserveSteps"]:
            return any(path[-1] == r[-1] for r in reserved)
        return any(conflict(path, r, allow_swaps=state.tuning.allow_swaps) for r in reserved)

    def select(tank, choices):
        role = arena.unit(draw, tank)["role"]
        start = state.tanks[tank].position
        guard = role == "Keeper" and not push
        goal = home if guard else away
        prefer = guard or start in goal or config["preferRelay"]
        damage = rules.weapon_for(state.tanks[tank].loadout, state.tuning).damage

        def priority(label):
            order = choices[label]
            path = route(tank, label)
            target = public["contacts"].get(order.target)
            finish = target and target["hull"] <= damage
            distance = min(arena.dist(path[-1], point) for point in goal)
            return (
                overlaps(path),
                prefer and path[-1] not in goal,
                not finish,
                distance if role == "Scout" else 0,
                target is None,
                distance,
                target["hull"] if target else 0,
                len(order.path),
                label,
            )

        return min(choices, key=priority)

    for tank, choices in menus.items():
        if tank not in labels:
            labels[tank] = select(tank, choices)
            reserved.append(route(tank, labels[tank]))
    return labels


def public_events(record, side, contacts):
    lines = []
    ids = {k for k in record["orders"] if rules.team_of(k) == side}
    for ev in record["events"]:
        kind, who, target = ev["kind"], ev.get("tank_id"), ev.get("target")
        if who in ids and kind == "shot" and target in contacts:
            detail = (
                f"hit for {ev['amount']}"
                if ev["reason"] == "hit"
                else ev["reason"].replace("_", " ")
            )
            lines.append(f"{who} → {target} · {detail}")
        elif who in ids and kind == "stop":
            lines.append(f"{who} stopped · {ev['reason'].replace('_', ' ')}")
        elif kind in ("support", "capacitor") and target in ids:
            lines.append(f"{target} gained {ev['amount']} pressure from {kind}")
        elif kind == "score":
            lines.append(f"{ev['team'].title()} scored on the opposing relay")
        elif kind == "contested":
            lines.append(f"A defender denied {ev['team'].title()} a point")
    # A knockout removes a contact from the next view. Confirm the team's
    # result without publishing any vanished unit's identity or final cell.
    disabled = sum(e["kind"] == "destroyed" and e["tank_id"] not in ids for e in record["events"])
    if disabled:
        lines.insert(0, f"Squad disabled {disabled} opponent" + ("s" if disabled != 1 else ""))
    for k in sorted(ids):
        old = record["before"]["tanks"][k]["hull"]
        new = record["after"]["tanks"][k]["hull"]
        if old != new:
            lines.append(f"{k} lost {old - new} hull" + (" · disabled" if not new else ""))
    return lines


class Match:
    def __init__(self, draw, side, kit, policy="mobile"):
        if not isinstance(policy, str) or policy not in PILOTS:
            raise ValueError("Choose a listed pilot")
        self.policy = policy
        if kit not in draw["teams"][side]["kits"]:
            raise ValueError("Choose one available kit")
        self.side = side
        self.draw = draw
        self.kits = {side: kit, other(side): draw["teams"][other(side)]["kits"][0]}
        self.token = secrets.token_urlsafe(20)
        self.board, self.state = arena.opening(draw, self.kits)
        self.rounds = []
        self.finished_from = None
        self.restore = None
        self.prepared = arena.prepare(self.state, self.draw, self.kits, None)

    def suggest(self, number, orders):
        if self.state.winner or type(number) is not int or number != self.state.number:
            raise ValueError("This turn is closed. Refresh to resume.")
        if not isinstance(orders, dict):
            raise ValueError("Expected a set of ally orders")
        _, views, menus = self.prepared
        return scripted(
            self.state,
            self.draw,
            self.side,
            views[self.side],
            menus[self.side],
            policy=self.policy,
            orders=orders,
        )

    def play_out(self):
        while not self.state.winner:
            number = self.state.number
            self.lock(number, self.suggest(number, {}))

    def finish(self, number, orders):
        """Only an exact retry of a finish request may refer to a closed turn."""
        if type(number) is not int:
            raise ValueError("Expected a turn number")
        if self.state.winner or number != self.state.number:
            if self.finished_from == (number, orders):
                return
            raise ValueError("This turn is closed. Refresh to resume.")
        self.lock(number, orders)
        self.play_out()
        self.finished_from = (number, dict(orders))

    def branch(self, turn):
        """Replay the human's sealed prefix against the same deterministic rival."""
        if not self.state.winner or type(turn) is not int or not 1 <= turn <= len(self.rounds):
            raise ValueError("Pick a turn in a finished replay")
        child = Match(self.draw, self.side, self.kits[self.side], self.policy)
        for record in self.rounds[: turn - 1]:
            choices = {k: v for k, v in record["choices"].items() if rules.team_of(k) == self.side}
            child.lock(record["turn"], choices)
            if child.rounds[-1] != record:
                raise ValueError("Replay diverged before the selected turn")
        child.restore = {
            k: v
            for k, v in self.rounds[turn - 1]["choices"].items()
            if rules.team_of(k) == self.side
        }
        return child

    def lock(self, number, orders):
        if (
            type(number) is not int
            or not isinstance(orders, dict)
            or any(type(v) is not str for v in orders.values())
        ):
            raise ValueError("Choose one listed order for every active unit")
        if self.rounds and number == self.rounds[-1]["turn"]:
            # A lost response can be retried without resolving the same turn twice.
            last = self.rounds[-1]
            if orders == {
                k: v for k, v in last["choices"].items() if rules.team_of(k) == self.side
            }:
                return
            raise ValueError("That turn was already played. Refresh to resume.")
        if self.state.winner or number != self.state.number:
            raise ValueError("This turn is closed. Refresh to resume.")
        rival = other(self.side)
        _, views, menus = self.prepared
        foe = scripted(self.state, self.draw, rival, views[rival], menus[rival], policy=self.policy)
        nxt, record = arena.advance(
            self.state,
            self.draw,
            self.kits,
            self.prepared,
            {self.side: orders, rival: foe},
        )
        upcoming = None if nxt.winner else arena.prepare(nxt, self.draw, self.kits, record)
        self.restore = None
        self.rounds.append(record)
        self.state = nxt
        self.prepared = upcoming

    def payload(self):
        state, side = self.state, self.side
        base = dict(
            id=self.token,
            policy=self.policy,
            allowSwaps=state.tuning.allow_swaps,
            releaseTurn=PILOTS[self.policy]["releaseTurn"],
            draw=offer(self.draw, side),
            kit=self.kits[side],
            board={k: self.board[k] for k in ("size", "walls", "east", "west", "enemyRelays")},
            turn=state.number,
            scores=dict(state.scores),
            winner=state.winner,
            last=[],
        )
        if state.winner:
            base.update(kits=self.kits, reason=state.reason, rounds=self.rounds)
            return base
        if self.restore is not None:
            base["restore"] = self.restore
        hidden, views, menus = self.prepared
        if self.rounds:
            base["last"] = public_events(self.rounds[-1], side, views[side]["contacts"])
        actions = {}
        allies = {}
        for tank, labels in menus[side].items():
            allies[tank] = state.tanks[tank].model_dump(mode="json") | {"cloaked": tank in hidden}
            actions[tank] = {
                label: dict(
                    path=order.path,
                    target=order.target,
                    cost=rules.order_cost(state, tank, order),
                )
                for label, order in labels.items()
            }
        base.update(
            own=allies,
            sight=views[side],
            actions=actions,
            suggested=self.suggest(state.number, {}),
        )
        return base


class Games:
    def __init__(self):
        self.games = OrderedDict()
        self.mutex = threading.Lock()

    def store(self, game):
        self.games[game.token] = game
        if len(self.games) > 64:
            self.games.popitem(last=False)
        return game.payload()

    def handle(self, url, data):
        if type(data) is not dict:
            raise ValueError("Expected a match request")
        with self.mutex:
            if url == "/api/draw":
                draw, side = draw_for(data)
                # Preview the actual deployment, withholding the opponent's positions.
                board, _ = arena.opening(draw, dict.fromkeys(SIDES, CFG["kits"][0]))
                preview = {k: board[k] for k in ("size", "walls", "east", "west")}
                preview["starts"] = {
                    k: cell for k, cell in board["starts"].items() if rules.team_of(k) == side
                }
                return offer(draw, side) | {"preview": preview}
            if url in ("/api/start", "/api/watch"):
                draw, side = draw_for(data)
                game = Match(draw, side, data["kit"], data.get("policy", "mobile"))
                if url == "/api/watch":
                    game.play_out()
                return self.store(game)
            if url in ("/api/lock", "/api/current", "/api/suggest", "/api/branch", "/api/finish"):
                token = data["id"]
                if type(token) is not str or token not in self.games:
                    raise ValueError("This local match has expired")
                game = self.games[token]
                self.games.move_to_end(token)
                if url == "/api/branch":
                    return self.store(game.branch(data["turn"]))
                if url == "/api/suggest":
                    return {"suggested": game.suggest(data["turn"], data["orders"])}
                if url == "/api/lock":
                    game.lock(data["turn"], data["orders"])
                elif url == "/api/finish":
                    game.finish(data["turn"], data["orders"])
                return game.payload()
            raise ValueError("Unknown command")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200, mime="application/json"):
        raw = data if isinstance(data, bytes) else json.dumps(data, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.split("?", 1)[0] in ("/", "/index.html"):
            self.reply(presentation.client(PAGE).encode(), mime="text/html")
        else:
            self.reply({"error": "Unknown page"}, 404)

    def do_POST(self):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        if (
            self.headers.get("Host") != origin[7:]
            or self.headers.get("Origin", origin) != origin
            or self.headers.get_content_type() != "application/json"
        ):
            self.reply({"error": "Open the local game address"}, 403)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16384:
                raise ValueError("Invalid request size")
            obj = json.loads(self.rfile.read(size))
            data = self.server.games.handle(self.path, obj)
        except (
            KeyError,
            TypeError,
            UnicodeError,
            json.JSONDecodeError,
            RecursionError,
        ):
            self.reply({"error": "Incomplete game request"}, 400)
        except ValueError as exc:
            self.reply({"error": str(exc)}, 400)
        else:
            self.reply(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.games = Games()
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
