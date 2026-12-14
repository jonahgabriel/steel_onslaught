# 5v5 features and ruleset options

**Can a captain use a past mistake to play a better rematch?**
Start with one missed relay contest. Give the losing captain a chance to find
that turn in its own history. Watch whether it changes course in time to deny a point.

League rules define what teams may do and see. A team's strategy decides how
to play within those limits. The runner schedules comparisons. The viewer
controls presentation. Each can have settings of its own. A new theme should
leave a recorded match unchanged.

## What we can run today

| Area | Available in this version | Where to start |
| --- | --- | --- |
| Field and clock | 48 × 48, 12 turns by default. The wide preset fixes two 64 × 64 Scatter layouts with 40 turns. | [League](league.json), [wide preset](wide.json) |
| Terrain | Classic, Scatter, Screens and Pockets. Vary the map seed independently of the squad seed in ordinary trials. | [Terrain comparisons](README.md#vary-terrain-while-holding-the-roster-fixed), [generator](cover.py) |
| Victory | An uncontested enemy relay scores once per turn. The default target is three. Elimination also wins. At the limit compare points, then remaining hull. | [Scoring](README.md#read-the-results) |
| Roster and shop | Seeded roles, loadouts, guilds and tiers. Paired draws toggle one Hunter's Cloak. Each captain sees both rosters and buys one of Radar, Plating or Capacitor for one credit. | [Draw and shop](draft.py) |
| Visibility and support | Sight, Scout bonus and cost, Support radius and recovery, cloak break range and continuous Radar radius. The team retains stale sightings. | [Values](league.json), [team view](arena.py) |
| Pilots | Scripted route checks, Keeper release and relay priority. In delegated play, one captain orders the whole team each turn. | [Scripted presets](pilots.json), [delegated turns](matches.py) |
| Starting memory | In registered trials the referee seals both captains' exact practice text before shopping. The league restricts record kinds and bytes. Each captain receives its block unchanged throughout the game. | [Registration and audit](README.md#league-starting-memory) |
| Ledger study | Compare full records, compact records, tagged lookup and focused views on archived positions. Live registered matches have no mid-match lookup. | [Memory trial](context/README.md) |
| Replay | Inspect team views. In local play, reopen a turn, change one order and let scripted pilots finish. Visual seeds, themes and ratings stay with the client. | [Change a decision](README.md#change-one-decision), [themes](README.md#generate-and-rate-themes) |

## First experiment to build

- [ ] **Pick a decision that can matter.** Find missed contests across several maps.
  Start with [Screens, turn 5](README.md#change-one-decision). Verify that changing
  one legal order denies the point. Include cases where the original move worked.
  Use an earlier match as practice history. Keep the outcome of the decision
  under test hidden until the captain has chosen.
- [ ] **Compare the same decision five ways.** Use current observations alone,
  full history, compact history, a tagged index with optional fetch, and a focused
  movement or scoring view. Fix the model, menu, map, other orders and per-call
  game budget. Repeat with fresh calls in separate directories so cached answers
  cannot mask variation.
- [ ] **Keep the evidence fair.** Only offer events the team could see before
  order lock. Verify each source against its ledger entry. Record the offered IDs,
  fetch or skip, returned evidence and final order in the private audit. Keep the
  public replay free of private prompts and practice notes.
- [ ] **Score the result.** Compare points denied and new mistakes against the
  control with no history. Count changed orders and successful lookups separately.
  Measure total tokens and latency across all calls, including retrieval. Show
  the first different move and its consequence side by side.

The [original study](context/README.md#what-was-measured) found that a tagged index
helped captains recall blocked moves. With tagged lookup, Luna chose the same
orders as the no-history control in all four positions. The next test counts how
many contests lookup saves and how many it costs.

## Rematches after the decision test

For games 2–6, also run the same setup with empty practice memory. Repeat
with the entrants in opposite seats. Keep the rules, draw and model fixed unless
the row calls for a change. Seal both entrants again and let both shop each game.
Record draws and use the next seed when the comparison requires a loser.

| Game | Change | What to look for |
| --- | --- | --- |
| 1 | Both start cold. | Record routes, missed contests and any repeated stops. |
| 2 | Only the loser writes one lesson linked to a turn it saw and brings it to the rematch. | Does it avoid the same mistake? |
| 3 | Both can consult their own verified histories. | Does the opponent adapt in return? |
| 4 | Allow one revision per trial to a loadout, a prompt or a strategy. | Which change alters the first contested turn? |
| 5 | Keep the revision and change terrain. | Does it still work on an unseen layout? |
| 6 | Give the winner's permitted memory to another model. | Does the new model improve over its own cold baseline? |

## More options to build

These are proposed 5v5 features. Some have prototypes in other modes. Each row
needs a comparison against the current game before it becomes a league default.

| Owner | Options | First comparison |
| --- | --- | --- |
| League | Compose and freeze versioned rule overlays. Save the resolved rules with a submitted seed. | Reproduce a match, then vary only the score target. See [2v2 rules](../search-arena/README.md#change-a-rule-and-replay-the-same-orders). |
| League | Require a full turn of control, rotate objectives, or assign attack and defense missions. | Compare lead changes, contests and 0–0 finishes against immediate scoring. |
| League | Vary terrain density, obstacle size, spawn separation and clock independently. | At fixed size and clock, compare time to first contact and route variety. |
| League | Add a third team and define scoring, elimination and tie rules for three sides. | Rotate all three seats and check whether one start wins disproportionately. |
| League | Limit team size, decision nodes, model calls, input and output tokens, and fetches. | Give one captain and five cooperating pilots the same total budget. |
| League | Hide the normally visible opposing roster, or add public results or replays before shopping. | Reveal one source at a time and compare purchases and opening routes. |
| Team | Spend promotion points on pilots, guild trade-offs, one-use smoke or scans, periodic radar or bounded rewind. | Pair equal-cost builds and measure where the choice first changes play. See [rewind](../search-arena/README.md#try-a-one-shot-rewind). |
| Team | Try movement cards, limited-use abilities, heat costs or programmable rules such as “if tied late, release the Keeper.” | Test one constraint at a time. Track forced waits and viable alternatives. |
| Team | Add a planning phase with separate pilots, mixed models and a shared order proposal. | Compare repeated collisions and uncontested points conceded with and without discussion. |
| Runner | Save the pilot revision and settings used to finish each replay branch. | Rebuild the [archived study](context/README.md#rebuild-the-original-study-locally) after changing the default pilot. Even remaining hull should match. |
| Runner | Rank submitted builds, promote winners and vary one inherited trait per generation. | Retest winners on held-out maps and rulesets. Compare [strategy transfer](../squad-lab/README.md) across models. |
| Viewer | Link observations, permitted evidence, orders, movement and scoring across rematches. | Jump from a score change to the first different choice in the [event explorer](../replay-explorer/README.md). |
