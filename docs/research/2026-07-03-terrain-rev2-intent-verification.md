# Terrain rev-2 design-intent verification — `terrain_rev2_intent_v1`

Date: 2026-07-03 (cells ran 2026-07-04T01:47Z). Treatment: `so battery` at
HEAD. Control: fresh matches recorded from the PINNED pre-rev-2 checkout
`fa674e73ed6128289865f0e9c06c3637c434f8e8` via plain `so run` in a detached
scratch worktree (nothing committed from it; registration removed after the
run). Machine summary committed alongside:
[`2026-07-03-terrain-rev2-intent-verification.summary.json`](2026-07-03-terrain-rev2-intent-verification.summary.json).

**Pre-registration honesty evidence:** contract
`contracts_data/experiments/terrain_rev2_intent_v1.yaml` (content hash
`03d0aa5b729f1507ad7f12b27f53b61db1564be12c509bf2e62113c080ed9d1e`), the full
control-arm protocol, and both decision rules were committed in `73957ae`
(2026-07-04T01:46:45Z); the first ledger event (both arms) was emitted at
2026-07-04T01:47:21Z. Both arms completed in full: treatment 100/100 cells
(`stop_reason=target_n_reached`), control 100/100 recordings, zero failures.

## Headline

**Split verdict: the match-length claim is CONFIRMED per the pre-registered
rule; the movement claim is FALSIFIED — decisively, in the wrong direction.**
Median match length rose 24 → 35.5 ticks (rev-2 longer in 100/100 pairs,
p ≈ 1.6e-30) and clears the committed ≥ 35 bar decisively (66/100 rev-2
matches ≥ 35 ticks, Wilson 95% lower bound 0.563 > 0.5). But
movement-per-match FELL 34 → 11 (rev-1 higher in 100/100 pairs, same p):
rev-2 matches for this config are longer with *less* maneuver — more
standing-and-shooting-through-cover, not more movement. Per the
mechanic-measurement doctrine (§3: measurement contradicting the doc means
the DOC is wrong), the terrain rev-2 design doc's "more maneuver" intent
prose should be revised citing this experiment id — flagged here as the
prescribed follow-up, not performed in this measurement lane.

## Design (per the pre-registration)

- Claims under test (terrain rev-2 doc §3): median ticks ROSE from the
  pre-rev-2 baseline (operator-cited median 14-23; committed bar ≥ 35; target
  band 40-60) and movement-per-match ROSE.
- Treatment `rev2_foundry` (via `so battery` at HEAD): berserker-light vs
  sniper-light stub personas (the SO-0004 verification config), 60x60 cover
  foundry, max_ticks 120, seeds 7000-7049 side-swapped (100 cells).
- Control `rev1_foundry` (NOT a battery arm — no flag can restore rev-1;
  the blocking path was deleted in `1a2a277`): same loadouts, same seeds,
  same side-swap and max_ticks, 40x40 wall foundry at the pinned checkout,
  one ledger per cell.
- Rules: (1) median-rise CONFIRMED iff paired sign test rev2 > rev1 rejects
  at p < 0.05 up AND Wilson 95% lower bound of P(rev2 ticks ≥ 35) > 0.5;
  (2) movement-rise CONFIRMED iff paired sign test on MOVEMENT_RESOLVED
  events per match rejects at p < 0.05 up.
- Prereg doc: [`2026-07-03-mechanic-batteries-prereg.md`](2026-07-03-mechanic-batteries-prereg.md).

## Results (100 seed-and-side-matched pairs)

| metric | rev1 (pinned fa674e7) | rev2 (HEAD) | paired sign test |
|---|---|---|---|
| ticks median [95% CI] | 24 [23, 24], IQR 22-26, range 18-35 | 35.5 [35, 37], IQR 34-39, range 31-48 | rev2 up 100/100, p ≈ 1.6e-30 |
| P(ticks ≥ 35) | 1/100 [0.002, 0.054] | 66/100 [0.563, 0.745] | bar clause: PASS (lower bound > 0.5) |
| P(ticks in 40-60 target band) | 0/100 | 18/100 [0.117, 0.267] | target band NOT reached |
| movement/match median [95% CI] | 34 [33, 35], range 26-51 | 11 [11, 11], zero variance | rev1 up 100/100, p ≈ 1.6e-30 |
| fires/match median [95% CI] | 11 [10, 11] | 50.5 [49, 53] | rev2 up 100/100, p ≈ 1.6e-30 |
| min per-mech fires (worst match) | 0 (some matches had a mech never fire) | 20 (≥ 3 bar passes everywhere) | — |
| subject (berserker) win rate | 1.000 [0.963, 1.000] (100-0-0) | 1.000 [0.963, 1.000] (100-0-0) | 100 ties |
| action entropy (all decisions) | 0.895 bits | 1.124 bits | descriptive |
| subject engagement range at fire | (see summary) | median 1 (all point-blank) | descriptive |

Control consistency with the cited baseline: the rev-1 median of 24 sits just
above the operator-cited 14-23 band (44/100 control matches inside it, Wilson
[0.347, 0.538]) — consistent in magnitude, one tick above the band's top for
this stub config.

## Decision-rule evaluation

1. **Median ticks rose: CONFIRMED.** Both clauses pass: sign test decisively
   up (100/100 discordant pairs rev-2-longer, p ≈ 1.6e-30) and the ≥ 35 bar
   clears decisively (Wilson lower bound 0.563 > 0.5). The 40-60 TARGET band
   is NOT reached — the rev-2 median is 35.5, and only 18% of matches land in
   the band (reported separately per the prereg; SO-0004's median 36 on
   fresh seeds said the same thing: the bar clears, the target band does
   not).
2. **Movement rose: FALSIFIED (decisive, opposite direction).** Movement fell
   in every one of 100 pairs (34 → 11 median, p ≈ 1.6e-30). The rev-2 arm's
   movement is CONSTANT at 11 per match (berserker charges exactly 10 cells,
   sniper takes 1 step then holds a covered position) — the rev-2 length gain
   comes from tripled HP and graduated-cover fire (fires 11 → 50.5), not from
   maneuver.

## Honest caveats

- **The comparison measures the whole fa674e7→HEAD ruleset+doctrine bundle,
  not the terrain mechanics in isolation.** The pinned control differs from
  HEAD not only in cover/board/HP but also in the stub personas' own
  decision tables (the sniper's cover-seek doctrine was rewritten as part of
  rev-2). No flag isolates the mechanics; this was the pre-registered,
  disclosed design. In particular the movement collapse is partly the new
  sniper doctrine (hold covered positions) — but that doctrine IS part of
  the shipped rev-2, so the falsified "more maneuver" claim is falsified for
  the ruleset as players get it.
- Config specificity: stub personas on matched light hulls. The operator's
  playtesting baseline (14-23) came from human-observed matches; the control
  median (24) lands adjacent to that band, which supports — but does not
  prove — transferability of the comparison to other pilot/loadout configs.
- The berserker won all 200 matches across both arms, so the win channel
  carries zero information here (100 ties in the paired outcome test); the
  known rev-2 matchup flip from the adaptation replication was a
  light-vs-heavy hull property, not a matched-hull property (quantified in
  the persona-balance report committed alongside).
- `llm_calls` in the battery summary (7,250) are deterministic stub-client
  calls; no network inference ran.

## Verdict

**Claim 1 (longer matches): CONFIRMED** — median 24 → 35.5, decisive at
n=100 pairs, ≥ 35 bar cleared decisively, 40-60 target band NOT reached.
**Claim 2 (more maneuver): FALSIFIED** — movement 34 → 11 per match,
decisive in the opposite direction. Corrective action per doctrine: revise
the terrain rev-2 design doc's intent prose citing
`terrain_rev2_intent_v1`; the "longer matches" intent survives measurement,
the "more maneuver" intent does not (for this config, maneuver was traded
for through-cover attrition).

## Ledger evidence

Treatment: one shared battery ledger (66,242 events, 100 matches) + the
runner's report/summary artifacts. Control: 100 single-match ledgers named
`cell.rev1_foundry.<seed>.<side>.sqlite3` in a labeled control directory.
All in the local scratch working directory for this wave (not committed, per
SO-0003/SO-0004 convention); the pinned SHA + committed seeds + protocol
regenerate equivalent ledgers. The committed machine summary preserves both
projections verbatim.
