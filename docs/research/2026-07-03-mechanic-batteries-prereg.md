# Pre-registration: first three battery experiments (cards / terrain rev-2 / persona balance)

Date: 2026-07-03. Committed BEFORE the first pre-registered cell of any of the
three experiments runs — the commit timestamp of this file (and of the three
experiment contracts committed alongside it) versus the ledger event
timestamps is the honesty evidence. Runner: `so battery` at HEAD
(`4273ed924c762f4ba73f02de9bd1df926ad6d1cf`, the W-D battery-runner commit).
Stub arms only — no LLM infrastructure is touched (deepseek DEGRADED,
OpenRouter unkeyed, qwen27 retired; nothing in these batteries needs a live
model).

Experiment contracts committed with this file (the registration guard refuses
content drift once any match is recorded against an id):

- `contracts_data/experiments/cards_on_off_match_quality_v1.yaml`
- `contracts_data/experiments/terrain_rev2_intent_v1.yaml`
- `contracts_data/experiments/persona_balance_rev2_v1.yaml`

Supplementary metric computation is ALSO fixed in this commit:
`scripts/battery_quality_metrics.py` (match-length / movement / fire
distributions with distribution-free order-statistic 95% median CIs, action
Shannon entropy, and seed-and-side-matched paired sign tests reusing
`learning/stats.py::exact_binomial_sign_test` / `wilson_interval` as-is). The
`so battery` stats projection (Wilson win-rate CIs, seed-matched McNemar
arm-vs-arm, TV divergence, engagement profile, per-arm `stop_reason`) is the
other half of every readout.

Amendment policy (battery-statsig design §2): once any cell is recorded, no
edits — a change is a NEW experiment id. No seeds will be added after seeing
results; an underpowered verdict at the pre-registered N is reported as
underpowered.

## Scout disclosure (design-time feasibility checks, disjoint seeds)

Before pre-registering, feasibility was scouted on seeds 100-102 (never part
of any pre-registered battery):

- Pinned pre-rev-2 checkout, berserker-light vs sniper-light, foundry:
  matches end by destruction at 19-29 ticks (consistent with the operator's
  14-23 median baseline claim).
- HEAD, proof heuristic loadouts, foundry / open_field: decisive endings at
  ~32 / ~23 ticks (cards off).
- HEAD, sniper vs opportunist persona override, foundry: stalls to the
  120-tick cap (both doctrines hold position) — so draw-rate is registered as
  a first-class outcome below, not discovered post hoc.
- The committed smoke battery `cards_on_off_smoke_v1` (seeds 4000-4009,
  open_field) was re-run into a fresh scratch ledger to prove the runner and
  the metrics script end-to-end before this registration. Its seeds/config
  are disjoint from everything below.

Seed-range disjointness ledger (previously used: 100-103 scouts, 200-209
smoke adaptation, 300-329 powered replication, 4000-4009 cards smoke,
5000-5199 stub adaptation, 9101-9116 SO-0004, 12345 tuned-duel trace):

| experiment | seeds | cells/arm |
|---|---|---|
| cards_on_off_match_quality_v1 | 6000-6099 | 200 |
| terrain_rev2_intent_v1 (both arms) | 7000-7049 | 100 |
| persona_balance_rev2_v1 | 8000-8099 | 200 |

All ledgers, battery reports, and control-cell recordings live in a local
scratch working directory (not committed, per SO-0003/SO-0004 convention).
Stub pilots are deterministic and the engine is seeded, so the committed
contracts + this protocol regenerate equivalent ledgers.

---

## (a) `cards_on_off_match_quality_v1` — cards ON vs OFF match quality

**Question** (mechanic-measurement §6(a)): does enabling Phase-1 cards change
match quality? Phase 1 has no cost-asymmetry claim to test, so the metrics
are the §2b mechanic-quality set, not per-card power. Both heuristic pilots
are hand-constrained when cards are on, and the opening deal draws from the
shared match RNG, so ON differs from OFF through both the action space and
the RNG stream.

- **Arms:** `cards_off` / `cards_on`; proof_blue_aggressive_hunter (subject)
  vs proof_red_predictive_ironclad; foundry; max_ticks 200.
- **N:** 100 seeds x 2 sides = 200 cells/arm (Wilson half-width ~±0.07 at
  p=0.5 on the win-rate channel). No early-stop rule: expected `stop_reason`
  is `target_n_reached` for both arms; anything else is reported as the
  deviation it is.
- **Primary decision rules:**
  1. *Win-rate channel:* the battery report's seed-matched arm-vs-arm paired
     comparison (`paired_comparison`, McNemar framing over 100 seed-level
     side-swapped pairs). DECISIVE iff the paired CI excludes 0.5.
  2. *Match length:* paired sign test on ticks over the 200 (seed, side)
     pairs (`exact_binomial_sign_test`, ties dropped). DECISIVE iff two-sided
     p < 0.05; direction reported.
- **Secondary (descriptive, CIs stated, no accept/reject):** movement and
  fire activity per match (medians + order-statistic 95% CIs + paired sign
  tests), pooled action-category Shannon entropy per arm, the battery's TV
  divergence and engagement-range profile, draw rates with Wilson CIs, and
  the persona-spread reading |win_rate − 0.5| per arm (one loadout pair, so
  spread reduces to this pair's distance from parity).

## (b) `terrain_rev2_intent_v1` — terrain rev-2 design-intent verification

**Claims under test** (terrain rev-2 doc §3, mechanic-measurement §3): the
rev-2 ruleset (graduated cover, 60x60 foundry, HP x3.5) RAISED median match
length from the pre-rev-2 baseline (operator-cited median 14-23; target band
40-60; committed verification bar: median >= 35) and RAISED
movement-per-match (more maneuver, not just longer stalls).

- **Treatment arm** (`rev2_foundry`, via `so battery` at HEAD):
  example_llm_berserker_light (subject) vs example_llm_sniper_light, foundry,
  max_ticks 120 — the SO-0004 verification configuration. Seeds 7000-7049,
  side-swapped: 100 cells.
- **Control arm** (`rev1_foundry`, NOT a battery arm): no config flag can
  restore rev-1 mechanics (the hard-block path was deleted in `1a2a277`), so
  control cells are fresh matches recorded from the PINNED pre-rev-2 checkout
  `fa674e73ed6128289865f0e9c06c3637c434f8e8` in a detached scratch worktree
  (`uv sync`'d, never committed from, worktree registration removed when
  done), via plain `so run`:
  - same seeds 7000-7049, same side-swap: side `a` = berserker-light seat A /
    sniper-light seat B; side `b` = loadout files swapped (berserker in seat
    B) — identical to the battery cell convention (subject sits in
    `mech.a.01` on side a, `mech.b.01` on side b).
  - `--arena foundry` (the rev-1 40x40 wall foundry as committed at that
    SHA), `--max-ticks 120`, no overlays, loadout-resolved stub pilots.
  - one ledger per cell, named `cell.rev1_foundry.<seed>.<side>.sqlite3`, in
    a clearly-labeled control directory in local scratch.
- **Primary decision rules** (evaluated by `battery_quality_metrics.py` over
  the 100 seed-and-side-matched pairs):
  1. *Median ticks rose:* CONFIRMED iff the paired sign test on ticks
     (rev2 > rev1) rejects at two-sided p < 0.05 with rev2 greater in the
     majority of discordant pairs, AND the Wilson 95% lower bound of
     P(rev2 ticks >= 35) exceeds 0.5 (i.e. the rev-2 median clears the
     committed >= 35 bar decisively). Whether the rev-2 median lands inside
     the 40-60 TARGET band is reported separately and honestly (SO-0004
     measured median 36 — the bar clears; the target band may not).
  2. *Movement rose:* CONFIRMED iff the paired sign test on
     movement-per-match (MOVEMENT_RESOLVED events, both mechs) rejects at
     two-sided p < 0.05 with rev2 greater in the majority of discordant
     pairs.
- **Secondary (descriptive):** medians + order-statistic CIs both arms
  (ticks, movement, fires), the control arm's consistency with the cited
  14-23 baseline band, per-mech fire counts vs the >= 3 bar, subject
  (berserker) win rate per arm with Wilson CIs — the known rev-2 matchup flip
  is expected to show here; it is context, not a claim under test.
- **Provenance rule for the report:** control = pinned `fa674e7` via plain
  `so run` with scripted seeds; treatment = HEAD via `so battery`. Stated in
  every table.

## (c) `persona_balance_rev2_v1` — persona win-rate balance on rev-2

**Question:** quantify stub-persona balance on the rev-2 ruleset with
matched-hull pairs, plus the asymmetric-hull matchup shape that produced the
0/200 degeneracy finding (adaptation powered replication). MEASUREMENT ONLY —
no rebalancing, no dial changes; this is the baseline the rebalance work
cites.

- **Arms** (subject = loadout_a_ref; foundry; max_ticks 120; seeds
  8000-8099, side-swapped -> 200 cells/arm):
  1. `bers_vs_snip_light` — identical light hulls, berserker vs sniper.
  2. `bers_vs_opp_light` — identical light hulls, berserker vs opportunist
     (new data contracts committed with this file: `pilot.llm.opportunist`
     stub pilot + `example_llm_opportunist_light` loadout, module-identical
     to the other light loadouts).
  3. `snip_vs_opp_light` — identical light hulls, sniper vs opportunist.
  4. `bers_light_vs_snip_heavy` — asymmetric hulls (new
     `example_llm_sniper_heavy` loadout, module-identical to
     example_predictive_heavy): the degenerate matchup's shape at
     pre-registered N. (Deviation from the replication's exact config,
     disclosed: its A-side hull was example_aggressive_light, which carries a
     targeting_assist gizmo the berserker-light hull lacks.)
- **Pre-registered balance bands** (per arm, decisive-only subject win rate
  with Wilson 95% CI):
  - BALANCED: CI overlaps [0.45, 0.55].
  - IMBALANCED: CI disjoint from [0.45, 0.55].
  - FULLY DEGENERATE: CI upper bound < 0.05 or lower bound > 0.95.
  - STALEMATE-DEGENERATE (orthogonal): draw-rate Wilson 95% lower bound >
    0.5 (scouting says `snip_vs_opp_light` will likely land here; the win
    channel of such an arm is reported as saturated-by-draws, with whatever
    decisive_n exists).
  - UNDERPOWERED: decisive_n low enough that the CI half-width exceeds
    0.15 — reported as underpowered, never padded with extra seeds.
- **No cross-arm paired tests are registered** (different subjects per arm);
  the readout is per-arm CIs plus descriptive quality metrics (ticks,
  activity, entropy) per arm.
