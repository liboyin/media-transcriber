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
