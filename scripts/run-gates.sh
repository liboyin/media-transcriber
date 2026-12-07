#! /bin/bash
# The gates: CI, the main agent and the review procedure run this script and nothing else.
set -euo pipefail
CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
.agents/tools/sync.py --check
.agents/tools/check_docs.py
ruff check .
mypy media_transcriber
# The project's coverage policy is 80%, below the tool's default of 90 (AGENTS.md, Gates).
COVERAGE_THRESHOLD=80 .agents/tools/check_coverage.py
