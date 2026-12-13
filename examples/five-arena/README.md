# Freight Exchange · 5v5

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
