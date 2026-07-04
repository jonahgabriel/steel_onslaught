# Cards ON vs OFF match quality — `cards_on_off_match_quality_v1`

Date: 2026-07-03 (cells ran 2026-07-04T01:47-01:48Z). Runner: `so battery` at
HEAD. Machine summary committed alongside:
[`2026-07-03-cards-on-off-match-quality.summary.json`](2026-07-03-cards-on-off-match-quality.summary.json)
(battery stats projection + quality-metrics projection, verbatim).

**Pre-registration honesty evidence:** contract
`contracts_data/experiments/cards_on_off_match_quality_v1.yaml` (content hash
`c14dd14d11d684bf5df5946be2cb162c57978ff543919eff2894c8624355d19c`), decision
rules, and the metric script were committed in `73957ae`
(2026-07-04T01:46:45Z); the first ledger event was emitted at
2026-07-04T01:47:21Z — 36 seconds later. No seeds were added after results
were seen; both arms ran to `stop_reason=target_n_reached` (200/200 cells
each, 400/400 total).

## Headline

**DECISIVE on both pre-registered primaries: enabling Phase-1 cards
transforms match quality for the heuristic proof pair.** Match length
explodes from a constant 32 ticks to median 176 [95% CI 171-179] — a 5.5x
increase, with 25/200 cells (12.5% [8.6%, 17.8%]) hitting the 200-tick cap as
draws. Every one of the 200 seed-and-side-matched pairs ran longer with cards
ON (sign test p ≈ 1.2e-60). The win-rate channel also moved decisively — but
only through draws: the blue subject lost every decisive cell in BOTH arms
(0/200 OFF, 0/175 ON), and cards ON converted 22/100 seeds from loss to
mixed/draw (McNemar p < 1e-4, decisive per the battery projection).

## Design (per the pre-registration)

- Arms: `cards_off` / `cards_on`; proof_blue_aggressive_hunter (subject) vs
  proof_red_predictive_ironclad; foundry (rev-2); max_ticks 200; seeds
  6000-6099 side-swapped (200 cells/arm). Both heuristic pilots are
  hand-constrained when cards are on; the opening deal draws from the shared
  match RNG.
- Primary 1 (win channel): battery seed-matched arm-vs-arm paired comparison;
  decisive iff paired CI excludes 0.5. Primary 2 (length): paired sign test
  on ticks over 200 (seed, side) pairs, p < 0.05.
- Prereg doc: [`2026-07-03-mechanic-batteries-prereg.md`](2026-07-03-mechanic-batteries-prereg.md).

## Results

Battery stats projection (subject win rate over decisive cells, Wilson 95%):

| arm | target_n | achieved_n | decisive_n | W-L-D | win_rate | 95% CI | CI half-width | stop_reason |
|---|---|---|---|---|---|---|---|---|
| cards_off | 200 | 200 | 200 | 0-200-0 | 0.000 | [0.000, 0.019] | ±0.009 | target_n_reached |
| cards_on | 200 | 200 | 175 | 0-175-25 | 0.000 | [0.000, 0.021] | ±0.011 | target_n_reached |

Arm-vs-arm (100 seed-level side-swapped pairs, McNemar/exact sign test):
cards_on better on 22 seeds, cards_off better on 0, 78 concordant →
p = 0.0000 (reported to 4 places by the projection; the raw two-sided value
is ~4.8e-7), **DECISIVE** — the paired CI [0.851, 1.000] for cards_on
excludes 0.5. Direction: every seed-level shift was loss→draw; the subject
never won a cell in either arm, so the win channel moved without anyone new
winning.

Match-quality metrics (per arm; medians with distribution-free 95% CIs):

| metric | cards_off | cards_on | paired sign test (on vs off) |
|---|---|---|---|
| ticks | 32 [32, 32] (zero variance) | 176 [171, 179], IQR 158-188, max 200 | 200/200 up, p ≈ 1.2e-60 |
| movement/match | 14 [14, 14] | 78 [77, 79] | 200/200 up, p ≈ 1.2e-60 |
| fires/match | 13 [13, 13] | 59 [57, 62] | 200/200 up, p ≈ 1.2e-60 |
| action entropy (all decisions) | 1.885 bits | 2.081 bits | descriptive |
| action entropy (subject) | 1.554 bits | 1.714 bits | descriptive |
| TV divergence (subject actions) | — | 0.0847 | descriptive |
| engagement range (subject fires) | median 10 (10-13) | median 2 (1-25) | descriptive |
| draw rate | 0.000 [0.000, 0.019] | 0.125 [0.086, 0.178] | 25 loss→draw cells |

Persona-spread reading (pre-registered as descriptive): |win_rate − 0.5| =
0.5 in both arms — this loadout pair is fully lopsided toward the red
ironclad with or without cards; cards did not restore competitiveness, they
lengthened the losing.

## Honest caveats

- **The OFF arm has zero aggregate variance.** All 200 OFF cells produced the
  identical top-line trajectory: 32 ticks, 13 fires, 14 moves, red wins —
  regardless of seed AND seat. (Event streams differ in low-level
  hit-resolution detail — 287-298 events per match — but no roll ever changed
  an aggregate.) The OFF arm is effectively one deterministic trajectory
  replicated 200 times, so its "n=200" carries far less independent
  information than the ON arm's genuinely seed-varying distribution
  (ticks 125-200). The paired tests remain valid; the CI widths on OFF-arm
  aggregates should not be read as evidence of a measured distribution.
- **Observed mechanism vs inference.** Observed: with cards ON the subject's
  action mix gains heavy venting (5,090 subject vents vs 400 OFF) and remains
  rare; fires happen at point-blank (median range 2 vs 10). Inference (marked
  as such): the hand constraint throttles both pilots' preferred actions —
  a pilot without the right card in hand substitutes or holds — which cuts
  effective damage throughput enough to stretch time-to-kill toward the tick
  cap. Phase-1 card balance (deal rates vs the heuristics' action demand) is
  the lever this finding hands to the balance loop.
- The 12.5% ON-arm draw rate is cap-truncation (all 25 draws at exactly 200
  ticks), so the ON-arm length distribution is right-censored; the true
  median is unaffected (176 < 200) but the mean and max are floor values.
- Win-rate channel saturation: with the subject at 0 wins in both arms, this
  battery says nothing about cards' effect on *who wins* in a competitive
  pairing — that needs a non-degenerate loadout pair (see the persona-balance
  report committed alongside for how lopsided the current pairs are).

## Verdict

**DECISIVE (both primaries), per the pre-registered rules.** Enabling
Phase-1 cards changes match quality massively for this pair: +144 ticks
median length (5.5x), +64 moves and +46 fires per match, +0.2 bits action
entropy, a point-blank engagement shift, and 12.5% cap-draws where the OFF
arm had none. `stop_reason=target_n_reached` on both arms; no early stop, no
truncation, no seed additions.

## Ledger evidence

Shared battery ledger (476,357 events, 400 matches), the runner's
`report.md`/`summary.yaml`/`summary.json`, and the quality-metrics JSON live
in the local scratch working directory for this wave (not committed, per
SO-0003/SO-0004 convention). Stub/heuristic pilots and a seeded engine make
the committed contract + runner regenerate equivalent ledgers; the committed
machine summary preserves both projections verbatim.
