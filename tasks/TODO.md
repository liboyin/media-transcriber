# TODO — Open work

This file holds the recommended order, the constraints that several tasks share, the index of open tasks and the index of deferred findings. [README.md](README.md) owns how tasks are recorded, bounded and closed.

- Read [AGENTS.md](../AGENTS.md), [DESIGN.md](../DESIGN.md) and the relevant operating instructions in the [project README](../README.md) before you accept an implementation task.
- A recorded task is not permission to combine unrelated changes or to redesign the service.
- For a group of related tasks, use the [grouped task execution skill](../.agents/skills/grouped-task-execution/SKILL.md).

## Recommended order

The tasks below combine the remaining initial backlog from [T1](closed/T1.md) with the findings and proposals of the [2026-12-10 project review](../project-reviews.md#2026-12-10--whole-repository-review-f6691ae).

1. [T17](open/T17.md) and [T18](open/T18.md) (group `t17-t18`): restore the failing devcontainer gate baseline, persist Antigravity CLI state, pin the standalone Compose CLI, enable `pytest-xdist` parallel gates, and raise the coverage gate to the shared 90% default.
2. [T19](open/T19.md), [T20](open/T20.md) and [T21](open/T21.md) (group `t19-t21`): close input-validation, revision-pinning, SRT-formatting and CLI gaps, make `faster-whisper` Linux-only and lazy-imported with adapter-owned library versions, and isolate `DecoderGroup`, warm-job durations and `/health` database checks.
3. [T9](open/T9.md): the benchmark and comparison subcommands.
4. [T11](open/T11.md): the Mac deployment with launchd.

These tasks are outside the sequence:

- T2 collects host checks as tasks land.
- T10 waits for the CUDA machine (DESIGN M15).

## Shared constraints

A host check needs a Docker daemon, a real accelerator or real host data, and runs outside the devcontainer with the user's authorization for each run ([DESIGN section 9](../DESIGN.md#9-deployment-and-development-environment)). Collect host checks in [T2](open/T2.md).

## Open tasks

- [T2](open/T2.md) — Low. Host checks.
- [T9](open/T9.md) — Medium. Benchmark command and result sets.
- [T10](open/T10.md) — Medium, blocked on the CUDA machine. Production CUDA image and Compose service.
- [T11](open/T11.md) — Medium. Mac deployment with launchd.
- [T17](open/T17.md) — High. Devcontainer baseline, Antigravity persistence, and pinned Compose CLI.
- [T18](open/T18.md) — Medium. Parallel test gate, 90% coverage policy, and shared test helpers.
- [T19](open/T19.md) — High. Input validation, revision pinning, SRT cue sanitization, and CLI entry point.
- [T20](open/T20.md) — Medium. Linux-only lazy faster-whisper adapter and adapter-owned library versions.
- [T21](open/T21.md) — Medium. Owned DecoderGroup, accurate warm-job durations, and isolated health DB checks.

## Deferred findings

- `worktree_gates.py remove` misses a FIFO in a reviewer worktree, because `git status` lists none, and deletes it. Deferred by [T15](closed/T15.md), confirmed at `v5.5.2` by [T16](closed/T16.md). Revisit trigger: a release of `agent-workflow-common` fixes it.
- `worktree_gates.py prepare` checks only the final target of a committed symlink, so a link that leaves the checkout and re-enters it can pass. The user accepted it in [T16](closed/T16.md), and T66 of `agent-workflow-common` is closed as accepted. Revisit trigger: this repository commits a symlink whose path leaves the tree.
