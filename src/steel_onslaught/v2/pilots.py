"""Pilots read a frozen planning snapshot and return one order for their own seat."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
from collections import deque
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from .rules import (
    ATTACK_COST,
    GOAL_INTERVAL,
    MAX_STEPS,
    ROUND_LIMIT,
    WEST,
    Action,
    Cell,
    Order,
    State,
    board,
    goals_for,
    options,
    preview,
    validate_order,
    weapon,
)

LUNA_MODEL: Final = "gpt-6-luna"
TERRA_MODEL: Final = "gpt-6.1-terra"
ASTRA_MODEL: Final = "gpt-6.2-astra"
_MODEL_NAMES: Final = {LUNA_MODEL: "Luna", TERRA_MODEL: "Terra", ASTRA_MODEL: "Astra"}
_TIMEOUT_SECONDS: Final = 90
_PUBLIC_STATE_FIELDS: Final = frozenset(
    {
        "opening",
        "cards",
        "redSmoke",
        "blueSmoke",
        "arena",
        "matchup",
        "red",
        "blue",
        "redHull",
        "blueHull",
        "redPressure",
        "bluePressure",
        "redScore",
        "blueScore",
    }
)

_DIRECTIONS: Final = (("N", 0, -1), ("E", 1, 0), ("S", 0, 1), ("W", -1, 0))
_DISABLED_FEATURES: Final = (
    "shell_tool",
    "unified_exec",
    "multi_agent",
    "multi_agent_v2",
    "apps",
    "plugins",
    "browser_use",
    "computer_use",
    "image_generation",
    "view_image",
)


class PilotError(RuntimeError):
    """An order could not be obtained. The caller may pause and offer a retry."""


class PilotIntent(StrEnum):
    """Short public objective chosen by the pilot before orders are revealed."""

    CAPTURE = "Capture the active relay"
    CONTEST = "Contest the active relay"
    SET_UP = "Set up for the next relay"
    ATTACK = "Attack at effective range"
    COVER = "Use cover"
    SURVIVE = "Preserve hull"
    CONSERVE = "Conserve pressure"


@dataclass(frozen=True)
class PilotedOrder:
    order: Order
    intent: PilotIntent


def _scoring_window(number: int) -> tuple[int, int]:
    if not 1 <= number <= ROUND_LIMIT:
        raise ValueError("The pilot requires a round inside the match limit.")
    starts = number - (number - 1) % GOAL_INTERVAL
    return starts, min(starts + GOAL_INTERVAL - 1, ROUND_LIMIT)


def available_intents(number: int) -> tuple[PilotIntent, ...]:
    _, ends = _scoring_window(number)
    return tuple(
        intent for intent in PilotIntent if intent != PilotIntent.SET_UP or ends < ROUND_LIMIT
    )


def luna_available() -> bool:
    return shutil.which("codex") is not None


def _distance(first: Cell, second: Cell) -> int:
    return abs(first[0] - second[0]) + abs(first[1] - second[1])


def scripted_order(number: int, state: State, seat: str) -> Order:
    """An objective pilot that considers cover, affordable shots, and the approaching relay."""
    routes = options(number, state, seat)
    start = state.red if seat == "red" else state.blue
    enemy = state.blue if seat == "red" else state.red
    pressure = state.redPressure if seat == "red" else state.bluePressure
    enemy_pressure = state.bluePressure if seat == "red" else state.redPressure
    hull = state.redHull if seat == "red" else state.blueHull
    enemy_hull = state.blueHull if seat == "red" else state.redHull
    points = state.redScore - state.blueScore if seat == "red" else state.blueScore - state.redScore
    smoke = state.redSmoke if seat == "red" else state.blueSmoke
    gun = weapon(state.matchup, seat)
    rival = weapon(state.matchup, "blue" if seat == "red" else "red")
    goals, next_goals = goals_for(number, state.opening), goals_for(number + 1, state.opening)
    best = Order(path=(), action="Hold")
    high_score = float("-inf")
    for route in routes:
        if route["contested"]:
            continue
        hold = Order.model_validate({"path": route["path"], "action": "Hold"})
        end = hold.path[-1] if hold.path else start
        view = preview(number, state, seat, hold)
        exposed = view["blocker"] is None and rival.reaches(_distance(end, enemy))
        shoot = view["canHit"] is True and len(hold.path) + ATTACK_COST <= pressure
        action: Action = "Attack" if shoot else "Hold"
        score = -3.0 * min(_distance(end, goal) for goal in goals) - len(hold.path) * 0.35
        if end in goals:
            score += 7
        if goals != next_goals:
            score -= 0.8 * min(_distance(end, goal) for goal in next_goals)
        # Smoke protects this route but spends a one-use card and forgoes the shot.
        threatened = exposed and enemy_pressure >= ATTACK_COST
        smoke_score = score - 2.5 if smoke and threatened else float("-inf")
        if shoot:
            score += 5 if enemy_hull > gun.damage else 20
        if threatened:
            if hull <= rival.damage and not (shoot and enemy_hull <= gun.damage and points >= 0):
                score -= 100
            elif not shoot:
                score -= 18
            else:
                score -= 3
        if view["blocker"] is not None and _distance(end, enemy) <= rival.maximum + 1:
            score += 1.5
        if smoke_score > score:
            score, action = smoke_score, "Smoke"
        if score > high_score:
            high_score = score
            best = Order(path=hold.path, action=action)
    return best


def _legal_choices(state: State, seat: str) -> dict[str, Order]:
    """Enumerate exact routes, including alternate paths to a cell and movement through a rival."""
    start = state.red if seat == "red" else state.blue
    pressure = state.redPressure if seat == "red" else state.bluePressure
    smoke = state.redSmoke if seat == "red" else state.blueSmoke
    stationary = Order(path=(), action="Hold")
    validate_order(state, seat, stationary)
    frontier = deque([("", start, stationary)])
    choices: dict[str, Order] = {}
    while frontier:
        steps, end, hold = frontier.popleft()
        route = steps or "STAY"
        choices[f"Hold {route}"] = hold
        if smoke:
            choices[f"Smoke {route}"] = Order(path=hold.path, action="Smoke")
        if len(hold.path) + ATTACK_COST <= pressure:
            choices[f"Attack {route}"] = Order(path=hold.path, action="Attack")
        if len(hold.path) >= min(MAX_STEPS, pressure):
            continue
        for direction, dx, dy in _DIRECTIONS:
            neighbor = (end[0] + dx, end[1] + dy)
            try:
                candidate = Order(path=(*hold.path, neighbor), action="Hold")
                validate_order(state, seat, candidate)
            except ValueError:
                continue
            frontier.append((steps + direction, neighbor, candidate))
    return choices


def _luna_prompt(number: int, state: State, seat: str, choices: dict[str, Order]) -> str:
    destinations = []
    labels = {order: label for label, order in choices.items()}
    smoke = state.redSmoke if seat == "red" else state.blueSmoke
    for route in options(number, state, seat):
        hold = Order.model_validate({"path": route["path"], "action": "Hold"})
        view = preview(number, state, seat, hold)
        destinations.append(
            {
                "end": route["end"],
                "path": route["path"],
                "crossesEnemy": route["contested"],
                "shotIfEnemyStays": view["canHit"],
                "wallIfEnemyStays": view["blocker"],
                "holdChoice": labels[hold],
                "attackChoice": labels.get(Order(path=hold.path, action="Attack")),
                **({"smokeChoice": labels[Order(path=hold.path, action="Smoke")]} if smoke else {}),
            }
        )
    active = goals_for(number, state.opening)
    starts, ends = _scoring_window(number)
    upcoming = None
    if ends < ROUND_LIMIT:
        next_relay = goals_for(ends + 1, state.opening)
        upcoming = {
            "relay": "West" if next_relay == WEST else "East",
            "activatesRound": ends + 1,
            "cells": sorted(next_relay),
        }
    observation = {
        "seat": seat,
        "round": number,
        "state": state.model_dump(include=set(_PUBLIC_STATE_FIELDS), exclude_none=True),
        "board": board(state.matchup, state.arena, state.opening, state.cards),
        "activeGoal": sorted(active),
        "nextRoundGoal": sorted(goals_for(number + 1, state.opening))
        if number < ROUND_LIMIT
        else None,
        "relaySchedule": {
            "activeRelay": "West" if active == WEST else "East",
            "scoresFromRound": starts,
            "scoresThroughRound": ends,
            "scoringRoundsLeftIncludingThisRound": ends - number + 1,
            "upcoming": upcoming,
        },
        "routes": destinations,
    }
    card_rules = (
        "Each seat has one Smoke card for the match; redSmoke and blueSmoke show who still has it. "
        "Smoke takes the action in place of firing and costs no action pressure. After movement "
        "it stops an otherwise valid enemy hit on your final cell this round, then expires. "
        if state.cards == "smoke"
        else ""
    )
    return (
        "Play your own tank in the abstract board game Steel Onslaught. Win the match. "
        "The other pilot is independently choosing this round and both paths move at once. "
        "If tanks swap or collide, movement stops. After movement Attack fires at the enemy's "
        "actual end cell. A wall touching the line between the cells blocks the shot. "
        "If both survive, either seat scores one point for ending inside the active relay "
        "with its rival outside. Both tanks inside contest it and neither scores. "
        "The active window includes its final round. The upcoming relay starts scoring on "
        "the listed activation round if the match lasts that long. "
        f"{card_rules}"
        "Use the board limits, scoring rules and pressure shown. Routes give one suggested "
        "path to each destination and a forecast if the enemy stays still. You may use any "
        "legal simple orthogonal path, including alternate paths to the same destination. "
        "Select one legal order and one brief public objective from the response schema. "
        "The objective states what you intend to achieve with this specific choice. "
        "It will be shown alongside your order once the round resolves. "
        "Each order label gives the action and "
        "the planned route: N lowers y, E increases x, S increases y, W lowers x. "
        "STAY means zero steps. Only use the supplied board state and answer directly.\n"
        + json.dumps(observation, separators=(",", ":"))
    )


def _failure(diagnostic: str, model: str) -> PilotError:
    name = _MODEL_NAMES.get(model, model)
    detail = diagnostic.lower()
    if any(word in detail for word in ("401", "unauthorized", "not logged in", "sign in", "login")):
        return PilotError(f"{name} sign-in failed. Run codex login on the game host, then retry.")
    if any(word in detail for word in ("429", "rate limit", "usage limit", "quota")):
        return PilotError(f"{name} reached its usage limit. Retry when the account has capacity.")
    return PilotError(
        f"{name} could not return an order. Check the host network, Codex CLI version and "
        f"account access to {model}, then retry."
    )


def _confirms_model(diagnostic: str, model: str) -> bool:
    """Read only startup metadata. Prompts and model responses can echo arbitrary text."""
    lines = diagnostic.strip().splitlines()
    if len(lines) == 1:
        return lines[0] == f"model: {model}"
    # A full Codex exec session prints its metadata between two banner separators.
    header: list[str] = []
    inside = False
    for line in lines:
        if line in {"user", "codex", "assistant", "system", "developer"}:
            break
        if line == "--------":
            if inside:
                return header == [model]
            inside = True
        elif inside and line.startswith("model:"):
            header.append(line.removeprefix("model:").strip())
    return False


def _run_codex(
    executable: Path,
    directory: Path,
    prompt: str,
    output_schema: dict[str, object],
    codex_home: Path | None,
    model: str,
) -> str:
    name = _MODEL_NAMES.get(model, model)
    schema = directory / "order.schema.json"
    answer = directory / "order.json"
    schema.write_text(json.dumps(output_schema), encoding="utf-8")
    command = [
        str(executable),
        "--no-daemon",
        "exec",
        "--ignore-user-config",
        "-m",
        model,
        "--ephemeral",
        "-s",
        "read-only",
        "--skip-git-repo-check",
        "--color",
        "never",
        "-c",
        'approval_policy="never"',
        "-c",
        "project_doc_max_bytes=0",
        "-c",
        'web_search="disabled"',
        "-c",
        "features={" + ",".join(f"{feature}=false" for feature in _DISABLED_FEATURES) + "}",
        "--output-schema",
        str(schema),
        "-o",
        str(answer),
        "-",
    ]
    # Start from a clean execution context. The CLI owns the signed-in account;
    # deployments with a separate profile supply its location at the launch boundary.
    environment = {
        "HOME": str(Path.home()),
        "PATH": os.pathsep.join((str(executable.parent), os.defpath)),
        "TMPDIR": str(directory),
    }
    if codex_home is not None:
        environment["CODEX_HOME"] = str(codex_home.expanduser().resolve())
    with subprocess.Popen(
        command,
        cwd=directory,
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=os.name == "posix",
    ) as child:
        try:
            _, diagnostic = child.communicate(prompt, timeout=_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                child.kill()
            child.communicate()
            raise PilotError(f"{name} timed out. Check the host connection and retry.") from None
    if child.returncode:
        raise _failure(diagnostic, model)
    if not _confirms_model(diagnostic, model):
        raise PilotError(f"Codex did not confirm {model}. Check model access and retry.")
    if not answer.is_file() or answer.stat().st_size > 4096:
        raise PilotError(f"{name} returned no usable order. Retry this seat.")
    return answer.read_text(encoding="utf-8", errors="replace")


def request_codex_json(
    prompt: str, schema: dict[str, object], codex_home: Path | None = None, *, model: str
) -> str:
    """Request a structured answer and require Codex to confirm the exact selected model."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,127}", model):
        raise PilotError("A model ID must be a single lowercase model slug.")
    executable = shutil.which("codex")
    if executable is None:
        raise PilotError("Install the Codex CLI on the game host, run codex login, then retry.")
    try:
        with tempfile.TemporaryDirectory(prefix="steel-codex-") as scratch:
            return _run_codex(
                Path(executable).absolute(), Path(scratch), prompt, schema, codex_home, model
            )
    except OSError as exc:
        name = _MODEL_NAMES.get(model, model)
        raise PilotError(
            f"{name} could not run the Codex CLI. Check the installation and retry."
        ) from exc


def request_luna_json(
    prompt: str, output_schema: dict[str, object], codex_home: Path | None
) -> str:
    """Return one structured answer from the signed-in Luna CLI, with no session history."""
    return request_codex_json(prompt, output_schema, codex_home, model=LUNA_MODEL)


def luna_order(
    number: int, state: State, seat: str, *, codex_home: Path | None = None
) -> PilotedOrder:
    """Make a fresh, independent authenticated request. All retries are explicit."""
    choices = _legal_choices(state, seat)
    intents = available_intents(number)
    prompt = _luna_prompt(number, state, seat, choices)
    output_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "order": {"type": "string", "enum": list(choices)},
            "intent": {"type": "string", "enum": [intent.value for intent in intents]},
        },
        "required": ["order", "intent"],
        "additionalProperties": False,
    }
    response = request_luna_json(prompt, output_schema, codex_home)
    try:
        selection = json.loads(response)
        if not isinstance(selection, dict) or selection.keys() != {"order", "intent"}:
            raise ValueError
        order = choices[selection["order"]]
        intent = PilotIntent(selection["intent"])
        if intent not in intents:
            raise ValueError
        validate_order(state, seat, order)
    except (KeyError, TypeError, ValueError):
        raise PilotError(
            "Luna returned an illegal order or public objective. Retry this seat."
        ) from None
    return PilotedOrder(order, intent)
