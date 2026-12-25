# Project reviews

This file preserves project-review evidence and finding provenance. Historical findings do not certify current behavior. [tasks/](tasks/) owns task state, and [DESIGN.md](DESIGN.md) owns accepted decisions.

Each new review adds a dated section with its revision, scope, environment, checks, findings and limitations. Earlier review text remains historical evidence.

## 2026-12-10 — Whole-repository review (`f6691ae`)

- **Revision and scope:** `f6691ae666f5e65c4c9a6e08ec8e09fd639b59d6` on `main`, whole repository (`media_transcriber/`, `stubs/`, `tests/`, `tasks/`, `.devcontainer/`, `Dockerfile`, `scripts/`, `pyproject.toml`, `uv.lock`, and active documentation).
- **Reviewer and environment:** main agent session (`b6701320-cba0-464b-8d90-9f1f7c84485a`, Gemini 4 Carbon at medium effort) in the Linux WSL2 devcontainer (`x86_64`, Python 3.14.4), with no accelerator and no real host data.
- **Checks performed:** `.agents/tools/sync.py --check`, `.agents/tools/check_docs.py` (33 files, 0 problems), `ruff check --no-cache .`, `mypy --cache-dir=/dev/null media_transcriber`, `mutate.py --tests tests` in a scratch copy (`1 failed, 424 passed in 24.19s`), per-file timing runs, and nine scratch probes through `mutate.py --add`. Never read `.env`.
- **Disposition:** on 2026-12-10 the user accepted all findings and strategic proposals into [DESIGN.md](DESIGN.md) (decisions M26 to M32) and tasks [T17](tasks/closed/T17.md) to [T21](tasks/closed/T21.md), plus refinements to [T2](tasks/open/T2.md), [T9](tasks/open/T9.md), [T10](tasks/open/T10.md) and [T11](tasks/open/T11.md).

### Findings

1. **Blocking — Gate suite fails on `main` after `postCreateCommand` edit ([T17](tasks/closed/T17.md)):** `tests/tooling/test_devcontainer.py:85` still asserts `.endswith('&& ./.devcontainer/postCreateCommand.sh')` after `5f98935` simplified `.devcontainer/devcontainer.json:16` to `"./.devcontainer/postCreateCommand.sh"`.
2. **Blocking — Submitting an `.srt` path certifies a subtitle file as `done` (`existing`) and clears its failures ([T19](tasks/closed/T19.md), DESIGN M26):** `media_transcriber/staging.py:74` accepts `.srt` request paths. When the `.srt` file exists, `paths.media == paths.srt`, `srt_exists` returns `True`, and the worker records `done` (`existing`) and deletes uncleared failures for that path.
3. **Blocking — `resolve_weights` does not enforce commit-hash pinning and traverses outside `refs/` ([T19](tasks/closed/T19.md), DESIGN M27):** `media_transcriber/config.py:105` and `media_transcriber/weights.py:40` accept non-SHA `revision` strings. `snapshot_download(..., local_files_only=True)` resolves `revision = "main"` through mutable `refs/main`, raises undocumented `IsADirectoryError` on `"."`, and reads arbitrary files outside `weights_dir` on `"../../../outside_file"`.
4. **Non-blocking — Non-finite floats (`nan`, `inf`) in TOML `decoding` tables break `GET /profiles` ([T19](tasks/closed/T19.md), DESIGN M27):** `media_transcriber/config.py:113` lacks `math.isfinite` on float decoding values. Pydantic v2 then serializes `nan` and `inf` as JSON `null` in `GET /profiles`.
5. **Non-blocking — Timed-out `/health` write checks block read endpoints and shutdown ([T21](tasks/closed/T21.md), DESIGN M31):** `media_transcriber/api.py:355` runs `store.check()` (30-second busy timeout) on the single `api-db` thread under a 5-second `asyncio.wait_for`. A timeout blocks WAL reads for 25 seconds, and `_Runtime.stop()` waits without a bound.
6. **Non-blocking — Warm jobs write a spurious `model` phase and report non-null `durations.model_load` ([T21](tasks/closed/T21.md), DESIGN M30):** `media_transcriber/worker.py:424` persists `Phase.MODEL` even when the model is resident. It reports a positive `durations.model_load` instead of `null` and discards `PipelineResult` timings.
7. **Non-blocking — `segments_to_srt` emits malformed cues on blank or CRLF text ([T19](tasks/closed/T19.md), DESIGN M32):** `media_transcriber/srt.py:58` turns whitespace-only segments into empty cue bodies (`\n\n\n`). It also splits cues on internal `\n\n` and leaves bare `\r` bytes from `\r\n`.
8. **Non-blocking — Process-global `_accepting` latch in `audio.py` hazards in-process isolation ([T21](tasks/closed/T21.md), DESIGN M29):** `media_transcriber/audio.py:34` sets an irreversible module-global `_accepting = False` on `kill_decoders()`, poisoning later `decode_waveform` calls in the same process.
9. **Non-blocking — Antigravity CLI devcontainer addition drifted from persistence, docs, and host checks ([T17](tasks/closed/T17.md), [T2](tasks/open/T2.md)):** `e9bd3e11` installed Antigravity CLI in `.devcontainer/postCreateCommand.sh:25` without persisting `~/.gemini` on `dev_persist` or updating `README.md`, `Dockerfile`, and `T2.md`.
10. **Non-blocking — `python3 -m media_transcriber` ignores `--help` and dumps a traceback on `SettingsError` ([T19](tasks/closed/T19.md), DESIGN M32):** `media_transcriber/__main__.py:24` parses no CLI arguments and prints a raw Python traceback when required settings are missing.
11. **Nit — Pre-T1 future-tense prose in `DESIGN.md` and duplicated version literal in `api.py` (`DESIGN.md`, [T19](tasks/closed/T19.md)):** `DESIGN.md:3-5` and `DESIGN.md:329` used pre-scaffolding future tense, and `media_transcriber/api.py:255` hardcoded `version='0.0.1'`.

### Strategic proposals

1. **Restrict `faster-whisper` to Linux and lazy-import it ([T20](tasks/closed/T20.md), DESIGN M28):** add `sys_platform == 'linux'` to `faster-whisper` in `pyproject.toml`, lazy-import it in `faster_whisper_adapter.py`, and move library version lookup onto `EngineAdapter`.
2. **Replace `audio.py`'s global decoder set with an owned `DecoderGroup` and in-place PCM scaling ([T21](tasks/closed/T21.md), DESIGN M29):** give each runtime its own `DecoderGroup` and scale float32 samples in place.
3. **Accelerate gates with `pytest-xdist` and shared test helpers ([T18](tasks/closed/T18.md)):** add `pytest-xdist` to `dev`, pass `-n auto` in `scripts/run-gates.sh`, and extract shared WAV and polling helpers into `tests/helpers.py`.
4. **Raise the coverage policy from 80% to the shared 90% default ([T18](tasks/closed/T18.md)):** remove `COVERAGE_THRESHOLD=80` from `scripts/run-gates.sh`, raise `--cov-fail-under` to `90` in `pyproject.toml`, and update `AGENTS.md#gates`.
5. **Pin Compose CLI in `Dockerfile`, trim `README.md`, and guard `TRANSCRIBER_DATABASE` ([T17](tasks/closed/T17.md), [T19](tasks/closed/T19.md), DESIGN M27):** copy `docker/compose-bin:v5.8.1` by digest in `Dockerfile` and link `.agents/README.md` from `README.md`. Also reject database paths inside `TRANSCRIBER_STAGING_DIR` syntactically at startup.
6. **Refine open tasks `T2`, `T9`, `T10`, and `T11`:** record the `5f98935` and `e9bd3e11` devcontainer checks in [T2](tasks/open/T2.md) and the CLI and device-sync constraints in [T9](tasks/open/T9.md). Record the CUDA library requirement in [T10](tasks/open/T10.md) and the ordering note in [T11](tasks/open/T11.md).

### Limitations

- No Docker daemon, real Metal or CUDA accelerator, model weights directory, staging share, or video library was accessed.
- The `mlx` and `mlx_whisper` stubs remain unverified against a live macOS installation until the MLX contract test in [T2](tasks/open/T2.md) runs.

## 2026-12-25 — Whole-repository review (`290ed66`)

- **Revision and scope:** `290ed663935913c37574c772e91f165656c2a866` on `main`, whole repository (`media_transcriber/`, `stubs/`, `tests/`, `tasks/`, `.devcontainer/`, `Dockerfile`, `scripts/`, `pyproject.toml`, `agent-workflow.json`, and active documentation).
- **Reviewer and environment:** main agent session (`4735bdef-6dc9-4f80-950f-ddf907e926fa`, Gemini at high effort) in the Linux devcontainer (`x86_64`, Python 3.14.4), with no Docker daemon, no accelerator, and no real host data.
- **Checks performed:** `.agents/tools/sync.py --check` (`0.10s`), `.agents/tools/check_docs.py` (42 files, 0 problems, `0.16s`), `ruff check --no-cache .` (`0.04s`), and `mypy --cache-dir=/dev/null media_transcriber` (18 files, 0 issues, `3.63s`). Also ran `mutate.py --tests tests --workers auto` (`477 passed in 10.47s`), gate timing in a disposable git clone (`check_coverage.py -n auto` in `10.81s`), and seven scratch probes via `mutate.py --add` (`7 passed in 0.81s`). Never read `.env`.
- **Disposition:** recorded on 2026-12-25 as open tasks [T23](tasks/open/T23.md) to [T26](tasks/open/T26.md) and refinements to [T2](tasks/open/T2.md), [T9](tasks/open/T9.md), and [T11](tasks/open/T11.md). No Blocking findings exist. Proposals that change product contracts or `DESIGN.md` await user disposition before implementation.

### Findings

1. **Non-blocking — Abandoned jobs run failure handling, log false failures, and touch the staging share during decoding shutdown ([T23](tasks/open/T23.md)):** `media_transcriber/worker.py:346-359` catches `_Abandoned` under `except Exception` and checks `self._abandoned.is_set()` only afterwards. Abandonment logs a spurious `internal` failure warning, and killing an `ffmpeg` child during decoding triggers `self._check_marker()` on a potentially stalled share after abandonment. Verified in scratch probes 1a and 1b.
2. **Non-blocking — `SIGTERM` during the fatal-error pause blocks for `shutdown_grace` and can trigger `os._exit(1)` mid-shutdown ([T23](tasks/open/T23.md)):** `media_transcriber/api.py:245-256` and `media_transcriber/api.py:282-301` keep `_Runtime._fatal` sleeping unconditionally on `transcriber-worker` while `_Runtime.stop()` still joins that thread for `shutdown_grace`. A `SIGTERM` during the fatal pause waits out the grace, logs a spurious abandonment warning, and can call `os._exit(1)` before database threads close when `shutdown_grace >= fatal_pause`. Verified in scratch probe 2.
3. **Non-blocking — `Store.recover()` leaves stale `durations.queue_wait` on requeued jobs ([T23](tasks/open/T23.md)):** `media_transcriber/store.py:510-515` clears `phase` and `started_at` when requeueing an interrupted job, but leaves `queue_wait_seconds` set from the interrupted attempt. Until the job starts again, `GET /jobs/{id}` returns `state: "queued"` and `started_at: null` with a non-null `durations.queue_wait`. Verified in scratch probe 3.
4. **Non-blocking — `test_devcontainer_compose_config_is_valid` still skips silently if `docker-compose` is missing ([T25](tasks/open/T25.md)):** `tests/tooling/test_devcontainer.py:124-126` keeps the pre-T17 `pytest.skip` fallback even though `Dockerfile` installs `docker/compose-bin:v5.8.1` and the running devcontainer already provides `/usr/local/bin/docker-compose`. Dropping `docker-compose` from the image or `PATH` would silently skip Compose validation instead of failing the gate.
5. **Nit — `GET /health` queries `importlib.metadata.version()` on the event loop on every request ([T23](tasks/open/T23.md)):** `media_transcriber/api.py:446` calls `adapter.library_version()` synchronously on every `/health` poll instead of caching it at startup alongside `rt.accelerators`. Verified in scratch probe 5.
6. **Nit — Minor documentation and status drift ([T25](tasks/open/T25.md), [T2](tasks/open/T2.md)):** `media_transcriber/staging.py:220-221` still cites unsupported hard links as an `OSError` case despite `rename_fallback=True`, and `media_transcriber/api.py:420` still calls `health-db` "the API's store". `README.md:77` omits that neither engine accepts `decoding` keys yet, and `tasks/open/T2.md:9` listed only `T16` on its Devcontainer status line (updated during recording).

### Strategic proposals

1. **Add startup preflight and record macOS `launchd` prerequisites ([T24](tasks/open/T24.md), [T11](tasks/open/T11.md)):** check `ffmpeg`, adapter profile fields, and database directory existence at startup or in `/health`, subject to a `DESIGN.md` decision. Document `PATH`, database directory, and macOS 15+ (`mlx` 0.33.0) prerequisites in `README.md` and [T11](tasks/open/T11.md), and note that `T11` no longer depends on [T9](tasks/open/T9.md) after `T19` stabilized `serve`.
2. **Prune completed history from `tasks/open/T2.md` ([T25](tasks/open/T25.md)):** replace retired pre-T16 devcontainer logs, the 2026-11-17 MLX smoke test, and settled pre-T12 SMB hard-link prose with one-line links to closed records (`T1`, `T5`, `T6`, `T12`). Keeping only open checks shortens `T2.md` for every closing task.
3. **Use two bulk queries in `Store.list_jobs()` and trim the redundant CLI subprocess ([T23](tasks/open/T23.md)):** replace the `2N + 1` per-job queries in `media_transcriber/store.py:369-373` with two bulk queries inside `_read()`. Test the UTF-16 case in `tests/test_main.py:114-142` in-process via `testee.cli()` to save about 1.3 seconds on the parallel critical path.
4. **Clarify `T9` device-synchronization scope and consider a reusable host-check smoke script ([T9](tasks/open/T9.md), [T26](tasks/open/T26.md)):** confirm during [T9](tasks/open/T9.md) bounding whether MLX and CTranslate2 leave asynchronous GPU work pending after segment materialization before adding a synchronization hook. Also consider a small host-only script under `scripts/` to run the recurring offline contract tests in [T2](tasks/open/T2.md).

### Limitations

- No Docker daemon, real Metal or CUDA accelerator, model weights directory, staging share, or video library was accessed.
- Real `mlx` and `mlx-whisper` behavior against `stubs/` and `ctranslate2` 4.9.5 and `mlx` 0.33.0 behavior on real hardware remain covered by the open host checks in [T2](tasks/open/T2.md).
- A scratch probe confirmed that `sqlite3.Connection.executescript` inside `BEGIN IMMEDIATE` keeps `in_transaction` true under Python 3.14 `autocommit=True`, so `store.initialize()` remains atomic.
