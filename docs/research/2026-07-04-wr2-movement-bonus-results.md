# W-R2 movement-since-last-fire bonus — measured result (SO-0010 follow-up)

Pre-registration: `docs/research/2026-07-04-wr2-movement-bonus-prereg.md`
(committed dcf085f, before the first ledger event). Experiment contract:
`contracts_data/experiments/wr2_movement_bonus_v1.yaml`.

## Design claim under test

`MOVEMENT_SINCE_FIRE_BONUS = 0.15` (commit 992731d, `reducers/weapons.py:77`)
was claimed to lift the symmetric matched-light brawl's movement off its
stuck 11/match floor.

## Method

Two paired arms on the identical 100 seed-matched cells (seeds 7000-7049,
`seed_matched_side_swap`), berserker-light vs sniper-light stub personas,
arena `foundry`, `max_ticks` 120 — same matchup as
`terrain_rebalance_intent_v1`'s `rebalance_foundry` arm.

- **Arm A (bonus ON, HEAD 992731d):** registered experiment
  `wr2_movement_bonus_v1`, run via `so battery` against
  `/tmp/so-wr2/movement_bonus.sqlite3`, projected with
  `scripts/battery_quality_metrics.py`.
- **Arm B (bonus OFF, scratch):** `MOVEMENT_SINCE_FIRE_BONUS` temporarily set
  to `0.0` in `reducers/weapons.py` (uncommitted edit, reverted immediately
  after the run — confirmed zero diff via `git diff` post-revert), run under
  a scratch, unregistered experiment id
  (`wr2_movement_bonus_v1_off`, not committed to the repo), same seeds/arm.

## Result

| arm | movement/match median | mean | min | max | 95% CI | variance |
|---|---|---|---|---|---|---|
| A — bonus ON (0.15, HEAD) | 11.0 | 11.0 | 11.0 | 11.0 | [11.0, 11.0] | zero |
| B — bonus OFF (0.0, scratch) | 11.0 | 11.0 | 11.0 | 11.0 | [11.0, 11.0] | zero |

**Delta (A - B): 0.0 movement/match.** Both arms reproduce the
already-committed pre-movement-bonus baseline
(`docs/research/2026-07-04-wr-rebalance-terrain.summary.json`, arm
`rebalance_foundry`, `movement_per_match.median=11.0`) exactly, confirming
the code-diff finding that no other dial changed between the two dial
commits relevant to this stub path (`819023c` -> `3d8d542`: only
`llm/pilot.py` / `llm/providers.yaml`, LLM-provider wiring not touched by the
deterministic stub battery).

Full projected stats: `docs/research/2026-07-04-wr2-movement-bonus.summary.json`
(arm A). Arm B's projection was inspected in-session and not persisted to
disk (scratch dial state; persisting it would misleadingly suggest a
permanent 0.0 experiment exists in the repo).

## PASS criterion (pre-declared)

PASS iff (a) movement/match no longer constant/zero-variance at 11, AND (b)
median >= 15.

**Result: FAIL.** Neither condition holds — movement/match is exactly 11,
zero variance, in both arms, n=100 each. This is the a priori expected
outcome stated in the prereg doc's static-code finding, not a surprise.

## Why (confirmed, not just inferred)

The static finding from the prereg doc is confirmed by the paired measurement:
`llm/stub.py`'s `_berserker_decision` / `_sniper_decision` are pure
geometry/state-machine functions with no read access to
`movement_bonus`/`moved_since_last_fire`/any accuracy signal. The bonus is
applied only inside fire-resolution math, strictly after the move-vs-fire
decision is locked in. Once the berserker reaches point-blank range it fires
every tick forever by construction and never moves again — there is no
mechanical path for a fire-resolution-only accuracy bonus to change a
decision function that never inspects it. Toggling the bonus 0.15 -> 0.0
changed win rate marginally (54% -> 51%, both within the ±0.096 Wilson CI of
each other — noise, not signal) and changed nothing about movement.

## Recommendation

Do not retune `MOVEMENT_SINCE_FIRE_BONUS` to a larger magnitude (0.20/0.25,
etc.) — the measured mechanism shows the dial is invisible to the decision
layer at any magnitude; it only reshapes hit probability after movement is
already decided. The next probe should be a WIRING change, not a magnitude
change:

1. Thread the accuracy delta (or an explicit reposition-incentive) into the
   stub personas' own move-vs-hold decision functions
   (`llm/stub.py::_berserker_decision` / `_sniper_decision`), so the
   geometry/state-machine logic can actually weigh "reposition for the
   accuracy bonus" against "hold point-blank." This is the mechanical fix
   the current commit's own message names as unresolved by construction.
2. Alternatively, re-run this exact battery against an LLM-pilot population
   (not the deterministic stub) that can read an accuracy incentive from its
   prompt/exemplars — a lever the stub structurally cannot respond to.

## Honesty note

No seed cherry-picking; no post-hoc criterion change. Both arms used the
identical 100 pre-registered seed/side cells. The FAIL matches the
pre-declared expectation exactly and is reported as measured, not narrated
around.
