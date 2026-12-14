# ![Steel Onslaught](docs/media/steel-onslaught.jpg)

**Steel Onslaught is a steampunk game engine for experiments with AI teams.**
Take command of a clockwork squad, put two pilots in charge, or replay their
orders one event at a time. Change the terrain, swap a loadout or give a pilot
a lesson from an earlier match. Then find the first turn where the games diverge.

**[Watch a complete match in your browser](https://jonahgabriel.github.io/steel_onslaught/)** ·
[Play V2](#play-switchyard-relay-v2) · [Follow a turn](docs/event-flow.md) ·
[Run a 5v5 experiment](examples/five-arena/README.md) · [Explore the event graph](examples/replay-explorer/README.md)

Press **Play match** to watch Luna pilot both squads. Pause on a move to follow
the order that led to it, or [jump to the first hit](https://jonahgabriel.github.io/steel_onslaught/?game=luna&step=29&event=7)
and see why Red 2 lost two hull. **Copy link** shares your selection. All three
recordings play without an account or a model connection.

## What did one square cost Blue?

Both matches start on the same Freight Exchange board. Watch **B1** near the
four gold squares at West. In the first match it gets there in round four.
In the rematch both blue units finish just outside. Red takes a lead that Blue
never recovers.

[![Two scripted replays. Blue reaches West in round four on the left and arrives one round late on the right. The first match ends 3–3 and Red wins the rematch 3–2.](docs/media/one-cell-short.gif)](docs/event-flow.md)

[Open round four](https://jonahgabriel.github.io/steel_onslaught/?game=opening&node=r4%3Astate),
[compare the rematch](https://jonahgabriel.github.io/steel_onslaught/?game=rematch&node=r4%3Astate)
or [read the scores without animation](docs/event-flow.md#one-cell-short).
Both demo matches run locally with scripted pilots. You can reproduce them without a model account.

## Play Switchyard Relay (V2)

On macOS, double-click **Play Steel Onslaught V2.command** in this checkout.
With uv installed, the same launcher command works from the repository root.

```sh
uv run --frozen so v2
```

The launcher opens a local browser window. First launch installs the locked dependencies.
Keep the launcher running while playing or watching.

To try the guide without signing in, choose **Watch 2v2 Luna replay**,
open **Event flow** and press **Play flow**. The panel follows one recorded
round from locked orders to the score. It also works in **2v2 grid trial**.

- **Play a match** puts you in the red tank against the offline blue pilot. Choose a destination or draw up to four steps. The preview assumes Blue holds still. Lock your order to reveal both routes, cover, damage and relay points.
- **Watch Luna vs Luna** starts two fresh, independent pilots using the installed Codex CLI and its signed-in account with access to `gpt-6-luna`. Each pilot sees the board, scoring windows and legal orders, then submits an order and a short public objective. For example, a pilot can submit `{"order":"Smoke STAY","intent":"Capture the active relay"}`. After both orders lock, the round shows each pilot’s declaration alongside the outcome. Older replays contain only the orders and outcomes. Provider delays show as pending orders. A failed pilot can be retried from the match.
- **Match archive** reopens a match by ID. A finished match can be replayed round by round, including its movement, blocked shots and score changes. Saved matches live in `~/.steel-onslaught/v2/`. Use `--data-dir` to select another directory.

The active relay switches sides every two rounds. With the east relay first, East scores in rounds 1–2 and West in rounds 3–4. The map marks the current scoring tiles and shows when the other relay opens. Either tank can score by ending the round alone on the active relay. Three points or a surviving tank after an elimination wins.

### Compare arenas and loadouts

Select **Siding** in the lobby to try an exposed shortcut and a longer route behind cover. The **Brawler** deals three hull damage at distances 1–3. The **Sniper** deals two at distances 4–8. Both spend three pressure per attack. The loadout selector lists Red first and lets you swap sides.

**First relay** selects which side of the arena holds the opening objective. Both tanks can contest it. To compare two openings, keep the arena and loadouts fixed and flip this setting for the second match.

**Smoke** is an optional single-use card for each tank. Plot a route and choose Smoke as the action. After movement, the tank deploys smoke on its final cell for that round’s firing phase. It spends the card even if the opponent holds fire. Movement still costs pressure, and the tank can score on the relay while covered.

In a finished replay, **Blocked shot** jumps to a wall that stopped an attack within the firing tank's range. **Relay denial** jumps to a contested relay entry or a knockout that prevented a point. These buttons appear when the match contains the corresponding event.

To share a single round from a finished match on the same local archive, append `&round=2` to its `#match=…` address. The replay starts at that round and pauses on the result.

## Run the four-tank experiment

Try [Freight Exchange 5v5](examples/five-arena/README.md) for a larger local match
or matched ONEX captain trials with Cloak, Radar and seeded squads.
You can also [compare two rulesets](examples/five-arena/README.md#compare-two-rulesets) and jump to the first turn where their outcomes differ.
See the [5v5 feature list](examples/five-arena/FEATURES.md) for current settings and proposed experiments.

**Freight Exchange** is a 2v2 experiment with square boards from 20 to 64 cells per side. The default is 20 × 20. From the game lobby, **Watch 2v2 Luna replay** plays a recorded 40 × 40 match in which Luna chose the orders for both squads. Playback works offline. Open **2v2 grid trial** from the game lobby to set the size and watch a scripted match round by round. Each tank equips a Brawler or Sniper weapon. Each side has a home relay. A team scores one point for ending a round on the **enemy** relay with no surviving defender inside it. Parking both tanks at home scores zero. Orders resolve simultaneously after every surviving tank has submitted.

For a longer approach, try the **search arena**. Its 48 × 48 board masks opposing tanks behind walls or outside sensor range. Play against a scripted squad or run a fresh Luna-vs-Luna match, then replay what each squad could see when it locked its orders. [Launch the search arena](examples/search-arena/README.md)

Use `--onex` for delegated arena matches and post-match prompt handoffs. Both squads use the installed ONEX router, and the replay identifies the models that actually answered. [Run the pilots with ONEX delegation](examples/search-arena/README.md#run-the-pilots-with-onex-delegation)

The event-chain tests send scripted orders through the local workflow. They exercise the turn without contacting a model.

```sh
uv run --frozen --extra dev pytest -q tests/v2/squad
```

Run the history experiment with scripted pilots and save its report with the following command.

```sh
uv run --frozen so squad-experiment --pilot scripted --output squad-study.json
```

Add `--grid-size 40` to double the width and height of the evaluation board. Cover and starting positions scale with the board. Each relay still occupies four cells, and movement, firing ranges, and the 12-round limit stay fixed. At 40 × 40, an uninterrupted advance reaches the enemy relay in round 8. At sizes 58–64, neither team can reach it before the limit.

The experiment varies when the side making the decisions sees two completed practice battles, one win and one loss. Both practice battles use the original 20 × 20 map. Frozen weapon selections normally require the same board size. For a size-only comparison, pass `--reuse-loadouts FILE --allow-cross-grid-loadouts` to reuse those exact selections on another grid. The four conditions are no history, history during loadout selection, history during order selection, and history during both. Each condition plays from both sides against the same scripted opponent. Use `--pilot luna` to run the signed-in model. Use `--help` for options.

### Try a guild

In the **2v2 grid trial**, choose a guild for either team. A guild changes one weapon class. Every step toward its specialty costs the affected tank one hull. Negative tiers reverse the trade. The standard squad starts at 6 hull per tank, moves up to 4 cells and spends 3 pressure to fire.

| Guild and affected tank | Tier −2 | Neutral | Tier +2 |
| --- | --- | --- | --- |
| Courier Brawler | 2 steps, 8 hull | 4 steps, 6 hull | 6 steps, 4 hull |
| Foundry Sniper | 5 pressure per shot, 8 hull | 3 per shot, 6 hull | 1 per shot, 4 hull |

To run the same rules from YAML, change the integer `tier` in either example file. The allowed values range from −2 to +2. Omit a team's file for a standard squad. Each match records its settings with its opening state.

```sh
uv run --frozen so squad-guild-trial --grid-size 40 \
  --red-overlay contracts_data/v2/squad_guilds/courier.yaml \
  --blue-overlay contracts_data/v2/squad_guilds/foundry.yaml \
  --output guild-match.json
```

Use `--pilot luna` for a fresh match with Luna choosing both squads' orders. The default uses scripted pilots.

To compare all five tiers against neutral squads on 20 × 20 and 40 × 40 boards, run the deterministic sweep. It uses the normal opening plus three focused fixtures for relay travel, close combat and repeated Sniper shots. Each side gets the same opportunity. The report includes the accepted orders and final scores for each case.

```sh
uv run --frozen python scripts/squad_guild_sweep.py --output-dir guild-results
```

### Test what one pilot can learn from another’s games

Squad lab gives a **receiver** a bounded excerpt of a **teacher’s public decisions and outcomes** before the receiver plays a different opening. A control plays the same opening with zero history. The experiment changes the receiver’s prompt. Its model weights stay fixed.

For a quick offline run, use the bundled practice recording. This plays eight scripted matches across two rule configurations, with the receiver on both sides.

```sh
uv run --frozen so squad-lab run examples/squad-lab/offline --output-dir runs/squad-offline --jobs 16
```

To follow a fresh recording from teacher to receiver, prepare a disposable copy of the two evaluation manifests.

```sh
study=$(mktemp -d)
mkdir "$study/corpora"
cp -R examples/squad-lab/offline "$study/offline"
```

Run the practice match, export Red’s recorded orders with their resolved outcomes, then evaluate using that new corpus.

```sh
uv run --frozen so squad-lab run examples/squad-lab/teachers/scripted.yaml --output-dir "$study/teacher"
uv run --frozen so squad-lab corpus --source "$study/teacher"/cases/*.json --seat red \
  --group-id scripted-practice-24 --output "$study/corpora/scripted-practice.json"
uv run --frozen so squad-lab run "$study/offline" --output-dir "$study/evaluation" --jobs 16
```

The scripted pilots follow a fixed policy, so their outcomes provide a reproducibility check. For a model experiment, the examples compare Astra’s and Luna’s practice games with the same Luna receiver, opponent, two seats and 4,096-byte allowance. `context_bytes` caps the UTF-8 bytes of public history delivered only to the receiver on each order request. Whole records must fit, so the actual byte count can be smaller. The board state and legal moves have their own place in the prompt. [Astra and Luna study and local model setup](examples/squad-lab/README.md)

To try another rules setup, drop a YAML manifest with a unique experiment ID into your evaluation directory. Change its board size, roster, guilds or treatment arms. Corpus paths resolve relative to that manifest. Use distinct practice and evaluation openings and group IDs. The runner checks these before dispatch. Use `--jobs 16 --model-jobs 2` to allow sixteen cases at once, with at most two model-backed cases. Set the latter to the number your endpoint can serve concurrently.

Open `$study/evaluation/analysis.json` to compare each treatment with its control on the same seat and repeat. Under `versus_control`, check `complete_pairs` and `unpaired` first, then the win/draw/loss `transitions` and treatment-minus-control changes in relay score and damage. Use `report.json` to find the individual case files. Each contains the orders, referee outcomes and exact historical excerpt. Rerun the same command into the same directory to reuse verified completions and retry unfinished cases. Live models can choose different orders on a fresh run.

## Play the original game

One command. No flags. A person can clone this repo and watch two visibly
different AI pilots fight on the 60x60 board.

```sh
uv run so play
```

That single command:

- serves the packaged **60x60 split-deck** overlay (`tactical_split_v1_qwen`) —
  a red **berserker** (3 movement / 2 weapon cards) versus a blue **sniper**
  (2 movement / 3 weapon cards);
- exposes **every configured model** (Qwen, GLM, OpenRouter, Gemini, plus a
  human seat) in the two pilot dropdowns, sourced from
  `contracts_data/model_catalogs/configured_v1.yaml`;
- starts the React deck at **http://localhost:5173** and writes the deck's
  bootstrap document for it;
- injects provider credentials from `~/.omnibase/.env`
  (`LLM_GLM_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`) — the browser
  roster still decides which model takes each seat.

Then open **http://localhost:5173**, pick a pilot for each side, and press
**START MATCH**. The match does **not** begin until you press it, and the setup
panel disappears once the match starts (it re-arms when the match ends).

Every launch input has a working default, and every one is overridable:

| Flag | Default |
|---|---|
| `--overlay` | `contracts_data/overlays/tactical_split_v1_qwen.yaml` |
| `--catalog-index` | `contracts_data/model_catalogs/configured_v1.yaml` |
| `--session` | `contracts_data/sessions/local_operator.yaml` |
| `--loadout-red` | `contracts_data/loadouts/llm_qwen35_berserker.yaml` |
| `--loadout-blue` | `contracts_data/loadouts/qwen35/sniper_ironclad.yaml` |
| `--seed` | `7` |
| `--port` | `8765` |
| `--bootstrap-output` | `frontend/.steel-onslaught-bootstrap.generated.json` |
| `--frontend / --no-frontend` | `--frontend` (start the Vite deck too) |

`so play-live` is the same launch without auto-starting the deck — use it when
you already run `npm run dev` yourself, or drive the sockets directly.

> **Credentials:** a seat backed by a secret-bearing provider (for example the
> GLM seats) needs its key in `~/.omnibase/.env`. Keyless local seats (the Qwen
> options served from the AI PC) run without one. If a selected seat has no
> credential the browser reports a per-start command failure — the server keeps
> running so you can pick a different pilot.

## Other commands

```sh
# Headless CLI match — text projection to stdout; the overlay picks the ledger.
uv run so run --overlay contracts_data/overlays/standard_v1_qwen.yaml \
              --loadout-a contracts_data/loadouts/llm_qwen35_berserker.yaml \
              --loadout-b contracts_data/loadouts/llm_qwen27_sniper.yaml \
              --seed 7

# Replay a recorded match to the browser deck (replay-only — it cannot start a
# new match; use `so play` for that).
uv run so serve --overlay contracts_data/overlays/standard_v1_qwen.yaml --match <id>
```

## Current status

The deterministic game/runtime baseline is shipped: the match runner composes
movement, sensors, weapons, armor and damage, heat/boiler failures, mode
transitions, card rounds, scoring, SQLite event ledgers, replay, and the
learning-artifact projection. The React pressure-deck frontend consumes the
canonical WebSocket event stream and includes contract-driven human/model seat
selection.

`so play` is the live, credential-injecting browser launch. The match server
begins a match only when the browser issues its Start Match command, and the
canonical event stream — not the command receipt — is the lifecycle authority
for showing and hiding the launch controls.

Run the deterministic proof locally with:

```sh
PATH="$PWD/frontend/node_modules/.bin:$PATH" uv run pytest -q tests/integration/test_proof_of_life.py
```

The implementation and remaining gates are tracked in `docs/plans/`.
