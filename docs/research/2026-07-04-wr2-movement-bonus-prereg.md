# W-R2 movement-since-last-fire bonus — PRE-REGISTRATION (SO-0010 follow-up)

> Committed BEFORE the first ledger event of either arm below. The seeds,
> pairing, and PASS/FAIL criterion are fixed here; the results doc (to be
> written after both arms run) reports against them without editing them.
> Amendment of a registered experiment is mechanically refused
> (`battery/registration.py`) — a changed dial is a new experiment id.

Date: 2026-07-04. Runner: `so battery` at HEAD (992731d, the W-R2 movement
bonus commit). Personas are the deterministic `llm/stub.py` doctrine tables —
zero network, zero metered LLM calls, same offline path as
`terrain_rebalance_intent_v1` / `persona_balance_rebalance_v1`.

## Design claim under test

`MOVEMENT_SINCE_FIRE_BONUS = 0.15` (`reducers/weapons.py:77`) lifts the
symmetric matched-light brawl's movement off its stuck 11/match floor, where
equal chassis speed + an always-ready weapon (machine_gun, cooldown 1) made
stationary point-blank trading the rational equilibrium. Asymmetric matchups
already recovered via the cover-cap + shoot-and-scoot doctrine landed at
819023c and are NOT the target of this measurement.

## Matchup

Berserker-light vs sniper-light stub personas — `example_llm_berserker_light`
vs `example_llm_sniper_light` (`contracts_data/loadouts/`). Identical chassis
(`chassis.light.scout_mk1`, equal speed) and identical weapon set
(`weapon.light.machine_gun` cooldown 1 + `weapon.light.shrapnel_thrower`);
they differ only in `pilot_id` (deterministic stub doctrine, `provider: stub`
per `contracts_data/pilots/llm_berserker.yaml` / `llm_sniper.yaml`). Arena
`foundry`, `max_ticks` 120. This is exactly the `rebalance_foundry` arm of
`terrain_rebalance_intent_v1` and the `bers_vs_snip_light` arm of
`persona_balance_rebalance_v1`.

## Static finding bearing on the expected result

`grep` over `src/steel_onslaught/llm/stub.py` shows neither
`_berserker_decision` nor `_sniper_decision` reads `movement_bonus`,
`moved_since_last_fire`, or any accuracy/hit-probability signal — both are
pure geometry/state machines (distance, cover, weapon-ready, LOS, heat,
elapsed_tick via `_parse_observation`). The bonus is applied only inside
fire-resolution (`match/runner.py:816-843`,
`movement_bonus = MOVEMENT_SINCE_FIRE_BONUS if mech.moved_since_last_fire
else 0.0` -> `resolve_hit_probability` in `reducers/weapons.py`), AFTER the
move-vs-fire decision is already made. Once the berserker's
`nearest_distance <= point_blank`, `_berserker_decision` fires every tick
forever and never moves again, regardless of any accuracy incentive — it has
no code path to see one. **The honest pre-declared expectation is therefore
that movement/match most likely stays at or very near the 11 floor for this
stub matchup.** The battery is still run and reported honestly — this is an
inference from a static read, not a measurement.

## Baseline (already committed, pre-movement-bonus, commit 819023c)

11/match, zero variance (95% CI [11, 11], n=100):

- `docs/research/2026-07-04-wr-rebalance-terrain.summary.json`, arm
  `rebalance_foundry`, `movement_per_match.median=11.0` (min=max=11.0).
- `docs/research/2026-07-04-wr-rebalance-results.md`, table row
  `bers_vs_snip_light`, move/match=11.
- Root structural cause: `docs/research/2026-07-03-terrain-rev2-intent-
  verification.md` line 58 ("movement/match median [95% CI] | ... | 11 [11,
  11], zero variance"); lines 81-84 ("the rev-2 arm's movement is CONSTANT at
  11 per match (berserker charges exactly 10 cells, sniper takes 1 step then
  holds a covered position)"). `docs/research/2026-07-04-wr-rebalance-
  results.md` lines 116-121 name this "a structural property, not a
  measurement artifact" and state only a mechanical reward for moving (this
  deferred bonus) could change it.

## Seeds

Seeds 7000-7049 (50 seeds) side-swapped = 100 matched cells,
`pairing_rule: seed_matched_side_swap` — identical to
`terrain_rebalance_intent_v1`'s `rebalance_foundry` arm, so this run is
directly seed-and-side-matched against that already-committed 11/match
zero-variance baseline. No separate control run is required for that arm —
it is itself a full deterministic population over these exact seeds/sides.

For the paired bonus-off scratch arm (arm B, not registered as a permanent
experiment — see below), the SAME 100 seed/side cells are re-run with
`MOVEMENT_SINCE_FIRE_BONUS` temporarily set to `0.0` in a scratch (uncommitted)
edit to `reducers/weapons.py`, then reverted. This reproduces the dial state
of the already-committed 819023c baseline under HEAD's runner code, as a
same-session paired check (no separate deterministic control run is strictly
required given the diff-confirmed dial equivalence, but is executed anyway per
instruction for a direct paired comparison).

## Registered experiment

`wr2_movement_bonus_v1` (`contracts_data/experiments/wr2_movement_bonus_v1.yaml`)
— new experiment id per SO-0010 convention (amending a recorded experiment_id
is mechanically refused). Arm `rebalance_foundry`, same loadouts/arena/seeds/
pairing as `terrain_rebalance_intent_v1`.

## PASS criterion (committed BEFORE running)

PASS iff BOTH:

- (a) movement/match is no longer constant/zero-variance at 11 across the 100
  cells (a detectable population-level shift, not isolated seed noise), AND
- (b) the median movement/match over the 100 seed-matched cells is >= 15 —
  chosen as a magnitude bar representing a real behavior change (not a
  +1/+2-tick rounding artifact) while staying well short of the rev-1
  reference of 34 and not demanding more than a single 0.15 accuracy dial
  could plausibly deliver.

FAIL iff movement/match median stays at or near 11 (<=12) or remains
zero/near-zero variance. Given the static-code finding above, **FAIL is the
a priori expected outcome for this stub-only matchup.**

## If FAIL

Report it as-is — the pre-registered battery re-measurement is the source of
truth. Do NOT retune the bonus magnitude to force a pass. The next probe to
recommend is a WIRING change, not a magnitude change: thread the accuracy
delta (or an explicit reposition-incentive) into the stub personas' own
move-vs-hold decision functions (`llm/stub.py` `_berserker_decision` /
`_sniper_decision`), since the current bonus only touches fire-resolution
math after the decision is already locked in — or run this same battery
against an LLM-pilot population (not the deterministic stub) that can
actually read an accuracy incentive from its prompt/exemplars, which the stub
structurally cannot.

## N

100 (50 seeds x 2 sides, seed_matched_side_swap).
