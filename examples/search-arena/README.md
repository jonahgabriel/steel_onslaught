# Freight Exchange search arena

Play the red squad against a scripted opponent on a 48 × 48 board. Both sides start with the map and their own positions. An opponent appears when either surviving ally has a clear line of sight within eight cells, counting horizontal and vertical steps. A wall can break contact. A last-seen marker shows where a tank was spotted and on which round. Orders can target only contacts visible when the round begins.

From the repository root, build a scripted replay and start the local server.

```sh
uv run --frozen python examples/search-arena/build_site.py --demo --output build/search-arena
uv run --frozen python examples/search-arena/serve.py --site build/search-arena --port 8788
```

Open the viewer and select **Play a match** to command your two tanks. Lock both orders each round. Each surviving squad can earn one point per round by occupying its opponent’s relay while it is undefended. Three points or elimination ends the match. The Long Search preset gives both squads 24 rounds. At the limit, relay points decide the winner, followed by remaining hull. The replay lets you switch between a squad’s knowledge when it chose its orders and the referee’s view of what happened. [Open the local arena](http://127.0.0.1:8788/)

To play a fresh Luna-vs-Luna match, run this command with a signed-in Codex CLI. Both pilots receive independent observations and select from the same legal orders as the human. After the final round, serve the new output directory to watch the match.

```sh
uv run --frozen python examples/search-arena/build_site.py --luna --output build/search-luna
uv run --frozen python examples/search-arena/serve.py --site build/search-luna --port 8789
```

Choose a new or empty output directory for each build. Pass `--size 20` through `--size 64` to change the grid. Pass `--sight N` to set a positive sensor radius, or `--sight open` to grant both squads full information. The default matchup pairs Red Courier +2 (sniper and brawler) and Blue Foundry +2 (two snipers). Pass `--round-limit 12` to reproduce the original short trial, or choose 12 rounds when starting a human match. The standard Freight Exchange game uses 12 rounds.

Each built site includes `case.json` with the complete planning observations and round records. A human match stays in the running server’s memory. Select **Save replay JSON** after the final round to keep a copy, then rebuild a viewer for it at any time.

```sh
uv run --frozen python examples/search-arena/build_view.py --case saved-match.json --out build/saved-replay
uv run --frozen python -m http.server 8790 --bind 127.0.0.1 --directory build/saved-replay
```

### Let a pilot revise its successor’s prompt

After a Luna match, use its complete `case.json` as the predecessor. This example asks Red’s pilot model to write one short tactics instruction and gives it to Blue in a fresh match.

```sh
uv run --frozen python examples/search-arena/build_site.py --luna \
  --inherit-from build/search-luna/case.json --mentor-seat red --recipient-seat blue \
  --output build/search-successor
```

The author receives its original seat’s observations and decisions and the public match result in a fresh Luna call. The recipient receives the instruction with each order request. The referee still enforces legal orders. Open the successor replay to read **Pilot handoff**. Its `case.json` includes the exact instruction, author model, seats, predecessor ID and result digest. To play the original prompt again, run `--luna` without a predecessor.

### Run the pilots with ONEX delegation

The arena can send both squads’ order requests to the installed ONEX product. Each request carries only the acting squad’s observation and its current legal-order schema. To use a configured local ONEX model, run:

```sh
uv run --frozen python examples/search-arena/build_site.py --onex \
  --onex-cli "$(command -v onex)" --output build/search-onex
```

Add `--onex-lane <declared-lane>` to dispatch through the deployed orchestrator. Automated arena games are marked as synthetic traffic and respect lane admission. A refusal ends the run and leaves its native ONEX receipt available. The published `case.json` lists the actual model, backend, run ID and correlation ID for each accepted turn. `--onex-state <directory>` can select a private receipt store outside the published site.

Add `--inherit-from <finished-case.json>` and the mentor and recipient seats to delegate the post-match author call too. This handoff requires the author to be served by the same model recorded for the predecessor seat.

### Try a one-shot rewind

In **Play a match**, set **UNDO window** before starting. Red’s second tank carries one charge.
The match creation contract accepts `rewindWindowRounds` from zero (off, the default) to the
round limit. For example, with a value of two, after round five the eligible openings are rounds
four and five. The carrier must have been alive at the chosen opening. It can redo a fatal turn.

Choose an opening and a different legal order. The squad journal records a `rewind_spent` event
linking the old head and the chosen checkpoint. The other tanks keep their original orders for
that round. The squads plan later rounds again using the revised board and contact histories.
The charge stays spent across journal restore. After the match, **UNDO replay** compares the
original and revised outcomes, including any rounds removed from the active timeline.

### Change a rule and replay the same orders

Open **Match rules** in the play screen, paste a JSON object, then choose **New match**.
For example, `{"tuning":{"brawler":{"maximum":4}}}` lets the brawler reach one cell farther.
**Save current rules** exports the full contract. Completed replays carry the same
contract and its SHA-256 fingerprint. Inspect or download it from **Match rules** in the replay.

Use repeated `--ruleset` flags to layer JSON files. Later files can change one nested
field while inheriting the rest. Arrays replace the whole previous array. An empty
`guilds` object clears both guilds. Unknown fields and impossible settings fail at launch.

```sh
uv run --frozen python examples/search-arena/build_site.py --demo --size 20 --round-limit 12 \
  --ruleset examples/search-arena/rulesets/forward-relays.json --output build/forward-relays
uv run --frozen python examples/search-arena/compare_rules.py \
  --case build/forward-relays/case.json --ruleset examples/search-arena/rulesets/longer-brawler.json \
  --output build/range-comparison.json --write-case build/range-variant.json
```

The comparison first reproduces the recorded outcome, including any discarded UNDO rounds.
It then submits the same orders under the changed rules and reports the first changed round,
events and tank state. If an order becomes unavailable or the recording runs out of orders,
the report identifies where the comparison stopped. Completed variants can be opened with
`build_view.py --case build/range-variant.json --out build/range-view`.

For a new balance rule, declare its default and bounds in the rules contract, use its resolved
value in the referee and pilot menu, and add a round that demonstrates its effect plus a
rejected configuration or order. Match experiments can vary these settings independently of
pilot choices or change several together.
