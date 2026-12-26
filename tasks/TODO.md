# TODO — Open work

This file holds the recommended order, the constraints that several tasks share, the index of open tasks and the index of deferred findings. [README.md](README.md) owns how tasks are recorded, bounded and closed.

- Read [AGENTS.md](../AGENTS.md), [DESIGN.md](../DESIGN.md) and the relevant operating instructions in the [project README](../README.md) before you accept an implementation task.
- A recorded task is not permission to combine unrelated changes or to redesign the service.
- For a group of related tasks, use the [grouped task execution skill](../.agents/skills/grouped-task-execution/SKILL.md).

## Recommended order

The tasks below combine the remaining initial backlog from [T1](closed/T1.md) with the findings and proposals of the [2026-12-25 project review](../project-reviews.md#2026-12-25--whole-repository-review-290ed66).

1. [T9](open/T9.md): the benchmark and comparison subcommands.
2. [T11](open/T11.md): the Mac deployment with launchd (independent of `T9` now that [T19](closed/T19.md) stabilized the `serve` CLI contract).
3. [T28](open/T28.md), then [T29](open/T29.md): submission IDs and empty transcriptions. The `youtube-whisperer` coordinator needs both before it goes live.
4. [T27](open/T27.md): the Azure Speech engine and its CPU deployment, which the user requested on 2026-12-26. It is independent of `T9` and `T11`.

These tasks are outside the sequence:

- T2 collects host checks as tasks land.
- T10 waits for the CUDA machine (DESIGN M15).
- T26 is deferred until after T9 lands.

## Shared constraints

A host check needs a Docker daemon, a real accelerator or real host data, and runs outside the devcontainer with the user's authorization for each run ([DESIGN section 9](../DESIGN.md#9-deployment-and-development-environment)). Collect host checks in [T2](open/T2.md).

## Open tasks

- [T2](open/T2.md) — Low. Host checks.
- [T9](open/T9.md) — Medium. Benchmark command and result sets.
- [T10](open/T10.md) — Medium, blocked on the CUDA machine. Production CUDA image and Compose service.
- [T11](open/T11.md) — Medium. Mac deployment with launchd.
- [T26](open/T26.md) — Low, deferred until after T9. Reusable host-only contract-test smoke script.
- [T27](open/T27.md) — Medium. Azure Speech engine and its CPU deployment.
- [T28](open/T28.md) — High. Submission IDs.
- [T29](open/T29.md) — Medium. Fail a transcription without text.

## Deferred findings

- `worktree_gates.py remove` misses a FIFO in a reviewer worktree, because `git status` lists none, and deletes it. Deferred by [T15](closed/T15.md), confirmed at `v5.5.2` by [T16](closed/T16.md). Revisit trigger: a release of `agent-workflow-common` fixes it.
- `worktree_gates.py prepare` checks only the final target of a committed symlink, so a link that leaves the checkout and re-enters it can pass. The user accepted it in [T16](closed/T16.md), and T66 of `agent-workflow-common` is closed as accepted. Revisit trigger: this repository commits a symlink whose path leaves the tree.
- A pending HTTP request draining under Uvicorn leaves a short SIGTERM window before `_Runtime.stop()` sets `_shutting_down` during a fatal pause (`media_transcriber/api.py`). Deferred by [T23](closed/T23.md#review). Revisit trigger: graceful shutdown during an active fatal pause needs to cover draining requests.
- A natural decoding error can enter `Worker._process`'s exception handler just before `abandon()` sets `_abandoned`, running one marker check and warning while still leaving the job `running` (`media_transcriber/worker.py`). Deferred by [T23](closed/T23.md#review). Revisit trigger: post-error shutdown logging or marker races become observable operationally.
- In `tests/test_api.py`, `test_stop_during_fatal_pause_wakes_promptly_without_exiting_process` relies on `runtime.stop()` setting `_shutting_down` during `finally`, so a regression in `stop()` could leave the daemon worker alive until the pause ends. Deferred by [T23](closed/T23.md#review). Revisit trigger: that fatal-pause test is edited again.
