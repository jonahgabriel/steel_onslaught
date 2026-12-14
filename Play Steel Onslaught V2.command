#!/bin/sh
# macOS Finder starts .command files with a minimal PATH.
set -eu
cd "$(dirname "$0")"
PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export PATH
if ! command -v uv >/dev/null 2>&1; then
  echo "Steel Onslaught needs uv to run. Install uv, then open this launcher again." >&2
  exit 1
fi
exec uv run --frozen so v2 "$@"
