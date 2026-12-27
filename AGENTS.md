This file owns the working principles of this project and the standards that every change must meet.

- All agents MUST read [WORKFLOW.md](WORKFLOW.md), and follow it, this file and the user's explicit instructions.
- Platform instructions with a higher priority prevail.
- The capitalized requirement words, such as MUST and MAY, have the meanings that BCP 14 (RFC 2119 and RFC 8174) defines.

# This Project

The sections below add what is specific to this project. Each one is a heading, so other documents can link to it, such as `AGENTS.md#safety`.

## Environment

[DESIGN section 9](DESIGN.md#9-deployment-and-development-environment) owns the development environment and the definition of host checks.

- The repository assumes its own devcontainer (`.devcontainer/`), with harness permissions set to Full Access or bypass.
- If you are not running in that devcontainer, stop and confirm with the user before you continue. A host check that the user has authorized for this run is the exception.
- The devcontainer has no Docker daemon. A check that needs one is a host check.

## Documents

[DESIGN.md](DESIGN.md) owns the product requirements, the architecture and the user's accepted decisions.

- **[README.md](README.md):** the project overview, and the procedures to build, run, configure and test.
- **[project-reviews.md](project-reviews.md):** historical project reviews and finding provenance.
- A task's closing also updates README's status line. It records each host check that it defers in [T2 (host checks)](tasks/open/T2.md).

## Public interfaces

- The HTTP API, which [DESIGN section 6](DESIGN.md#6-http-api-summary) summarizes.
- The configuration: the environment variables and the profiles file.
- The on-disk layouts: the SQLite database, the staging root's marker file, the published SRT files and the benchmark's result sets.

## Gates

`scripts/run-gates.sh` is the default script, with one change. It passes `-n auto` to `check_coverage.py` so tests run in parallel under `pytest-xdist` at the default 90% coverage policy.

## Tests

- No test reaches a model hub or another external service, through any client.
- No test loads a real model or the Azure Speech SDK, or uses an accelerator. Engine adapters are tested against fakes.
- A test MAY run ffmpeg only on synthetic audio that the test creates.
- Each test's own SQLite database stays in a test-owned temporary directory.
- These high-impact invariants need mutation evidence:
  - The staging share loses no file: publication is atomic under the `NEVER` overwrite policy, and every path resolves inside the staging root.
  - A job is acknowledged only after its state is durable: the SQLite queue transactions, retention deletes and restart recovery.
  - The worker owns and stops its ffmpeg child processes and its loaded model.
  - Audio that may have reached Azure is never sent again without a new job, and the Azure key never leaves the process except to Azure.

## Review

Every formal review uses Codex as the reviewer. The main harness can change, so this file does not name it.

- Under Codex, the main agent starts the reviewer as a Codex subagent.
- Under any other harness, `dispatch.py` runs the Codex CLI without its sandbox, in the devcontainer. The user accepted that on 2026-12-07.

## Safety

- Real host data is the staging share, the model weights directory, the video library that holds the benchmark recordings, and the credentials of Azure Speech.
- NEVER write, move or rename anything in the video library. A benchmark run only reads its recordings.
- The devcontainer mounts no host data. Do not add a mount that reaches it.
- Never read a `.env` file. `.env` is git-ignored, so do not commit it.

**Actions that need the user's explicit authorization.**

- Each host check, as [DESIGN section 9](DESIGN.md#9-deployment-and-development-environment) defines it. Examples are a run of the service against the real share, a benchmark run, a model download and an engine contract test on real hardware. Each run against Azure Speech is one too, because Azure bills it.

A host check runs outside the devcontainer's isolation. It can write into the share that the user's library workflow depends on, and a model download uses the network and large amounts of disk.
