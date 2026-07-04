# Persona balance on terrain rev-2 — `persona_balance_rev2_v1`

Date: 2026-07-03 (cells ran 2026-07-04T01:47-01:48Z). Runner: `so battery` at
HEAD, stub personas only (deterministic, zero network). Machine summary
committed alongside:
[`2026-07-03-persona-balance-rev2.summary.json`](2026-07-03-persona-balance-rev2.summary.json).

**Pre-registration honesty evidence:** contract
`contracts_data/experiments/persona_balance_rev2_v1.yaml` (content hash
`6630e878a02307552be912f11091132b20f019094ddbccf586032528ae81b5dc`) and the
balance bands were committed in `73957ae` (2026-07-04T01:46:45Z); the first
ledger event was emitted at 2026-07-04T01:47:21Z. All four arms ran to
`stop_reason=target_n_reached` (200 cells each, 800/800 total). MEASUREMENT
ONLY — no rebalancing was performed; this is the baseline the rebalance work
cites.

## Headline

**Persona balance on rev-2 is degenerate in three of four arms, and the
dominant axis is the HULL, not the persona.** On matched light hulls the
berserker crushes everything that engages it (0.995 [0.972, 0.999] vs sniper;
0.970 [0.936, 0.986] vs opportunist). Flip the sniper onto the heavy
artillery hull and the same berserker loses everything (0.000 [0.000,
0.019]) — replicating the adaptation-replication degeneracy (0/200) at
pre-registered N with side-swap. And sniper-vs-opportunist on matched hulls
never fights at all: 200/200 draws at the 120-tick cap with ZERO weapon
fires — a no-contact equilibrium where both doctrines wait for a detection
that never comes.

## Design (per the pre-registration)

- Motivation: `2026-07-03-adaptation-powered-replication.md` found
  berserker-vs-sniper fully degenerate on rev-2 (0/200 stub, 0/30 qwen35
  pairs both arms) on the light-vs-heavy matchup, and its follow-up note
  called for a matchup with a non-degenerate baseline.
- Arms (subject = first-listed persona; foundry; max_ticks 120; seeds
  8000-8099 side-swapped → 200 cells/arm):
  `bers_vs_snip_light`, `bers_vs_opp_light`, `snip_vs_opp_light` (all
  matched light-scout hulls, module-identical loadouts differing only in
  persona), and `bers_light_vs_snip_heavy` (asymmetric hulls — the degenerate
  finding's shape; disclosed deviation: the replication's A-hull carried a
  targeting_assist gizmo this berserker-light hull lacks).
- Pre-registered bands on the decisive-only Wilson 95% CI: BALANCED (overlaps
  [0.45, 0.55]), IMBALANCED (disjoint from it), FULLY DEGENERATE (CI upper
  < 0.05 or lower > 0.95), STALEMATE-DEGENERATE (draw-rate Wilson lower
  bound > 0.5), UNDERPOWERED (CI half-width > 0.15).
- Prereg doc: [`2026-07-03-mechanic-batteries-prereg.md`](2026-07-03-mechanic-batteries-prereg.md).

## Results (subject win rate over decisive cells, Wilson 95% CI)

| arm | W-L-D | win_rate | 95% CI | half-width | draw rate [CI] | pre-registered band verdict |
|---|---|---|---|---|---|---|
| bers_vs_snip_light | 199-1-0 | 0.995 | [0.972, 0.999] | ±0.013 | 0.000 [0.000, 0.019] | **FULLY DEGENERATE** (toward berserker) |
| bers_vs_opp_light | 194-6-0 | 0.970 | [0.936, 0.986] | ±0.025 | 0.000 [0.000, 0.019] | **IMBALANCED** (toward berserker; CI reaches below 0.95, so not "fully degenerate" by the band) |
| snip_vs_opp_light | 0-0-200 | — (decisive_n = 0) | [0.000, 1.000] | ±0.500 | 1.000 [0.981, 1.000] | **STALEMATE-DEGENERATE** (win channel saturated by draws) |
| bers_light_vs_snip_heavy | 0-196-4 | 0.000 | [0.000, 0.019] | ±0.010 | 0.020 [0.008, 0.050] | **FULLY DEGENERATE** (toward heavy sniper) |

Match-quality texture per arm (medians, from the quality projection):

| arm | ticks | movement/match | fires/match | notes |
|---|---|---|---|---|
| bers_vs_snip_light | 37 [36, 37] | 11 (constant) | 53 [52, 54] | point-blank brawl; berserker charges 10 cells, sniper holds cover |
| bers_vs_opp_light | 40 [39, 40] | 19 [19, 20] | 34.5 [30, 40] | only arm where the opponent maneuvers (opportunist flanks/disengages) |
| snip_vs_opp_light | 120 (all at cap) | 1 (constant) | 0 — zero fires in 24,000 ticks | sniper takes ONE step to covered overwatch, then both REMAIN forever (47,400 of 47,600 decisions) |
| bers_light_vs_snip_heavy | 65 [59, 65], IQR 51-79 | 13 (constant) | 76 [68, 76] | longest real fights; heavy hull + artillery grinds the light berserker down |

The battery projection's mechanical cross-arm rows (arm-vs-arm sign tests, TV
divergence — e.g. TV 0.99 between `snip_vs_opp_light` and every fighting arm)
are preserved in the committed machine summary; per the prereg they are
descriptive only, not balance claims (different subjects per arm).

## Honest caveats

- **Stub personas, not LLM personas.** These are the deterministic doctrine
  tables in `llm/stub.py`. The adaptation replication showed qwen35 agreeing
  with the stub on the asymmetric matchup's degeneracy (0/30 both arms), but
  the matched-hull and opportunist results here have no LLM cross-check yet.
- **Zero variance rows are real, not artifacts:** movement is literally
  constant per arm in three arms (deterministic doctrines + fixed spawns);
  the win/draw counts are the variance-bearing channel.
- The `snip_vs_opp_light` stalemate is a property of two passive doctrines
  plus spawn separation exceeding sensor range: neither ever detects the
  other, so neither ever has a trigger to advance past its first move. Its
  win channel is honestly reported as saturated (decisive_n = 0), not
  "balanced".
- Side-swap symmetry held: no arm's result depends on seat. Per-side subject
  records (side a / side b): bers_vs_snip_light 100-0 / 99-1;
  bers_vs_opp_light 99-1 / 95-5; bers_light_vs_snip_heavy 0-97(3 draws) /
  0-99(1 draw); snip_vs_opp_light 100 draws / 100 draws.

## Verdict (baseline evidence for rebalance)

At the pre-registered N=200/arm with ±0.01-0.03 CI half-widths on the
decisive arms, rev-2 persona balance is: **berserker >> {sniper, opportunist}
on equal light hulls; heavy-hull sniper >> light berserker; sniper and
opportunist mutually inert.** Every pairwise persona relationship measured is
either fully degenerate, imbalanced, or a total stalemate — no arm lands in
the BALANCED band. Implications the rebalance work can cite directly
(inference, marked): (1) hull/loadout asymmetry dominates persona doctrine on
rev-2; (2) the sniper doctrine's cover-camping only converts to wins when the
hull out-ranges and out-tanks the attacker; (3) passive-vs-passive needs a
detection or forcing mechanic (or doctrine change) before any balance tuning
of those personas is even measurable.

## Ledger evidence

One shared battery ledger (674,657 events, 800 matches) + the runner's
report/summary artifacts, in the local scratch working directory for this
wave (not committed, per SO-0003/SO-0004 convention). Deterministic stub
pilots + seeded engine: the committed contract regenerates equivalent
ledgers. The committed machine summary preserves both projections verbatim.
