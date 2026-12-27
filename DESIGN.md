# media-transcriber: Requirements and Design

This document owns the product requirements, system design, product contracts and accepted user decisions. [README](README.md) covers setup and operation. Task files, [AGENTS.md](AGENTS.md), [WORKFLOW.md](WORKFLOW.md) and the repository skills own outstanding work and working procedures (section 11).

Status: accepted requirements, written 2026-11-17 in a design discussion that started from `TRANSCRIPTION_REDESIGN.md` in `youtube-whisperer` at revision `474f5dc` (the "source revision"). Section 16 records the implemented architecture. Section 13 records the user's decisions. Section 15 records assumptions that stand unless the user objects. Record later decisions with new IDs after the last one in section 13, and update section 16 as components change.

Requirement words (MUST, SHOULD, MAY) follow BCP 14. Behavior inherited from `youtube-whisperer` cites the source revision. It describes what the code did there, which this project reimplements rather than imports.

## 1. Purpose and context

`youtube-whisperer` currently downloads YouTube media, transcribes media that lacks captions, and stores everything in one staging directory. The user is splitting it up. `youtube-collector` has taken over YouTube acquisition. `media-transcriber` takes over transcription. `youtube-whisperer` becomes an orchestrator that calls both.

The project serves two purposes (M1):

1. **Transcriber service.** A LAN-only HTTP service that turns a media file on the shared staging area into an SRT beside it. It runs either natively on an Apple M-series Mac or in Docker on an NVIDIA CUDA machine.
2. **Benchmark tool.** A command that measures how long the same Whisper model takes on the same audio. It uses the service's engine code and measures time only (M12).

The redesign handoff left the backend, the interface, the queue and file access open. This document settles all four. The initial engines are MLX Whisper on Apple silicon and faster-whisper on CUDA (M13). Tuning each platform's default profile follows benchmark results (M5).

## 2. Goals and non-goals

Goals:

- Transcribe one media file into one SRT, prioritizing the time to finish a single file over throughput across many files (D53 at the source revision).
- Run on Apple silicon with native GPU acceleration, and on NVIDIA CUDA, from one codebase (M3).
- Give each submission a job identifier with its state, outcome and failure reason, followed by polling.
- Publish the SRT beside its media on the staging share, atomically, without ever overwriting a file (M7, M9).
- Measure the speed of engine profiles reproducibly, so that a later run can be compared with an earlier one on the same machine (M5).

Non-goals for this version:

- Re-transcribing over an existing SRT, or recording which engine produced an SRT (M9).
- Azure Speech or any other cloud engine. M33 added Azure Speech after this version.
- Automatic fallback from one engine or machine to another. A caller names a profile or takes the deployment's default.
- Language auto-detection. The caller states the source language (M8).
- Translation, diarization, word-level timestamps, and output formats other than SRT.
- Choosing between the Mac and the CUDA machine. The orchestrator routes jobs (M8).
- Deciding whether a video needs transcription. The orchestrator decides from the collector's caption outcome.
- Cancellation, automatic retry of a job that has failed, authentication, multi-user use, exposure beyond a trusted LAN, or horizontal scaling. Restart recovery deliberately repeats an interrupted job (5.9).
- Backward compatibility with `youtube-whisperer`'s Python entry points (assumption A1).
- Claiming that results from different machines measure the same engine on different hardware (M5).
- Measuring transcript quality, such as word error rate, in the benchmark (M12).

## 3. Consumers

| Consumer | Uses the project to |
|---|---|
| `youtube-whisperer` orchestrator | Submit one media file per job to the Mac or the CUDA service, poll the job, and record failures on its own side |
| The user | Submit jobs directly, check failures, clear reviewed failures, and run benchmarks to choose and re-check engine profiles |

Orchestrator workflow:

1. The collector publishes `<videoID> - <Title>.mp4` into staging and reports captions `unavailable` or `error`.
2. The orchestrator chooses a deployment and submits the MP4's path relative to the staging root, with the source language.
3. The transcriber returns a job identifier. The orchestrator reads the job at regular intervals.
4. When the job's turn arrives, the transcriber publishes `<videoID> - <Title>.srt` beside the MP4.
5. The next read shows the job `done` with the outcome `transcribed`, or `existing` when an SRT was already there.
6. The user moves the pair into the permanent video library.

Benchmark workflow:

1. The user picks recordings from the video library: one English and one Chinese (7.2).
2. On one machine, the user runs the benchmark with a list of engine profiles.
3. The tool writes a result set (7.5). The user compares it with earlier result sets, from the same machine or from another one.

## 4. Terms

- **Staging area:** the shared directory that the collector writes into, an SMB share in the user's deployment. Each host mounts it at its own path, configured as the staging root.
- **Media file:** any file in the staging area with an audio track that ffmpeg can decode.
- **Engine:** an adapter around one inference library, such as faster-whisper or MLX Whisper.
- **Engine profile:** a named, fixed combination of engine, model and revision, precision, and decoding settings. Profiles are the unit that the service offers and that the benchmark measures.
- **Deployment:** one running service process on one host, with its configured profiles and default profile.
- **Job:** one accepted submission: a media path, a source language and a profile.
- **Failure:** a self-contained record that a job did not succeed, kept until the user clears it.
- **Corpus:** the set of recordings that the benchmark runs.
- **Result set:** the files that one benchmark run writes.

## 5. Service functional requirements

### 5.1 Submission

`POST /jobs` accepts:

- `path` (required): the media file's path relative to the staging root.
- `language` (required): the source language as a BCP 47 tag (5.4).
- `profile` (optional): the name of one of the deployment's profiles. If it is absent, the deployment's default profile applies.
- `submission_id` (optional): a UUID that the caller chooses. The service stores it, shows it on the job in its canonical lowercase form, and compares it with nothing. A caller that got no answer can find its job by it in `GET /jobs` (M37).

A valid submission returns 202 with the job's initial representation and identifier. The API validates syntactically only and MUST NOT touch the staging share, as in the collector's C25: a stalled SMB share must not stall the API. A path that is absolute, contains `..` or a hidden component, has the `.srt` suffix in any case (M26), or is empty returns 422. An unknown profile, or a language that the profile does not support, returns 422. Every valid submission creates a new job. Submitting the same file again is harmless, because the later job finds the published SRT `existing`.

### 5.2 Paths and the staging root

- The staging root is configured per deployment. The CUDA deployment bind-mounts the share into its container. The Mac deployment reads the share through its macOS SMB mount, such as a path under `/Volumes` (M7).
- Paths in requests, responses and failure records are relative to the staging root, so the collector, the orchestrator and each transcriber may mount the share at different paths.
- The worker MUST resolve a path inside the staging root and MUST reject a path that resolves outside it, including through a symlink.

### 5.3 Engine profiles

- Each deployment configures the profiles it offers and its default profile (M8). The configuration names each profile's engine and decoding settings, and for a Whisper engine also the model, its revision and the precision (M39).
- `GET /profiles` lists the deployment's profiles, their settings and their supported languages, without touching the share or loading a model.
- The service holds at most one resident model at a time. A job for another profile replaces the resident model (M8).
- Initial engines are listed in section 8. Choosing each platform's default profile is a benchmark decision (M5).

### 5.4 Language

- The caller states the source language. The service does not detect it (M8).
- Any well-formed BCP 47 tag is accepted if the profile's engine supports its language. There is no fixed whitelist like the source revision's four tags.
- The engine adapter maps the tag to its own code. For Whisper engines that is the primary language subtag, so `zh-CN`, `zh-TW` and `zh` all become `zh`. Azure Speech supports exactly `en-US` and `zh-CN`, in any letter case (M39).
- The job records both the requested tag and the code the engine received.

### 5.5 Processing a job

The worker processes one job at a time (M8). For each job it:

1. Checks the staging marker (5.10).
2. Resolves the media path and the SRT path. The SRT path is the media path with the suffix `.srt`.
3. Applies the `NEVER` policy: if a file already exists at the SRT path, the job ends `done` with the outcome `existing`, before any decoding or model work (M9).
4. Decodes the audio with ffmpeg into a mono 16 kHz float32 waveform, as at the source revision (`waveform_loader.py`). An empty waveform fails the job before any model work.
5. Loads the profile's model if it is not resident.
6. Transcribes the waveform, consuming every lazy segment before staging, as at the source revision.
7. Applies the rejection policy: if any segment contains a known bad phrase, the whole run is rejected and no SRT is written. The policy comes from `rejection_policy.py` and applies to the Whisper engines only (M36).
8. Serializes the segments to SRT and publishes the file (5.6). If no text is left, the job fails and no SRT is written (M35).

The engine adapter returns timed segments in an engine-neutral form. SRT is an export of those segments, not the engine's output format.

### 5.6 Output and publication

- The SRT is written beside its media, with the media's stem and the suffix `.srt`. Only an exact name match counts as an existing SRT.
- Publication MUST be atomic, as at the source revision and in the collector. The complete text is written in a fresh hidden `.staging-<random>` directory beside the destination and published with pathlib-extensions' `StagedFile` under `NEVER`. A competing file that appears during the job is preserved, and the job ends `existing`. On a filesystem without hard links, such as the Mac's SMB mount, a competing file can be replaced instead. That happens only if it appears between the final check and the rename (M21).
- If the media file is gone when the SRT is about to be published, the job fails with category `missing` and nothing is written (M20).
- A failure or interruption leaves previous output intact and removes its own stage directory. A stage directory left by an abrupt exit is not scavenged.
- SRT formatting follows the source revision's shared formatter: millisecond rounding before decomposition, hours always present, comma milliseconds, and outer whitespace stripped from text. Line breaks are normalized to `\n`, empty interior lines and whitespace-only segments are dropped (M32), and consecutive segments with identical text become one cue (M19).
- The transcriber writes only new SRT files. It never deletes, renames or replaces anything in staging.

### 5.7 Job states and outcomes

```text
Job: queued → running → done | failed
```

| Transition | When |
|---|---|
| created as `queued` | The submission is accepted |
| `queued` → `running` | The worker starts the job |
| `running` → `done` | The SRT is published (`transcribed`) or already exists (`existing`) |
| `running` → `failed` | Any step in 5.5 fails, which creates a failure record |
| `running` → `queued` | The service restarts while the job runs (5.9) |

A `done` job records its outcome, the profile used, the language code the engine received, the SRT's relative path, and the job's durations: queue wait, model load, decoding, transcription and publication. A job's representation embeds its uncleared failure.

### 5.8 Failures, following a job and retention

These follow the collector's sections 5.8 to 5.10 (assumption A2):

- A caller follows a job by reading `GET /jobs/{id}` at its own interval. There is no long polling and no push channel.
- A job stays readable while it is `queued` or `running`, and for a retention period after it ends, assumed 7 days. The submission transaction deletes expired jobs.
- A failure records the job, the path, the profile, the phase (`staging`, `model`, `decoding`, `transcription`, `rejection` or `publication`), a category and the raw message.
- Categories are `missing` (the media file is gone), `decoding`, `rejected`, `empty` (no speech found), `model` (loading failed or the device is unavailable), `filesystem` and `internal`. A cloud engine adds `authentication` (it refused the credentials) and `service` (it failed or took too long).
- A failure stays until the user clears it, or until a later job for the same path ends `done`.

### 5.9 Restart recovery

- On startup, a job left `running` returns to `queued`. Because of the `NEVER` check, repeating a job that had already published its SRT is harmless.
- A job of Azure Speech is the exception (M33). If it was interrupted in its transcription or later, recovery fails it, because Azure may have charged for the audio. The user decides whether to submit it again.
- On SIGTERM, the worker stops taking jobs. Inference that is still running when the shutdown grace ends is abandoned, and recovery handles the job on the next start. The worker asks Azure Speech to stop then.
- An error that escapes the worker's handling of a job ends the process with a failure status, after a fixed pause, as in the collector's C53. Recovery counts interruptions and fails a job at the third, as in the collector's C59.
- On the Mac, a supervisor restarts the process: launchd or an equivalent the builder chooses (assumption A4). In Docker, `restart: unless-stopped` does.
- A Mac that sleeps or shuts down only delays queued jobs. The SQLite queue persists them.

### 5.10 Staging availability

- The staging root MUST contain the marker file `.media-transcriber-root`, which the user creates once (M8). The transcriber never creates it.
- Before starting each job and before publishing, the worker MUST check that the marker exists.
- While the marker is missing or the root cannot be read, the worker pauses without changing any record and resumes on its own. On macOS an unmounted SMB share leaves an empty directory or no directory under `/Volumes`, so this guard is required on both platforms.
- A job already running when the share disappears fails with category `filesystem`.

### 5.11 Health

`GET /health` MUST report, without touching the share:

- whether the database is readable and writable
- the worker's most recent marker check and its age, and therefore whether work is paused
- whether the worker thread runs and has not failed
- the worker's current activity, the job it serves, when the activity started, and when the worker last reported progress
- the platform, the configured profiles, the resident model if any, and the engine library versions
- whether the accelerator that each profile needs is available, such as a CUDA device or Metal. For Azure Speech, it is whether the SDK loads and the credentials are set. No request goes to Azure

A running thread is not proof of progress, because a thread blocked on a stalled share still runs. Health therefore follows the collector's C55 rule, not its older C43 rule (decision M17):

- The worker records whether its current activity touches the share. Idle waiting, the marker check, resolving paths, decoding and publication touch it. Loading the model and transcribing do not, because the waveform is already in memory.
- While the worker is idle or touches the share, `/health` compares the age of its last marker check with a staleness limit (M18).
- During decoding and publication, the worker checks the marker again at an interval, between chunks of ffmpeg's output or of the written file. Progress alone does not refresh the check, because a successful read or write does not show that the marker is still present.
- During an activity that does not touch the share, `/health` reports the last check, its age and the activity's duration for information only, without calling them stale. A long transcription is normal and is not unhealthy.
- The service cannot tell a slow transcription from a hung one. `/health` reports the duration and leaves the judgment to the user.

It returns 200 when everything is healthy and 503 otherwise, with the same body in both cases. The staleness limit is an implementation default.

## 6. HTTP API summary

| Endpoint | Purpose |
|---|---|
| `POST /jobs` | Submit a transcription job (5.1) |
| `GET /jobs` | Every retained job with its uncleared failure |
| `GET /jobs/{id}` | One job (5.7, 5.8) |
| `GET /profiles` | The deployment's engine profiles (5.3) |
| `GET /failures` | All uncleared failures, oldest first |
| `DELETE /failures` | Clear all failures |
| `DELETE /failures/{id}` | Clear one failure |
| `GET /health` | Service health and paused state (5.11) |

An unknown job or failure returns 404. Validation errors return 422. Exact JSON schemas are left to implementation. FastAPI's OpenAPI document at `/docs` publishes them.

## 7. Benchmark

### 7.1 Purpose and uses

The benchmark is a re-runnable regression check (M5). It answers: "did a dependency, engine, model conversion or OS update make transcription slower on this machine?" Two other uses build on it:

- **Backend selection:** one run with candidate profiles alongside the current default. The user records the chosen default profile per platform as a decision in this file.
- **Machine comparison:** result sets from two machines, read side by side. Different platforms run different engines, so such a comparison is of deployments, not of hardware alone.

### 7.2 Corpus

- The repository contains no benchmark recordings (M14). The user keeps one English and one Chinese recording in the video library, and names them and their languages on the command line.
- The benchmark only reads a recording. It MUST NOT write, move or rename anything in the video library.
- Each result set records every recording's SHA-256 and duration. The comparison command warns when two result sets used different recordings.
- The benchmark MUST NOT use the staging share or the service's database as its input or its output.

### 7.3 What one run does

1. Record the environment: the chip or GPU model and core count, installed memory, OS version and drivers. Also record the power source where readable, the Python and engine versions, and the model's identity and hash.
2. For each profile, measure a cold start: process start, model load and first transcription.
3. For each recording and profile, run warm repetitions with the model resident, after a warm-up. The number of repetitions is a setting.
4. Run the same pipeline function the service worker runs: 5.5 steps 4 and 6 to 8, with the model already loaded. The measured time covers decoding, transcription, rejection and SRT serialization. Write the SRT to the result set, not to staging.
5. Consume every lazy output and synchronize asynchronous device work before stopping a timer.
6. Keep every raw timing. Report the median and the spread.

### 7.4 Metrics

The headline metric is wall time from the start of decoding to a complete SRT, for one recording (M11). The benchmark also reports, as diagnostics:

- decoding, inference and serialization times separately
- the real-time factor (processing time divided by audio duration) and its inverse
- cold model-load time
- failures and rejections

The benchmark measures time only (M12). It computes no quality score and needs no reference transcripts. A profile can therefore look faster because it transcribes worse, for example by dropping speech at chunk boundaries. The user judges quality by reading the produced SRTs.

The benchmark measures neither energy nor memory use, and the project records no threshold for "materially faster" (M14). The user reads the timings and decides.

### 7.5 Result sets

- One run writes one result set in machine-readable files. It holds the environment record, the recordings' hashes and durations, the profiles with their settings, the raw timings and the produced SRTs.
- A comparison command reads two or more result sets and reports differences per profile and recording.
- Result sets are written outside the repository, to a directory given on the command line. Whether any part is committed is open (Q4).

### 7.6 Execution

- The benchmark is a subcommand of the project's command-line entry point, beside the default `serve` command that starts the service and the `compare` command that compares result sets (M32).
- It runs only on a host with the real accelerator. Each run is a host check that needs the user's authorization (M10, section 9).
- It never runs inside the automated test suite. Tests cover its logic with fake engines and tiny synthetic audio.

## 8. Engines and platforms

All engines sit behind one adapter interface (M3, M5). An adapter loads a model for a profile, reports the languages it supports, and transcribes a waveform into engine-neutral timed segments.

| Engine | Platform | Status |
|---|---|---|
| MLX Whisper | Apple silicon, native | First version. The Mac engine (M13) |
| faster-whisper | CUDA in Docker | First version. The CUDA engine, configured as at the source revision: `float32`, sequential (M13) |
| Azure Speech | CPU in Docker, network | Its own deployment, with continuous recognition ([T27](tasks/closed/T27.md), M33). Never a fallback |
| TensorRT-LLM, whisper.cpp | CUDA, both | Not chosen: too early to decide (M13). A later decision may add one as a benchmark candidate behind the same adapter interface |
| WhisperKit | Apple | Out of scope: it is Swift and needs a process boundary |

- The default model is full Whisper `large-v3` (D53 at the source revision). Turbo and distilled weights are different models. A profile that uses them names them, and results never present them as `large-v3`.
- Within-file batching, such as faster-whisper's `BatchedInferencePipeline`, is a profile setting, measured as a separate profile.
- MLX is installed only on macOS (M28). faster-whisper and the Azure Speech SDK are optional extras, so each Linux image has only its own engine (M39). Where an engine library is not installed, its adapter is type-checked against narrow stubs and tested with fakes (M10, M28).

## 9. Deployment and development environment

Service deployment:

- **CUDA:** one Docker Compose service runs one process with the NVIDIA runtime and `restart: unless-stopped`. It has a bind mount of the staging share, and volumes for the database and the model weights.
- **Azure:** one Docker Compose service on any CPU host, with the same restart policy, a bind mount of the staging share and its own database volume (M33). Its key and region come from the environment.
- **Apple:** one native macOS process runs from a uv-managed environment, and a supervisor restarts it (assumption A4). The database and model weights are in configured local directories outside the share. Docker on the Mac cannot use Metal, so the Mac service MUST NOT run in a container.
- All are unauthenticated and LAN-only, as decision D5 at the source revision states. None is exposed to the public internet.
- The SQLite database is never on the SMB share.
- Model weights are downloaded once into the configured weights directory, which has the layout of a Hugging Face cache (M22). Neither the service nor a test downloads weights implicitly during a job.

Development environment (M10):

- The default environment is the repository's devcontainer, as in `youtube-collector`. The gates run there. Its storage is development-only: no real staging share, no real model weights directory, no video library.
- A **host check** is work that needs a real accelerator or real host data, run outside the devcontainer. A Mac host check runs on the user's Mac, and a CUDA host check runs on the CUDA machine (M15).
- Host checks include the MLX and faster-whisper adapters' contract tests, every run of the service against the real share, every benchmark run, every model download, and every request to Azure.
- Each host check needs the user's authorization for that run, like the collector's runs against real YouTube. The authorization covers only the stated run.
- An agent that finds itself outside the devcontainer stops and confirms with the user, unless the user has authorized that host check.

This section is the one definition of the development environment and host checks. Section 11 and AGENTS refer to it.

Dependencies are locked with uv. `pyproject.toml` declares no upper bounds, and every full upgrade's `uv.lock` diff is reviewed, as in the collector's C32.

## 10. Behavior carried over and dropped

Carried over from `youtube-whisperer` at the source revision, reimplemented here:

| Behavior | Source |
|---|---|
| ffmpeg decoding to mono 16 kHz float32 | `transcriber/waveform_loader.py` |
| Failing on an empty waveform before model work | `whisper_transcriber.py` |
| Fully consuming lazy segments before publication | D22 and `whisper_transcriber.py` |
| Whole-run rejection on known bad phrases | `transcriber/rejection_policy.py` |
| Resident model kept across jobs | `get_default_whisper_model` |
| SRT formatting rules | `adaptors/srt_deduplicator.py` |
| `NEVER` preflight before model work, atomic staged publication | D48, D49; pathlib-extensions `StagedFile` |
| LAN-only, unauthenticated trust model | D5 |

Changed or dropped:

| Behavior at the source revision | Here |
|---|---|
| Redis Streams and the dead-letter list | SQLite job table and the failure resource, as in the collector |
| Fixed language whitelist and BCP to ISO conversion | Any tag the engine supports, mapped by the adapter |
| faster-whisper as the only local engine, CUDA `float32` or CPU `int8` | faster-whisper CUDA `float32` on NVIDIA, MLX Whisper on Apple (M13). No CPU production path |
| `OverwritePolicy.ALWAYS` on SRT helpers | `NEVER` only (M9) |
| Python entry points under D18 | Not kept. The HTTP API is the interface (assumption A1) |
| WAV sidecar conversion | Dropped. Decoding happens in memory |
| Azure transcriber | Planned by T27 (M33) |
| SRT deduplication of caption downloads | Not part of the transcriber. Captions belong to the collector |

## 11. Engineering standards and governance

The repository adopts the governance of `youtube-collector`, which `ClipboardTTS` shares. That is AGENTS.md, STYLE.md, `tasks/` with TODO and completion records, `tests/README.md` and `project-reviews.md`. It also includes the adversarial review, grouped task execution and project review skills, the shared `agent-workflow-common` tools through `agent-workflow.json`, and the coverage gate, mypy and ruff ([T1](tasks/closed/T1.md)).

On 2026-12-07 the user chose to depend on the latest releases of `agent-workflow-common` and `docker-build-common`. This supersedes the sibling checkout of the shared tools. The repository installs a tagged release of the shared workflow with `.agents/tools/sync.py`, and pins the build helpers to a tag ([T16](tasks/closed/T16.md)).

Adaptations for this project:

- **Environment rule.** AGENTS adopts section 9's development environment and host checks (M10) in place of the collector's Docker-only rule.
- **Real host data.** The staging share, the real model weights directory, the video library that holds the benchmark recordings, and the Azure credentials. Agents never point a development or test run at them.
- **Gates.** `scripts/run-gates.sh`, in the devcontainer. It runs the shared checks, ruff, mypy and the coverage gate at 90% under `pytest-xdist` ([T18](tasks/closed/T18.md)). Platform-only engine code is covered there through fakes, and its real behavior through the host checks.
- **Isolation of tests.** No real models, accelerators or network. Engine adapters are tested against fakes. An optional contract test per real engine runs only as a host check.
- **Benchmark evidence.** Historical benchmark evidence states its revision, machine, recording hashes and limitations, and does not certify current results. This follows WORKFLOW's rule on facts.

## 12. Integration with the orchestrator and the collector

Switching the orchestrator over is a later, separate phase, as for the collector:

1. The orchestrator learns from the collector that an item's captions are `unavailable` or `error`, with the MP4's path relative to the staging root.
2. It submits that path, the language and optionally a profile to one deployment, and saves the job ID.
3. It polls until the job ends. A failure with category `missing` means the media file was not found. A likely cause is that the user moved it, but an unmounted or misconfigured share and a wrong path are also possible. The orchestrator records the failure and does not resubmit on its own.
4. It records the failure the job carries and does not clear it. A missing job (404) most likely means the job has passed its retention. A recreated database or a request to the wrong deployment gives the same answer, so the orchestrator reports it rather than assuming success.

For a video that needs transcription, the SRT appears in staging some time after its MP4. Until then, an MP4 without an SRT means transcription is pending or failed. The user decides when to move files out of staging. Moving an MP4 before its job runs is one way that job can fail with category `missing`.

## 13. Decisions agreed in discussion (2026-11-17)

| ID | Decision |
|---|---|
| M1 | The project has two purposes: a transcriber service that runs on Apple M-series or on CUDA, and a benchmark tool that measures the same Whisper model on the same audio. |
| M2 | The service follows `youtube-collector`'s shape: a LAN-only, unauthenticated HTTP service with its own SQLite queue, submission returning a job ID, and polling. This supersedes the redesign handoff's orchestrator-owned queue, as the collector's C1 did. |
| M3 | One Python codebase with one adapter per engine. It runs in Docker on CUDA and as a native macOS process on Apple silicon. Swift engines such as WhisperKit are out unless wrapped behind a process boundary later. |
| M4 | ffmpeg decoding, the rejection policy, the `NEVER` preflight and atomic staged SRT publication carry over from `youtube-whisperer`. |
| M5 | The benchmark is a re-runnable regression check at its core. Backend selection and machine comparison are uses of its stored results. It times the service's own engine adapters, so a candidate backend gets an adapter. Results from different machines are not presented as like-for-like hardware comparisons. |
| M6 | Azure Speech stays as an engine a caller can choose by name, postponed past the first version. It is never an automatic fallback. M33 ends the postponement. |
| M7 | The service reads media from, and writes the SRT to, the same SMB staging share the collector writes to. Requests use paths relative to the staging root, and each host mounts the share at its own path. The SRT is published beside its media. |
| M8 | A marker file of the transcriber's own guards against an unmounted share. Each process runs one job at a time with one resident model. Each deployment configures its engine profiles and a default. A request names the source language. |
| M9 | No re-transcription over an existing SRT: `NEVER` only, so no provenance sidecar is needed. |
| M10 | The devcontainer is the default development environment and runs the gates. Work that needs the Mac GPU or a CUDA GPU, including every benchmark run, is a host check that needs the user's authorization per run. |

Decisions on the proposals, made by the user later on 2026-11-17:

| ID | Decision |
|---|---|
| M11 | The benchmark's headline metric is wall time from the start of decoding to a complete SRT for one recording. Inference-only time is a diagnostic. |
| M12 | The benchmark measures time only. It computes no quality score, so the corpus needs no reference transcripts. |
| M13 | The engines are MLX Whisper on Apple silicon and faster-whisper on CUDA, as `youtube-whisperer` uses it, both with full `large-v3`. TensorRT-LLM was considered and set aside: it is too early to decide on it. Its Whisper path takes clips of at most 30 seconds without timestamps, so it would need its own splitting and timing. |

Decisions on the open questions, made by the user later on 2026-11-17:

| ID | Decision |
|---|---|
| M14 | Settles Q1 to Q3: the repository contains no benchmark recordings. The user keeps one English and one Chinese recording in the video library. The benchmark measures neither energy nor memory use, and no speed threshold is recorded. |
| M15 | Settles Q5: the Apple deployment is the user's M2 Mac. The CUDA machine is not available yet, so the CUDA deployment and its host checks wait until it is. |
| M16 | Settles Q6: no other engine is added for now. MLX Whisper and faster-whisper are the only engines (M13). M33 adds Azure Speech. |

Decision from the external review of revision `e6b4354`, applied at the user's request:

| ID | Decision |
|---|---|
| M17 | Health judges progress, not thread liveness, following the collector's C55 rule: the staleness limit applies only while the worker is idle or in an activity that touches the share (5.11). |

Decision on the open point that T1 recorded in T7, made by the user on 2026-11-17:

| ID | Decision |
|---|---|
| M18 | Refines M17 as `youtube-collector`'s T42 refines C55: during decoding and publication, the worker refreshes staging freshness only by checking the marker again between chunks. A progress report alone does not refresh it (5.11). |

Decisions made by the user when T3 and T6 were bounded, and after T2's checks of the staging share, on 2026-11-17 and 2026-11-18:

| ID | Decision |
|---|---|
| M19 | SRT serialization merges consecutive segments with identical text into one cue that spans them, as `youtube-whisperer`'s transcription path did at the source revision. This affects T3. |
| M20 | Publication requires that the media file still exists. If it is gone, the job fails with category `missing` and no SRT is written, so no SRT is left without its media and the transcriber never creates a directory. This affects T6 and T7. |
| M21 | Refines 5.6 and M9 after T2's checks showed that the Mac's SMB mount supports neither hard links nor an exclusive rename, and that a plain rename replaces files. Where hard links are unsupported, publication writes the complete SRT in the hidden stage, checks that no SRT exists, and renames the stage into place. The user accepts that an SRT created by another writer between the check and the rename is replaced. Only another transcription of the same media could create one. The behavior is added to pathlib-extensions. This affects T6, T7, T11 and the new T12. |

Decisions made by the user when T4 and T5 were bounded, on 2026-11-17:

| ID | Decision |
|---|---|
| M22 | The weights directory has the layout of a Hugging Face cache. An adapter finds a profile's weights offline from its model and revision, at `models--<org>--<name>/snapshots/<revision>/`. The path enforces the revision pin. Both libraries download whenever they get a name that is not a local directory, so an adapter passes them only the resolved directory. This affects T4, T5, T8, T10, T11 and T2. |
| M23 | The MLX baseline profile runs full `large-v3` in `float16`, mlx-whisper's default. That is the precision of T2's smoke test on the M2 Mac. The CUDA baseline stays `float32`. Choosing each platform's default profile remains a benchmark decision (M5). This affects T5. |

Decisions made by the user when T7 and T8 were bounded, on 2026-11-18:

| ID | Decision |
|---|---|
| M24 | A deployment configures its profiles in a TOML file that `TRANSCRIBER_PROFILES_FILE` names. The file lists each profile's engine, model, revision, precision and decoding settings, and may name the default. Without the setting, the deployment offers its platform's baseline profile: MLX Whisper on macOS, and faster-whisper elsewhere. This affects T8, T10 and T11. |
| M25 | `run_pipeline` takes a model loader instead of a loaded model. It calls the loader after decoding and before transcription, which keeps the order of 5.5 steps 4 and 5. The worker loads the profile's model only if it is not resident. The benchmark passes a loader that returns its resident model. The worker and the benchmark therefore still share one function (7.3). This affects T7 and T9. |

Decisions made by the user from the [2026-12-10 project review](project-reviews.md#2026-12-10--whole-repository-review-f6691ae):

| ID | Decision |
|---|---|
| M26 | A media path in `POST /jobs` and job path resolution MUST NOT end with `.srt` in any letter case (422 at submission). An `.srt` file is transcription output, never media input, so `paths.media` and `paths.srt` never alias one file (5.1, 5.5). This affects [T19](tasks/closed/T19.md). |
| M27 | Refines M22 and section 9: a profile's `revision` MUST be a 40-character lowercase hexadecimal commit hash (`[0-9a-f]{40}`), checked when profiles load and before weights resolve, so mutable branch refs and relative paths cannot bypass the snapshot pin. Decoding float options MUST be finite, and `TRANSCRIBER_DATABASE` is rejected syntactically at startup if it lies inside `TRANSCRIBER_STAGING_DIR`. This affects [T19](tasks/closed/T19.md). |
| M28 | Refines section 8, 5.11 and M10: `faster-whisper` is installed only on Linux (`sys_platform == 'linux'`) and imported lazily by its adapter, mirroring `mlx-whisper` on macOS. Each `EngineAdapter` reports its own installed library version for `/health` and the benchmark. This affects [T20](tasks/closed/T20.md), [T9](tasks/open/T9.md), [T11](tasks/closed/T11.md) and [T2](tasks/open/T2.md). |
| M29 | Refines 5.9: an owned `DecoderGroup` instance per service runtime tracks running ffmpeg children and closes acceptance when a worker is abandoned, replacing module-global decoder state so in-process runs stay isolated. This affects [T21](tasks/closed/T21.md) and [T9](tasks/open/T9.md). |
| M30 | Refines 5.5, 5.7 and M25: when a job's profile model is already resident, the worker skips recording the `model` phase in the store and leaves `durations.model_load` null. Job stage durations come from `PipelineResult` (`decoding`, `model_load` when loaded, and `transcription` including rejection and serialization) plus timed `publication`. This affects [T21](tasks/closed/T21.md). |
| M31 | Refines 5.11: `/health` checks database writability on a dedicated short-timeout connection serialized against concurrent stacking rather than on the API's request executor thread, so write-lock contention cannot stall read endpoints or hang graceful shutdown. This affects [T21](tasks/closed/T21.md). |
| M32 | Refines 5.6 and 7.6: `segments_to_srt` normalizes `\r\n` and `\r` to `\n`, drops empty interior lines, and skips segments whose stripped text is empty. `python3 -m media_transcriber` parses CLI arguments (`--help` and an optional `serve` subcommand defaulting to `serve`, beside `benchmark` and `compare` in [T9](tasks/open/T9.md)) and exits with status 2 and a clean message on `SettingsError`. This affects [T19](tasks/closed/T19.md), [T9](tasks/open/T9.md), [T10](tasks/open/T10.md) and [T11](tasks/closed/T11.md). |

Decisions made by the user on 2026-12-26, for the `youtube-whisperer` coordinator and after its design review. Each one names its task. M35 and M37 are implemented:

| ID | Decision |
|---|---|
| M33 | Azure Speech is added now, as an engine in its own CPU deployment (ends M6's postponement, and extends M16). To name the Azure deployment is an explicit choice of Azure, so a job there needs no profile. Azure is still never a fallback, and the benchmark does not run it. The requirements of M22, M24 and M27 for weights and revisions apply to the Whisper engines only. An Azure job whose audio may have been sent is never requeued, which limits 5.9. [T27](tasks/closed/T27.md). |
| M34 | **Superseded by M37.** A caller MAY give a submission ID with a job. A second submission with the same ID and the same content returns the original job, and different content is refused. The coordinator uses it when an answer is lost, because a second job could bill Azure twice. This changes 5.1 for such jobs only. [T28](tasks/closed/T28.md). |
| M35 | A transcription without text fails and publishes nothing, because an empty SRT looks like finished work. This changes 5.5. [T29](tasks/closed/T29.md). |
| M36 | The rejected phrases of 5.5 step 7 apply to the Whisper engines only. They are hallucinations of Whisper, and a match would discard an Azure transcript that is already paid for. [T27](tasks/closed/T27.md). |
| M37 | A submission MAY carry a submission ID, which the service stores and shows on the job. It is a label and changes nothing else. After a lost answer, the coordinator finds its job by this ID and never sends it again. A repeat that returns the original job was dropped, because it is safe only while the job is retained. [T28](tasks/closed/T28.md). |
| M38 | The engine name of Azure Speech is `azure-speech`. The coordinator checks it through `/health`. [T27](tasks/closed/T27.md). |
| M39 | Settles the details of M33, which the user approved on 2026-12-26. Azure Speech supports exactly `en-US` and `zh-CN`, in any letter case. The failure categories `authentication` and `service` are new. An Azure profile has no model, revision, precision or decoding settings. faster-whisper and the Speech SDK are optional extras, `cuda` and `azure`, and the development environment installs neither, which refines M28. Each job records whether it may be repeated, so a later change of the profiles cannot make a paid job repeatable. [T27](tasks/closed/T27.md). |

## 14. Open questions

| ID | Question |
|---|---|
| Q4 | Which parts of a result set are committed, if any. Numbers and environment records are small. Produced SRTs may contain copyrighted speech. The user considers it too early to decide. |

Q1 to Q3, Q5 and Q6 are settled as M14 to M16.

## 15. Assumptions

These follow from repository evidence or the discussion, and stand unless the user objects:

- **A1:** nothing in this project keeps backward compatibility with `youtube-whisperer`'s Python API. The orchestrator talks HTTP. API, settings and database change without migration, as in the collector's C44.
- **A2:** job retention, failure records, polling, restart recovery and crash handling follow the collector's sections 5.8 to 5.12, adapted to one job per submission. Health follows 5.11 and M17 instead of the collector's older C43 rule.
- **A3:** the Python version follows the collector (3.14) if faster-whisper, CTranslate2 and MLX Whisper publish wheels for it. Otherwise the project uses the newest version they all support. The builder verifies this before scaffolding.
- **A4:** the Mac supervisor is launchd, unless the builder finds a simpler equivalent. The service is started by the user, and the repository provides the configuration.
- **A5:** the tuning values (retention, grace periods, pause before exit, repetitions) are starting defaults, not measured requirements.

## 16. Architecture

This section records the modules as tasks build them. It describes the current code, not plans.

| Module | Responsibility | Task |
|---|---|---|
| `media_transcriber/engine.py` | `Segment`, `Profile`, and the `EngineAdapter` (including `library_version`) and `TranscriptionModel` protocols that every engine implements (section 8, M28). An adapter says whether a job may be repeated, and a model whether it hallucinates (M33, M36) | T3, T20, T27 |
| `media_transcriber/audio.py` | Decoding with an ffmpeg child process into a mono 16 kHz float32 waveform (scaled in place), read in chunks with a checkpoint between them (5.5 step 4, M18). An owned `DecoderGroup` tracks running children for one runtime so shutdown can kill abandoned decoders without global state (5.9, M29) | T3, T7, T21 |
| `media_transcriber/rejection.py` | Whole-run rejection of known bad phrases of the Whisper engines (5.5 step 7, M36) | T3 |
| `media_transcriber/srt.py` | SRT serialization with CRLF normalization, empty-line filtering, blank-segment skipping, and merging of consecutive identical cues (5.6, M19, M32) | T3, T19 |
| `media_transcriber/pipeline.py` | `run_pipeline`: decoding (forwarding an optional `DecoderGroup`), the model load through a loader, transcription, rejection and serialization. It returns the text and the stage timings, and never touches staging. The worker and the benchmark share it (5.5, 7.3, M25, M29) | T3, T7, T21 |
| `media_transcriber/staging.py` | Request path validation without filesystem access (rejecting `.srt` inputs), containment in the staging root through symlinks, the marker check, the `NEVER` preflight, and atomic SRT publication through `StagedFile` that never creates a directory. Where hard links are unsupported, publication renames after a check (5.1, 5.2, 5.6, 5.10, M18, M20, M21, M26) | T6, T12, T19 |
| `media_transcriber/whisper_languages.py` | Whisper's 100 language codes, and the mapping of a BCP 47 tag to its primary subtag (5.4) | T4 |
| `media_transcriber/weights.py` | Offline lookup of a profile's 40-character commit-hash snapshot in the weights directory, which has the layout of a Hugging Face cache (section 9, M22, M27) | T4, T19 |
| `media_transcriber/faster_whisper_adapter.py` | The faster-whisper adapter for Linux: CUDA, the profile's precision, sequential decoding with the library's defaults, lazy imports of faster-whisper and CTranslate2, `library_version`, and the `float32` baseline profile (section 8, M13, M28). It refuses a snapshot without `tokenizer.json`, which the library would fetch from the Hub | T4, T20 |
| `media_transcriber/mlx_whisper_adapter.py` | The MLX Whisper adapter for macOS, `library_version`, and the `float16` baseline profile (section 8, M13, M23, M28). It loads through mlx-whisper's `ModelHolder`, which `transcribe` always reads, and imports MLX only when it loads or transcribes | T5, T20 |
| `media_transcriber/azure_speech_adapter.py` | The Azure Speech adapter: the audio goes to the SDK from memory in chunks, through one continuous recognition that ends on every way out. The timeout is 1.5 times the audio, but at least 60 seconds. No text of the SDK leaves the module, because it can hold the key (section 8, M33, M39) | T27 |
| `media_transcriber/store.py` | The SQLite store of jobs and failures: one connection per thread with configurable busy timeout, one `BEGIN IMMEDIATE` transaction per write, retention in the submission's transaction, supersession by a `done` job, and recovery with the interruption cap, which never repeats a paid job (5.7 to 5.9, M31, M33) | T7, T21, T27 |
| `media_transcriber/worker.py` | The worker thread: the marker pause, one job at a time through staging and `run_pipeline`, resident-model reuse without `model` phase writes, stage timings from `PipelineResult`, failure categories, the fatal callback, and the activity and marker check that `/health` reads (5.3, 5.5, 5.8 to 5.11, M17, M18, M30) | T7, T21 |
| `media_transcriber/config.py` | Settings from `TRANSCRIBER_`-prefixed environment variables (rejecting a database path inside the staging root), and the TOML profiles file (enforcing 40-character hex revisions and finite decoding floats) or the platform's baseline. The credentials of Azure are required only with an Azure profile, and the weights directory only with a Whisper profile. The only module that reads settings from the environment (5.3, M24, M27, M39) | T8, T19, T27 |
| `media_transcriber/languages.py` | The syntactic BCP 47 check of a request's language (5.4) | T8 |
| `media_transcriber/responses.py` | The response models that publish every field in the OpenAPI document (section 6) | T8 |
| `media_transcriber/api.py` | The FastAPI app and the service's composition: every endpoint of section 6, package-metadata version, the lifespan that starts and stops the worker and bounded daemon database threads, an owned `DecoderGroup`, store calls on `api-db`, deduplicated short-timeout `/health` writability checks on `health-db`, adapter-reported library versions and startup accelerator checks, and the process exit after the worker fails (5.1, 5.3, 5.8, 5.9, 5.11, M28, M29, M31) | T8, T19, T20, T21 |
| `media_transcriber/__main__.py` | `python3 -m media_transcriber [--help] [serve]`: CLI argument parsing, exit status 2 on `SettingsError`, and one uvicorn process (7.6, section 9, M32) | T8, T19 |

Dataflow of one transcription: `run_pipeline` calls `decode_waveform`, then the loader, then the model's `transcribe`. It consumes every segment, through `reject_bad_segments` for a Whisper model, and then calls `segments_to_srt`. ffmpeg runs as a subprocess, not through `ffmpeg-python`, because the decoder needs chunked reads and owns the child's lifecycle.

Each adapter reports its installed library version and whether its accelerator is available. faster-whisper asks CTranslate2 for a CUDA device (returning `False` off Linux), and MLX asks whether Metal is available (returning `False` off macOS). Azure Speech reports whether its SDK loads and has credentials. Each adapter imports its engine library lazily inside the methods that need it. A Whisper adapter resolves weights through `resolve_weights` and passes the library only the local snapshot directory, because both libraries download when given a repository name. `stubs/` holds narrow type stubs for the engine libraries, which ship none.

Staging is separate from the pipeline. The worker calls `require_marker`, `resolve_job_paths` and `srt_exists` before the pipeline, and `publish_srt` after it. The marker check is the checkpoint of both decoding and publication. During decoding it runs at most once per interval, and during publication at every call.

The worker records each phase that runs in the store before entering it, skipping `model` when the profile is already resident. It records the outcome or failure with `PipelineResult` timings in one write when the job ends. Before publication it checks the marker and resolves the job's paths again, because the share may have changed during inference. `publish_srt` checks the media once more before the link (M20), and then calls a last hook. Through that hook the worker refuses an abandoned job, and otherwise holds a lock until publication returns. Abandonment takes the same lock, waiting at most 5 seconds, so once it returns nothing more is published unless the link has stalled on the share.

Before another profile loads, the worker drops the resident model and calls its adapter's `release`, which empties mlx-whisper's global `ModelHolder` (5.3). Every store error ends the worker, also one raised inside the loader, so a broken database never becomes a job failure. The worker publishes its activity and its last marker check as immutable values, which `/health` reads from another thread without touching the share.

When the shutdown grace ends with a job still running, the API abandons the worker and kills running ffmpeg children in its `DecoderGroup`. The abandoned job records nothing more. It stops before its model load, before transcription, and before or during publication, so late inference never publishes. No decoder starts on that group after the kill, while other runtimes stay isolated (M29). Abandonment also calls the resident model's `stop`, which ends a running Azure recognition. Restart recovery then repeats the job, or fails it if it was paid for (5.9).

The API never touches the share. A submission is checked syntactically, stored on `api-db`, and the worker is woken. `/health` checks database writability on its own short-timeout `health-db` connection without stacking probes or blocking `api-db` reads (M31), and reads the worker's activity and marker check from memory. Its accelerator results come from one check per engine at startup.
