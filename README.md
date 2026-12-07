# media-transcriber

Transcribe media on a shared staging area into SRT subtitles, as a LAN-only HTTP service on an Apple M-series Mac or an NVIDIA CUDA machine, and benchmark the Whisper engines that do it.

- [DESIGN.md](DESIGN.md) owns the requirements and the design.
- [tasks/TODO.md](tasks/TODO.md) owns the outstanding work.
- [AGENTS.md](AGENTS.md) and [WORKFLOW.md](WORKFLOW.md) own the working standards.

**Status:**

- The governance framework, the devcontainer and the gates are in place ([T1](tasks/closed/T1.md)).
- The engine interface, the transcription pipeline ([T3](tasks/closed/T3.md)), the staging layer ([T6](tasks/closed/T6.md)), and the faster-whisper ([T4](tasks/closed/T4.md)) and MLX Whisper ([T5](tasks/closed/T5.md)) adapters exist.
- The job store and the worker ([T7](tasks/closed/T7.md)), and the HTTP API with its entry point ([T8](tasks/closed/T8.md)), exist. The service has not yet run against the real share or a real accelerator, and no deployment exists yet. [tasks/TODO.md](tasks/TODO.md) gives the order of the work.
- The CUDA machine is not available yet (DESIGN decision M15).

## Security / trust model

The service is unauthenticated and intended for a trusted LAN only. Do not expose it to the public internet. [DESIGN section 9](DESIGN.md#9-deployment-and-development-environment) describes the deployment.

## Dev Container (recommended)

Open the repository in VS Code and reopen it in the Dev Container (`.devcontainer/`). [DESIGN section 9](DESIGN.md#9-deployment-and-development-environment) owns the split between the devcontainer and host checks.

**The image.**

- The container's `app` service builds the Dockerfile's `dev` target (`.devcontainer/docker-compose.devcontainer.yaml`).
- That target installs the locked runtime dependencies, the `dev` dependencies and the editable project into the venv at `/opt/venv`. The venv is first on `PATH`.
- If `PYPI_PROXY` is set, every PyPI package is fetched through it.
- The image is Ubuntu 26.04 with its distro Python 3.14. It also contains ffmpeg, uv, git and curl.
- The build fails if `uv.lock` no longer matches `pyproject.toml`.
- The production CUDA image is a later task, [T10](tasks/open/T10.md).

**The creation hook.** The hook installs no Python packages. It does these steps:

1. It checks offline that `uv.lock` still matches `pyproject.toml`, and it fails if they differ. It never rewrites the lock.
2. It runs `.devcontainer/setup-github-ssh.sh`, which fetches GitHub's SSH host keys over HTTPS from `api.github.com/meta` and writes them to `~/.ssh/known_hosts`.
3. It installs Claude Code and standalone Codex with their native installers.

Sign in with `codex login` before you use the direct CLI review. [The review skill](.agents/skills/adversarial-review/SKILL.md#reviewer-session) owns the dispatch.

**Git over SSH.**

- The container mounts your `~/.gitconfig` read-only. It mounts no SSH keys.
- Git over SSH uses the SSH agent that VS Code forwards from the host.
- Load your key into the host's agent, for example with `ssh-add`, before you open the container. Then check with `ssh-add -l` inside it.

**Storage.**

- It needs no `.env` file.
- It bind-mounts the workspace and your `~/.gitconfig`, and it has a `dev_db` volume and a `dev_persist` volume for Claude Code and Codex state.
- It never mounts the staging share, the model weights directory or the video library. Work that needs them is a host check.

## Configuration

The service reads its settings from the environment when it starts. An empty variable takes its default. An invalid value stops the service with a message that names the variable.

| Variable | Meaning | Default |
|---|---|---|
| `TRANSCRIBER_STAGING_DIR` | The staging root, which holds the marker `.media-transcriber-root` | required |
| `TRANSCRIBER_DATABASE` | The SQLite file. Never put it on the share | required |
| `TRANSCRIBER_WEIGHTS_DIR` | The weights directory, laid out as a Hugging Face cache (DESIGN M22) | required |
| `TRANSCRIBER_PROFILES_FILE` | The TOML file of engine profiles | the platform's baseline profile |
| `TRANSCRIBER_HOST` | The address that the server binds | `0.0.0.0` |
| `TRANSCRIBER_PORT` | The TCP port | `8000` |
| `TRANSCRIBER_JOB_RETENTION_DAYS` | How long a finished job stays readable | `7` |
| `TRANSCRIBER_SHUTDOWN_GRACE` | Seconds that shutdown waits for the current job | `30` |

**The profiles file** (DESIGN M24) lists each profile in a `[[profiles]]` table. `default` names the profile that a request without one runs, and the first profile is the default without it. `decoding` is optional. Without the file, the service offers the baseline of its platform: `mlx-whisper-large-v3` on macOS and `faster-whisper-large-v3` elsewhere.

```toml
default = "mlx-whisper-large-v3"

[[profiles]]
name = "mlx-whisper-large-v3"
engine = "mlx-whisper"
model = "mlx-community/whisper-large-v3-mlx"
revision = "49e6aa286ad60c14352c404340ded53710378a11"
precision = "float16"
```

The service never downloads weights. Download each profile's model and revision into the weights directory on the host first, with `hf download <model> --revision <revision> --cache-dir <weights>`. A download is a host check (DESIGN section 9).

These values are implementation defaults, not settings:

- `/health` calls a marker check stale after 120 seconds, but only while the worker is idle or touches the share.
- The worker checks the marker every 30 seconds while idle, every 5 seconds while paused, and at most every 10 seconds during decoding.
- A failed worker ends the process with status 1 after 60 seconds, for the supervisor to restart it.
- uvicorn gives open requests 5 seconds after SIGTERM.
- Recovery fails a job at its third interruption.

## Running the service

Run one process from the repository's environment:

```sh
TRANSCRIBER_STAGING_DIR=/path/to/staging TRANSCRIBER_DATABASE=/path/to/transcriber.sqlite3 \
TRANSCRIBER_WEIGHTS_DIR=/path/to/weights python3 -m media_transcriber
```

- Never run it against the real share from the devcontainer. A run against the real share is a host check.
- FastAPI publishes the request and response schemas at `/docs`.
- `/health` returns 503 until the worker's first marker check, and while the marker is missing.
- The CUDA deployment is [T10](tasks/open/T10.md), and the Mac deployment is [T11](tasks/open/T11.md).

## Updating dependencies

- `pyproject.toml` declares the dependencies: runtime dependencies under `[project]`, and dev tools in the `dev` dependency group.
- `uv.lock` pins the full resolution, including the artifact hashes.
- mlx-whisper is a runtime dependency only on macOS, through a platform marker. Linux installs neither MLX nor torch ([T5](tasks/closed/T5.md#dependency-measurement)).
- The lock changes only through deliberate commands: `uv lock`, the update script below, or `uv add`. A rebuild of the container never changes it.

Refresh the lock from the dev container with the update script. The script locks, and then applies the new lock to the container's venv with `uv sync --locked`.

```sh
scripts/update-dependencies.sh                  # move every package to the newest version pyproject.toml allows
scripts/update-dependencies.sh faster-whisper   # move only the named packages
```

- To add a runtime dependency, use `uv add <package>`. To add a dev tool, use `uv add --group dev <package>`. Both update `pyproject.toml`, `uv.lock` and the venv together.
- The script talks to PyPI directly, because a lock resolved through the mirror would record the mirror's URLs. A rebuild of the dev container then installs the new lock through the mirror.

After an update:

1. Review the `uv.lock` diff.
2. Run the gates under [Testing](#testing).
3. Commit `pyproject.toml` and `uv.lock` together.
4. Rebuild the image to deploy the new lock. The image installs only what the lock records.

## Testing

[WORKFLOW.md](WORKFLOW.md#validation-and-review) owns when the gates are required. [tests/README.md](tests/README.md) owns how tests are written. One command runs every gate, in the dev container:

```sh
scripts/run-gates.sh
```

- It checks the synced files with `.agents/tools/sync.py --check`, and then runs the documentation check, `ruff check .` and `mypy media_transcriber`.
- It ends with the coverage gate, `.agents/tools/check_coverage.py`. It requires at least 80% statement coverage and branch coverage, for every measured file and for the project.
- The coverage gate refuses to run unless `python3` matches the version that `.python-version` pins. Rebuild the container when this check fails.
- pytest also keeps its configured aggregate floor of 80%.
- [.agents/README.md](.agents/README.md) describes each shared tool and its options.

**During development.**

- Tests run in random order through `pytest-randomly`. Reproduce an ordering failure with the printed `--randomly-seed=<seed>`.
- Use focused checks: `pytest --no-cov <paths>`. The option avoids the aggregate coverage failure that a partial selection causes.
- Inspect the per-file coverage and the warnings in the final run.

**A separate worktree.**

- Run the gates in the tree that is validated.
- In a separate git worktree, set `PYTHONPATH` to the worktree's root.
- Without that setting, the dev container's editable install supplies the main tree's package. The coverage gate then refuses to run, because it would measure the wrong files.
- `worktree_gates.py prepare` sets `PYTHONPATH` itself for the worktree in which it runs the gates.

**Checks that need Docker.**

- The dev container has no Docker daemon. Image builds and container creation are therefore host checks, like the other host checks that [DESIGN section 9](DESIGN.md#9-deployment-and-development-environment) defines.
- Record host checks in the host-check task, [T2](tasks/open/T2.md).
- `docker compose config` needs no daemon. To validate Compose changes in the dev container, do these steps:
  1. Download the standalone Compose binary for the session from the Compose GitHub release.
  2. Check the binary against the SHA-256 that the release publishes.
  3. Run it in a scratch copy of the repository without `.env`, with `COMPOSE_PROJECT_NAME` unset.

**The documentation check.** [WORKFLOW.md](WORKFLOW.md#validation-and-review) requires it for every change that touches a Markdown file.

- Run `.agents/tools/check_docs.py` from the repository. It takes less than a second.
- In `DESIGN.md`, `project-reviews.md` and the task files, it checks the style of changed lines only.
- `.agents/tools/check_docs.py --references AGENTS.md` lists each line that links to that file or to one of its headings. Use it before you rename or move a file or a heading.

**Tool configuration.** `pyproject.toml` configures the tools.

- pytest rejects unregistered markers and unexpected passes of `xfail` tests.
- pytest turns every warning into a test failure. Assert an expected warning with `pytest.warns`.
- Ruff skips `.agents`, whose synced files `agent-workflow-common` lints.
- Ruff enforces pycodestyle (120-character lines), Pyflakes, import order, bugbear, pyupgrade and Google-style docstrings.
- mypy reports missing imports as errors.
- A dependency that ships no type information gets a narrow `ignore_missing_imports` override when the application first imports it.
- Tests are intentionally outside the mypy gate.

## Shared workflow

The repository installs a release of the shared workflow from [agent-workflow-common](https://github.com/liboyin/agent-workflow-common). The `sync` object of `agent-workflow.json` records the release and each synced file.

- The synced files are WORKFLOW.md, STYLE.md, `tasks/README.md`, the skills under `.agents/skills/`, the tools under `.agents/tools/` and `scripts/update-dependencies.sh`. Never edit them here.
- [.agents/README.md](.agents/README.md) describes the tools, their configuration in `agent-workflow.json`, and [how to update to a later release](.agents/README.md#conform-to-the-release).
- Change a synced file in `agent-workflow-common`, which owns it and its tests, and install the change with a new release.
- The project's own files are AGENTS.md, `.agents/review-profile.md`, `tests/README.md`, DESIGN.md, the tasks and `scripts/run-gates.sh`.
- Temporary review evidence stays outside the repository. Governance, documentation and durable review records stay tracked, but Docker's build context excludes them.

## Build helpers

The Dockerfile's apt and uv steps use the scripts of [docker-build-common](https://github.com/liboyin/docker-build-common). The build context `build_common` in `.devcontainer/docker-compose.devcontainer.yaml` pins them to a tag, now `v1.3.0`.

- Set `BUILD_COMMON_CONTEXT` in `.env` to a local clone to build offline, or to test a change to the helpers before it is tagged.
- An image build is a host check, because the dev container has no Docker daemon.
