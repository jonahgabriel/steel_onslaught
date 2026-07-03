# Steel Onslaught

Steampunk tactical mech battle — event-bus-native, replayable, contract-driven contest framework.

Built on OmniNode primitives: event-sourced workflows, reducer-owned state, effect-node UI projections, deterministic replay.

Status: design phase. Implementation plan in `docs/plans/`.

## Development

Install the git hooks once per clone (they are NOT auto-installed):

```bash
uv run pre-commit install --hook-type pre-commit --hook-type pre-push
```

This wires ruff, ruff-format, mypy `--strict`, the public-repo sanitization gate
(`scripts/check_sanitization.py` — blocks absolute developer-machine paths,
private Tailscale/LAN IP literals, and embedded ssh host recipes), and the
report-only no-faked-boundary check. CI mirrors these as the `python-test`,
`frontend-test`, `sanitize-text`, and `evidence-schema` jobs.

Work items are receipted in-repo under `evidence/` (`SO-NNNN` tickets); see
`evidence/README.md`.
