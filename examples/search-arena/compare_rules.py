"""Replay the same recorded orders under successive layers of match configuration."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from ruleset import SearchRuleset, read_overlay, resolve
from scenario import replay_case
from search_rules import legal_orders, observe

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow import OrderCommand, SquadWorkflow
from steel_onslaught.v2.squad_workflow.models import REWIND_CARRIER
from steel_onslaught.v2.transfer_runner import _digest

type Json = dict[str, Any]


def recorded_profile(case: Json) -> SearchRuleset:
    result = case["result"]
    if case["version"] != "search-arena-case.v1" or _digest(result) != case["resultSha256"]:
        raise ValueError("Expected an intact full match case.")
    start = rules.State.model_validate(result["initial"])
    if "ruleset" in result:
        config = SearchRuleset.model_validate(result["ruleset"])
        if config.fingerprint() != result.get("rulesetSha256"):
            raise ValueError("Ruleset fingerprint mismatch.")
    else:
        config = SearchRuleset.from_opening(
            start, result["sight"], result.get("rewindWindowRounds", 0)
        )
    if config.initial_state() != start or config.sight != result["sight"]:
        raise ValueError("Ruleset does not reproduce the recorded opening.")
    return config


def simulate(
    result: Json,
    config: SearchRuleset,
    *,
    verify: bool = False,
    write_case: Path | None = None,
) -> Json:
    initial = config.initial_state()
    match_id = result["id"]
    variant_id = match_id + "-" + config.fingerprint()[:12] if write_case else match_id
    workflow = SquadWorkflow.create(
        variant_id, initial, rewind_window_rounds=config.rewind_window_rounds
    )
    frames = result["rounds"]
    fork = result.get("rewind")
    cutoff = fork["event"]["payload"]["round"] - 1 if fork else 0
    # "redo" revisits an earlier checkpoint after the entire original suffix has played.
    commands = (
        [("lock", r) for r in frames[:cutoff] + fork["discarded"]]
        + [("redo", frames[cutoff])]
        + [("lock", r) for r in frames[cutoff + 1 :]]
        if fork
        else [("lock", r) for r in frames]
    )
    first = None
    initial_tanks = initial.model_dump(mode="json")["tanks"]
    if initial_tanks != result["initial"]["tanks"]:
        first = {"round": 0, "change": "deployment"}
    history: dict[int, dict[str, Json]] = {}
    divergence = None
    for kind, row in commands:
        view = workflow.view()
        n = row["number"]
        orders = {k: rules.Order.model_validate(v) for k, v in row["orders"].items()}
        if kind == "redo":
            if not config.rewind_window_rounds:
                divergence = {"round": n, "reason": "rewind disabled"}
                break
            original_menu = legal_orders(history[n][rules.team_of(REWIND_CARRIER)]).get(
                REWIND_CARRIER, {}
            )
            if orders[REWIND_CARRIER] not in original_menu.values():
                divergence = {
                    "round": n,
                    "tank": REWIND_CARRIER,
                    "reason": "revised order unavailable at checkpoint",
                }
                break
            try:
                workflow = workflow.redo(n, orders[REWIND_CARRIER], view["rewindHead"])
            except ValueError as exc:
                divergence = {"round": n, "reason": str(exc)}
                break
            history = {key: v for key, v in history.items() if key <= n}
        else:
            if view["result"]:
                break
            state = rules.State.model_validate(view["current"])
            if state.number != n or set(state.living) != set(orders):
                divergence = {"round": n, "reason": "living roster or round differs"}
                break
            history[n] = {}
            for seat in rules.TEAMS:
                obs = observe(state, seat, config.sight, history.get(n - 1, {}).get(seat))
                history[n][seat] = obs
                for tank, menu in legal_orders(obs).items():
                    if orders[tank] not in menu.values():
                        divergence = {"round": n, "tank": tank, "reason": "order unavailable"}
                        break
                if divergence:
                    break
            if divergence:
                break
            for tank, order in orders.items():
                receipt = workflow.submit(
                    OrderCommand(
                        match_id=variant_id,
                        round=n,
                        tank_id=tank,
                        command_id=f"{view['observation_id']}-{tank}",
                        observation_id=view["observation_id"],
                        order=order,
                    )
                )
                if receipt.status != "accepted":
                    raise ValueError(f"Referee rejected a legal menu order: {receipt.reason}")
        actual = workflow.view()["rounds"][-1]
        if verify and actual != row:
            raise ValueError(f"Baseline failed to reproduce round {n}.")
        if not first and (
            actual["events"] != row["events"]
            or any(
                actual["state"][k] != row["state"][k]
                for k in ("tanks", "scores", "winner", "reason")
            )
        ):
            first = {
                "round": n,
                "change": "resolution",
                "recordedScores": row["state"]["scores"],
                "variantScores": actual["state"]["scores"],
                "recordedEvents": row["events"],
                "variantEvents": actual["events"],
                "tanks": {
                    t: {"recorded": old, "variant": actual["state"]["tanks"][t]}
                    for t, old in row["state"]["tanks"].items()
                    if old != actual["state"]["tanks"][t]
                },
            }
    end = workflow.view()
    state = end["current"]
    if verify and (divergence or end["rounds"] != frames or state["winner"] != result["winner"]):
        raise ValueError(f"Baseline did not reproduce the recorded match: {divergence}")
    if verify and fork and end["rewind"]["discarded"] != fork["discarded"]:
        raise ValueError("Baseline did not reproduce the original rewind branch.")
    if write_case is not None and state["winner"] and divergence is None:
        variant = replay_case(
            variant_id,
            config.sight,
            {
                "id": variant_id,
                "initial": initial.model_dump(mode="json"),
                "mirrored": config.mirrored,
                "gridSize": config.size,
                "loadouts": dict(config.roster),
                "sourceMatch": match_id,
                **(
                    {"rewindWindowRounds": config.rewind_window_rounds}
                    if config.rewind_window_rounds
                    else {}
                ),
                "rounds": end["rounds"],
                "reason": state["reason"],
                "winner": state["winner"],
                **({"rewind": end["rewind"]} if "rewind" in end else {}),
            },
            pilots=dict.fromkeys(rules.TEAMS, "recorded orders"),
            profile=config,
        )
        with write_case.open("x", encoding="utf-8") as out:
            json.dump(variant, out, separators=(",", ":"))
    return {
        "rulesetSha256": config.fingerprint(),
        "ruleset": config.document(),
        "status": "order_unavailable"
        if divergence
        else "finished"
        if end["result"]
        else "orders_exhausted",
        "rounds": len(end["rounds"]),
        "winner": state["winner"],
        "reason": state["reason"],
        "scores": state["scores"],
        "firstDifference": first or divergence,
        "unavailable": divergence,
        "roundsSha256": _digest(end["rounds"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument(
        "--ruleset",
        action="append",
        required=True,
        type=Path,
        help="JSON overlay; repeat to compose layers in order",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--write-case", type=Path, help="New file for a finished variant replay")
    args = parser.parse_args()
    case = json.loads(args.case.read_bytes())
    original = recorded_profile(case)
    variant = resolve(original.document(), *(read_overlay(path) for path in args.ruleset))
    report = {
        "source": case["result"]["id"],
        "baseline": simulate(case["result"], original, verify=True),
        "variant": simulate(case["result"], variant, write_case=args.write_case),
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
