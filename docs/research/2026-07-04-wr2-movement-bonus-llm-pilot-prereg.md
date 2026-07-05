# W-R2 movement-since-last-fire bonus — LLM-PILOT follow-up PRE-REGISTRATION (SO-0011)

> Committed BEFORE the first ledger event of `wr2_movement_bonus_llm_pilot_v1`.
> The endpoint/model, seeds, pairing, and PASS/FAIL criterion are fixed here;
> the results doc (written after the battery runs) reports against them
> without editing them. Amendment of a registered experiment is mechanically
> refused (`battery/registration.py::ExperimentAmendedError`) — a changed dial
> is a new experiment id, exactly as `wr2_movement_bonus_llm_pilot_v1` is
> itself a new id relative to the stub-only `wr2_movement_bonus_v1`.

## Why this follow-up exists

`wr2_movement_bonus_v1` (stub battery, `docs/research/2026-07-04-wr2-movement-
bonus-results.md`) FAILed: movement/match delta 0.0 (11/match both bonus-ON
and bonus-OFF, n=100 each), because `llm/stub.py`'s `_berserker_decision` /
`_sniper_decision` are pure geometry/state machines with no read access to
`movement_bonus`/`moved_since_last_fire` — the bonus only reshapes
fire-resolution accuracy AFTER the move-vs-fire decision is already locked.
That doc's own recommendation named this exact follow-up: re-run the identical
matchup against an LLM-pilot population that can (in principle) read
behavioral doctrine from its persona prompt, since the stub structurally
cannot.

## Endpoint / model (recon, verified this session)

- **Provider:** `qwen35` (`src/steel_onslaught/llm/providers.yaml`), model
  `Qwen3.6-35B-A3B`, served via vLLM at `http://<tailnet-201-5090>:8000` — the
  `.201` 5090 box, reached over Tailscale from this Mac.
- Reachability re-verified this session: `curl -m 8 http://<tailnet-201-5090>:8000/v1/models`
  -> HTTP 200.
- GLM (`https://api.z.ai/api/coding/paas/v4/chat/completions`): HTTP 429,
  weekly/monthly quota exhausted (resets 2026-07-09) — not usable now.
- OpenRouter: `OPENROUTER_API_KEY` absent from this Mac's env/dotfiles — fails
  closed by design, not probed.
- `.200` Mac Studio (<tailnet-200-macstudio>): ICMP reachable, no HTTP model server
  answered on the checked ports — not usable now.
- Endpoint address supplied at runtime by a NEW, gitignored
  `src/steel_onslaught/llm/providers.local.yaml` (`endpoints: {qwen35: "http://
  <tailnet-201-5090>:8000/v1/chat/completions"}`) — never committed, per the
  existing `providers.yaml` header convention.

## Arm design

Same matchup/geometry as the stub baseline and `wr2_movement_bonus_v1`:
berserker-light vs sniper-light (`example_llm_berserker_light` /
`example_llm_sniper_light`), arena `foundry`, `cards_enabled: false`,
`max_ticks: 120`, `pairing_rule: seed_matched_side_swap`. HEAD carries
`MOVEMENT_SINCE_FIRE_BONUS = 0.15` (commit 992731d) — this run does NOT touch
that dial; only the provider binding changes.

**Provider binding — both seats on the SAME provider.** A new overlay,
`contracts_data/pilots/overlays/qwen35_berserker.yaml` (`target:
pilot.llm.berserker, parameters: {provider: qwen35}`), sibling of the
existing `qwen35.yaml` (`target: pilot.llm.sniper`). The registered
experiment's single arm (`qwen35_foundry`) binds
`overlay_refs: [qwen35_berserker, qwen35]` — positionally bound to
`loadout_a_ref`/`loadout_b_ref` and traveling WITH the loadout through the
side-swap (`contracts/experiment.py::ModelSOBatteryArm` docstring). Both
seats therefore always resolve to qwen35 regardless of side, so any movement
delta is attributable to persona-doctrine reasoning under an LLM, not a
provider-quality asymmetry. Execution is stock `so battery
wr2_movement_bonus_llm_pilot_v1` — no custom driver script was needed; arm-
level `overlay_refs` is a first-class field the stock runner already resolves
(`battery/runner.py::_prepare_arm`/`_prepare_seat`), unlike the exemplar-refs
surface which does require a driver.

## Latency reality-check (measured this session, BEFORE the registered battery ran)

A one-shot `so run` timing probe — seed 7000, same loadouts/overlays/arena,
ledger `/tmp/so-wr2-llm/probe_seed7000.sqlite3` (a throwaway ledger, never
registered under any experiment_id, not part of the battery) — was killed by
a 2-minute tool timeout at tick 6 (unscored, no MATCH_SCORED; discarded, not
counted as data). Ledger timestamps from that probe:

- Tick 1: BOTH mechs' LLM calls hit the provider's 30s client timeout
  (`LLM call failed: timed out` x2) — REMAIN fallback, ~82s for tick 1 alone.
- Ticks 2-6: latencies varied widely per call: 0.6s, 0.66s, 1.1s, 1.6s, 2.6s,
  3.1s, 12s, 20s (all `llm_completion_resolved` timestamps minus their
  `llm_completion_requested` timestamps, both mechs, 2 calls/tick in the
  non-registers per-tick decide() loop).
- Overall: 6 ticks in ~114s wall -> ~19s/tick average, dominated by the
  occasional near-ceiling call rather than a stable per-call cost.

At ~19s/tick and a match length in the tens of ticks (the stub baseline's
median for this exact matchup was 47 ticks — an LLM population may differ,
but no faster measurement exists yet), a full match projects to roughly
10-20+ minutes, and the originally-registered 10-seed/20-cell battery
(`seed_range_count: 10` in the first draft of
`wr2_movement_bonus_llm_pilot_v1.yaml`) projects to several hours of
sequential wall-clock — impractical within this session.

**Disclosed reduction, decided BEFORE running the registered battery:**
`seed_range_count` cut from 10 to **3** in the committed contract (seeds
7000-7002) x `seed_matched_side_swap` = **6 cells total**. This is a
latency-driven re-disclosure per the operator's own pre-stated rule ("if
early cells show materially different latency once actually timed in-match,
the reduction must be re-disclosed, not silently re-sized") — the reduction
happened before any cell of `wr2_movement_bonus_llm_pilot_v1` itself scored,
based on a throwaway timing probe outside the registered ledger, not on
peeking at battery results.

**N: 6** (3 seeds x 2 sides), down from the originally-planned 20.

## PASS criterion (committed BEFORE running, proportional restatement for N=6)

Original criterion (N=20): PASS iff median movement/match >= 14 AND >= 15/20
(75%) of matches individually show movement > 11. Restated for the disclosed
N=6, same thresholds, proportional count:

**PASS iff BOTH:**
- (a) median movement/match across the 6 scored cells is **>= 14**
  (at least +3 over the 11/match stub floor), AND
- (b) **>= 5 of the 6 matches** (the ceiling of 75% of 6 = 4.5) individually
  show a MOVE-resolved event count strictly greater than 11.

**FAIL otherwise** (median <= 11, or fewer than 5/6 matches exceed 11).
**MARGINAL** is reported if the two conditions disagree (e.g. median clears
14 but fewer than 5/6 matches individually exceed 11, or vice versa) — this
label is not in the original binary PASS/FAIL text but is used here honestly
because N=6 is small enough that one discordant cell can flip a sub-condition
without changing the qualitative picture; it is reported, not resolved in
either direction.

Movement metric definition: identical to the stub battery's `moveMed` —
MOVE-resolved event count per match, via `scripts/battery_quality_metrics.py`
`movement_total` (the same script, same field, used for
`wr2_movement_bonus_v1`'s stub result).

## Incentive-visibility note (carried forward, must ride with any result)

**FALSE.** Traced the full observation/prompt path (recon, this session):
`pilot_tick.py::_estimated_hit_probability` (the only numeric accuracy signal
surfaced to the LLM, via `pilot.py::_serialize_observation` as
`estimated_hit_probability: X.XX`) computes only
`best_accuracy * best_confidence * (1 - cover_penalty)` — it never reads
`mech.moved_since_last_fire` and never adds `MOVEMENT_SINCE_FIRE_BONUS`.
`moved_since_last_fire` is never threaded into `ModelSOPilotObservation` or
any LLM-visible field. `contracts_data/pilots/personas/berserker.yaml` /
`sniper.yaml` (the entire system prompt) make no mention of moving improving
accuracy or shoot-and-scoot. **An LLM pilot on this exact wiring has no way to
perceive the moved-shooter accuracy bonus from its prompt** — the same
structural blindness the stub battery found, for a different mechanical
reason (stub personas ignore dynamic signal by design; here the signal simply
is not wired into the observation at all). A rise in movement in this arm, if
observed, shows LLM-vs-stub behavioral divergence, NOT incentive-sensing.
Testing the stronger claim ("because the LLM perceives the bonus") needs a
separate follow-up arm with the observation/prompt deliberately amended to
surface the bonus — explicitly out of scope here.

## Registered experiment

`wr2_movement_bonus_llm_pilot_v1`
(`contracts_data/experiments/wr2_movement_bonus_llm_pilot_v1.yaml`) — new
experiment id (amending `wr2_movement_bonus_v1` is mechanically refused, and
would be wrong regardless: this run changes the provider binding, not just a
dial). Single arm `qwen35_foundry`.

## Comparison basis

Against the committed stub floor: `wr2_movement_bonus_v1` arm
`rebalance_foundry`, movement/match median 11.0, zero variance, n=100
(`docs/research/2026-07-04-wr2-movement-bonus.summary.json`). No paired
bonus-OFF qwen35 arm is run in this pass (the stub paired check already
isolated the bonus dial's effect at 0.0 delta on the stub path; re-running a
second full LLM arm at 0.0 would double the already-tight wall-clock budget
for no comparative benefit here, since the LLM arm's comparison target is
"does provider=LLM change movement vs provider=stub," not the bonus dial
itself). Comparison used: **qwen35 (bonus ON, HEAD) vs the committed stub
11/match floor.**

## If FAIL or MARGINAL

Report as measured. Do NOT retune `MOVEMENT_SINCE_FIRE_BONUS` to force a
pass — this is a measurement-lane run; production balance code is untouched
(verified via `git diff --stat` before commit, see the results doc). Do not
cherry-pick which of the 6 cells to report.

## N

6 (3 seeds x 2 sides, `seed_matched_side_swap`), reduced from the originally
planned 20 for the latency reasons disclosed above, before this experiment's
first cell ran.
