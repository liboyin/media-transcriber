#! /bin/bash
set -euo pipefail
# The image's dev target already installed the locked runtime and dev dependencies through
# PYPI_PROXY, so no Python dependencies are installed here. Confirm that uv.lock still matches
# pyproject.toml: --offline keeps this check off the network, and nothing here rewrites the
# lock, because refreshing it is a deliberate scripts/update-dependencies.sh. An up-to-date lock is
# confirmed from the files alone; a stale one fails.
if ! uv lock --check --offline; then
    echo "postCreateCommand: uv.lock does not match pyproject.toml; run 'uv lock' and then 'uv sync --locked'" >&2
    exit 1
fi
# Directories on the dev_persist volume, which outlive the container; the Compose override sets
# CLAUDE_CONFIG_DIR and CODEX_HOME, and Antigravity CLI keeps its state in ~/.gemini. They must
# exist before the installers below write Claude Code, Codex and Antigravity CLI state.
gemini_persist_dir="${GEMINI_PERSIST_DIR:-$(dirname -- "${CLAUDE_CONFIG_DIR:?}")/gemini}"
for state_dir in "${CLAUDE_CONFIG_DIR:?}" "${CODEX_HOME:?}" "$gemini_persist_dir"; do
    install -d -m 700 "$state_dir"
done
if [ ! -e "$HOME/.gemini" ] || [ -L "$HOME/.gemini" ]; then
    ln -sfn "$gemini_persist_dir" "$HOME/.gemini"
fi
# Record GitHub's host keys, so the first fetch or push over SSH neither prompts nor trusts an
# unverified key. The shared workflow needs no clone: its files are committed (.agents/README.md).
bash .devcontainer/setup-github-ssh.sh
# use native installer of Claude Code
curl -fsSL https://claude.ai/install.sh | bash
# Install standalone Codex for direct CLI review, without prompting or launching a session.
curl -fsSL https://chatgpt.com/codex/install.sh | CODEX_NON_INTERACTIVE=1 sh
# Install the Antigravity CLI.
curl -fsSL https://antigravity.google/cli/install.sh | bash
# The installers use this directory; this non-interactive shell has not picked it up. No later
# step needs it now: the export only lets a step added after the installers run the CLIs.
export PATH="$HOME/.local/bin:$PATH"
