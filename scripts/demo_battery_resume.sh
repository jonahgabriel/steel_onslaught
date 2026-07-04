#!/usr/bin/env bash
# W-D resumability demonstration (battery-statsig design §3): start a battery,
# SIGKILL it mid-run, re-invoke, and prove zero double-run + zero dropped cells
# from the committed ledger alone. The automated equivalent lives in
# tests/integration/test_battery_resume_sigkill.py — this script is the
# operator-facing walkthrough.
#
# Usage: scripts/demo_battery_resume.sh [workdir]
set -euo pipefail

cd "$(dirname "$0")/.."
WORKDIR="${1:-$(mktemp -d)}"
LEDGER="$WORKDIR/ledger.sqlite3"
OUT="$WORKDIR/out"
EXP="$WORKDIR/resume_demo.yaml"

cat > "$EXP" <<'YAML'
experiment_id: resume_demo
arms:
  - arm_id: passive
    loadout_a_ref: proof_red_defensive_passive
    loadout_b_ref: proof_blue_defensive_passive
seed_battery:
  seed_range_start: 500
  seed_range_count: 12
metrics:
  - win_rate_ci
max_ticks: 150
YAML

scored() {
  sqlite3 "$LEDGER" \
    "SELECT COUNT(DISTINCT match_id) FROM events WHERE event_type='match_scored'" \
    2>/dev/null || echo 0
}

echo "== phase 1: start the battery in the background, then SIGKILL it mid-run"
# Job control (-m) gives the background job its own process group, so the
# SIGKILL takes out the real python process, not just the `uv run` wrapper.
set -m
uv run so battery "$EXP" --ledger-path "$LEDGER" --output-dir "$OUT" \
  >/dev/null 2>&1 &
BATTERY_PID=$!
until [ "$(scored)" -ge 1 ]; do sleep 0.05; done
kill -9 -- "-$BATTERY_PID"
wait "$BATTERY_PID" 2>/dev/null || true
set +m
BEFORE=$(scored)
echo "   killed with $BEFORE/24 cells committed (interrupted cell rolled back)"

echo "== phase 2: prove the committed ledger holds no partial cells"
PARTIAL=$(sqlite3 "$LEDGER" "
  SELECT COUNT(*) FROM (
    SELECT match_id FROM events WHERE match_id LIKE 'match.resume_demo.%'
    GROUP BY match_id
    HAVING SUM(event_type='match_scored') = 0
  )")
echo "   partial (started-but-unscored) cells in committed ledger: $PARTIAL"
[ "$PARTIAL" -eq 0 ] || { echo "FAIL: partial cell survived the kill"; exit 1; }

echo "== phase 3: re-invoke — the outstanding-set computation resumes"
uv run so battery "$EXP" --ledger-path "$LEDGER" --output-dir "$OUT" >/dev/null 2>&1
AFTER=$(scored)
echo "   resumed to $AFTER/24 cells"
[ "$AFTER" -eq 24 ] || { echo "FAIL: cells were silently dropped"; exit 1; }

echo "== phase 4: prove zero double-run (one MATCH_STARTED per deterministic id)"
DUPES=$(sqlite3 "$LEDGER" "
  SELECT COUNT(*) FROM (
    SELECT match_id FROM events
    WHERE match_id LIKE 'match.resume_demo.%' AND event_type='match_started'
    GROUP BY match_id HAVING COUNT(*) > 1
  )")
echo "   match_ids with duplicate MATCH_STARTED: $DUPES"
[ "$DUPES" -eq 0 ] || { echo "FAIL: a cell was double-run"; exit 1; }

echo "== PASS: interrupted at $BEFORE/24, resumed to 24/24, zero double-run,"
echo "   zero dropped cells. Report: $OUT/report.md"
