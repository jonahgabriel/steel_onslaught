# Tactical card + learning integration handoff

Integration base: `bd10f15`  
Lanes: tactical deck `a63bfb3` and card-learning telemetry `a921bbd`  
Integrated branch: `feat/so-card-learning-integration`

The tactical pack and card-level learning projection cherry-pick without
conflicts. The tactical deck uses existing canonical reducer paths: primary
and secondary weapon fire, Evasion mode switch, and defensive reposition. The
learning lane records per-card selection and outcome telemetry without making
the learning loop authoritative over match state.

Validation:

- `uv run pytest tests/cards tests/learning tests/replay/test_rule_pack_provenance.py -q` — 331 passed
- `uv run pytest -q --ignore=tests/integration` — 1815 passed
- `uv run ruff format --check src tests` — 278 files already formatted
- `uv run ruff check src tests` — passed
- `uv run mypy src tests` — 278 files, no issues

The full suite has one environment-only failure in
`tests/integration/test_proof_of_life.py`: the frontend subprocess cannot find
the `vite` executable (`sh: vite: command not found`).
