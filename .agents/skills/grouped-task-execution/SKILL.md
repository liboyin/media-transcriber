---
name: grouped-task-execution
description: Select and implement a small group of related open tasks and review the integrated group. Use for grouped backlog execution in this repository.
---

# Grouped Task Execution

Use this workflow for a group of related backlog tasks.

The main agent implements the group itself, without implementation subagents. The main agent also owns the integration, the final validation and the commit boundaries.

## 1. Select and bound

1. Choose a small, high-value group of tasks that share a behavior, an invariant or a dependency.
2. Revalidate each task against the current code.
3. Bound each task under the [task rules](../../../tasks/README.md#bound-a-task). Keep one authoritative boundary for each task in `tasks/open/<ID>.md`.
4. Record the intended commit boundaries and their order before implementation.

Grouping does not expand authorization, and it does not settle an unresolved material decision.

## 2. Implement in dependency order

- Implement foundations before the behavior that depends on them.
- Run focused checks between stages.

## 3. Integrate and commit

1. Resolve the integration issues, and check the combined diff for risks that only the combined changes create.
2. Check the integrated work against the accepted boundaries, contracts, decisions, documentation and conventions, and record each deviation from step 1.
3. Confirm the commit boundaries. [Review Scope](../adversarial-review/SKILL.md#review-scope) says when tasks may share one review.
4. Verify the done criteria of each task, and close each one in the candidate under the [task rules](../../../tasks/README.md#close-a-task), omitting the final verdict and evidence sections until landing.
5. If the candidate changes a rule in a governance file, obtain the review that [Governance Files](../../../WORKFLOW.md#governance-files) requires before you commit.
6. Commit the candidate on a work branch, prepare it for review, and run hash-matched mutation evidence against the prepared reviewer worktree.

These rules also apply:

- Commit, validate and review each independent candidate in the order from step 1.
- An intermediate state needs full gates and its own review only if it is committed independently.
- Independent candidates MAY be reviewed in parallel, each on its own branch with its own reviewer worktree.

## 4. Review and resolve

- Apply the [review procedure](../adversarial-review/SKILL.md#procedure) to the integrated group.
- [Review Scope](../adversarial-review/SKILL.md#review-scope) says what the review covers, and when tasks that were already reviewed need a further review.

## 5. Land

Land the group as the [review procedure](../adversarial-review/SKILL.md#5-land-main-agent) describes. Each completion record gains its verdict and evidence there.

## 6. Report and reflect

- Report the changes, checks, verdicts, deferrals and limitations. Link the completion records.
- If governance friction arose, end the handoff with what you observed and concrete improvements, separating friction from your own execution mistakes.
- Treat this feedback as a proposal. [Governance Files](../../../WORKFLOW.md#governance-files) says where a lesson goes and who approves a governance edit.
