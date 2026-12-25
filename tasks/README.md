# Tasks

This directory owns the state of tasks. This file owns how a task is recorded, bounded and closed. [STYLE.md](../STYLE.md#glossary) defines the terms. This file is synced from `agent-workflow-common`, and AGENTS.md holds the project's own task rules.

- [TODO.md](TODO.md) holds the recommended order, the constraints that several tasks share, the index of open tasks and the index of deferred findings.
- [open/](open/) holds one file for each open task.
- [closed/](closed/) holds one completion record for each closed task and for each committed non-trivial ad-hoc change. The directory listing is the index of closed tasks.

## Two kinds of work

- A **recorded task** is opened in `open/` and closed into `closed/`.
- An **ad-hoc change** is requested directly and skips `open/`.

These rules apply to an ad-hoc change:

1. State its boundary to the user before implementation, as [WORKFLOW.md](../WORKFLOW.md#scope-and-decisions) requires for every change.
2. If the change is non-trivial, its commit adds a completion record at `closed/<ID>.md` with the next ID. A cohesive ad-hoc batch sharing one review and landing MAY share one completion record. Keep separate records for tasks already opened in `open/`.
3. If the change is trivial or documentation-only, a descriptive commit message is enough.
4. If the change grows beyond one cohesive change, or will not finish in the session, record it as a task.

## Maintaining tasks

### Record a task

- Create `open/<ID>.md` at the moment you record the task. One file for each task keeps concurrent work away from the same lines.
- Group closely related findings into one task, such as findings with one cause, one fix or one file, so that they share one boundary, one review and one record. Keep unrelated findings in separate tasks.
- Add one line to TODO's index: the ID, the priority, the title and a link.
- Change that line only when the task is added, re-prioritized or closed.
- Give the task a stable ID. Never reuse an ID.
- State the severity or priority, the evidence status, the relevant paths, the expected outcome, the validation criteria and the dependencies.
- Keep a hypothesis distinguishable from a validated defect.
- Preserve the reviewer's classification, and record the user's dispositions.
- Keep the task compact until it is accepted for implementation.

### Bound a task

Before implementation, expand the task's file in place into a boundary. Use the [skeleton](#open-task-file) as a menu of prompts, and omit fields that do not apply instead of writing empty placeholders.

- Check TODO's deferred findings for a revisit trigger that the change fires, such as an edit to a named file. Revisit each such finding in the change, and fix it or record why it stays deferred.
- Beyond the boundary in [WORKFLOW.md](../WORKFLOW.md#scope-and-decisions), record the implementation direction, assumptions, compatibility surface and required mutation evidence whenever they apply.
- The compatibility surface names every public interface whose signature or meaning the change could affect. Examples are an HTTP contract, a CLI, a setting and an on-disk layout. It states which of them are preserved.
- AGENTS.md names the project's public interfaces. Python modules are internal, unless DESIGN declares a public API.
- The boundary must be in a committed file or in the candidate, because the working record is machine-local.
- The working record links to the boundary and does not copy it. Give the reviewer the boundary's path.
- If a group of tasks shares a constraint, state it once and link to it. Put it in TODO's shared constraints or in the first task's file.
- Each task keeps its own acceptance criteria.

### Record decisions

- Record each accepted decision in [DESIGN.md](../DESIGN.md), with its rationale and the tasks that it affects.
- Keep unresolved choices explicit.
- If a decision changes, update the affected task files and dependencies before the implementation commit.

### Choose the order

- Use the explicit dependencies and TODO's recommended order to choose the next task.
- Severity and readiness are separate. A defect that needs a decision is not Non-blocking for that reason.
- A non-blocking issue does not block unrelated work. Do not require a whole phase to close first.

### Close a task

Close a task in the candidate, before its review. Do these steps in the closing commit:

1. Run `.agents/tools/close_task.py <ID>`. It moves `open/<ID>.md` to `closed/<ID>.md`, removes the task's line from TODO's index, and fixes every link that the move changed. It stages nothing. The accepted boundary then becomes the record's "Origin and boundary" without a copy.
2. Replace the priority line under the title with a one-line `**Outcome:**`.
3. Append the remaining sections of the [closed record](#closed-record).
4. Update only the documents that the task made stale:
   - DESIGN's sections on architecture and deployment, for added or changed modules and for deployment.
   - README's operating sections. Current operations belong in README.
   - TODO's recommended order.
   - Each open task that names the closed task.
   - Each further document that AGENTS.md names for a closing.

These rules apply to the record:

- Before the review, the record names which invariants need mutation evidence and omits the final review, gate and mutation sections instead of writing `Pending.` placeholders. Run the [scratch runner](../.agents/skills/adversarial-review/references/scratch-testing.md#the-scratch-runner) against the reviewer worktree after `prepare`, so that the evidence matches the committed tip, and put the results in the working record. After the review passes, append the verdict and evidence to the record and change nothing else.
- Before the review, the record cites no commit of the candidate, because a squash before the review can rewrite them.
- The appended evidence MAY cite the reviewed tip and the candidate's commits, because the landing keeps them.
- If a check or the review was not performed, state that and the reason. A review waiver is not a passed review.
- The record MUST be self-contained, because other machines see only committed files.
- The record MAY link other committed files.
- Keep essential evidence in the record or in a durable linked artifact, under the [evidence-retention rules](../.agents/skills/adversarial-review/SKILL.md#evidence-retention). Temporary paths alone are not an archive.

### If several tasks share evidence

- Each task keeps its own record and its own acceptance evidence.
- Link shared evidence by section, and do not repeat it. Identify the candidate that it applies to, and state any differences.
- For a task group landing together, append the full shared review and evidence to one anchor record. Append a short verdict and a link to that section in each sibling record.
- Tasks that are committed separately keep their own validation, mutation outcomes and review verdict.
- A shared section does not make validation reusable. [Evidence reuse](../.agents/skills/adversarial-review/references/evidence-reuse.md) owns that decision.
- Use stable headings for linked sections. Short fields may stay inline.

### Defer a task, or accept it without change

- Record a deferral, or an acceptance without change, explicitly. Give the reason and a revisit trigger.
- A deferred review finding that no open task holds gets one line in TODO's deferred findings. The line names the finding, links the record that deferred it and states the revisit trigger. Remove the line when the finding is fixed or accepted without change.
- A deferred task stays in `open/`.
- An obsolete task, or a task accepted without change, needs a closed record with its Outcome line.
- Do not drop inherited work silently.
- A documentation rewrite is not an implementation fix.

### After a restructure of the tasks

Check that the dependencies between the tasks are still consistent. The [documentation check](../.agents/README.md#check_docspy) checks the links, the IDs and the TODO index.

## Open task file

Treat the boundary bullets as prompts rather than required boxes. Include only the fields that carry real signal for the task.

```markdown
# <ID>: <title>

**Priority:** <severity or priority, and status such as deferred>.

<Compact entry: evidence, paths, outcome, validation, dependencies.>

## Origin and boundary

<Added when the task is accepted for implementation: where it comes from.>

- **Intent:** <what the change achieves, citing DESIGN sections and decisions>
- **Dependencies:** <tasks and decisions it relies on>
- **Implementation direction:** <modules, functions and the approach>
- **Decisions within DESIGN's latitude (assumptions):** <each assumption, its evidence and its effect>
- **Compatibility surface:** <every public interface affected, and which are preserved>
- **Non-goals:** <what the task deliberately leaves out>
- **Validation:** <tests and checks that distinguish failure>
- **Mutation evidence:** <the invariants that need it>
- **Done:** <gates, review, closed record, and host checks or the reason they are deferred>
```

## Closed record

At closing, the file gains the `**Outcome:**` line. Preserve its origin, accepted boundary and superseding decisions. Append only the sections below that carry real signal for the task, and do not add empty placeholders:

- Revalidation: the check of the task against the code.
- Implementation, or another disposition.
- Validation: the commands and results, with the revision and environment.
- Mutation evidence: what was required and what was performed. Each accepted kill is traceable to its replacement, test and failure excerpt, as [Evidence Retention](../.agents/skills/adversarial-review/SKILL.md#evidence-retention) requires.
- Review: the findings, with their validation and dispositions.
- Host checks.
- Limitations and cleanup.
