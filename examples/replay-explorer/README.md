# Squad replay explorer

[Watch three complete games in the browser](https://jonahgabriel.github.io/steel_onslaught/).
Use **Play match** to follow the action through the final result. Select one
event and choose **Explore full chain** for the detailed view below.

## Build the public site

From the repository root, choose a new output directory and run

```sh
uv run --frozen python examples/replay-explorer/build_public.py --output build/public-replays
uv run --frozen python -m http.server 8775 --bind 127.0.0.1 --directory build/public-replays
```

Open [the local preview](http://127.0.0.1:8775/). This builder accepts only
the shipped Luna recording and the two bundled scripted games. It checks
their pinned digests, resolves the orders through the workflow and verifies
each round before writing the site. It exports only the board, initial state,
rounds, winner and reason plus the derived event graph and site metadata.
Reconstructed locks are labelled separately from recorded events.

The Pages branch `codex/steel-public-demo` serves only the contents of its
`docs/` directory. Publish the complete output of `build_public.py` there,
including `.nojekyll`. Keep custom case exports private. They can contain
pilot receipts and briefing material.

## Explore a workflow locally

Open a node to see what led to it. A round starts with an observation shared by both pilots. The referee waits for an accepted order from every living tank. Follow a lock into the resolution, then pick a move, blocked route, shot, hull loss, relay contest or result to highlight it on the board. Each round links to the opening observation of the next one.

For a guided replay, use the **Event flow** link beside a match to start at the
orders for its first scoring round. Matches without a relay point open at round
one. Use **Play flow** to watch one round or the panel arrows to step through
simultaneous events. Select **Workflow** to inspect the underlying records or
**Events** to isolate one unit’s move. The board’s own playback controls follow
the entire match. [Compare two openings, one cell apart](../../docs/event-flow.md).

Run the built-in match from the repository root. The two scripted pilots play the match locally.

```sh
uv run --frozen python examples/replay-explorer/build_site.py --demo --output build/replay-demo
uv run --frozen python -m http.server 8775 --bind 127.0.0.1 --directory build/replay-demo
```

Open [the replay list](http://127.0.0.1:8775/) and choose the match. In **Workflow**, expand either squad’s orders, then select **Round 1 resolved** to see all four required locks. Select an event and expand its upstream or downstream connections with the disclosure buttons. **Link to selection** keeps the match, round and selection in the URL. The **Events** tab has a movement filter. **Match graphs** shows end-of-round hull and relay scores.

## Use a local battle recording

Point the builder at a completed JSON case from a [squad lab run](../squad-lab/README.md). Repeat `--case` to show multiple matches together. Use a new or empty output directory. The generated site includes a copy of every imported case.

```sh
uv run --frozen python examples/replay-explorer/build_site.py \
  --case "runs/my-experiment/cases/<case-id>.json" --output build/my-replays
uv run --frozen python -m http.server 8775 --bind 127.0.0.1 --directory build/my-replays
```

The builder checks the recorded result digest and replays the archived orders through `SquadWorkflow`. Each resolved round must match the recording. Pilot receipt data, optional briefing questions, selected public excerpts and referee events come from the case. Order-lock and resolution IDs are reconstructed by the workflow. Relationship labels identify required locks, recorded input and output, and dependencies derived from game rules. Model-backed seats show their saved planning receipts. Scripted seats show the deterministic policy. Opening a replay uses only the output directory.

## Compare encounters across seasons

Build the offline rematch demo and open its match list.

```sh
uv run --frozen python examples/replay-explorer/build_site.py --rematch-demo --output build/rematches
uv run --frozen python -m http.server 8775 --bind 127.0.0.1 --directory build/rematches
```

Choose **Compare rematches**. These two demonstration seasons use scripted pilots. Rook and Ivy swap starting sides. Rook changes its first tank from a brawler to a sniper for its return game. Select Rook and choose **First changed order**. Its openings line up after rotating the board. In round two its brawler advances four squares and holds fire, while its new sniper advances two and attacks Ivy’s first tank. Follow either order into the original replay. The conditions table shows which recorded differences in the build, board, rules and briefing accompany the orders.

For your own games, provide the completed case files and a JSON manifest identifying each competitor across its encounters. At least one pair must have met twice. Use the case file’s `case_id` as the game ID and keep each competitor’s identity stable across seat or build changes.

```json
{
  "version": 1,
  "matches": [
    {"game": "<first-case-id>", "season": "Spring", "red": "rook", "blue": "ivy"},
    {"game": "<return-case-id>", "season": "Summer", "red": "ivy", "blue": "rook"}
  ]
}
```

```sh
uv run --frozen python examples/replay-explorer/build_site.py \
  --case first.json --case return.json \
  --rematch-manifest competitors.json --output build/meetings
```

The manifest supplies league identities and season labels. Recordings supply the actual pilots, tank builds, orders, outcomes, and available briefing evidence. Entries follow manifest order, including fixtures played in parallel.
