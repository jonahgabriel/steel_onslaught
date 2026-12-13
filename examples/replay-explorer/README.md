# Squad replay explorer

Open a node to see what led to it. A round starts with an observation shared by both pilots. The referee waits for an accepted order from every living tank. Follow a lock into the resolution, then pick a move, blocked route, shot, hull loss, relay contest or result to highlight it on the board. Each round links to the opening observation of the next one.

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
