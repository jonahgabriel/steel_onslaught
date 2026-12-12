# Steel Onslaught

Steampunk tactical mech battle — event-bus-native, replayable, contract-driven contest framework.

Built on OmniNode primitives: event-sourced workflows, reducer-owned state, effect-node UI projections, deterministic replay.

## Play Switchyard Relay (V2)

On macOS, double-click **Play Steel Onslaught V2.command** in this checkout.
With uv installed, the same launcher command works from the repository root.

```sh
uv run --frozen so v2
```

The launcher opens a local browser window. First launch installs the locked dependencies.
Keep the launcher running while playing or watching.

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

**Freight Exchange** is a 2v2 experiment with square boards from 20 to 64 cells per side. The default is 20 × 20. From the game lobby, **Watch 2v2 Luna replay** plays a recorded 40 × 40 match in which Luna chose the orders for both squads. Playback works offline. Open **2v2 grid trial** from the game lobby to set the size and watch a scripted match round by round. Each tank equips a Brawler or Sniper weapon. Each side has a home relay. A team scores one point for ending a round on the **enemy** relay with no surviving defender inside it. Parking both tanks at home scores zero. Orders resolve simultaneously after every surviving tank has submitted.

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
