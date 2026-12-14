"""Serve the search arena locally and play the red squad against its scripted opponent."""

from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import secrets
import threading
import webbrowser
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from ruleset import SearchRuleset, resolve
from scenario import choose, replay_case
from search_rules import legal_orders, observe, select_orders

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow import OrderCommand, SquadWorkflow
from steel_onslaught.v2.squad_workflow.models import REWIND_CARRIER

type Json = dict[str, Any]


class RequestError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class HumanMatch:
    def __init__(
        self,
        size: int,
        sight: int | None,
        round_limit: int,
        rewind_window: int = 0,
        *,
        profile: SearchRuleset | None = None,
    ) -> None:
        self.id = secrets.token_hex(12)
        self.profile = profile or SearchRuleset(
            size=size, sight=sight, round_limit=round_limit, rewind_window_rounds=rewind_window
        )
        self.sight = self.profile.sight
        self.initial = self.profile.initial_state()
        self.state = self.initial
        self.rewind_window = self.profile.rewind_window_rounds
        self.workflow = SquadWorkflow.create(
            self.id, self.initial, rewind_window_rounds=self.rewind_window
        )
        self.openings: dict[int, tuple[Json, Json]] = {}
        self.branch: str | None = None
        self.rewind_request: Json | None = None
        self.red = observe(self.initial, "red", self.sight)
        self.blue = observe(self.initial, "blue", self.sight)
        self.decisions: dict[int, dict[str, str]] = {}
        self.replay: Json | None = None
        self.lock = threading.Lock()

    def player_view(self) -> Json:
        finished = self.state.winner is not None
        result = {
            "id": self.id,
            "round": self.state.number,
            "finished": finished,
            "ruleset": self.profile.document(),
            "rulesetSha256": self.profile.fingerprint(),
            "winner": self.state.winner,
            "reason": self.state.reason,
            "scores": dict(self.state.scores),
            "observation": None if finished else self.red,
            "options": {} if finished else {k: list(v) for k, v in legal_orders(self.red).items()},
        }
        if self.rewind_window:
            result["undo"] = self.undo_view()
        if self.branch:
            result["branch"] = self.branch
        if finished:
            result["replay"] = f"/api/matches/{self.id}/replay"
        return result

    def undo_view(self) -> Json:
        available = []
        if self.branch is None:
            for number in sorted(self.openings)[-self.rewind_window :]:
                red = self.openings[number][0]
                original = self.decisions[number].get(REWIND_CARRIER)
                if original is None:
                    continue
                options = [key for key in legal_orders(red)[REWIND_CARRIER] if key != original]
                if options:
                    available.append(
                        {
                            "round": number,
                            "original": original,
                            "options": options,
                            "own": red["own"],
                            "contacts": red["contacts"],
                            "routes": red["routes"][REWIND_CARRIER],
                        }
                    )
        return {
            "window": self.rewind_window,
            "tank": REWIND_CARRIER,
            "spent": self.branch is not None,
            "head": self.workflow.view()["rewindHead"],
            "board": self.red["board"],
            "sight": self.sight,
            "available": available,
        }

    def rewind(self, body: Json) -> Json:
        if (
            set(body) != {"round", "choice", "head"}
            or type(body["round"]) is not int
            or not isinstance(body["head"], str)
            or not isinstance(body["choice"], str)
        ):
            raise RequestError(400, "Supply the checkpoint, current head, and a replacement order.")
        if self.rewind_request is not None and self.rewind_request == body:
            return self.player_view()
        number = body["round"]
        if self.branch is not None or not self.rewind_window or number not in self.openings:
            raise RequestError(409, "UNDO is unavailable for that checkpoint.")
        red, blue = self.openings[number]
        menu = legal_orders(red).get(REWIND_CARRIER, {})
        order = menu.get(body["choice"])
        if order is None or body["choice"] == self.decisions[number].get(REWIND_CARRIER):
            raise RequestError(400, "Choose a different legal order for the equipped tank.")
        try:
            revised = self.workflow.redo(number, order, body["head"])
        except ValueError as exc:
            raise RequestError(409, str(exc)) from exc
        choices = {**self.decisions[number], REWIND_CARRIER: body["choice"]}
        self._advance(revised, number, choices, red, blue)
        self.branch = revised.view()["rewind"]["event"]["event_id"]
        self.rewind_request = dict(body)
        self.openings.clear()
        self.decisions = {n: d for n, d in self.decisions.items() if n <= number}
        return self.player_view()

    def submit(self, body: Json) -> Json:
        number, choices = body.get("round"), body.get("choices")
        if body.get("branch") != self.branch:
            raise RequestError(409, "These orders belong to another timeline.")
        if (
            set(body) != ({"round", "choices", "branch"} if self.branch else {"round", "choices"})
            or type(number) is not int
            or not isinstance(choices, dict)
            or not all(isinstance(label, str) for label in choices.values())
        ):
            raise RequestError(400, "Supply the round and one choice for each living tank.")
        if self.decisions.get(number) == choices:
            return self.player_view()
        if self.state.winner is not None or number != self.state.number:
            raise RequestError(409, "This round has already closed or is not current.")
        try:
            orders = select_orders(self.red, choices)
        except ValueError as exc:
            raise RequestError(400, "Choose an available order for each living tank.") from exc
        orders.update(select_orders(self.blue, choose(self.blue)))
        # Resolve on a private journal. A failed compute or admission must leave the
        # human's previous round intact and retryable.
        next_workflow = SquadWorkflow.restore(self.workflow.dump_journal())
        observation_id = next_workflow.view()["observation_id"]
        for tank in self.state.living:
            receipt = next_workflow.submit(
                OrderCommand(
                    match_id=self.id,
                    round=number,
                    tank_id=tank,
                    command_id=f"{self.branch or self.id}-{number}-{tank}",
                    observation_id=observation_id,
                    order=orders[tank],
                )
            )
            if receipt.status != "accepted":
                raise RuntimeError("The squad workflow could not commit this round.")
        self._advance(next_workflow, number, choices, self.red, self.blue)
        return self.player_view()

    def _advance(
        self,
        next_workflow: SquadWorkflow,
        number: int,
        choices: dict[str, str],
        red_opening: Json,
        blue_opening: Json,
    ) -> None:
        view = next_workflow.view()
        next_state = rules.State.model_validate(view["current"])
        if next_state.winner is None:
            red = observe(next_state, "red", self.sight, red_opening)
            blue = observe(next_state, "blue", self.sight, blue_opening)
            self.red, self.blue = red, blue
            self.replay = None
        else:
            self.replay = replay_case(
                self.id,
                self.sight,
                {
                    "id": self.id,
                    "initial": self.initial.model_dump(mode="json"),
                    "mirrored": self.initial.mirrored,
                    "gridSize": self.initial.size,
                    "loadouts": {k: t.loadout for k, t in self.initial.tanks.items()},
                    "rounds": view["rounds"],
                    **({"rewindWindowRounds": self.rewind_window} if self.rewind_window else {}),
                    **({"rewind": view["rewind"]} if "rewind" in view else {}),
                    "winner": next_state.winner,
                    "reason": next_state.reason,
                },
                pilots={"red": "human", "blue": "scripted"},
                profile=self.profile,
            )
        self.workflow, self.state = next_workflow, next_state
        self.decisions[number] = dict(choices)
        if self.rewind_window and self.branch is None:
            self.openings[number] = red_opening, blue_opening
            self.openings.pop(number - self.rewind_window, None)


class ArenaServer(ThreadingHTTPServer):
    def __init__(self, site: Path, port: int) -> None:
        self.site = site.resolve(strict=True)
        if not self.site.is_dir():
            raise ValueError("The site must be a built arena directory.")
        self.sessions: dict[str, dict[str, HumanMatch]] = {}
        self.lock = threading.Lock()
        super().__init__(("127.0.0.1", port), ArenaHandler)
        self.cookie_name = f"steel_search_{self.server_port}"


class ArenaHandler(BaseHTTPRequestHandler):
    server: ArenaServer
    timeout = 10.0

    def _send(self, status: int, data: bytes, mime: str, cookie: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if cookie is not None:
            self.send_header(
                "Set-Cookie",
                f"{self.server.cookie_name}={cookie}; Path=/api/; HttpOnly; SameSite=Strict",
            )
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, status: int, obj: Json, cookie: str | None = None) -> None:
        self._send(
            status, json.dumps(obj, separators=(",", ":")).encode(), "application/json", cookie
        )

    def _body(self) -> Json:
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415, "Send an application/json body.")
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdecimal() or len(length) > 5:
            raise RequestError(400, "Send a bounded JSON object.")
        if int(length) > 32768:
            raise RequestError(413, "The request is too large.")
        try:
            value = json.loads(self.rfile.read(int(length)))
        except (ValueError, RecursionError) as exc:
            raise RequestError(400, "Send a JSON object.") from exc
        if not isinstance(value, dict):
            raise RequestError(400, "Send a JSON object.")
        return value

    def _owner(self) -> str:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            return ""
        owner = cookie.get(self.server.cookie_name)
        return owner.value if owner else ""

    def _create(self) -> None:
        body = self._body()
        if set(body) - {"size", "sight", "roundLimit", "rewindWindowRounds", "ruleset"}:
            raise RequestError(400, "Unknown match setting.")
        patch = body.get("ruleset", {})
        if not isinstance(patch, dict):
            raise RequestError(400, "Expected a ruleset object.")
        if "sight" in body and body["sight"] is None:
            raise RequestError(400, "Set sight to null inside a ruleset for open sight.")
        keys = {
            "size": "size",
            "roundLimit": "round_limit",
            "rewindWindowRounds": "rewind_window_rounds",
            "sight": "sight",
        }
        try:
            profile = resolve(
                {target: body[key] for key, target in keys.items() if key in body}, patch
            )
        except ValueError as exc:
            raise RequestError(400, str(exc)) from exc
        match = HumanMatch(
            profile.size,
            profile.sight,
            profile.round_limit,
            profile.rewind_window_rounds,
            profile=profile,
        )
        owner = self._owner()
        with self.server.lock:
            if owner not in self.server.sessions:
                owner = secrets.token_urlsafe(32)
                self.server.sessions[owner] = {}
            self.server.sessions[owner][match.id] = match
        self._json(201, match.player_view(), owner)

    def _match(self, match_id: str, action: str) -> None:
        with self.server.lock:
            match = self.server.sessions.get(self._owner(), {}).get(match_id)
        if match is None:
            raise RequestError(404, "Unknown match in this browser session.")
        body = self._body() if self.command == "POST" else {}
        with match.lock:
            if action == "orders" and self.command == "POST":
                value = match.submit(body)
            elif action == "rewind" and self.command == "POST":
                value = match.rewind(body)
            elif action == "" and self.command == "GET":
                value = match.player_view()
            elif action == "replay" and self.command == "GET":
                if match.replay is None:
                    raise RequestError(409, "The replay unlocks when the match ends.")
                value = match.replay
            else:
                raise RequestError(404, "Unknown match endpoint.")
        self._json(200, value)

    def _dispatch(self) -> None:
        host = self.headers.get("Host", "")
        if host not in {
            f"localhost:{self.server.server_port}",
            f"127.0.0.1:{self.server.server_port}",
        }:
            raise RequestError(403, "Use the local arena address.")
        if (
            self.command == "POST"
            and self.headers.get("Origin", f"http://{host}") != f"http://{host}"
        ):
            raise RequestError(403, "Use this arena's origin to play.")
        path = urlsplit(self.path).path
        parts = path.strip("/").split("/")
        if parts == ["api", "status"] and self.command == "GET":
            self._json(200, {"human": True})
        elif parts == ["api", "ruleset"] and self.command == "GET":
            self._json(200, SearchRuleset().document())
        elif parts == ["api", "matches"] and self.command == "POST":
            self._create()
        elif parts[:2] == ["api", "matches"] and len(parts) in (3, 4):
            self._match(parts[2], parts[3] if len(parts) == 4 else "")
        elif parts[0] == "api" or self.command not in ("GET", "HEAD"):
            raise RequestError(404, "Unknown endpoint.")
        else:
            page = (self.server.site / (unquote(path).lstrip("/") or "search.html")).resolve()
            if not page.is_relative_to(self.server.site) or not page.is_file():
                raise RequestError(404, "Page not found.")
            self._send(
                200,
                page.read_bytes(),
                mimetypes.guess_type(page.name)[0] or "application/octet-stream",
            )

    def do_GET(self) -> None:
        try:
            self._dispatch()
        except RequestError as exc:
            self._json(exc.status, {"error": str(exc)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            logging.getLogger(__name__).exception("Local search arena request failed")
            self._json(500, {"error": "Could not complete this game request. Please retry."})

    do_POST = do_GET  # noqa: N815
    do_HEAD = do_GET  # noqa: N815

    def log_message(self, format: str, *args: Any) -> None:
        pass


def make_server(site: Path, port: int = 0) -> ArenaServer:
    return ArenaServer(site, port)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--site", type=Path, required=True, help="Built search arena site directory"
    )
    parser.add_argument("--port", type=int, default=8788, help="Local port, or 0 for a free port")
    parser.add_argument("--open", action="store_true", help="Open the human game in a browser")
    args = parser.parse_args()
    with make_server(args.site, args.port) as server:
        url = f"http://127.0.0.1:{server.server_port}/play.html"
        print(f"Play the search arena at {url}", flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
