"""Publish a complete offline replay, with the same observer rules for both pilots."""

import argparse
import json
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

from build_view import build_case, write_json
from scenario import run_demo
from search_rules import Json, model_prompt

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.pilots import LUNA_MODEL, PilotError, request_luna_json


def luna_choices(observation: Json) -> dict[str, str]:
    prompt, schema = model_prompt(observation)
    print(f"Round {observation['round']} · {observation['seat']} squad choosing", flush=True)
    answer = json.loads(request_luna_json(prompt, schema, None))
    if not isinstance(answer, dict) or not all(isinstance(v, str) for v in answer.values()):
        raise ValueError("Luna returned an invalid squad order")
    return answer


def build(output: Path, *, size: int, sight: int | None, luna: bool, round_limit: int = 24) -> None:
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
        if luna:
            match_id = f"luna-{uuid4().hex}"
            case = run_demo(
                size,
                sight,
                choose_order=luna_choices,
                pilot_name=LUNA_MODEL,
                match_id=match_id,
                round_limit=round_limit,
            )
        else:
            case = run_demo(size, sight, round_limit=round_limit)
        build_case(case, site, play_url="./play.html")
        write_json(site / "case.json", case)
        site.replace(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="Run two deterministic scripted squads")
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
    parser.add_argument("--output", type=Path, required=True, help="New or empty site directory")
    args = parser.parse_args()
    try:
        sight = None if args.sight == "open" else int(args.sight)
        build(
            args.output, size=args.size, sight=sight, luna=args.luna, round_limit=args.round_limit
        )
    except (OSError, ValueError, PilotError) as error:
        sys.exit(str(error))
    print(f"Replay ready in {args.output}")


if __name__ == "__main__":
    main()
