# TODO — Open work

This file holds the recommended order, the constraints that several tasks share, the index of open tasks and the index of deferred findings. [README.md](README.md) owns how tasks are recorded, bounded and closed.

- Read [AGENTS.md](../AGENTS.md), [DESIGN.md](../DESIGN.md) and the relevant operating instructions in the [project README](../README.md) before you accept an implementation task.
- A recorded task is not permission to combine unrelated changes or to redesign the service.
- For a group of related tasks, use the [grouped task execution skill](../.agents/skills/grouped-task-execution/SKILL.md).

## Recommended order

The tasks below combine the remaining initial backlog from [T1](closed/T1.md) with the findings and proposals of the [2026-12-25 project review](../project-reviews.md#2026-12-25--whole-repository-review-290ed66).

1. [T23](open/T23.md) and [T25](open/T25.md): fix worker abandonment, fatal-pause shutdown, recovery queue wait, cached `/health` versions, Compose test enforcement, and minor documentation drift.
2. [T9](open/T9.md): the benchmark and comparison subcommands.
3. [T11](open/T11.md): the Mac deployment with launchd (independent of `T9` now that [T19](closed/T19.md) stabilized the `serve` CLI contract).

These tasks are outside the sequence:

- T2 collects host checks as tasks land.
- T10 waits for the CUDA machine (DESIGN M15).
- T24 and T26 are proposals from the 2026-12-25 review awaiting user disposition.

## Shared constraints

A host check needs a Docker daemon, a real accelerator or real host data, and runs outside the devcontainer with the user's authorization for each run ([DESIGN section 9](../DESIGN.md#9-deployment-and-development-environment)). Collect host checks in [T2](open/T2.md).

## Open tasks

- [T2](open/T2.md) — Low. Host checks.
- [T9](open/T9.md) — Medium. Benchmark command and result sets.
- [T10](open/T10.md) — Medium, blocked on the CUDA machine. Production CUDA image and Compose service.
- [T11](open/T11.md) — Medium. Mac deployment with launchd.
- [T23](open/T23.md) — Medium. Worker abandonment, fatal-pause shutdown, recovery queue wait, and cached health versions.
- [T24](open/T24.md) — Low, proposal awaiting DESIGN decision. Startup preflight for ffmpeg, profile validity, and database directory.
- [T25](open/T25.md) — Low. Enforce devcontainer Compose check, fix doc drift, and prune T2.md.
- [T26](open/T26.md) — Low, proposal awaiting user disposition. Reusable host-only contract-test smoke script.

## Deferred findings

- `worktree_gates.py remove` misses a FIFO in a reviewer worktree, because `git status` lists none, and deletes it. Deferred by [T15](closed/T15.md), confirmed at `v5.5.2` by [T16](closed/T16.md). Revisit trigger: a release of `agent-workflow-common` fixes it.
- `worktree_gates.py prepare` checks only the final target of a committed symlink, so a link that leaves the checkout and re-enters it can pass. The user accepted it in [T16](closed/T16.md), and T66 of `agent-workflow-common` is closed as accepted. Revisit trigger: this repository commits a symlink whose path leaves the tree.
