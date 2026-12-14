# Freight Exchange · 5v5

[Browse current ruleset options and upcoming experiments](FEATURES.md)

## Play locally

From the repository root, start the loopback server with uv.

```sh
uv run --frozen python examples/five-arena/human.py
```

Pick Red or Blue, enter a 32-bit seed or draw a new one, select a team upgrade and lock
one order per surviving unit. The other captain follows a deterministic policy. Fill open
orders uses that policy as a suggestion. Each side sees its own roster, current contacts
and stale sightings. The full turn history opens at the end. Play another round or save the
match JSON before stopping the server. No model service is required for this mode.

Save your **Private match code**. After a restart, choose **Resume with a private code**
on the same server and enter it. Anyone with the code can command your team. Only
locked orders survive a restart. Use `--store PATH` to choose the SQLite file. It
defaults to `$XDG_STATE_HOME/steel-onslaught/five.sqlite3` with `~/.local/state`
as the fallback state directory. Keep that file private. Use `--legacy` for a new
in-memory game with the earlier referee.

### Compare two rulesets

Run a paired match without a model service. Use a fresh output directory for each pair.

```sh
uv run --locked python examples/five-arena/experiment.py .onex_state/paired --wide --verify
# Rebuild the same finished replay, even after the original settings change.
uv run --locked python examples/five-arena/experiment.py .onex_state/paired --replay --verify
```

Open the printed `replay.html` link. From **Referee**, jump to **First difference**,
then **Switch rules** to compare the same phase. If one game ends earlier the viewer
stops at its final phase. Look for the completed steps, hit chance, roll and damage.
A team view shows what was visible to that side. The finished file contains **both**
squads. Share only the finished HTML and keep the private directory local.

Both runs use the same roster, terrain, kits and scripted policy. The policy responds
to its current board, so later orders can diverge. Use `--mode pilots` to dispatch
one decision per surviving pilot instead of a team decision. The wide board supports
Classic and Scatter. Use `--terrain scatter --map-seed 42` to change the ground or
`--seed` to change the roster. Omit `--wide` to also try Screens and Pockets.

[The example](movement.json) compares Classic with an experimental profile that
changes several modifiers together. Classic keeps guaranteed hits for eligible attacks.
Movement uses skill by distance, completed movement, evasion, critical hits and damage
variance. The public seed fixes the roster. Each new pair draws its own private key
for combat rolls. Replay uses committed outcomes. Adding `--verify` recomputes
those outcomes against the recorded inputs and key, without any controller calls.

Pass `--rules FILE` with a copy of the example to isolate a single setting. To
test recovery precedence alone, use this file.

```json
{
  "version": "five-experiment.v1",
  "arms": [
    {"title": "Classic"},
    {"title": "Support first", "overlays": [{"id": "reverse", "recovery": ["support", "capacitor"]}]}
  ]
}
```

### How a round commits

The [opening](opening.py) freezes the league, roster and ordered overlays for each
match. [Team admission](../../src/steel_onslaught/nodes/node_steel_team_admission_orchestrator)
checks every living seat against the same observation before saving a team lock.
The [workflow](../../src/steel_onslaught/v2/squad_workflow/durable.py) resolves both
locks together, commits the outcome once and publishes the resulting projection.
A crash can leave one team waiting or both locks ready to resolve. A retry with the
same command and payload recovers its receipt. A conflicting retry fails.

Human games, paired experiments and new delegated trials use this workflow.
Delegated trials retain private native receipts alongside the journal and validate
them on resume. Earlier receipt-only archives remain available for offline playback.
Keep the whole private directory when moving an active trial. The delegated CLI
checks that the league files still match the original run.

For a transport check, run the same signed seat commands through an isolated
librdkafka test broker. The test covers reordered delivery, duplicate commands,
a lost acknowledgment, a restart and an unauthorized submission. It needs no
shared cluster and does not test a production broker's access rules or failover.

```sh
uv run --locked --extra dev --extra live pytest -q --strict-markers examples/five-arena/test_broker_proof.py
```

To run the same comparison on a separate Apache Kafka process, set `KAFKA_HOME`
to a trusted local distribution with Java available. Tested with Kafka 3.9.1.
This optional command starts a new single-node KRaft broker on loopback, checks
the cluster ID before creating topics, then shuts it down. It uses temporary
storage. It never connects to a configured lab cluster.

```sh
uv run --locked --extra live python examples/five-arena/broker_proof.py --kafka-home "${KAFKA_HOME:?Set KAFKA_HOME first}"
```

### Check a game against the new 5v5 workflow

This offline comparison uses the original arena as the reference for one game.
The shadow workflow receives only completed frames and never supplies the next state.

```sh
uv run --locked python examples/five-arena/shadow.py --wide --seed 283463311 --terrain classic --policy mobile
```

Red wins 3–1 in 24 turns. On turn 7 Blue 3 has space for one pressure point.
Its Capacitor gets credit before Blue 5 can help. Swapping the two recovery
steps gives Blue 5 credit and leaves Blue 3 at the same pressure. The check
compares the ordered events as well as the final board.

The operator's version 2 journal stores the opening state, roles, kits,
visibility inputs and ordered [overlays](../../src/steel_onslaught/nodes/node_steel_match_manifest_compute/models/model_steel_overlay.py).
Later edits replace only the values they supply. The source hash tracks the
submitted stack. The behavior hash covers the effective rules and dependencies.
The existing in-memory squad orchestrator accepts one order per living unit.
It returns the final lock and the outcome together. The reducer rebuilds the
projection from the facts, and a separate verification pass recomputes each
round. The command reports `verified` only after a complete match.

This comparison shares the arena's menu and sight functions and the squad
referee. It checks their wiring and event history. It cannot catch a mistake
shared by both paths. No live models, saved pilot responses or second
authoritative match store are needed. Keep the private journal out of player
views because it contains unrevealed orders.

### Generate and rate themes

In play, a replay, or a map comparison, choose **Generate**. The visual seed
sets the palette, type, spacing, terrain finish, unit silhouettes and event cues.
The Red and Blue names stay fixed. A preview changes no orders or match data.
Enter a visual seed and choose **Load** to try the exact same appearance elsewhere.

- Try `117440879` for Copper Forge with riveted plates, or `371204376` for Teal Chalk.
- Use the arrows beside **1 / 100** to compare designs on the same turn. The
  stars set one editable rating per visual seed. **Rankings** keeps the scores
  in local browser storage for this origin. When storage is blocked, ratings
  last for the tab. After rating two designs in a round, **Mix next 100** draws
  from up to eight of the highest-rated designs and varies their traits.
- For manual marker overrides, choose Classic or Crests. Reopening **Rate themes**
  restores the generated silhouette for that seed. Selecting Field, Foundry or
  Blueprint returns to a fixed palette.
- **Sound off** is the default. Click it to enable a short tone for visible phase
  changes and a higher note for scoring. Closing the lab mutes it. Brief route
  and score effects respect the device’s reduced-motion preference.

A visual seed is an unsigned 32-bit integer. The low 16 bits design the colors,
the next eight set layout and materials, and the high eight select markers and
event cues. Distinct seeds can have similar traits. The seed never selects
a roster or terrain layout. Share a replay or map link to carry the current
appearance and turn. Ratings, round history and sound preferences stay local.

For a viewer agent, pass `window.SteelTheme.schema` and give the returned
choice to `window.SteelTheme.choose`. The viewer makes no inference calls.

```js
window.SteelTheme.choose({generate: 117440879})  // Procedural design
window.SteelTheme.choose({theme: "foundry", markers: "crests"})
window.SteelTheme.choose({themeSeed: 42})       // Existing catalog sampler
```

In a fragment, `theme=generated&themeSeed=117440879` requests generation.
Older preset links with a seed retain their original meaning. Fixed and
generated appearances share the same OmniUI token names. The tests exercise
all 65,536 palettes and check a round against Core’s renderer contract.
Run the generator and inheritance tests with Node 22 and no package install.

```sh
node --test examples/five-arena/forge.test.js examples/five-arena/theme_ratings.test.js
```

To build another fixed palette, add an entry to [themes.json](themes.json), give it a
stable key and revision, then restart the game server or regenerate the HTML.
[presentation.py](presentation.py) checks the merged base tokens against Core's
`ModelRendererThemeContract` v1.0.0. It emits OmniUI's `--onex-*` properties and
theme identity. [presentation.css](presentation.css) maps those properties to
game roles. Board texture tokens and unit silhouettes belong to the client.
The Canvas game and SVG replays draw the same team paths, with text labels and
a matching legend. Exported pages work offline.

### Change one decision

**Watch both pilots** simulates a match using the selected policy on each side.
Your side uses your chosen upgrade or its first offer. The other team uses its first
offer. Choose **Play turn** on any replay frame to reopen the start of that turn.
The referee rebuilds the earlier turns, checks each record against the original and
gives you your side's orders and field of view. The referee view in the replay can
reveal information you would not have during a fresh match.

Try the two links under the pilot selector. Both use Mobile Keeper, one cloak and
Plating on both teams. Change only the listed Blue order and choose **Lock and simulate
the rest**. This leaves all other orders on that turn intact and recomputes later
decisions. **Original replay** returns to the source turn. The server holds up to
64 matches in memory. Save a replay before stopping it.

| Terrain | Roster / map | Move to try | What changed in this game |
| --- | --- | --- | --- |
| Screens | 3 / 1003 | Turn 5, B2 chooses Guard 29,23 | B2 denies R2 a point. Red's 3–0 win becomes a Blue 3–0 win. |
| Scatter | 6 / 1006 | Turn 6, B3 chooses Press 21,23 | Blue's last survivor reaches the west relay. Blue wins 3–1 instead of losing by elimination. |

### Repeat the comparison

The [pilot settings](pilots.json) govern suggestions and scripted play. The original
pilot checks destinations only. Home Keeper reserves each movement step, including
waiting at an endpoint. Keeper release allows a tied or trailing Keeper to advance
from turn 5. Relay priority favors getting onto the objective when reachable. Mobile
Keeper combines all three changes. Manual orders take priority when filling open slots.
An allied conflict warning is advisory. Opposing orders stay sealed until resolution.

```sh
uv run --frozen python examples/five-arena/compare_pilots.py --json pilots-results.json
```

The runner uses the first listed kits and a cloak, with each roster on Classic,
Scatter, Screens and Pockets. Non-classic map seeds equal the roster seed plus 1000.
The first comparison used roster seeds 1–24. The second used 101–124. Each row below
covers the same 96 games in that second batch.

| Policy | 0–0 finishes | Games with contests | Both scored | Draws | Mean turns |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original | 46 | 55 | 15 | 5 | 7.86 |
| Home Keeper | 46 | 55 | 18 | 5 | 7.62 |
| Keeper release only, with route checks | 28 | 44 | 20 | 7 | 7.70 |
| Relay priority only, with route checks | 36 | 81 | 18 | 8 | 7.73 |
| Mobile Keeper | 15 | 71 | 23 | 11 | 7.41 |

All four policies with route checks eliminated the 40 allied same-step, same-cell
stops in this batch. Opponents can still interrupt movement. Mobile Keeper produced
more games where both sides scored, more draws and slightly shorter matches. These
measurements describe deterministic self-play. They do not measure model behavior
or player enjoyment.

## League starting memory

In a registered 5v5 trial each captain declares the entire practice context it
brings to the match. The referee seals **both teams before either can shop**.
The same private context goes into every decision for that captain. There is
no live retrieval or mid-match replacement of practice records in this mode.
Each captain still sees a fresh observation and legal menu on each turn.

The referee chooses a league file. For an empty start use
`{"id":"cold","maxBytes":0,"allow":[]}` and declare an empty `items` list on
each team. A league that allows practice notes could use this `silver.json`.

```json
{"id":"silver","maxBytes":4096,"allow":["lesson","history"]}
```

Keep `entrants.json` and the trial output directory private. Source IDs can
name a practice event, a ledger entry or a content digest. Each ordered record
must contain the actual text. A reference alone is insufficient. Use a stable
entrant ID even if its seat changes between trials.

```json
{
  "red": {"id":"team-a","items":[]},
  "blue": {"id":"team-b","items":[
    {"kind":"lesson","source":"practice-17.turn-6","text":"The east relay was contested."}
  ]}
}
```

The following command makes live ONEX calls. Use a fresh directory. The limit
covers the exact UTF-8 memory block including the source labels, JSON framing
and separators. An empty block costs zero bytes. Invalid or over-budget entries
stop both teams before dispatch. Registered trials require fresh purchases.

```sh
uv run --frozen python examples/five-arena/trial.py --out .onex_state/silver-01 \
  --live --seed 42 --memory-league silver.json --entrants entrants.json
```

Save the starting commitment printed before dispatch in a separate referee log.
Use that original value for `START_COMMITMENT` below. A verifier with the trial
directory can replay offline without the original submission files.

```sh
uv run --frozen python examples/five-arena/trial.py --out .onex_state/silver-01 \
  --audit-memory s42-veil blue --expected-commitment "$START_COMMITMENT"
```

Open `private/memory/s42-veil/blue.audit.json`. Registration, each ordered item,
and the final byte count and digest form a chain. A separate branch for each
shop or turn input links the seal to the exact prompt, schema, request limits,
model and checked ONEX receipt. The audit is a projection of the pre-dispatch
records and native receipts. Altered or missing records fail verification.

Only `replay/` and `snapshot/` are intended for viewers. They include the league
policy and a salted commitment. Keep the referee files, logs and audit out of
shared folders. A public replay reveals both teams' actions as usual.

This verifies the inputs supplied by the game. The referee still needs to check
any claimed practice source against the original ledger. Provider-side history,
training weights and whether a model used a lesson are outside this audit.

## Compare delegated captains

Use a configured ONEX delegation client that supports deployed-lane structured decisions.
Set `ONEX_CLI` to its executable when it differs from the user-local install. A live run
sends game observations and legal choices to the configured dev lane. It honors synthetic
traffic admission and may wait for capacity. Offline playback never calls a provider.

```sh
out=.onex_state/five-01
uv run --frozen python examples/five-arena/trial.py --out "$out" --live --seed 42 --seed 43
# In a second terminal, view the sealed turns while the captains play.
uv run --frozen python examples/five-arena/trial.py --out "$out" --snapshot
# Re-verify the entire run and rebuild the finished replay offline.
uv run --frozen python examples/five-arena/trial.py --out "$out"
```

Open the printed file URL. The snapshot and finished replay have separate folders.
Use **Referee** to compare purchases and jump to a Radar contact. Switch to a color
at order lock to see what that captain knew. Step through movement and resolution to
see where a route stopped or why a shot missed. Team views are playback filters.
The downloaded replay includes both sides. Keep the private receipt store local.

Each seed plays twice. Odd seeds test Blue and even seeds test Red. The tested captain's
two offers differ only in the opposing Hunter's Cloak. Both buyers choose independently.
Without explicit seeds, `league.json` runs two matched pairs and two additional paired
purchase probes. The random draw fixes role slots, chassis, guilds, tiers and menu order.
It does not fix model sampling. One captain chooses orders for all living teammates on a
side each turn. Each receives rules and a reduced menu of legal routes, with no tactical
recommendation, opponent orders or examples. The simulator resolves both locks together.

A pair uses four purchase decisions plus two decisions per turn per game. Set
`--workers 1` to serialize calls or increase up to four. Reuse the same command after an
interruption. Accepted orders are checked against the original prompt, contract, response
and native receipt. Missing or invalid orders halt the match. To resample, use a new
output directory. Use one live process per output directory.

## Read the results

The Hunter hides beyond two cells unless it attacked last turn. Radar grants shared
contacts within eight cells including through walls. A contact still needs a legal attack
route. Scout and Support affect sight and pressure. The other roles describe starting
assignments. Taking the opposing relay scores once per turn unless the defender also
occupies it. Three points, elimination or the turn limit ends play. At the limit, points
then surviving hull decide the winner.

The analysis in `replay/results.json` counts paired buys separately from observed orders.
It removes Radar from visibility on each recorded board, then removes Cloak as well.
A target restored by the second change belongs to the Cloak count. Independent wall or
range effects are reported separately. These checks establish the available choices and
what was selected. They cannot establish the captain’s motivation or isolate the effect
of equipment on a match outcome.

## Checks

```sh
uv run --frozen pytest --strict-markers -q tests/test_five_roster.py examples/five-arena
uv run --frozen playwright install chromium
uv run --frozen python examples/five-arena/test_human.py
uv run --frozen python examples/five-arena/check_replay.py "file://$PWD/$out/replay/index.html"
```

To exercise all three clients together, start the local game and generate a
terrain comparison as shown below. Use a completed replay for the first URL.

```sh
uv run --frozen python examples/five-arena/check_themes.py \
  "file://$PWD/$out/replay/index.html" \
  --maps "file://$PWD/.onex_state/maps/index.html" --play http://127.0.0.1:8807/
```

The browser scripts check desktop and phone layouts. Run the human browser check in a
scratch folder if you want to keep its screenshots outside the checkout.

## Vary terrain while holding the roster fixed

In the local lobby, select Scatter, Screens or Pockets. **Random map** draws new walls
without rerolling the squad. The preview shows your starting cells and both relays.
A squad seed and a map seed together reproduce a starting layout. Classic is unchanged.

On the 48-cell board, Scatter places 100 separate one- or two-cell obstacles. Screens
places 36 short straight segments. Pockets places 36 L shapes. Every generated map
uses 140 wall cells, with the eastern half rotated from the west. Classic uses 142.
The map generator reserves starting cells and the approaches to the relays.

To screen layouts offline, start the game on a known local port and run the survey in
another terminal. Omit the play port for a standalone report without a game link.

```sh
uv run --frozen python examples/five-arena/human.py --port 8807
uv run --frozen python examples/five-arena/survey.py --out .onex_state/maps --play-port 8807
```

The default survey pairs each layout with Classic across four squad seeds. Both
scripted sides receive Radar in one run and Plating in another. Twelve map seeds
per generated style give 296 matches, including the eight Classic controls. Repeat
`--map-seed` and `--seed` to choose your own sample. Compare contacts at the first
lock, changed opening paths, first sight, first damage, contested turns, scoring
and turns without hits or objective events. A changed route may reflect different
legal choices. None of these measures establishes deliberate use of cover.

### Run a controlled ONEX rematch

```sh
classic=.onex_state/first
variant=.onex_state/rematch
uv run --frozen python examples/five-arena/trial.py --out "$classic" --seed 42 --live
uv run --frozen python examples/five-arena/trial.py --out "$variant" --seed 42 --live \
  --terrain scatter --map-seed 18 --reuse-shops "$classic"
uv run --frozen python examples/five-arena/survey.py --from-runs "$classic" "$variant" \
  --seed 42 --out .onex_state/comparison
```

The shop sees the two rosters and the rules before deployment. With `--reuse-shops`,
the runner requires identical offers and validates the four original purchase
receipts. It requests every turn afresh. Captains receive their current contacts and
legal route choices. The final offline command verifies both histories and checks the
rosters, purchases, deployments and relays before rendering synchronized replays.
Independent model sampling can still change an outcome.

### Run the wide Scatter preset

The optional `--wide` preset plays two pairs on a 64 × 64 board with 248 wall
cells and a 40-turn limit. Red deploys in column 8 and Blue in column 55.
The default trial keeps its 48 × 48 board and 12-turn clock.

| Squad seed | Scatter map seed |
| --- | --- |
| 15714 | 44794 |
| 46369 | 93043 |

```sh
out=.onex_state/five-wide
uv run --frozen python examples/five-arena/trial.py --out "$out" --live --wide
# Read completed turns offline while a match is running.
uv run --frozen python examples/five-arena/trial.py --out "$out" --snapshot
# Rebuild the finished replay without making model calls.
uv run --frozen python examples/five-arena/trial.py --out "$out"
```

The runner applies `wide.json` to the default league, then freezes the result
in the output directory. The preset supplies all four rosters and maps. Use a
fresh directory and omit seed, terrain and purchase overrides. The two captains
choose their own upgrades. Matching the original starting hulls requires both
captains to buy Radar. To verify both recorded openings without a provider, run
`uv run --frozen pytest -q examples/five-arena/test_trial.py -k wide`.

## Ledger memory

[Run the memory checks](context/README.md) to compare full records, compact records,
indexed lookup and focused projections on team-visible turn history.
