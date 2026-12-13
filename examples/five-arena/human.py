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
from draft import CFG, SIDES, other, shop, spec

from steel_onslaught.v2 import squad_rules as rules

PAGE = Path(__file__).with_name("human.in")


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
    )


def scripted(state, draw, side, public, menus):
    """Lock from the same visible choices the human gets. Opposing orders are sealed."""
    home = rules.enemy_relay(state, other(side) + "-1")
    away = rules.enemy_relay(state, side + "-1")
    claimed = set()
    labels = {}

    def select(tank, choices):
        role = arena.unit(draw, tank)["role"]
        start = state.tanks[tank].position
        goal = home if role == "Keeper" else away

        def priority(label):
            order = choices[label]
            end = order.path[-1] if order.path else start
            target = public["contacts"].get(order.target)
            damage = rules.weapon_for(state.tanks[tank].loadout, state.tuning).damage
            finish = target and target["hull"] <= damage
            distance = min(arena.dist(end, point) for point in goal)
            return (
                end in claimed,
                end not in goal and (start in goal or role == "Keeper"),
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
        label = select(tank, choices)
        order = choices[label]
        claimed.add(order.path[-1] if order.path else state.tanks[tank].position)
        labels[tank] = label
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
    def __init__(self, draw, side, kit):
        if kit not in draw["teams"][side]["kits"]:
            raise ValueError("Choose one available kit")
        self.side = side
        self.draw = draw
        self.kits = {side: kit, other(side): draw["teams"][other(side)]["kits"][0]}
        self.token = secrets.token_urlsafe(20)
        self.board, self.state = arena.opening(draw, self.kits)
        self.rounds = []
        self.prepared = arena.prepare(self.state, self.draw, self.kits, None)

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
        foe = scripted(self.state, self.draw, rival, views[rival], menus[rival])
        nxt, record = arena.advance(
            self.state,
            self.draw,
            self.kits,
            self.prepared,
            {self.side: orders, rival: foe},
        )
        upcoming = None if nxt.winner else arena.prepare(nxt, self.draw, self.kits, record)
        self.rounds.append(record)
        self.state = nxt
        self.prepared = upcoming

    def payload(self):
        state, side = self.state, self.side
        base = dict(
            id=self.token,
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
            suggested=scripted(state, self.draw, side, views[side], menus[side]),
        )
        return base


class Games:
    def __init__(self):
        self.games = OrderedDict()
        self.mutex = threading.Lock()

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
            if url == "/api/start":
                draw, side = draw_for(data)
                game = Match(draw, side, data["kit"])
                self.games[game.token] = game
                if len(self.games) > 64:
                    self.games.popitem(last=False)
            elif url in ("/api/lock", "/api/current"):
                token = data["id"]
                if type(token) is not str or token not in self.games:
                    raise ValueError("This local match has expired")
                game = self.games[token]
                self.games.move_to_end(token)
                if url == "/api/lock":
                    game.lock(data["turn"], data["orders"])
            else:
                raise ValueError("Unknown command")
            return game.payload()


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
            self.reply(PAGE.read_bytes(), mime="text/html")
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
