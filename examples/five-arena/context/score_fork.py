"""One simultaneous re-lock, then optional paired scripted continuations."""

import arena
from draft import SIDES, other


def _hull(state, side):
    return sum(t.hull for k, t in state.tanks.items() if arena.rules.team_of(k) == side)


def _step(before, after, side):
    rival = other(side)
    own = after.scores[side] - before.scores[side]
    theirs = after.scores[rival] - before.scores[rival]
    taken = _hull(before, side) - _hull(after, side)
    dealt = _hull(before, rival) - _hull(after, rival)
    return dict(
        own_points=own,
        enemy_points=theirs,
        score_swing=own - theirs,
        damage_dealt=dealt,
        damage_taken=taken,
        hull_swing=dealt - taken,
        winner=after.winner,
        reason=after.reason,
    )


def _finish(state, frame, draw, kits, side):
    from human import scripted

    while state.winner is None:
        prepared = arena.prepare(state, draw, kits, frame)
        _, views, menus = prepared
        locks = {s: scripted(state, draw, s, views[s], menus[s]) for s in SIDES}
        state, frame = arena.advance(state, draw, kits, prepared, locks)
    rival = other(side)
    return dict(
        winner=state.winner,
        reason=state.reason,
        turn=frame["turn"],
        side_score=state.scores[side],
        enemy_score=state.scores[rival],
        hull_margin=_hull(state, side) - _hull(state, rival),
        result={side: "win", rival: "loss", "draw": "draw"}[state.winner],
    )


def evaluate(game, turn, side, answers, *, rollout=True):
    """Evaluate a complete side lock. Positive swings favor the evaluated side.

    Rebuild the archived turn before changing anything. Only the opponent's
    simultaneous lock is fixed. Both continuations use fresh scripted orders.
    """
    frames = game["rounds"]
    if side not in SIDES or type(turn) is not int or not 1 <= turn <= len(frames):
        raise ValueError("Invalid fork side or turn")
    previous = frames[turn - 2] if turn > 1 else None
    frame = frames[turn - 1]
    start = previous["after"] if previous is not None else game["initial"]
    state = arena.rules.State.model_validate(start)
    if state.number != turn or frame["before"] != start:
        raise ValueError("Broken chain at fork")
    draw, kits = game["draw"], game["kits"]
    prepared = arena.prepare(state, draw, kits, previous)
    locks = {
        s: {k: v for k, v in frame["choices"].items() if arena.rules.team_of(k) == s} for s in SIDES
    }
    recorded = arena.advance(state, draw, kits, prepared, locks)
    if recorded[1] != {k: v for k, v in frame.items() if k != "calls"}:
        raise ValueError("Archived turn differs from replay")
    candidate = arena.advance(state, draw, kits, prepared, locks | {side: answers})
    result = dict(
        recorded=_step(state, recorded[0], side),
        candidate=_step(state, candidate[0], side),
        changed_units=sorted(k for k, label in answers.items() if label != locks[side][k]),
    )
    if rollout:
        baseline = _finish(*recorded, draw, kits, side)
        result["rollout"] = dict(
            policy="human.scripted",
            recorded=baseline,
            candidate=_finish(*candidate, draw, kits, side)
            if result["changed_units"]
            else baseline.copy(),
        )
    return result
