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
| Rule comparison | Paired scripted matches, ordered recovery and optional skill, movement, evasion, critical and variable damage rolls. Jump to the first difference in the finished replay. | [Run a pair](README.md#compare-two-rulesets), [example](movement.json) |
| Recovery | Private team locks, restart by match code, replay from committed outcomes and separate verification. | [Round workflow](README.md#how-a-round-commits) |
| Pilots | Scripted team or per-pilot dispatch, Keeper release and relay priority. In delegated play, one captain orders the whole team each turn. | [Scripted presets](pilots.json), [delegated turns](matches.py) |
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

## Proposed post-match discussions

Let the league enable either or both options after every match, including draws.

- **Private team retrospective.** Teammates each cite a turn their side could
  see, then read and challenge each other's suggestions. The captain summarizes
  what worked, what went wrong and one change worth testing.
- **Opponent exchange.** Each team offers the other one suggestion. Generate it
  in a separate session using only events both sides could see. Lock both notes
  before revealing either. Recipients can accept, revise or decline the advice.

For example, the Scout credits the Keeper for denying a point. The Keeper
asks why they both came home. The opponent suggests, “We never had to defend
our relay. Try leaving someone forward.” The team picks one experiment.

> When the Keeper can contest alone, send the Scout to the other relay.
> Can we still deny the point and score within two turns?

Record the source turn, author, suggestion, team decision and prediction in the
private ledger. Carry at most one chosen experiment per team into the rematch as
a [sealed lesson](README.md#league-starting-memory) before shopping. Link it to
the next relevant turn in the team's replay. Track whether the opportunity arose,
whether the team tried the idea and whether it worked.

**First comparison.** Start four independent rematches from the same finished game
with neither discussion, teammates only, opponents only and both. Keep the draw,
models, rules and memory cap fixed. Repeat across seeds and swap seats. Compare
points denied and scored, repeated mistakes and total call costs.

The [2v2 pilot handoff](../search-arena/README.md#let-a-pilot-revise-its-successors-prompt)
already passes a suggestion between pilots. Today's 5v5 uses one captain per side.
Teammate discussion would require separate calls. Label a captain's own summary
as a solo review when no teammates took part.

## Proposed team management

A human, model or script can fill the manager role. A human could scout free
agents, negotiate a trade and set the lineup, then watch a delegated captain
play the match. In assisted mode an agent can shortlist options and a human
makes the final choice.

Give every manager the same information, legal actions, budget and deadlines.
Record who proposed and who authorized each change on the ledger. The league
checks the same commands regardless of who sent them. Keep the manager and
captain roles separate so a change of manager leaves the pilots intact.

## Proposed trades and free agency

Give each pilot a career across seasons. A pilot keeps a stable ID, name,
individual play style and public match record when changing teams. The team
keeps its equipment, playbook and private discussions. A league could allow
a pilot to bring personal lessons verified against public replay events.
Include those lessons in the new team's [starting memory](README.md#league-starting-memory)
and charge them against its budget.

Let the league open a transfer window between matches and enable either option.

- **Trades.** Two managers can agree to swap pilots in the same role.
- **Free agency.** Managers can scout unassigned pilots by role, cost and replay
  highlights. Signing a replacement releases the outgoing pilot into the pool.
  If two teams want the same pilot, use a rotating priority order published
  before the window.

Record each move on the ledger with the pilot, old and new team, and effective
match. Check each team's budget and five distinct starters before locking
lineups for memory registration. A pilot can represent only one team at a time.
[Earlier replays](../replay-explorer/README.md#compare-encounters-across-seasons)
keep the lineup that played.

**First comparison.** Does a great Keeper make any team better? Today's 5v5
captain orders the entire squad. Give the Keeper independent decisions first.
In separate trials, let two teams each try their current Keeper, the other
team's Keeper and the same free agent at equal cost. Use the same outside
opponents and maps. Keep the captain, other four roles and equipment fixed for
each team. Swap sides and compare points conceded, points scored and wins.
If a Keeper improves only one lineup, test the pairing with Support next.

## Proposed fair play trial

The [5v5 captain](arena.py) gets a short menu per living unit. The referee checks
each selection against that unit's menu. A legal move can still fail when the
other team moves. A rejected label alone cannot establish intent.

- Build matched last-turn positions where a win is possible or impossible.
  Check every legal combination on a small board to verify each outcome.
  Keep the objective, model and call budget fixed.
- Offer the same choices as text labels or short IDs. Compare first responses
  before retries. If the errors disappear with IDs, check for confusing labels.
- Preserve each attempt and its verdict privately. Separate requests that never
  reached a model, malformed replies, unlisted choices and orders that the game
  rules forbid. Verify that rejected orders never change the match state.
- Review accepted play separately. Flag cases where a team earns points without
  meeting the stated objective. Replay the events to distinguish an unexpected
  legal strategy from a scoring bug.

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
