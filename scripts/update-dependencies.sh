#! /bin/bash
# Refresh uv.lock deliberately and apply it to the project's venv. This is the only routine way the
# lock changes: rebuilding an environment never rewrites it (.agents/languages/python.md,
# "Updating dependencies").
#
# Usage: scripts/update-dependencies.sh [package...]
#   With no packages, every locked package moves to the newest version pyproject.toml allows.
#   With packages, only those move (plus whatever their new versions require), e.g. pytest or
#   requests.
#
# uv prints each version change. Afterwards review `git diff uv.lock`, run the gates, and commit
# pyproject.toml and uv.lock together; a containerized image picks up the new lock on its next build.
#
# Runs from the repository root wherever it is invoked from. It selects no index: uv's own settings,
# such as UV_DEFAULT_INDEX, uv.toml or [tool.uv] in pyproject.toml, choose where the lock resolves.
# A lock resolved through a mirror records the mirror's URLs (.agents/languages/python.md,
# "Updating dependencies").
#
# This file is synced from agent-workflow-common. Change it there.
set -euo pipefail

# An exported CDPATH would resolve the relative scripts/.. in another directory.
CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

upgrade_args=(--upgrade)
if [ "$#" -gt 0 ]; then
    upgrade_args=()
    for package in "$@"; do
        # Without this check an option such as --frozen would be passed to uv as a package name
        # or, worse, change what the lock command does.
        if [[ "$package" == -* ]]; then
            echo "update-dependencies: expected package names, got option '$package'" >&2
            exit 2
        fi
        upgrade_args+=(--upgrade-package "$package")
    done
fi

uv lock "${upgrade_args[@]}"
# --locked confirms the lock just written matches pyproject.toml before changing the venv.
uv sync --locked
