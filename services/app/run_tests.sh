#!/bin/bash
# Run the test suite on the host.
# The venv lives outside the repo because the app container mounts services/app
# and rebuilds .venv with its own Python, which breaks host runs.
set -euo pipefail

cd "$(dirname "$0")"
root="$(cd ../.. && pwd)"

set -a
source "$root/.env"
set +a
export PG_IP=localhost
export UV_PROJECT_ENVIRONMENT="${UV_PROJECT_ENVIRONMENT:-$HOME/.venvs/foms-app}"

uv sync --quiet
uv run pytest "$@"
