"""Publish a complete offline replay, with the same observer rules for both pilots."""

import argparse
import json
import sys
import tempfile
from functools import partial
from pathlib import Path
from uuid import uuid4

from build_view import build_case, write_json
from handoff import author_handoff
from onex_pilot import OnexPilot
from ruleset import SearchRuleset, read_overlay, resolve
from scenario import run_demo
from search_rules import Json, model_prompt

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.pilots import LUNA_MODEL, PilotError, request_luna_json
from steel_onslaught.v2.transfer_runner import _digest


def model_choices(
    observation: Json, *, handoff: Json | None = None, onex: OnexPilot | None = None
) -> dict[str, str]:
    instruction = (
        handoff["instruction"]
        if handoff and handoff["recipientSeat"] == observation["seat"]
        else None
    )
    prompt, schema = model_prompt(observation, instruction=instruction)
    print(f"Round {observation['round']} · {observation['seat']} squad choosing", flush=True)
    raw = (
        onex.complete(prompt, schema, observation["seat"], observation["round"])
        if onex
        else request_luna_json(prompt, schema, None)
    )
    answer = json.loads(raw)
    if not isinstance(answer, dict) or not all(isinstance(v, str) for v in answer.values()):
        raise ValueError("Pilot returned an invalid squad order")
    return answer


def build(
    output: Path,
    *,
    size: int,
    sight: int | None,
    luna: bool,
    round_limit: int = 24,
    inherit_from: Path | None = None,
    mentor_seat: rules.Team | None = None,
    recipient_seat: rules.Team | None = None,
    onex: OnexPilot | None = None,
    profile: SearchRuleset | None = None,
) -> None:
    profile = profile or SearchRuleset(size=size, sight=sight, round_limit=round_limit)
    size, sight, round_limit = profile.size, profile.sight, profile.round_limit
    if inherit_from is None and (mentor_seat or recipient_seat):
        raise ValueError("Seat selection requires --inherit-from")
    if inherit_from is not None and not (luna or onex):
        raise ValueError("A prompt handoff requires --luna or --onex")
    if onex and onex.state_root.is_relative_to(output.resolve()):
        raise ValueError("Store private ONEX receipts outside the published site")
    rules.validate_grid_size(size)
    if round_limit not in (12, 24):
        raise ValueError("Round limit must be 12 or 24")
    if sight is not None and (type(sight) is not int or not 1 <= sight <= 2 * (size - 1)):
        raise ValueError(f"Sight must be between 1 and {2 * (size - 1)}, or open")
    if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        raise ValueError(f"Choose a new or empty output directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        site = Path(scratch) / "site"
        handoff = None
        if inherit_from is not None:
            mentor = mentor_seat or "red"
            handoff = author_handoff(
                json.loads(inherit_from.read_bytes()), mentor, recipient_seat or mentor, onex=onex
            )
        if luna or onex:
            match_id = f"{'onex' if onex else 'luna'}-{uuid4().hex}"
            case = run_demo(
                size,
                sight,
                choose_order=partial(model_choices, handoff=handoff, onex=onex),
                pilot_name="ONEX" if onex else LUNA_MODEL,
                match_id=match_id,
                profile=profile,
                round_limit=round_limit,
            )
        else:
            case = run_demo(size, sight, round_limit=round_limit, profile=profile)
        if handoff is not None:
            case["result"]["handoff"] = handoff
        if onex is not None:
            case["result"]["delegations"] = onex.calls
            for team in rules.TEAMS:
                models = dict.fromkeys(
                    c["model"] for c in onex.calls if c["seat"] == team and c["round"] is not None
                )
                case["result"]["pilots"][team] = " / ".join(models)
        if onex or handoff is not None:
            case["resultSha256"] = _digest(case["result"])
        build_case(case, site, play_url="./play.html")
        write_json(site / "case.json", case)
        site.replace(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="Run two deterministic scripted squads")
    mode.add_argument(
        "--onex", action="store_true", help="Delegate both squads' orders through ONEX"
    )
    parser.add_argument(
        "--onex-lane", help="Use the named deployed Kafka lane instead of in-process delegation"
    )
    parser.add_argument(
        "--onex-state",
        type=Path,
        help="ONEX receipt directory (uses the ONEX state root by default)",
    )
    mode.add_argument(
        "--luna", action="store_true", help="Run a new match with two signed-in Luna pilots"
    )
    parser.add_argument("--size", type=int, default=48, help="Square board width, 20 to 64 cells")
    parser.add_argument("--sight", default="8", help="Team sight radius in cells, or open")
    parser.add_argument(
        "--round-limit",
        type=int,
        choices=(12, 24),
        default=24,
        help="Long Search allows 24 rounds. Select 12 for the original trial",
    )
    parser.add_argument(
        "--ruleset",
        type=Path,
        action="append",
        default=[],
        help="Apply a JSON ruleset overlay; later files take precedence",
    )
    parser.add_argument("--inherit-from", type=Path, help="Finished search case for a Luna mentor")
    parser.add_argument(
        "--mentor-seat", choices=("red", "blue"), help="Predecessor seat (default red)"
    )
    parser.add_argument(
        "--recipient-seat", choices=("red", "blue"), help="Successor seat (defaults to mentor seat)"
    )
    parser.add_argument("--output", type=Path, required=True, help="New or empty site directory")
    parser.add_argument("--onex-cli", help="Executable for the installed ONEX delegation CLI")
    args = parser.parse_args()
    if (args.onex_lane or args.onex_state or args.onex_cli) and not args.onex:
        parser.error("ONEX routing options require --onex")
    try:
        sight = None if args.sight == "open" else int(args.sight)
        profile = resolve(
            {"size": args.size, "sight": sight, "round_limit": args.round_limit},
            *(read_overlay(p) for p in args.ruleset),
        )
        build(
            args.output,
            profile=profile,
            size=args.size,
            sight=sight,
            luna=args.luna,
            round_limit=args.round_limit,
            inherit_from=args.inherit_from,
            mentor_seat=args.mentor_seat,
            recipient_seat=args.recipient_seat,
            onex=OnexPilot(args.onex_lane, args.onex_state, args.onex_cli or "onex")
            if args.onex
            else None,
        )
    except (OSError, ValueError, PilotError) as error:
        sys.exit(str(error))
    print(f"Replay ready in {args.output}")


if __name__ == "__main__":
    main()
