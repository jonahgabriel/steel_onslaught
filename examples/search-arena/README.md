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
