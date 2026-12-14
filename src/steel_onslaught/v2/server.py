"""Local operator gateway and background dispatch for Switchyard Relay."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlsplit
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError

from steel_onslaught.match.composition import build_event_factory
from steel_onslaught.v2 import rules
from steel_onslaught.v2.pilots import (
    PilotedOrder,
    PilotError,
    luna_available,
    luna_order,
    scripted_order,
)
from steel_onslaught.v2.squad_rules import MAX_SIZE, MIN_SIZE, GuildOverlay, guild_preset
from steel_onslaught.v2.store import MatchStore

Pilot = Callable[[int, rules.State, str], rules.Order | PilotedOrder]
_LOG = logging.getLogger(__name__)
_ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
    "/squad-grid": ("squad-grid.html", "text/html"),
    "/squad-replay": ("squad-grid.html", "text/html"),
    "/api/squad-replay": ("freight-exchange-luna-control.json", "application/json"),
    "/squad-grid.js": ("squad-grid.js", "text/javascript"),
    "/squad-grid.css": ("squad-grid.css", "text/css"),
    "/squad-flow.js": ("squad-flow.js", "text/javascript"),
    "/squad-flow.css": ("squad-flow.css", "text/css"),
}
_SEATS: tuple[Literal["red", "blue"], ...] = ("red", "blue")


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Create(_Request):
    matchup: rules.Matchup = "standard"
    arena: rules.Arena = "switchyard"
    opening: rules.Seat = "red"
    cards: rules.Cards = "none"
    mode: Literal["human", "luna"]


class _Draft(rules.Order):
    round: StrictInt = Field(ge=1, le=rules.ROUND_LIMIT)

    def order(self) -> rules.Order:
        return rules.Order(path=self.path, action=self.action)


class _Lock(_Draft):
    command_id: str = Field(alias="commandId", min_length=1, max_length=128)


class _Snapshot(BaseModel):
    mode: Literal["human", "luna"]
    status: str
    round: int
    current: rules.State
    ready: dict[str, bool]


class _RequestError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


def _grid_options(query: str) -> tuple[int, GuildOverlay | None, GuildOverlay | None]:
    message = (
        f"Supply one integer size between {MIN_SIZE} and {MAX_SIZE}, "
        "with optional redGuild and blueGuild."
    )
    try:
        params = parse_qsl(query, keep_blank_values=True, strict_parsing=True, max_num_fields=3)
    except ValueError as exc:
        raise _RequestError(HTTPStatus.BAD_REQUEST, message) from exc
    options = dict(params)
    if len(params) != len(options) or options.keys() - {"size", "redGuild", "blueGuild"}:
        raise _RequestError(HTTPStatus.BAD_REQUEST, message)
    value = options.get("size", "")
    if not (
        len(value) == 2
        and value.isascii()
        and value.isdecimal()
        and MIN_SIZE <= int(value) <= MAX_SIZE
    ):
        raise _RequestError(HTTPStatus.BAD_REQUEST, message)
    try:
        red = guild_preset(options.get("redGuild", "neutral"))
        blue = guild_preset(options.get("blueGuild", "neutral"))
    except ValueError as exc:
        raise _RequestError(
            HTTPStatus.BAD_REQUEST, "Select a known guild preset for each team."
        ) from exc
    return int(value), red, blue


@lru_cache(maxsize=8)
def _grid_replay(size: int, red: GuildOverlay | None, blue: GuildOverlay | None) -> bytes:
    from steel_onslaught.v2.squad_experiment import scripted_grid_battle

    battle = scripted_grid_battle(size, red_guild=red, blue_guild=blue)
    public = {key: battle[key] for key in ("board", "initial", "rounds", "winner", "reason")}
    if red is not None or blue is not None:
        public["guilds"] = battle["guilds"]
        public["effectiveStats"] = battle["effectiveStats"]
    return json.dumps(public, separators=(",", ":")).encode()


class Game:
    """Dispatch only missing pilot locks. The store owns all game transitions."""

    def __init__(
        self, store: MatchStore, pilot: Pilot, available: Callable[[], bool], delay: float
    ) -> None:
        self.store = store
        self.pilot = pilot
        self.available = available
        self.delay = delay
        self.token = secrets.token_urlsafe(32)
        self._guard = threading.RLock()
        self._stopped = threading.Event()
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="relay-pilot")
        self._pending: set[tuple[str, int, str]] = set()

    def recover(self) -> None:
        for match in self.store.list_matches():
            if match["status"] == "playing":
                self._schedule(str(match["id"]))

    def create(
        self,
        mode: Literal["human", "luna"],
        matchup: rules.Matchup = "standard",
        arena: rules.Arena = "switchyard",
        opening: rules.Seat = "red",
        cards: rules.Cards = "none",
    ) -> dict[str, object]:
        if mode == "luna" and not self.available():
            raise _RequestError(
                HTTPStatus.SERVICE_UNAVAILABLE, "Sign in to Codex to start Luna pilots."
            )
        match_id = self.store.create(mode, matchup, arena, opening, cards)
        self._schedule(match_id)
        return self.view(match_id)

    def view(self, match_id: str) -> dict[str, object]:
        view = self.store.view(match_id)
        number = view["round"]
        board = view["board"]
        cycle, interval = board["goalCycle"], board["goalInterval"]
        view["phaseGoals"] = cycle[((number - 1) // interval) % len(cycle)]
        view["nextGoals"] = cycle[(number // interval) % len(cycle)]
        view["options"] = []
        if view["status"] == "playing" and view["mode"] == "human" and not view["ready"]["red"]:
            view["options"] = rules.options(
                number, rules.State.model_validate(view["current"]), "red"
            )
        return view

    def _schedule(self, match_id: str) -> None:
        with self._guard:
            if self._stopped.is_set():
                return
            view = self.store.view(match_id)
            if view["status"] != "playing" or view["pilotError"]:
                return
            snap = _Snapshot.model_validate(view)
            for seat in _SEATS:
                key = (match_id, snap.round, seat)
                if (
                    snap.ready[seat]
                    or (snap.mode == "human" and seat == "red")
                    or key in self._pending
                ):
                    continue
                self._pending.add(key)
                self._pool.submit(self._run_pilot, key, snap)

    def _run_pilot(self, key: tuple[str, int, str], snap: _Snapshot) -> None:
        match_id, number, seat = key
        try:
            if self._stopped.wait(self.delay if snap.mode == "luna" else 0):
                return
            # A queue can outlive the match that originally requested the work.
            with self._guard:
                if self.store.view(match_id)["status"] != "playing":
                    return
            pilot = self.pilot if snap.mode == "luna" else scripted_order
            selection = pilot(number, snap.current, seat)
            if isinstance(selection, PilotedOrder):
                order, intent = selection.order, selection.intent
            else:
                order, intent = selection, None
            with self._guard:
                current = _Snapshot.model_validate(self.store.view(match_id))
                if self._stopped.is_set() or current.status != "playing" or current.round != number:
                    return
                cmd = uuid5(NAMESPACE_URL, f"steel-onslaught/v2/{match_id}/{number}/{seat}")
                self.store.lock(match_id, seat, number, str(cmd), order, pilot_intent=intent)
        except Exception as exc:
            message = (
                str(exc) if isinstance(exc, PilotError) else "Pilot order failed. Retry this round."
            )
            _LOG.warning("%s pilot failed in round %s (%s)", seat, number, type(exc).__name__)
            with self._guard:
                self.store.set_pilot_error(match_id, number, message)
        finally:
            with self._guard:
                self._pending.discard(key)
                self._schedule(match_id)

    def human_order(self, match_id: str, request: _Lock) -> dict[str, object]:
        with self._guard:
            snap = _Snapshot.model_validate(self.store.view(match_id))
            if snap.mode != "human":
                raise _RequestError(HTTPStatus.FORBIDDEN, "Both seats belong to Luna.")
            # Let the durable authority return the original receipt even after resolution.
            receipt = self.store.lock(
                match_id, "red", request.round, request.command_id, request.order()
            )
            self._schedule(match_id)
            return receipt

    def preview(self, match_id: str, draft: _Draft) -> dict[str, object]:
        snap = _Snapshot.model_validate(self.store.view(match_id))
        if snap.mode != "human":
            raise _RequestError(HTTPStatus.FORBIDDEN, "The watcher has no planning seat.")
        if snap.status != "playing" or snap.round != draft.round or snap.ready["red"]:
            raise _RequestError(HTTPStatus.CONFLICT, "This planning round has closed.")
        return rules.preview(snap.round, snap.current, "red", draft.order())

    def control(self, match_id: str, action: str) -> dict[str, object]:
        with self._guard:
            if action == "abort":
                self.store.abort(match_id)
            else:
                self.store.clear_pilot_error(match_id)
            self._schedule(match_id)
            return self.view(match_id)

    def close(self) -> None:
        self._stopped.set()
        self._pool.shutdown(wait=True, cancel_futures=True)


class GameAlreadyRunningError(OSError):
    """Another process owns this save directory's SQLite lease."""


def _save_identity(data_dir: Path) -> bytes:
    # Distinguish other local games if a stale advertised port has been reused.
    # Device/inode survive symlink aliases. No path or session token leaves the server.
    stat = data_dir.stat()
    return hashlib.sha256(f"steel-v2:{stat.st_dev}:{stat.st_ino}".encode()).hexdigest().encode()


def running_game_port(data_dir: Path) -> int | None:
    """Probe the lease owner's advertised local port, allowing for concurrent startup."""
    expected = _save_identity(data_dir)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            with (data_dir / "operator.port").open("rb") as marker:
                raw = marker.read(6)
            if raw.isdigit() and len(raw) <= 5 and 0 < (port := int(raw)) < 65536:
                connection = HTTPConnection("127.0.0.1", port, timeout=0.3)
                try:
                    connection.request("GET", "/api/health")
                    response = connection.getresponse()
                    if response.status == 200 and response.read(65) == expected:
                        return port
                finally:
                    connection.close()
        except (HTTPException, OSError):
            pass
        time.sleep(0.05)
    return None


class GameServer(ThreadingHTTPServer):
    def __init__(self, port: int, game: Game, lease: sqlite3.Connection, data_dir: Path) -> None:
        self.save_identity = _save_identity(data_dir)
        self.lease = lease
        self.game = game
        super().__init__(("127.0.0.1", port), _Handler)

    def server_close(self) -> None:
        super().server_close()
        self.game.close()
        self.lease.close()


class _Handler(BaseHTTPRequestHandler):
    server: GameServer
    timeout = 10.0

    def log_message(self, format: str, *args: object) -> None:
        _LOG.debug(format, *args)

    def _reply(self, status: HTTPStatus, data: bytes, mime: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status: HTTPStatus, value: object) -> None:
        self._reply(status, json.dumps(value, separators=(",", ":")).encode(), "application/json")

    def _check_host(self) -> None:
        host = self.headers.get("Host", "")
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if host not in allowed or self.headers.get("Origin") not in (None, f"http://{host}"):
            raise _RequestError(HTTPStatus.FORBIDDEN, "Open the game at its local launch address.")

    def _body(self) -> object:
        if not secrets.compare_digest(
            self.headers.get("X-SO-Token", "").encode(), self.server.game.token.encode()
        ):
            raise _RequestError(HTTPStatus.FORBIDDEN, "Reload the game to renew the local session.")
        if self.headers.get_content_type() != "application/json":
            raise _RequestError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Expected JSON.")
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 8192:
            raise _RequestError(HTTPStatus.BAD_REQUEST, "Expected a small JSON object.")
        return json.loads(self.rfile.read(length))

    def _dispatch(self, post: bool) -> None:
        self._check_host()
        resource = urlsplit(self.path)
        path = resource.path
        game = self.server.game
        if not post and path in _ASSETS:
            name, mime = _ASSETS[path]
            data = files("steel_onslaught.v2").joinpath("web", name).read_bytes()
            self._reply(HTTPStatus.OK, data, mime)
            return
        if not post and path == "/api/squad-grid":
            self._reply(
                HTTPStatus.OK, _grid_replay(*_grid_options(resource.query)), "application/json"
            )
            return
        if not post and path == "/api/health":
            self._reply(HTTPStatus.OK, self.server.save_identity, "text/plain")
            return
        body = self._body() if post else None
        if path == "/api/bootstrap" and not post:
            value: object = {"token": game.token, "lunaAvailable": game.available()}
        elif path == "/api/matches":
            value = (
                game.create(
                    (request := _Create.model_validate(body)).mode,
                    request.matchup,
                    request.arena,
                    request.opening,
                    request.cards,
                )
                if post
                else {"matches": game.store.list_matches()}
            )
        else:
            parts = path.strip("/").split("/")
            if parts[:2] != ["api", "matches"] or len(parts) not in (3, 4):
                raise _RequestError(HTTPStatus.NOT_FOUND, "No such game resource.")
            match_id = parts[2]
            if not post and len(parts) == 3:
                value = game.view(match_id)
            elif post and len(parts) == 4 and parts[3] == "order":
                value = game.human_order(match_id, _Lock.model_validate(body))
            elif post and len(parts) == 4 and parts[3] == "preview":
                value = game.preview(match_id, _Draft.model_validate(body))
            elif post and len(parts) == 4 and parts[3] in ("retry", "abort"):
                _Request.model_validate(body)
                value = game.control(match_id, parts[3])
            else:
                raise _RequestError(HTTPStatus.NOT_FOUND, "No such game resource.")
        self._json(HTTPStatus.OK, value)

    def _serve(self, post: bool) -> None:
        try:
            self._dispatch(post)
        except _RequestError as exc:
            self._json(exc.status, {"error": str(exc)})
        except ValidationError as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": exc.errors()[0]["msg"]})
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON."})
        except KeyError:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Match not found."})
        except ValueError as exc:
            self._json(HTTPStatus.CONFLICT, {"error": str(exc)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            _LOG.exception("Local game request failed")
            self._json(
                HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Could not complete this game request."}
            )

    def do_GET(self) -> None:
        self._serve(post=False)

    def do_POST(self) -> None:
        self._serve(post=True)


def make_server(
    data_dir: Path,
    port: int = 0,
    *,
    luna_pilot: Pilot = luna_order,
    has_luna: Callable[[], bool] = luna_available,
    round_delay: float = 1.8,
) -> GameServer:
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    # An OS-released SQLite lock prevents two launchers dispatching the same pilot.
    lease = sqlite3.connect(data_dir / "operator.lock", timeout=0, check_same_thread=False)
    try:
        lease.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError as exc:
        lease.close()
        if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
            raise GameAlreadyRunningError(
                "Another game server is using this save directory."
            ) from exc
        raise
    try:
        store = MatchStore(data_dir / "relay.sqlite3", event_factory=build_event_factory())
        game = Game(store, luna_pilot, has_luna, round_delay)
        server = GameServer(port, game, lease, data_dir)
    except BaseException:
        lease.close()
        raise
    try:
        game.recover()
        # A stale port alone grants no ownership; the next launcher first tries the lease.
        marker = data_dir / "operator.port"
        marker.unlink(missing_ok=True)
        descriptor = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w", encoding="ascii") as output:
            output.write(str(server.server_port))
    except BaseException:
        server.server_close()
        raise
    return server
