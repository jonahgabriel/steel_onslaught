from ledger import CFG, enc, load


def decide(lock, history):
    return (
        "Personal Steel Onslaught playtest. No tools or external "
        "information. Output only a JSON object mapping your one living "
        "unit ID to one exact listed order, no other text. Previous "
        "observations can be stale.\n"
        + lock.prompt
        + "\nEarlier team information, in chronological order unless requested by ID:\n"
        + enc(history)
    )


def cases(arch, site):
    locks, _ = load(arch, site)
    return [
        next(lock for lock in locks if [lock.game["draw"]["id"], lock.turn, lock.side] == target)
        for target in CFG["liveCases"]
    ]
