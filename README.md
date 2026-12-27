# media-transcriber

Transcribe media on a shared staging area into SRT subtitles, as a LAN-only HTTP service, and benchmark the Whisper engines that do it. A deployment runs on an Apple M-series Mac, on an NVIDIA CUDA machine, or on any Docker host through Azure Speech.

- [DESIGN.md](DESIGN.md) owns the requirements and the design.
- [tasks/TODO.md](tasks/TODO.md) owns the outstanding work.
- [AGENTS.md](AGENTS.md) and [WORKFLOW.md](WORKFLOW.md) own the working standards.

**Status:**

- The governance framework, the devcontainer and the gates are in place ([T1](tasks/closed/T1.md), [T16](tasks/closed/T16.md), [T17](tasks/closed/T17.md), [T18](tasks/closed/T18.md), [T22](tasks/closed/T22.md), [T25](tasks/closed/T25.md)).
- The engine interface, the transcription pipeline ([T3](tasks/closed/T3.md)), the staging layer ([T6](tasks/closed/T6.md)), and the platform-scoped faster-whisper ([T4](tasks/closed/T4.md), [T20](tasks/closed/T20.md)) and MLX Whisper ([T5](tasks/closed/T5.md)) adapters exist.
- The Azure Speech adapter exists, with its image and Compose service ([T27](tasks/closed/T27.md)). Neither has been built or run against Azure yet.
- The Mac deployment with launchd exists ([T11](tasks/closed/T11.md)). It [passed its checks on the Mac](tasks/closed/T11.md#host-checks), and [T30](tasks/open/T30.md) has the two that remain.
- The job store and the worker ([T7](tasks/closed/T7.md), [T21](tasks/closed/T21.md), [T23](tasks/closed/T23.md)), the HTTP API with its entry point ([T8](tasks/closed/T8.md), [T21](tasks/closed/T21.md), [T23](tasks/closed/T23.md), [T28](tasks/closed/T28.md), [T29](tasks/closed/T29.md)), and input-validation and CLI hardening ([T19](tasks/closed/T19.md)) exist. The service has run against the real share and Metal on the Mac only. [tasks/TODO.md](tasks/TODO.md) gives the order of the work.
- The CUDA machine is not available yet (DESIGN decision M15).

## Security / trust model

The service is unauthenticated and intended for a trusted LAN only. Do not expose it to the public internet. [DESIGN section 9](DESIGN.md#9-deployment-and-development-environment) describes the deployment.

## Dev Container (recommended)

Open the repository in VS Code and reopen it in the Dev Container (`.devcontainer/`). [DESIGN section 9](DESIGN.md#9-deployment-and-development-environment) owns the split between the devcontainer and host checks.

**The image.**

- The container's `app` service builds the Dockerfile's `dev` target (`.devcontainer/docker-compose.devcontainer.yaml`).
- That target installs the locked runtime dependencies, the `dev` dependencies and the editable project into the venv at `/opt/venv`. The venv is first on `PATH`.
- If `PYPI_PROXY` is set, every PyPI package is fetched through it.
- The image is Ubuntu 26.04 with its distro Python 3.14. It also contains ffmpeg, uv, git, curl and the standalone Docker Compose CLI (`docker-compose`).
- The build fails if `uv.lock` no longer matches `pyproject.toml`.
- The production images are separate stages of the Dockerfile. The [Azure deployment](#the-azure-deployment) has one, and the CUDA image is a later task, [T10](tasks/open/T10.md).

**The creation hook.** The hook installs no Python packages. It does these steps:

1. It checks offline that `uv.lock` still matches `pyproject.toml`, and it fails if they differ. It never rewrites the lock.
2. It runs `.devcontainer/setup-github-ssh.sh`, which fetches GitHub's SSH host keys over HTTPS from `api.github.com/meta` and writes them to `~/.ssh/known_hosts`.
3. It links `~/.gemini` onto `/home/ubuntu/persist/gemini` and installs Claude Code, standalone Codex and Antigravity CLI with their native installers.

Sign in with `codex login` before you use the direct CLI review. [The review skill](.agents/skills/adversarial-review/SKILL.md#reviewer-session) owns the dispatch.

**Git over SSH.**

- The container mounts your `~/.gitconfig` read-only. It mounts no SSH keys.
- Git over SSH uses the SSH agent that VS Code forwards from the host.
- Load your key into the host's agent, for example with `ssh-add`, before you open the container. Then check with `ssh-add -l` inside it.

**Storage.**

- It needs no `.env` file.
- It bind-mounts the workspace and your `~/.gitconfig`, and it has a `dev_db` volume and a `dev_persist` volume for Claude Code, Codex and Antigravity CLI state.
- It never mounts the staging share, the model weights directory or the video library. Work that needs them is a host check.

## Configuration

The service reads its settings from the environment when it starts. An empty variable takes its default. An invalid value stops the service with a message that names the variable.

| Variable | Meaning | Default |
|---|---|---|
| `TRANSCRIBER_STAGING_DIR` | The staging root, which holds the marker `.media-transcriber-root` | required |
| `TRANSCRIBER_DATABASE` | The SQLite file. Its parent directory must exist, and it must lie outside `TRANSCRIBER_STAGING_DIR` and never on the share | required |
| `TRANSCRIBER_WEIGHTS_DIR` | The weights directory, laid out as a Hugging Face cache (DESIGN M22) | required with a Whisper profile |
| `TRANSCRIBER_AZURE_SPEECH_KEY`, `TRANSCRIBER_AZURE_SPEECH_REGION` | The key and the region of an Azure Speech resource | required with an Azure profile |
| `TRANSCRIBER_PROFILES_FILE` | The TOML file of engine profiles | the platform's baseline profile |
| `TRANSCRIBER_HOST` | The address that the server binds | `0.0.0.0` |
| `TRANSCRIBER_PORT` | The TCP port | `8000` |
| `TRANSCRIBER_JOB_RETENTION_DAYS` | How long a finished job stays readable | `7` |
| `TRANSCRIBER_SHUTDOWN_GRACE` | Seconds that shutdown waits for the current job | `30` |

**The profiles file** (DESIGN M24, M27) lists each profile in a `[[profiles]]` table. `default` names the profile that a request without one runs, and the first profile is the default without it. Each `revision` must be a 40-character lowercase hexadecimal commit hash, and `decoding` is optional with finite numbers, booleans or strings. Neither `faster-whisper` nor `mlx-whisper` accepts any `decoding` key yet, so a profile with one fails when loaded. Without the file, the service offers the baseline of its platform: `mlx-whisper-large-v3` on macOS and `faster-whisper-large-v3` elsewhere.

```toml
default = "mlx-whisper-large-v3"

[[profiles]]
name = "mlx-whisper-large-v3"
engine = "mlx-whisper"
model = "mlx-community/whisper-large-v3-mlx"
revision = "49e6aa286ad60c14352c404340ded53710378a11"
precision = "float16"
```

An Azure profile has only a `name` and the engine `azure-speech`. It supports exactly `en-US` and `zh-CN`.

The service never downloads weights. Download each profile's model and revision into the weights directory on the host first, with `hf download <model> --revision <revision> --cache-dir <weights>`. A download is a host check (DESIGN section 9).

These values are implementation defaults, not settings:

- `/health` calls a marker check stale after 120 seconds, but only while the worker is idle or touches the share.
- The worker checks the marker every 30 seconds while idle, every 5 seconds while paused, and at most every 10 seconds during decoding.
- A failed worker ends the process with status 1 after 60 seconds, for the supervisor to restart it.
- uvicorn gives open requests 5 seconds after SIGTERM.
- Recovery fails a job at its third interruption. It fails an Azure job at the first one if the transcription had begun, because Azure may have charged for it.
- If a profile name moves between a Whisper engine and Azure, its queued jobs fail, except for a file that already has an SRT. Submit the failed files again.
- An Azure recognition may take 1.5 times the duration of the audio, but at least 60 seconds.

## Running the service

Run one process from the repository's environment:

```sh
TRANSCRIBER_STAGING_DIR=/path/to/staging TRANSCRIBER_DATABASE=/path/to/transcriber.sqlite3 \
TRANSCRIBER_WEIGHTS_DIR=/path/to/weights python3 -m media_transcriber
```

- Pass `--help` to inspect CLI usage, or pass the optional `serve` subcommand (`python3 -m media_transcriber serve`). Invalid settings exit with status 2.
- Ensure `ffmpeg` is available on `PATH` (for example `/opt/homebrew/bin` on Apple Silicon macOS) and that the parent directory of `TRANSCRIBER_DATABASE` already exists.
- On macOS, `mlx` 0.33.0 requires macOS 15 or newer.
- Never run it against the real share from the devcontainer. A run against the real share is a host check.
- FastAPI publishes the request and response schemas at `/docs`.
- `/health` returns 503 until the worker's first marker check, and while the marker is missing.
- The CUDA deployment is a later task, [T10](tasks/open/T10.md).

### The Mac deployment

launchd runs the service as an agent of the logged-in user, from `deploy/media-transcriber.plist`. It starts again after every exit, and by default also at login. It needs an Apple silicon Mac with macOS 15 or newer, `uv`, and Homebrew's `ffmpeg`.

**Install it.** Use a checkout of its own, outside `Documents`, `Desktop` and `Downloads`, which macOS protects.

1. Mount the staging share, and add it to the login items, so that it is mounted again after a restart.
2. In the checkout, write the agent's file. Set the staging root on this Mac and the folder for the weights in the first two lines, both as absolute paths:

   ```sh
   STAGING="/Volumes/share/staging"
   WEIGHTS="$HOME/.local/share/media-transcriber/weights"
   mkdir -p ~/Library/LaunchAgents
   sed -e "s|__REPO__|$PWD|" -e "s|__HOME__|$HOME|" -e "s|__STAGING__|$STAGING|" -e "s|__WEIGHTS__|$WEIGHTS|" \
     deploy/media-transcriber.plist > ~/Library/LaunchAgents/media-transcriber.plist
   plutil -p ~/Library/LaunchAgents/media-transcriber.plist
   ```

   - The folder for the weights must be on a local disk that is mounted whenever the service runs.
   - Compare the printed paths with the real ones. `sed` damages a path that contains `&`, `|`, `<` or a backslash, so edit the file by hand for such a path.

3. In the same terminal, create the environment and the directories, and download the weights once (3.1 GB):

   ```sh
   uv sync --locked --no-dev
   mkdir -p "$WEIGHTS" ~/.local/share/media-transcriber ~/Library/Logs &&
     .venv/bin/hf download mlx-community/whisper-large-v3-mlx \
       --revision 49e6aa286ad60c14352c404340ded53710378a11 --cache-dir "$WEIGHTS"
   ```

4. Start it, in one of two ways:

   - **At every login, and now:** `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/media-transcriber.plist`.
   - **Only by hand:** launchd loads what is in `~/Library/LaunchAgents` at login, so move the file away first. Run the second command whenever you want the service.

     ```sh
     mv ~/Library/LaunchAgents/media-transcriber.plist ~/.local/share/media-transcriber/
     launchctl bootstrap gui/$(id -u) ~/.local/share/media-transcriber/media-transcriber.plist
     ```

   To change to the other way later, move the file. Step 2 always writes it to `~/Library/LaunchAgents`, so move it again after you repeat that step.

5. macOS can ask two questions about `python3.14`, also after the next restart. Allow both:

   - **Files on a network volume:** without it, the service cannot read the share. macOS can also allow this by itself and only show a notification.
   - **Incoming network connections:** without it, the firewall can keep other machines from the service.

6. Read `http://<host>:8000/health`. It is healthy once the service sees the marker of the share.

**Stop or update it.**

- `launchctl bootout gui/$(id -u)/media-transcriber` stops it until the next login, or until you start it by hand. Delete the `.plist` file to remove it for good.
- A stop can take a minute. `launchctl print gui/$(id -u)/media-transcriber` fails once the service is gone, and only then can it start again.
- To update, stop it, run `git pull` and `uv sync --locked --no-dev`, repeat step 2 with the same two paths if the file in `deploy/` changed, and start it.
- To move the weights, stop it, move their folder, repeat step 2 with the new path, and start it.
- An update of Python can make macOS ask for the network volume again.

**Know its limits.**

- The log is `~/Library/Logs/media-transcriber.log`. Nothing rotates it.
- The service does not run while nobody is logged in, or while the Mac sleeps. Queued jobs wait.
- An invalid setting ends the service at once. launchd then tries again every 30 seconds, and the log names the setting.

### The Azure deployment

`docker-compose.yaml` runs the service `azure` on any Linux host with Docker, without a GPU. It needs Docker Compose 2.23.1 or later, because the profiles are written in the Compose file. Azure bills every transcription.

1. Mount the staging share on the host.
2. Put these variables into `.env` beside the Compose file:

   | Variable | Meaning | Default |
   |---|---|---|
   | `STAGING_DIR` | The staging share on the host | required |
   | `TRANSCRIBER_AZURE_SPEECH_KEY`, `TRANSCRIBER_AZURE_SPEECH_REGION` | The credentials | required |
   | `AZURE_HOST_PORT` | The port on the host | `8003` |

3. Run `docker compose up -d --build azure`.
4. Read `http://<host>:8003/health`. It shows the engine `azure-speech`, and it is healthy once the service sees the marker of the share. It does not test the key.

- The container's user has the ID 1000 and must be able to write to the share.
- The key stays in `.env` and in the container's environment. Do not commit `.env`.
- If the service stops during a transcription, the job fails with a message that Azure may have charged for it. Look for the SRT on the share before you submit the file again.
- `docker compose down -v` deletes the job records.

## Updating dependencies

The [Python guide](.agents/languages/python.md#updating-dependencies) owns the shared `scripts/update-dependencies.sh` workflow for `pyproject.toml` and `uv.lock`.

- `faster-whisper` is the extra `cuda` and the Azure Speech SDK is the extra `azure`, so each image installs its own engine only (DESIGN M39). The dev container installs neither.
- `mlx-whisper` is a runtime dependency only on macOS (`sys_platform == 'darwin'`, [T5](tasks/closed/T5.md#dependency-measurement)). Every installation keeps `huggingface-hub` for offline cache resolution.
- The update script resolves directly against PyPI unless you configure another index in `uv`, and then syncs the container's `/opt/venv` with `uv sync --locked`.
- After an update, review `git diff uv.lock`, run the gates under [Testing](#testing), commit `pyproject.toml` and `uv.lock` together, and rebuild the image to deploy the new lock.

## Testing

[WORKFLOW.md](WORKFLOW.md#validation-and-review) owns when the gates are required. [tests/README.md](tests/README.md) owns how tests are written. One command runs every gate, in the dev container:

```sh
scripts/run-gates.sh
```

- It checks the synced files with `.agents/tools/sync.py --check`, and then runs the documentation check, `ruff check .` and `mypy media_transcriber`.
- It ends with the coverage gate, `.agents/tools/check_coverage.py -n auto`, running tests in parallel under `pytest-xdist`. It requires at least 90% statement coverage and branch coverage, for every measured file and for the project.
- The coverage gate refuses to run unless `python3` matches the version that `.python-version` pins. Rebuild the container when this check fails.
- pytest also keeps its configured aggregate floor of 90%.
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
- `docker-compose config` needs no daemon. The `Dockerfile` `dev` stage installs `docker-compose`, and `tests/tooling/test_devcontainer.py` runs `docker-compose config` in a scratch directory without `.env`.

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

The repository installs a tagged release of [agent-workflow-common](https://github.com/liboyin/agent-workflow-common), recorded in `agent-workflow.json`. [.agents/README.md](.agents/README.md) lists the [synced files](.agents/README.md#synced-files), describes the tools, and explains [how to update to a later release](.agents/README.md#conform-to-the-release).

- Never edit synced files here. Change them in `agent-workflow-common` and install a new release.
- The project's own files are AGENTS.md, `.agents/review-profile.md`, `tests/README.md`, DESIGN.md, the tasks and `scripts/run-gates.sh`.
- Temporary review evidence stays outside the repository, and `.dockerignore` excludes governance, documentation and review records from the image build context.

## Build helpers

The Dockerfile's apt and uv steps use the scripts of [docker-build-common](https://github.com/liboyin/docker-build-common). The build context `build_common` in `.devcontainer/docker-compose.devcontainer.yaml` pins them to a tag, now `v1.3.0`.

- Set `BUILD_COMMON_CONTEXT` in `.env` to a local clone to build offline, or to test a change to the helpers before it is tagged.
- An image build is a host check, because the dev container has no Docker daemon.
