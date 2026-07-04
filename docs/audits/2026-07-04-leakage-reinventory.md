# Public-release leakage re-inventory — 2026-07-04

> Rolling plan W-G item 8 / handoff item 8. The leak FIX shipped in W-A
> (`2ab4c8b`, `scripts/check_sanitization.py` + `sanitize-text` CI job +
> pre-commit hook). W-B..W-E added 141 files / +14,973 lines since
> (`git diff --stat 2ab4c8b..8a730b4`). This is a **re-sweep, not a fix
> wave** — findings are reported, not remediated, per the dispatch scope.

**Scope:** every tracked file at HEAD `8a730b4` (525 files), with explicit
attention to the 141 files touched since the W-A fix commit `2ab4c8b`.
**Repo is public:** `origin` = `https://github.com/jonahgabriel/steel_onslaught`.

## Method

1. Located the W-A leak-sweep implementation: `scripts/check_sanitization.py`
   (stdlib-only, `re`-based), wired as both a blocking pre-commit hook
   (`.pre-commit-config.yaml`, `types: [text]` — any text file pre-commit
   detects, not extension-limited) and the CI `sanitize-text` job
   (`.github/workflows/ci.yml:73-78`, `python3 scripts/check_sanitization.py
   --all`). It detects five patterns: `/Users/` and `/Volumes/` absolute <!-- # sanitize-ok -->
   paths, Tailscale CGNAT IPs (`100.64.0.0/10`), private LAN IPs <!-- # sanitize-ok -->
   (`192.168.0.0/16`), and embedded `ssh user@host` recipes, over a fixed <!-- # sanitize-ok -->
   extension allowlist (`.py .pyi .yaml .yml .toml .lock .md .txt .json .ts
   .tsx .js .jsx .sql .ini .cfg .sh .html .css .example`) with a narrow path
   allowlist (self-referential gate/test files, `*.local.yaml*` overlay) and
   a per-line `# sanitize-ok` escape hatch.
2. Ran the gate itself in its CI mode (`--all`) against HEAD.
3. Reproduced/extended its checks by hand for leak classes the gate does
   **not** cover but the dispatch explicitly names: other private IP ranges
   (10.0.0.0/8, 172.16.0.0/12), private hostnames (`.201`/`.200`/`.local`
   mDNS), API keys/tokens (literal values, not env-var names), OMN-ticket
   internals, personal identifiers beyond the repo's own public GitHub
   handle, and internal/non-public URLs.
4. Manually inspected the two tracked files outside the gate's scanned-suffix
   set (`.gitignore`, `src/steel_onslaught/py.typed`) since they're invisible
   to `--all` mode by extension (though pre-commit's `types: [text]` would
   still catch them on a staged commit).
5. Confirmed the gate is live-wired (not advisory-only): both the pre-commit
   hook and the CI job invoke the same script/mode, and `sanitize-text` is
   one of the branch's required status-check contexts (per the W-A commit
   message's verified `required_status_checks` list).

## Findings

### Finding 1 — internal Linear ticket IDs (`OMN-XXXX`) embedded in public docs

- **Class:** OMN-ticket internals.
- **Severity:** LOW.
- **Files/lines:**
  - `.pre-commit-config.yaml:72` — `# omnibase_core's own OMN-13497 burn-down; flip to blocking by dropping`
  - `docs/plans/2026-04-30-steel-onslaught-mvp.md:1665` — `...ONEX Pattern Gate are DISABLED per OMN-10111 — skipped.)`
  - `docs/plans/2026-07-03-evidence-tickets-design.md:213` — `...OMN-13418). Production promotion keeps requiring a fresh,`
- **What it exposes:** three internal Linear ticket IDs from a separate,
  private company tracking system (OmniNode's `OMN-` project), referenced
  as citations inside this public personal repo's docs. Not a secret and
  not independently exploitable, but it confirms the existence and rough
  scale of an internal ticket numbering system (`OMN-10111`..`OMN-13497`
  spans thousands of tickets) to any public reader, and ties this repo's
  authorship to that private org's workspace conventions.
- **Why it's a re-sweep finding and not covered by the W-A gate:** the W-A
  gate's five patterns target machine/network leakage (paths, IPs, ssh
  recipes) only; it was never scoped to ticket-ID redaction. The org's own
  established public-doc sanitization policy strips `OMN-XXXX` from public
  docs everywhere **except** the `onex_change_control` repo (kept there for
  record-keeping) — `steel_onslaught` is not that repo, so under the same
  policy these three references are in-scope for removal.
- **Failure mode if uncorrected:** none of these three references leak
  credentials or network detail; the exposure is organizational-context
  (private tracker existence/scale), consistent across all three hits.
- **Corrective action (not applied — report only per dispatch scope):**
  replace the three `OMN-XXXX` citations with content-only descriptions
  (e.g. "the upstream no-faked-boundary burn-down", "the ONEX Pattern Gate
  disablement", "the production-promotion approval-gate doctrine") that
  carry the same information without the internal ticket ID. A future wave
  should also add ticket-ID redaction as a sixth pattern class in
  `scripts/check_sanitization.py` (regex `\bOMN-\d+\b`) so this doesn't
  require a manual re-sweep every time.

No other findings survived verification. Full detail on everything checked
and cleared is below.

## ALL-CLEAR — swept and confirmed clean

| # | Class | Method | Result |
|---|-------|--------|--------|
| 1 | Gate's own 5 patterns (`/Users/`, `/Volumes/`, Tailscale CGNAT, LAN IP, `ssh user@host`) | `uv run python scripts/check_sanitization.py --all` over all 525 tracked files | **Exit 0** — zero forbidden patterns. Only intentional hits are in the two allowlisted self-referential files (`scripts/check_sanitization.py`, `tests/test_check_sanitization.py`) which the gate correctly skips by design. <!-- # sanitize-ok --> |
| 2 | Other private IP ranges: `10.0.0.0/8`, `172.16.0.0/12` | `git grep -nE` over full tree | 0 hits |
| 3 | `.201`/`.200`/`192.168.86.x` host-suffix literals (the operator's LAN infra) | `git grep -nE` over full tree | 0 hits |
| 4 | `.local` mDNS hostnames outside test fixtures | `git grep -noE '[A-Za-z0-9_-]+\.local'` | 0 hits (the two `.local.yaml`/`.local.yaml.example` config-overlay filenames are a naming convention, not a hostname literal, and are already gate-allowlisted) |
| 5 | API keys/tokens — literal values (`sk-`, `ghp_`, `gho_`, `github_pat_`, `AIza`, `xox[baprs]-`, generic `key/token/secret/password = <16+ char value>`) | `git grep -niE` over full tree | 0 hits |
| 6 | Committed `.env`/`.env.*` files | `git ls-files \| grep -E '\.env'` | 0 — `.env`/`.env.local`/`.env.*.local` are gitignored, none tracked |
| 7 | Personal identifiers: full name, email addresses, phone numbers | `git grep -niE` for `jonah\|gabriel`, email regex, phone regex, `\bgray\b` | Only hits are the repo's own public GitHub handle `jonahgabriel` (matches `origin` remote — already public as the repo's URL/owner) in plan-doc prose and `jonah/<branch>` naming convention text. No email addresses, phone numbers, or additional name variants found anywhere in file content. Git commit-author metadata (`jonah.gabriel@gmail.com`) is orthogonal to this content sweep — it is intrinsic to any public GitHub repo's `git log` and isn't a file-content leak; rewriting it is a destructive history operation out of scope for a report-only re-sweep. |
| 8 | Internal/non-public URLs: `omninode.ai`, `linear.app`, `infisical`, other private/AWS hosts | `git grep -niE` over full tree | 0 hits |
| 9 | All URLs generally (`https?://...`) minus known-benign hosts | `git grep -noE 'https?://...'` then excluded pypi/github/schema/w3/npm/localhost | Every remaining hit is either a legitimate public vendor API endpoint already required for the game's LLM providers (`api.z.ai`, `openrouter.ai`, `generativelanguage.googleapis.com`, `fonts.googleapis.com`/`gstatic.com`, `biomejs.dev`, `opencollective.com`, `tidelift.com` — funding/schema links from `frontend/package-lock.json`) or an RFC 2606 reserved test domain used only in unit-test fixtures (`example.test`, `api.test`, `host.local`, `overlay.test` in `tests/llm/test_client_http.py`). None resolve to private infrastructure. |
| 10 | `api_key_env` / secret-name references (env var **names**, not values) | `git grep -niE` for `*_API_KEY` mentions | All hits are the sanctioned contract pattern — `api_key_env: "LLM_GLM_API_KEY"` / `OPENROUTER_API_KEY` etc. name the environment variable to resolve at runtime; no literal key value appears anywhere. |
| 11 | Files outside the gate's scanned-extension allowlist | Manual read of `.gitignore` and `src/steel_onslaught/py.typed` | `.gitignore` contains only standard ignore patterns + a documented comment about the gitignored `providers.local.yaml` overlay (no leak). `py.typed` is an empty PEP 561 marker file. |
| 12 | Gate wiring / required-context verification | Read `.pre-commit-config.yaml` + `.github/workflows/ci.yml` | Pre-commit hook and CI job invoke the identical script (`scripts/check_sanitization.py`, staged-files vs `--all`); `sanitize-text` is a required branch-protection context (verified at W-A landing, `2ab4c8b` commit message). Gate is enforcing, not advisory. |
| 13 | Repo/package name references (`omnibase_core`, `omnibase_spi`, `omnimarket`, `omniclaude`, `omniintelligence`, `omnibase_infra`, `$OMNI_HOME` env-var mentions) | Reviewed each hit in context | Not a leak under any of the six named classes: `omnibase_core`, `omnibase_spi`, and `omnimarket` are stated in this repo's own docs as PyPI-published packages (confirmed independently — `uv.lock` pulls `omnibase_core-0.46.4` and `omnibase_spi-0.23.0` from `files.pythonhosted.org`, the real public PyPI file host), so their internal module paths are already downloadable by anyone. `$OMNI_HOME` is an environment-variable **name**, not a literal machine path — no `/Users/...` value is attached to it anywhere in this repo. <!-- # sanitize-ok --> Recorded here for completeness, not treated as a finding. |

## Verdict

**1 finding, LOW severity** (OMN-ticket-ID citations, 3 occurrences across 3
files) — reported, not fixed, per dispatch scope. **Everything else is
ALL-CLEAR**: the W-A sanitization gate is live, correctly wired as a
required CI context and a blocking pre-commit hook, and passes clean
(`exit 0`) against the entire current tree including all 141 files added by
W-B through W-E. No absolute developer-machine paths, no LAN/Tailscale IPs,
no embedded ssh recipes, no other private IP ranges, no literal API keys or
tokens, no committed `.env` files, no internal/non-public URLs, and no
personal identifiers beyond the repo owner's own already-public GitHub
handle were found anywhere in tracked content.
