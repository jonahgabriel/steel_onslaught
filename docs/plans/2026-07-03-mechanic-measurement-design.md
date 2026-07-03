# Mechanic measurement: ablation, design-intent verification, auto-balance

> **Status:** design note (2026-07-03). Rides
> `2026-07-03-battery-statsig-design.md`'s runner as its execution substrate
> (cross-ref added there, see bottom of this doc). Reads
> `2026-07-03-card-system-design.md` for the `cards_enabled` opt-in
> precedent and the drop-in extension model, `2026-07-03-terrain-rev2-cover-scale.md`
> for its verification bar (§3 there is the template §3 below generalizes),
> and `docs/research/2026-07-02-eval-framework-reuse-survey.md` (R4) for
> what platform A/B machinery does and does not already exist.
> **Operator briefs (2026-07-03):**
> > "add functionality to measure cards to see if they are overpowered for
> > their cost — maybe automated experiments for rebalancing"
> > "we already have A/B testing built into omninode"
> > "we can even do measurements of all mechanics, not just card buying"

## 1. Thesis

Every mechanic is ablatable config; the battery runner measures anything.
This is not a new capability to invent — it is a generalization of a
pattern that already shipped.

**Precedent, verified against source, not assumed.** Card system Phase 1
landed behind `cards_enabled: bool = False` on both `MatchRunner.run()`
(`src/steel_onslaught/match/runner.py:200`) and `assemble_match_live()`
(`src/steel_onslaught/match/composition.py:71`). The runner's own comment
states the honesty property directly: "Opt-in per match: when disabled (the
default), no hands are dealt, observations carry an empty hand, and pilots
behave exactly as before — so every non-card match (and the proof-of-life
suite) is byte-identical" (`match/runner.py:255-258`). That claim is
enforced, not just asserted in prose:
`tests/match/test_runner_cards.py::test_cards_disabled_emits_no_card_events`
proves the OFF path emits zero card events and `final.hands == {}`, and
`tests/cards/test_fold_ignores_card_events.py` proves the fold keeps
combat/mech state byte-identical when `HAND_DEALT` never fires ("Because
`hands` defaults empty, a match that emits no HAND_DEALT keeps state
equality and replay-validity exactly as before").

**That IS mechanic ablation.** A boolean flag gating a mechanic, with a
proven-identical OFF path, is the minimum viable ablation arm: run the same
seeds with the flag on, run them with the flag off, diff the outcomes. The
generalization this doc proposes is not a new mechanism — it's recognizing
`cards_enabled` as the first instance of a pattern and applying it
everywhere:

- **Cover vs walls** (terrain Rev 2) is a `cover_penalty` curve parameter —
  ablate by comparing the new graduated-penalty model against a
  `cover_penalty: 0` control (mechanically equivalent to the old
  hard-block... actually not equivalent, since movement-through is also new;
  the honest ablation arm is "Rev 2 cover model" vs "Rev 1 hard-block",
  which requires keeping the Rev 1 code path addressable, not deleted
  outright, for exactly as long as this comparison has value — see §6(b)).
- **Clamber cost** (terrain Rev 2, §1: "entering an obstacle cell costs +1
  tick of clamber") is a numeric parameter on the arena/movement contract —
  ablate across a small grid (0, 1, 2 ticks) the same way `learning/search.py`
  already does bounded-lattice sweeps for pilot params.
- **Heat market** (card Phase 3) is gated the same way cards themselves
  are — a `drafting_enabled` (or equivalent) flag composing with
  `cards_enabled`, since Phase 3 is layered on top of Phase 1/2 cards per
  that doc's own sequencing.
- **Registers / hand size / register count** are already contract fields
  per the card doc's Decision section ("`hand_size` and `register_count`
  are fields on the deck contract... not constants") — this doc adds
  nothing new there, it just names deck-contract sweeps as battery arms.
- **Modes** (any future ruleset switch — e.g. a scoring-formula variant, a
  different weapon-range curve) get the same treatment: a contract flag or
  parameter block, never a code branch invisible to the experiment layer.

**The pinning mechanism already exists in the adjacent doc, reused
verbatim.** The battery doc's §3 commits `MATCH_STARTED` to carry resolved
overlay content hashes (Wave 2, shared with `experiment_id`/`arm_id`). A
mechanic ablation arm is not a new payload shape — it is another entry in
that same resolved-contract-hash set. Every ledger already carries, or will
carry once Wave 2 lands, an exact fingerprint of which ruleset it played:
`cards_enabled` (today, a plain field on `MATCH_STARTED` — verified absent
from the payload today, since the runner constructor takes the flag but the
audited `MATCH_STARTED` shape per the battery doc's own §3 is `seed,
max_ticks, mechs, arena` only; adding it is in scope here, see §6), plus
whichever cover-penalty/register-count/drafting-flag values were resolved
for that match. No new pinning mechanism — the same field this codebase is
already committed to adding.

## 2. Cards (asymmetric, per-side) measure differently than mechanics (symmetric rules)

These are two different measurement problems wearing the same battery
runner. Conflating them produces wrong conclusions — a card's win-rate
contribution and a mechanic's effect on match quality answer different
questions and need different metrics.

### 2a. Cards

**Tier 1 — observational mining over existing ledgers.** Cheap outlier
detector, no new matches required: for every completed battery or accumulated
match set with cards on, compute per-card `play_rate`, `win_correlation`
(does a deck containing/playing this card win more often, unpaired — a
correlation, not a causal claim), `damage_per_play`, and `heat_efficiency`
(damage or effect per unit `heat_cost`, since heat is this game's only
currency per the card doc's Phase 3 §1 rejection of a second resource).
**Confounds stated, not hidden:** deck composition, opponent persona,
board position, and match length all vary uncontrolled across the mined
ledger set — tier 1 output is a triage signal ("this card's numbers look
weird, go look closer"), never a balance verdict on its own.

**Tier 2 — ablation batteries.** Paired-seed arms swapping card X for a
baseline (power-neutral filler) card, run through the battery doc's §2
pairing rule (same seeds every arm, side-swap per seed — required here
per the card doc's own "Explicitly designed-in constraints: Deals by SEAT").
Compute the marginal win-rate delta and its CI via `wilson_interval` /
`paired_comparison` (`learning/stats.py`, reused as-is — no new statistics,
same discipline the battery doc holds itself to in its own §4). **Cost
normalization is the balance question, not the win-rate delta alone**: a
card's contribution-per-cost is `marginal_win_rate_delta /
normalized_cost`, where normalized cost accounts for both the existing
`heat_cost` (play cost, per the card doc's Node decomposition table) and,
once Phase 3 lands, `buy_cost` (acquisition cost, per Phase 3 §1's "two
heat numbers" design). **A card is OP when contribution-per-cost exceeds
the pre-registered fair band** — not when its raw win-rate delta is
positive. A strong card at a proportionally high cost is working as
designed; a strong card at a low cost is the actual finding. The fair band
itself is a pre-registered range (e.g. "marginal win-rate delta per
heat_cost point should fall within X-Y"), fixed in the experiment contract
before the battery runs, per the battery doc's pre-registration discipline
(§2 there: "no peeking at partial results").

**Tier 3 — interaction scans, later.** v1 is deliberately narrow and
states that honestly: a fixed reference context (standard deck, mirror
personas) and a fixed small supply, matching Phase 3's own v1 scope
("Phase 3 - the heat market" §4: supply piles are data,
`contracts_data/supplies/*.yaml`, "per-pile counts" — a fixed small count,
not yet the market-row variant). Card-vs-card interaction effects (does
card A's value change conditional on card B being in the same deck) are
combinatorially expensive and explicitly deferred — v1 tier 3 answers "does
this card look different against a mirror persona vs an aggressive one,"
not the full interaction matrix. A market-row variant (larger, rotating
supply) is a later tier-3 extension, not v1.

**Watch thinning-rate explicitly.** The card doc names a trash cap as
balance-relevant (Phase 3 §2, "Trashing rides the draft moment... deck-
thinning toward a persona's doctrine") — a deck that thins too aggressively
changes draw-probability dynamics independent of any single card's power.
Tier 2 ablations involving trash-capable decks must report thinning rate
(trashes per match, deck-size trajectory) alongside win-rate delta, or a
"this card is OP" finding may actually be "this deck's thinning rate is
miscalibrated" mislabeled.

### 2b. Mechanics

Mechanics are symmetric rules — both sides play under the same ruleset, so
there is no per-side cost-normalization question. The measurement question
is match-quality, not marginal contribution:

- **Match-length distribution** — median, spread; the terrain Rev 2
  doc's own §3 target (median 40-60 ticks) is a direct instance of this
  metric, computed the same way for any mechanic that plausibly moves match
  length.
- **Activity per tick** — actions-taken / decisions-with-effect per tick,
  distinguishing a "long but idle" match (nothing changed, engine just
  didn't terminate) from a "long and eventful" one. Terrain Rev 2's
  verification bar already implicitly demands this via its "both mechs fire
  >= 3x per match" check (§3 there) — generalized here to any mechanic.
- **Lead changes / comeback frequency** — how often the trailing player (by
  score or HP) overtakes; directly the metric the heat-market's claimed
  anti-snowball property needs (§3 below).
- **Persona win-rate spread** — does a mechanic change flatten or widen the
  win-rate differentiation between personas (berserker/sniper/etc.)?
  Flattening toward 50/50-everywhere across all persona pairs is a signal
  the mechanic is erasing doctrine differentiation the game's design
  otherwise depends on; widening beyond the pre-mechanic spread is a signal
  one persona now dominates. Neither is automatically bad — but an
  unclaimed shift either direction needs the design doc to say whether it
  was intended.
- **Action-category entropy** — Shannon entropy over the action-category
  distribution (movement/rotate/attack/vent/special, the same categories
  the card doc's dealer contract already declares) per match. A mechanic
  that collapses entropy (everyone spams one category) is measurably
  degenerate, the same failure mode the card doc's Phase 1 motivation
  section names in prose ("kills degenerate spam equilibria") without
  giving it a number — this metric is that number.
- **Snowball index** — correlation between having an early lead (score or
  HP delta at, e.g., the 25% match-length mark) and winning. High
  correlation = snowball-prone; low/negative = comeback-friendly. This is
  the metric the heat-market's "naturally anti-snowball" claim (Phase 3 §1)
  is directly testable against (§3 below).

## 3. Design-intent verification (the rigor mechanism)

Every mechanic's design doc states intent in prose. This framework's actual
job is turning each stated intent into a **pre-registered testable claim
with a CI** — not a vague "does it feel right" but a number computed from
the same ledger the battery already produces, checked against a
pre-registered threshold before the first battery for that claim runs.

**Concrete instances, both already stated in already-landed design docs:**

- **Heat market claims anti-snowball** (card doc, Phase 3 §1: "Naturally
  anti-snowball, with no special-case rule... Comeback texture falls
  directly out of the thermodynamics already in the boiler economy"). The
  testable claim: **snowball index (§2b) must DECREASE with drafting ON
  relative to drafting OFF**, same-seed paired battery, `cards_enabled=True`
  in both arms (drafting is a Phase 3 layer on top of Phase 1/2 cards) and
  a `drafting_enabled` flag as the sole difference between arms.
- **Terrain Rev 2 claims longer matches + more maneuver** (terrain doc §3:
  "median 40-60 ticks," cover model "directly extends time-to-kill"). The
  testable claim: **median ticks must RISE** relative to the Rev 1
  baseline, **and movement-per-match must RISE** (more maneuvering, not
  just more standing around trading misses — this is the "activity per
  tick" metric from §2b applied specifically to movement actions, which the
  terrain doc's own verification bar (§3 there) already gestures at via
  "both mechs fire >= 3x per match" but does not state as a movement
  metric explicitly — this doc's addition is naming movement-per-match as
  its own tracked number, not just fire-count). **Cite the existing bar
  directly:** terrain Rev 2's build-round verification bar (median >= 35
  ticks, both mechs fire >= 3x, cover-penalty occurrences > 0, screenshots)
  is the template this section generalizes — every mechanic with a stated
  design intent gets an equivalent bar, expressed as pre-registered
  battery-doc `metrics` + a threshold, not just this one mechanic getting a
  bespoke checklist.

**Measurement contradicting the doc means the DOC is wrong.** If a battery
run against the pre-registered claim comes back the wrong direction (heat
market's snowball index does not decrease; terrain Rev 2's median ticks
does not rise), the design doc's stated intent is falsified for the shipped
implementation as measured. The corrective action is **revise the design
doc**, citing the experiment id that falsified it — not quietly keep the
old prose and hope the next reader doesn't check. This is the platform
doctrine's general rule ("truth is proven through contracts, event logs,
materialized projections... durable evidence") applied specifically to
design intent: a design doc's claims about its own mechanic are exactly the
kind of self-report that needs external verification, and now there is a
mechanism to produce it.

**Design-by-measurable-intent.** The practical consequence for future
design docs in this repo: a mechanic's design section should state its
intent in a form this framework can turn into a metric + threshold, not
just prose. "Longer matches" is measurable (median ticks). "Feels more
tactical" is not, until it is decomposed into activity/entropy/spread
metrics the way §2b does. This doc does not mandate a template for every
future design doc — it establishes that intent claims which cannot be
decomposed this way are unverified by construction, and that is a fact
worth stating plainly in the doc rather than leaving implicit.

## 4. Auto-balance loop

**Flag outlier -> propose adjustment -> re-run -> verify -> ship.** The
loop, concretely:

1. Tier 1/2 card mining (§2a) or a mechanic's design-intent battery (§3)
   flags an outlier — a card whose contribution-per-cost exceeds the fair
   band, or a mechanic parameter whose measured effect misses its
   pre-registered claim.
2. Propose a YAML adjustment scoped to the smallest lever that plausibly
   fixes it — a card's `heat_cost` or (Phase 3) `buy_cost`, a mechanic's
   numeric parameter (`cover_penalty` curve constant, clamber-cost ticks,
   register/hand-size count). Never a code change for a balance finding;
   if the fix requires code, the finding is a bug, not a balance issue, and
   routes to normal engineering, not this loop.
3. **Re-run the battery to verify the change landed** — same experiment
   contract shape, new arm pointing at the adjusted YAML, same seed battery
   for a clean before/after comparison. This step is not optional
   ceremony: an adjustment that "should" fix contribution-per-cost but
   wasn't re-measured is exactly the self-report this platform's doctrine
   exists to prevent.
4. Ship the revision once the re-run battery confirms the metric moved
   into the fair band (cards) or the claim now holds (mechanics).

**Balance versions are pinned by contract hashes in `MATCH_STARTED`** (§1)
— every ledger says exactly which balance revision it played, so a
leaderboard or exemplar pool spanning multiple balance revisions never
silently mixes them. The fair band / intent claims themselves live in the
**committed experiment contract**, not in this loop's runtime state, for
the same pre-registration reason the battery doc gives (§2 there): a loop
that could adjust its own threshold after seeing results is p-hacking with
extra steps. The threshold is fixed before the auto-balance loop runs
against it; only the YAML parameter under test moves.

**Candidate machinery, evaluated honestly.** `learning/search.py`
(`iter_grid`, `hill_climb_neighbors`, `random_restart` over a quantized
parameter lattice — `ModelSONumericBound`), `learning/lineage_store.py`
(content-addressed persistence of every trial, first-write-wins by digest),
and `learning/promotion.py` (minting-rule gate: p-value threshold,
`min_decisive_n`, `min_param_distance`, evaluated via
`ModelSOPairedComparison`/`wilson_interval`-backed stats) are candidate
machinery for this loop's steps 2-4 — but **verified as built for the
pilot-tuning learning loop and never yet run for card costs or mechanic
parameters.** The shapes line up structurally: a card's `heat_cost` or a
mechanic's `cover_penalty` is exactly the kind of scalar
`learning/search.py`'s bounded lattice already sweeps, and `promotion.py`'s
minting gate (decisive-n, param-distance, p-value) is exactly the "verify
the change landed" discipline step 3 needs. **What is undetermined, not
assumed:** whether `search.py`'s `ParamDict`/`BoundsDict` types and
`promotion.py`'s `ModelSOPromotionThresholds` can represent a card-cost or
mechanic-parameter search space without modification, or whether this loop
needs a thin sibling (same shapes, different param-space binding) rather
than a direct reuse. That determination is implementation-time work, not
resolved by this design note — flagged here so the eventual dispatch does
not silently assume either answer.

## 5. Platform reuse mandate

**"We already have A/B testing built into omninode" — checked, not
assumed.** The R4 eval-framework reuse survey
(`docs/research/2026-07-02-eval-framework-reuse-survey.md`) inventoried
exactly this question for a related but distinct purpose (cross-model
strategy comparison) and its headline finding generalizes directly here:
**none of `omnimarket`/`omniclaude`/`omniintelligence` contain a symmetric
pairwise-contest / win-loss / ELO concept.** What exists is (a) single-shot
code-gen quality scoring (`node_llm_eval_harness`), (b) asymmetric
baseline-vs-delegated A/B (`node_delegation_ab_runner` — always one
"frontier" path vs one "cheap" path, not model-vs-model or config-vs-config
symmetric), and (c) shadow-vs-active routing-policy promotion with a
`win_rate`/significance-threshold gate (`node_objective_ab_framework_compute`
— genuinely has a win-rate + significance concept, but the "win" unit is
"did the shadow variant's evaluation of one `EvidenceBundle` pass," not two
configs contesting the same interactive match).

**Rule: reuse platform contract SHAPES verbatim where possible.** The
`weighted-dimension rubric -> scored -> replay-safe recorded verdict`
pattern from `node_delegation_quality_gate_reducer/judge`
(R4 survey §5) and the `run_count`/`win_rate`/significance-threshold
promotion-readiness shape from `node_objective_ab_framework_compute` (R4
survey §6) are both genuinely relevant *shapes* for this doc's fair-band
threshold and promotion gate (§4) — reuse the shape, state it explicitly
when adopted.

**Direct import is blocked by the D3 omnimarket-import lane** (sibling
version misalignment, tracked in the LLM pilot plan's divergence register
and reconfirmed by the R4 survey's own friction analysis: both
structurally-closest candidates are `async def handle` with
`asyncio.gather`, which violates this repo's hard "no asyncio under
`src/steel_onslaught/llm/`" rule, and their DI fallback paths pull
`omnibase_infra`/`omnibase_core` — reopening D3 in the wrong direction
rather than resolving it). **Until D3 opens, mirror the shapes behind a
seam** — the same move already made for `ProtocolLlmClient` (a game-local
sync Protocol shaped like the platform's inference seam, not an import of
it) — and swap the engine later if/when D3 resolves and the sync/asyncio
mismatch is no longer a blocker.

**State exists-vs-new honestly, per the R4 survey's own discipline:** this
doc's win-rate/CI/decisiveness machinery is NOT new — it is
`learning/stats.py` (`wilson_interval`, `paired_comparison`) reused as-is,
per the battery doc's own §4 ("No new statistical machinery is proposed
here"). What IS new is the auto-balance loop's wiring (§4) and the
mechanic-vs-card metric split (§2). Steel Onslaught's own
`reducers/scoring.py` + `projections/leaderboard/handler.py` (R4 survey,
"What Steel Onslaught already has") remain the correct in-repo outcome
authority — nothing in this doc proposes replacing deterministic
`MatchStateFold` + `verify_replay_validity` win/loss with a heuristic
judge score. An LLM-judge rubric (R4 survey §5's one genuinely reusable
*pattern*) stays out of scope for win/loss determination here; it remains
a candidate only for a future "judge rationale quality" extension, exactly
as the survey itself scopes it.

## 6. Sequencing

**Rides the #7 battery runner — blocked by it.** Every mechanism in §1-§4
(deterministic cell match_ids, resumable outstanding-cell computation,
`wilson_interval`/`paired_comparison` wiring, `stop_reason` honesty,
`MATCH_STARTED` resolved-contract-hash extension) is the battery doc's own
scope, not duplicated here. This doc adds the card-vs-mechanic metric
split (§2), the design-intent-claim discipline (§3), and the auto-balance
loop (§4) on top of that substrate — it cannot run before `so battery`
exists.

**Card ablations need Phase 1 cards landed** (Wave 1 gate, already the
in-flight workflow's target) — §2a's tier 1/2 measurements read Phase 1's
`HAND_DEALT`/`CARDS_DISCARDED`/`PILOT_DECISION_MADE.card_id` events, which
do not exist until that lands.

**Mechanic-intent verification starts with terrain Rev 2's bar** (§3) —
its median-ticks/fire-count/cover-penalty-occurrence/screenshot bar is
already fully specified and does not wait on anything in this doc; it is
cited here as the template, not reproposed.

**Heat-market claims verified when Phase 3 lands** — the anti-snowball
claim (§3) needs `drafting_enabled` and `CARD_GAINED`/`CARD_TRASHED` events,
which are Phase 3 scope per the card doc's own sequencing ("Phase 3 lands
after Phase 2 registers").

**First concrete experiments to run, in order:**

(a) **Cards ON vs OFF match-quality battery** — the flag exists TODAY
    (`cards_enabled`, verified §1). This is runnable the moment `so
    battery` lands, with zero additional mechanic work — the cheapest
    first proof that the measurement framework itself works end-to-end,
    using the mechanic-quality metrics from §2b (match length, activity,
    entropy, persona spread) rather than a card-specific metric, since
    Phase 1 alone has no cost-asymmetry claim to test yet.

(b) **Terrain Rev 2 intent verification** — median-ticks/movement-per-match
    claims (§3), against terrain Rev 2's own stated baseline (median 14-23
    ticks pre-Rev-2, target 40-60 post). Requires the Rev 1 hard-block code
    path to remain addressable as the control arm's ruleset (§1's flagged
    caveat) for exactly this comparison — worth confirming at dispatch time
    whether that control is a config flag or a pinned pre-Rev-2 commit's
    ledger set, since the terrain doc itself does not gate the Rev 2 change
    behind a flag the way cards are gated.

(c) **Per-card ablations** (§2a tier 2) — once (a) proves the runner/metric
    pipeline and Phase 1 cards have accumulated enough mined ledger volume
    for tier 1 to flag candidates worth a tier 2 battery.

(d) **Heat-market snowball claim** (§3) — after Phase 3 lands.

---

**Cross-reference added to `2026-07-03-battery-statsig-design.md`:** this
doc is the mechanic/card measurement layer riding that doc's runner — see
the cross-ref line added there.
