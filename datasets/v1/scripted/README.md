# Did matching the scoring rule help a scripted goalie?

**The rule mattered. The two ways of looking it up gave identical results by design.** The script won 174 of 384 endgame decisions when it used practice results for the same team and scoring rule. Pooling the team's results across both rules gave 163 wins. The original script won 141 times.

A team has five mechs. Its Keeper acts as a goalie. On turn 38, with three turns left and the score tied at zero, the script could sometimes replace the Keeper's usual order with Guard to return home.

* **Contested** rewards occupying the other team's base at the end of a turn. Each team there earns one point if the defender has no mech left in that base. Three points win. If both reach three on the same turn, they draw. Otherwise at turn 40 the higher score wins, with total remaining health breaking ties.
* **Survival** awards no base points. At the end of turn 40, add up the health left on each team. Two mechs with 3 and 4 health beat three with 1, 1 and 3 by 7 to 5. Equal totals draw.

In both modes, eliminating the opposing team takes priority.

## Recount the results

Run the [checker](check_game.py) in this directory with uv and Python 3.12 or newer installed. It uses only the standard library, with no network calls or game installation.

```sh
uv run --offline --no-cache --no-project python -I -B check_game.py
```

Each of 96 evaluation maps contributes four decisions, one for each team under each scoring rule. These are paired comparisons within maps. The 384 decisions share starts and histories. Treating them as 384 independent matches would overstate the evidence.

| Choice of history | Contested wins / 192 | Survival wins / 192 | Total wins / 384 | Draws | Losses |
|---|---:|---:|---:|---:|---:|
| Original order, no history | 50 | 91 | 141 | 102 | 141 |
| Same team, both rules pooled | 83 | 80 | 163 | 76 | 145 |
| Same team and rule, table filter | 83 | 91 | 174 | 74 | 136 |
| Same team and rule, graph links | 83 | 91 | 174 | 74 | 136 |

Filtering by rule gained **16 wins and lost 5** compared with pooling, a net gain of 11, all in Survival. Compared with the original script it gained **36 and lost 3**, a net gain of 33, all in Contested. A gain means a draw or loss became a win. A lost win means the reverse.

For example, Red's Keeper had 43 wins with its usual order and 55 with Guard in 102 pooled practice pairs. In the 51 Survival pairs, the usual order led 22 to 20. Pooling sent the goalie back to defend a base that awarded no points. The filter kept its original order.

## Follow the evidence

1. [practice.csv](practice.csv) contains 202 eligible practice pairs. Each row records outcomes for both orders, scored 1 for win, 0 for draw and −1 for loss. Both orders can win on the same board. The checker groups rows by team for pooling. It filters by team and rule for the table, and independently intersects the two sets of IDs from the 404 exported links for the graph. It requires identical IDs for all four team and rule combinations. The script selects Guard only if eligible and strictly ahead in practice wins.
2. [decisions.csv](decisions.csv) contains one row per evaluation seed, rule and team. The checker includes all 180 decisions without an eligible alternative. The other 204 each have a second recorded outcome. The study description says the shortest Guard route qualified when two route lengths could reach home. The export supplies the resulting eligibility flag. The fields `original`, `pooled`, `flat` and `graph` give the acting team's outcomes under the four policies above. A branch value of `red` or `blue` means that team alone changed its order.
3. [openings.csv](openings.csv) gives the ten starting positions and health values (`hull`) on each 64 × 64 map. [branches.jsonl](branches.jsonl) contains 192 original endings shared by both teams and 204 alternatives. Each line holds one branch, keyed by seed, rule and order variant, with orders and events for turns 38–40. The checker confirms the other nine initial orders stay fixed. Later orders can change.
4. The checker applies the recorded moves and damage, removes defeated units, recomputes base occupancy, points and total health, then derives each winner. It compares the results with the saved events and decision rows. It checks all 396 endings and 1,188 turns before reporting the paired counts.

For a manual check, see line 14 of the decision table and lines 10–11 of the replay file. In `706003-Contested-original`, Red and Blue each scored every turn, drawing 3–3. In `706003-Contested-red`, Red's Keeper returned home on turn 38, blocking Blue's first point. Red won 3–2.

## Provenance and limits

These are scripted late-game choices from the December 2026 Steel Onslaught study. The three CSVs preserve all fields of the sanitized exports `Practice links.csv`, `Keeper decisions.csv` and `Opening units.csv` in UTF-8 with LF line endings. The replay file preserves the full `events` mapping in the sanitized `All endings.html` as sorted records with `record` and `turns` fields. It omits the viewer and its executable code.

The study reports 96 practice maps separate from evaluation. Only **73 practice position IDs** have eligible rows in this export. The remaining 23 positions and the original practice seeds are absent. The checker cannot establish practice map coverage or separation from evaluation, regenerate practice outcomes, derive legal routes, rebuild terrain, simulate combat or verify the origin of the exported links. It accepts those inputs as recorded.

The graph and table had to agree on every retrieved record before the script could use them. This tests filtering by rule. It provides no evidence of a performance advantage specific to a graph, or of how a model would choose in a full match.
