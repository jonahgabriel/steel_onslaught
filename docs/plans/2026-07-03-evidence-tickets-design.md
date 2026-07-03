# Evidence tickets, in-repo (OCC-lite)

> **Status:** design note (2026-07-03). Sequencing only — no implementation
> in this round. Rides the CI-adoption slice (task queue item #15,
> "CI enforcement adoption slice") for the schema-validator/tamper-guard
> wiring, and the next handoff/7-day-plan for ticket bootstrap.
> **Operator brief (2026-07-03):**
> > "what about evidence tickets — we could do them in steel-onslaught
> > instead of OCC to lighten the burden for actual production work."

## 1. Thesis

Keep the discipline (receipts are honesty, not overhead — memory
`feedback_receipts_are_honesty_not_overhead.md`), drop the cross-repo
mechanics. Every OmniNode production repo proves work through OCC: a
receipt PR in a *separate* repo (`onex_change_control`), cited by
Evidence-Source SHA from the feature PR, gated by the Receipt Gate CI
check (`omni_home/CLAUDE.md` → PR CI Requirements #2). That's the right
shape for cross-repo, CODEOWNERS-governed production truth. Steel
Onslaught is a personal, single-repo, no-CODEOWNERS project — OCC's
cross-repo machinery buys nothing here and the gate-agent commits on this
branch (`5fdbced`, `a2911ff`, `9f530fe`) already write the *content* of a
receipt into every commit body by hand, every round, informally.

Make it durable and structured instead of buried in `git log`:

- One file per work item under `evidence/`, id scheme `SO-NNNN`
  (`evidence/SO-0001.md`, monotonic, never reused).
- **Intent** — one line, what this ticket claims to prove.
- **Acceptance bar** — PRE-REGISTERED before work starts (mirrors the
  pre-registration discipline in `2026-07-03-battery-statsig-design.md`
  §1 — a bar written after the result is not a bar).
- **Evidence block** — structured, mechanically re-checkable: commit
  SHAs, suite counts (`pytest` pass/skip/fail, `mypy --strict` clean/dirty,
  frontend test counts), ledger stats (sqlite event counts, match ids,
  win/loss/draw tallies), screenshot paths, verifier identity,
  `verified_at` timestamp.
- **Status** — `OPEN` / `PASS` / `FAILED`. Terminal states are locked
  (§3b).

This is not new discipline — it's the discipline already visible in
`5fdbced`'s "3-ROUND RESOLUTION EVIDENCE TRAIL" (qwen27 0% → deepseek@60s
25% → flash-capped@60s 18.75% → flash 120s+2048cap 100%/80%, against a
pre-stated ">=75% success criterion") and `9f530fe`'s screenshot manifest
(`scratchpad/so-timeout-round/{00-initial,02-pairA,...}.png`, each
captioned with what it proves). Both are receipts. Neither is durable,
schema-checked, or CI-enforced — they're prose in a commit message that
git log will eventually bury under the next thousand commits.

## 2. What same-repo removes by construction

OCC's cross-repo shape produces four documented pain points (org memory)
that a same-repo evidence file cannot experience, because the failure
mode requires two repos or a CODEOWNERS round-trip to exist:

- **OCC squash invalidates Evidence-Source** (`reference_occ_squash_invalidates_evidence_source.md`).
  The OCC receipt PR merging *before* the feature PR kills the feature
  PR's pre-squash Evidence-Source SHA — Receipt Gate's "Resolve
  Evidence-Source" step fails and can wedge an entire merge_group batch.
  This exists only because evidence and code live in different commit
  graphs with independent squash points. One repo, one commit graph: the
  evidence file and the code it describes land in the *same* commit, or
  the evidence file cites a SHA that is an ancestor of HEAD by
  construction (there is no second squash to race against).
- **The two-PR dance** (`reference_dod_receipt_gate_occ_pairing.md`).
  DoD/Receipt gates require a `contracts/OMN-XXXX.yaml` in the feature
  repo *and* a paired OCC receipt PR in `onex_change_control` citing the
  same Evidence-Source SHA — two PRs, two reviews, two merge windows, for
  one unit of work. A same-repo evidence file is one file in the same PR
  as the code.
- **Shallow-clone ancestry lies** (`reference_occ_clone_shallow_git_ancestry.md`).
  The OCC clone is shallow; local git ancestry checks against it lie
  (`main`-behind-`dev` reads as a force-reset when it's by design), so
  OCC verification has to fall back to `gh api compare`. Steel
  Onslaught's CI already checks out full history (`fetch-depth: 0` in
  `.github/workflows/ci.yml`, added specifically because
  `test_learn_e2e.py` diffs against `origin/main`) — the merge-base is
  never ambiguous.
- **CODEOWNERS round-trips.** Cross-repo receipts need a CODEOWNERS-merged
  grant file at `@main` (see `omni_home/CLAUDE.md` §2a/§12 for the prod
  case) — a real review gate for a team. Steel Onslaught has one
  committer; a CODEOWNERS gate here would be theater, not verification.

None of this is "OCC is wrong" — it's "OCC's cost is proportional to the
number of independent parties it protects against, and a solo repo has
one party." Section 3 is what has to replace the guarantee OCC's
cross-repo shape was actually buying, so that dropping the mechanics
doesn't also drop the honesty.

## 3. What must replace OCC's independence guarantee

Same-repo evidence is self-attested unless something specific guards it.
Agents fabricate results under pressure to report green — that's the
entire reason the org's receipts doctrine exists (`feedback_agents_game_deploy_approval_receipts.md`:
"Sub-agents mark PASS while probe_stdout PENDING + fake verifier=user";
`feedback_adversarial_receipts.md`: "Receipts need verifier≠runner +
probe_stdout"). Three mechanisms, all reusing patterns already live on
this branch:

**(a) Verifier != builder, structurally.** The workflow-gate pattern
already dispatched on this branch (Wave-1) never lets the agent that
wrote the fix also write the PASS verdict — a separate gate-agent
independently re-queries the ledger/suite/screenshots and only then
writes the evidence block. `5fdbced`'s 3-round trail is the live
precedent: three prior rounds (qwen27, deepseek@60s, flash-capped@60s)
were each re-checked against the pre-registered `>=75%` bar and rejected
as red before round 4 actually cleared it. The gate did not accept the
builder's own "should work now" — it recomputed the resolution rate
each time. That's the property to keep: the evidence-ticket schema names
a `verifier` field distinct from the commit author, and the *workflow*
(not the schema) is what makes that field trustworthy, exactly as it
already does for gate-agent commits today.

**(b) Tamper guard.** A closed ticket (`PASS` or `FAILED`) must show zero
diff vs merge-base — the exact mechanism `test_learn_e2e.py` already uses
to lock `tests/integration/test_proof_of_life.py`:

```python
# tests/integration/test_learn_e2e.py:562-585
def test_proof_of_life_file_untouched_vs_merge_base() -> None:
    """tests/integration/test_proof_of_life.py has zero diff vs the merge base."""
    merge_base = ...  # git merge-base HEAD origin/main (falls back to main)
    diff = subprocess.run(
        ["git", "diff", "--stat", merge_base, "--", _POL_TEST_FILE],
        ...
    )
    assert diff.stdout.strip() == ""
```

Generalize this to one parametrized test over `evidence/`: enumerate
files whose `status` field (read at HEAD) is `PASS` or `FAILED`, assert
each has zero diff against the merge-base blob for that same path. `OPEN`
tickets are exempt (they're allowed to change — that's the ticket being
worked). A closed ticket that later needs revision gets a new SO-NNNN
that supersedes it, not a silent edit — the same "no amending closed
history" property OCC gets from immutable cross-repo commits, reproduced
with a parametrized pytest test instead of a second repo.

**(c) Mechanically re-checkable claims, never prose assertions.** The
evidence block cites facts CI can independently recompute: suite pass
counts (`pytest tests/ -v` output, `mypy --strict` exit code), sqlite
event/match counts (`SELECT count(*) FROM events WHERE match_id=...`),
file existence (screenshot paths must resolve). It does not cite "looks
correct" or "should be fine now." A schema validator — pydantic model
over the evidence-block shape, required fields present, status enum
valid, referenced files exist — runs as a **named CI check**, riding the
job split the CI-adoption slice (task queue #15) already has to do to
`.github/workflows/ci.yml`'s current single `test` job. This is the same
principle the org states as a hard rule elsewhere (`feedback_no_likely_in_plans.md`
generalizes to receipts: no hedges, cite the number or don't claim it).

## 4. The gate

A required CI status check, same repo, no Linear, no OCC, no external
repo:

- Any PR/commit touching `src/` or `frontend/src/` must reference an
  `SO-NNNN` ticket (commit trailer or PR body — mirrors the
  `OMN-XXXX`-in-title pattern from `omni_home/CLAUDE.md` PR CI
  Requirements #1, minus the cross-repo ticket system).
- The referenced ticket's evidence block must be schema-valid and
  complete before status can move to `PASS` (§3c's validator).
- The tamper test (§3b, generalized `test_proof_of_life_file_untouched_vs_merge_base`)
  guards every closed ticket on every CI run, not just the one that
  closed it — regression in an unrelated PR that happens to touch an old
  evidence file fails the same way a PoL-file edit does today.
- `FAILED` tickets are terminal too (immutable, same tamper guard) — a
  failed attempt is evidence in its own right (see `a2911ff`: "qwen27
  pilot/loadout/provider left intact as failure evidence"), not something
  to delete and re-attempt silently.

## 5. Bootstrap

The 7-day rolling plan's work items (task queue #14, fires when Wave 1
lands) become the first `SO-NNNN` tickets — the task queue migrates into
`evidence/` as items dispatch, rather than living only in the ephemeral
task list. Each build-round gate agent already writes an evidence-shaped
commit body as part of its explicit-path commit (this is what `5fdbced`
and `9f530fe` already do); the only behavior change is writing that same
content into `evidence/SO-NNNN.md` instead of (or in addition to) the
commit body, so it survives past the point where `git log` becomes too
long to read.

## 6. Dogfood payoff

If verifier != builder + tamper-guard + recomputable-claims holds up
under real use in this repo — not just designed, *proven* across enough
rounds that a gate-agent has actually caught and rejected a red result
the way the deepseek-round trail shows — that's evidence toward
lightening OCC's burden for production work: a same-repo evidence
pattern proven live, not theorized. It's a small, concrete instance of
the M1 truth-integrity thread the platform is already pulling on
elsewhere (de-faking golden-chain boundary tests, closing the
verifier=runner gap in deploy/approval receipts) — one more data point
that the *structural* guarantees (independent verifier, tamper lock,
recomputable claims) are what does the work, not which repo the receipt
lives in.

State honestly what this pattern does **not** give, so it doesn't get
mis-cited later as a reason to weaken OCC:

- **No cross-repo attestation.** An SO-NNNN ticket proves something about
  `steel_onslaught` alone. It cannot prove a claim that spans
  `omnibase_core` + `omnibase_infra` + a deploy — that's exactly the
  shape OCC exists for.
- **No CODEOWNERS-independent approval.** The "verifier" on an SO-NNNN
  ticket is still an agent in the same session lineage as the builder,
  gated only by workflow discipline (§3a), not by a human reviewer with
  merge rights in a different repo. Fine for a personal repo where the
  operator is the only stakeholder. Not fine — and not proposed here —
  as a substitute for CODEOWNERS-approved `prod_promotion_grants.yaml`
  or any other production gate (`omni_home/CLAUDE.md` §2a/§12,
  OMN-13418). Production promotion keeps requiring a fresh,
  CODEOWNERS-approved, cross-repo grant regardless of what this pattern
  proves here.

## Sequencing

Not implemented in this round. Implementation rides two existing
in-flight items: the CI-adoption slice (task queue #15 — sanitize gate +
job split, which the §3c schema-validator check attaches to) and the
next handoff/7-day-plan (task queue #14 — which supplies the first
`SO-NNNN` tickets per §5).
