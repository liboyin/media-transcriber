---
name: adversarial-review
description: Independently review non-trivial code, test, or configuration changes and return reviewer-owned findings without editing the repository. Use when WORKFLOW.md requires a review before a change reaches the main branch.
---

# Adversarial Review

[WORKFLOW.md](../../../WORKFLOW.md#validation-and-review) owns when a review is required and which changes are exempt. This skill owns how a review runs. The project's [review profile](../../review-profile.md) adds its focus areas and its scratch-copy safety rules.

## Review Scope

- The first assessment covers the complete candidate, with every accepted boundary and integration path.
- Tightly coupled tasks MAY share one commit and one review. Each independently committed change needs its own review.
- A follow-up covers the delta, the paths and invariants it affects, and the unresolved findings.
- If the scope or the design changes substantially, review the complete candidate again.
- An integrated review of a group reassesses the earlier conclusions.
- Tasks that were already reviewed need a further group review only for integration risks that no review covered. Record that decision.

If you want to reuse earlier mutation evidence, such as after a cosmetic fix, read [evidence reuse](references/evidence-reuse.md) first. A verdict is never reused, because it covers only the tip that it assessed.

## Reviewer Session

- Use one independent reviewer for each task or closely coupled group. Keep its session for follow-ups.
- Start the reviewer without the main agent's conversation.
- Replace the reviewer only for unrelated work, a substantial redesign or an unavailable reviewer. Record the reason, and transfer the open findings and dispositions.
- Compaction or a new user turn alone is not a reason to replace the reviewer.

The `dispatch` object of `agent-workflow.json` names the reviewer's `model` and `effort`. Both ways of starting the reviewer use those values, unless the user selects another model or effort for a review. That choice then covers the review and its follow-ups, and `dispatch.py` takes it as `--model` and `--effort`. How to start it depends on the main agent's harness:

- **Codex:** use `spawn_agent` with `fork_turns: "none"`, and pass the configured model as `model` and the effort as `reasoning_effort`. Continue the recorded reviewer with `followup_task`.
- **Any other harness,** such as Claude Code or Gemini CLI: run `.agents/tools/dispatch.py` from the repository root. It reads the same configuration, writes the prompt, starts or resumes the Codex CLI, and prints the session ID and the report. Its `--help` text lists the arguments.

If the requested model or dispatch path is unavailable:

1. Report the blocker to the user and ask for direction.
2. Do not use another model or dispatch path without that direction.
3. Do not claim a review verdict.

Wait for the reviewer's exit status and report before you decide on any finding.

## Procedure

### 1. Commit and prepare (main agent)

1. If the candidate changes a rule in a governance file, obtain the review that [Governance Files](../../../WORKFLOW.md#governance-files) requires before you commit.
2. Commit the candidate on a work branch. Close each task in it under the [task rules](../../../tasks/README.md#close-a-task), naming the invariants that need mutation evidence and omitting the final review and evidence sections until landing. You MAY squash its commits now, before the first preparation.
3. Run `worktree_gates.py prepare <path>` from the source checkout, with a new path outside the repository. [worktree_gates.py](references/worktree_gates.py) refuses uncommitted work, runs `scripts/run-gates.sh` on the tip in a worktree of its own, and creates the reviewer worktree at `<path>`. It prints the root, the base and the tip. Its `--help` text describes each check.
4. Resolve each failure with a new commit, and prepare again.
5. Run the required mutation evidence with the [scratch runner](references/scratch-testing.md#the-scratch-runner) against the prepared reviewer worktree, such as `mutate.py --repo <path>`, so that the evidence identifies the exact tip.
6. Note the processes that you own, if any are relevant, and record the gate and hash-matched mutation results in the [working record](#evidence-retention).

For a follow-up, add `--previous <earlier path>`, the reviewer worktree of the previous assessment. The preparation refuses a worktree that no review finished, a tip that is not a strict ancestor of the new tip, and a base that differs from the previous base. The new worktree's record holds the previous tip.

The source checkout stays free during the review. Work on another branch, or in another Git worktree. A commit on the work branch only changes the tip of the next preparation.

### 2. Dispatch (main agent)

Immediately before the reviewer starts, run `worktree_gates.py start <path>`. It verifies the prepared worktree and marks it as started. A finished review needs a fresh worktree for another dispatch. It prints the root, the base, the tip and, for a follow-up, the previous tip. `dispatch.py` runs it itself. Under Codex, run it before `spawn_agent` and before each `followup_task`. A failure blocks the dispatch.

Ask the [recorded reviewer](#reviewer-session) to read this skill and perform step 3. Supply only these items:

- The root, the base and the tip that `start` printed. For a follow-up, add the previous tip that it printed and the delta.
- The in-scope paths.
- The purpose, in a few sentences.
- The path to each accepted boundary at the tip. A task group has one for each task. Step 1 closed each task in the candidate, so the boundary is its completion record, `tasks/closed/<ID>.md`, for a recorded task and for an [ad-hoc change](../../../tasks/README.md#two-kinds-of-work) alike.
- The location of the working record that holds the evidence, and a separate report destination if you need one.

These rules protect the reviewer's independence:

- Add a constraint, an accepted finding that the reviewer must not raise again, or other evidence only if the reviewer needs it.
- Do not send the diff, the conversation, a summary of the architecture, a suspected defect or your own conclusion.
- Answer a reviewer's question with the minimum of facts. Record each material exchange under Assumptions in the report.

**Read-only repository.** Every dispatch keeps the repository read-only.

- The reviewer MAY write evidence outside the repository.
- Reading the source or the diff needs no scratch copy.
- Anything that needs writable state runs in a scratch copy. This includes tests, mutants and the application.
- The check after the review detects the changes that Git shows when it runs. It is not a security boundary.

**Scratch runs.** Every scratch run MUST go through the project's [scratch runner](references/scratch-testing.md#the-scratch-runner), or meet its contract by hand if the project has none for the language.

- Read the [scratch-testing recipe](references/scratch-testing.md) and the [guide](../../README.md#language-guides) of the tested language before the first run.
- If the runner cannot copy the candidate safely, return `Review blocked`.
- A scratch run copies the reviewer worktree, so that the copy holds the tip.
- The reviewer never prepares, starts, finishes, removes or lands anything, because each of these changes the repository's Git metadata.
- A scratch copy does not isolate settings, services or host data. The safety rules of [AGENTS.md](../../../AGENTS.md) and the scratch-copy safety rules of the [review profile](../../review-profile.md) apply to every scratch run.

### 3. Investigate and report (reviewer)

Read these before you judge the change:

- The current AGENTS.md, WORKFLOW.md and review profile.
- The complete diff from the base to the tip. Never read ignored untracked content.
- The relevant source, tests, documentation and configuration.

Try to falsify the change:

- Probe boundary cases, failure cases and state transitions.
- Look for tests that can pass for the wrong reason.
- Where relevant, scrutinize the focus areas that the [review profile](../../review-profile.md) lists.
- Assess correctness, preserved behavior, simplicity, design, documentation and testability.
- Do not manufacture findings, treat taste as a defect, or inflate severity.

Classify each finding by its impact, its likelihood, the requirements and the risk of deferral:

- **Blocking:** the main agent must resolve it before the change reaches the main branch.
- **Non-blocking:** a genuine issue that the main agent may reasonably defer.
- **Nit:** a low-impact issue of style or readability with an obvious local remedy.

Judge the likelihood against the project's ordinary use:

- A Blocking finding names a realistic scenario in which the defect occurs, and the harm that follows.
- A finding that needs an environment that AGENTS.md, DESIGN or the review profile rules out is at most Non-blocking.
- In a follow-up, classify a new case in a fix's own code by the same rules. A narrower variant of a resolved finding is not Blocking for that reason alone.

Verify safely and within bounds:

- Rely on the supplied passing gates for the tip. Do not repeat the full suite without a specific concern.
- If you need a focused test, run it in a scratch copy, such as with `mutate.py --tests`.
- Apply the [mutation requirements](../../../WORKFLOW.md#tests) of WORKFLOW.md, also for removed or weakened coverage.
- Check the supplied evidence independently, as [Evidence Retention](#evidence-retention) describes.
- If required evidence is missing, produce it in a scratch run or return `Review blocked`.
- If the protection of a property is doubtful, request more mutants.
- A kill that a runner reports is a mechanical result. Accept a kill as evidence only after its failure detail shows a relevant behavioral failure. Collection, syntax, import, build, lint, environment and provenance failures are not kills.

Then finish:

1. Preserve the evidence.
2. Clean up only the scratch artifacts and processes that you own.
3. Return the [report](#report). You MAY propose a remedy.

### 4. Validate and decide (main agent)

1. Run `worktree_gates.py finish <path> --root <root> --base <base> --tip <tip>`, with the values that `start` printed. It checks the worktree again and marks it as reviewed. A failure blocks acceptance of the review.
   - Run it only for a verdict that assesses the candidate. After `Review blocked`, leave the worktree unmarked, so that no follow-up starts from it.
   - Read the verdict yourself, under every harness. `dispatch.py` never runs `finish`. It prints the command on a `FINISH` line after it has checked the worktree again.
2. Investigate each finding yourself. Do not change the reviewer's classification.
3. Record each finding as **Validated**, **Could not validate** or **Not independently validated**. Add the evidence and the disposition.
4. Report every Non-blocking finding and every unfixed Nit to the user.

The class of a finding decides what you do with it:

- **Blocking:**
  - Validate the claim, and the premise and expected effect of any remedy, before you implement it. Fix each validated finding.
  - If you cannot validate the finding, return the factual counterevidence to the reviewer.
  - If an equivalent Blocking finding stays unvalidated in two consecutive assessments, stop and ask the user for direction.
- **Non-blocking:**
  - Investigate before you implement.
  - If you defer the finding, record the reason and a revisit trigger.
- **Nit:**
  - Validate and fix it if that is practical and in scope.
  - Otherwise, record a justified deferral and a revisit trigger.

These rules apply to every disposition:

- Honor the user's existing dispositions. A deferral is not acceptance without change.
- `Review blocked` is not a passing verdict.
- If you change the candidate, apply [Review Scope](#review-scope) to the change.
- A fix is a new commit on the work branch, never an amend or a rebase, so that the earlier tip stays an ancestor. Prepare a new reviewer worktree with `--previous`, and dispatch a follow-up, such as `dispatch.py --resume SESSION --delta TEXT`.
- A rewrite of a reviewed commit needs a new first assessment of the rewritten candidate.

### 5. Land (main agent)

Land the change once no Blocking finding remains and every finding has a disposition.

1. Append the verdict and evidence under the [task rules](../../../tasks/README.md#if-several-tasks-share-evidence) (full shared evidence in one anchor record and a short verdict and link in each sibling record for a group). Commit only the append, as one commit on the reviewed tip. The evidence MAY cite the reviewed tip and the candidate's commits, because the landing keeps them.
2. Run `worktree_gates.py land <path> <commit> --record <record> [--remove]`, with the reviewer worktree of the final review and `--record` once for each record. It takes the base and the tip from that worktree, and `--remove` removes that worktree once it lands.
3. `land` checks that the commit's sole parent is the reviewed tip, that it only appends the evidence, that `main` is at the reviewed base, and that `check_docs.py` passes on the commit. If that check fails, fix the record and amend the evidence commit. `land` then fast-forwards `main` to the commit. It moves only the branch, so first switch any worktree that uses `main` to another branch, and finish any rebase of `main`.
4. If `main` lacks the base, land the change below it first. If the base changes, integrate the destination, prepare without `--previous` and obtain a full assessment against the new base.
5. Remove any remaining reviewer worktree with `worktree_gates.py remove <path>`. Both `remove` and `land --remove` refuse a worktree that changed after the preparation or holds an ignored file, because each could be someone's work.

## Report

- The reviewer owns one section of the working record, or a separate report if that is requested or clearer.
- Cite the existing boundary, gate results and mutation evidence. Do not repeat them.
- Each finding gives its class, evidence, impact and path, and a line where possible.
- Omit empty sections. Omit a dismissed hypothesis unless it explains a material decision.
- A clean review still gives its verification and an explicit verdict.
- A follow-up MAY describe only the delta, the new verification, the updates to findings and the revised verdict.

```markdown
## Adversarial Review Report

**Target:** <the candidate and the scope. For a follow-up, the earlier target>
**Reviewer:** <the session, the model and the effort>
**Verification:** <the paths and evidence that you checked, and the probes with their results. Refer to the gates>
**Assumptions and limitations:** <material qualifications>
**Cleanup:** <the scratch copies and processes that you cleaned up, or "none created">

### Findings

1. **<Blocking, Non-blocking or Nit>** — `path:line`: <the defect, the evidence and the impact. A remedy is optional>

### Verdict

<One of: "No blocking findings". "N blocking findings. Fix and review again". "Review blocked", with the reason>
```

The main agent appends the result of `finish`, and the validation and disposition of each finding. The main agent does not alter the reviewer's section or repeat the report. For a clean review, the result of `finish` is enough.

## Evidence Retention

**The working record.**

- Create one [working record](references/review-record.md) for each task or cohesive group, before any evidence work starts.
- Keep it outside the repository and outside every scratch copy. Use the location that the user requests, or another writable location.
- Temporary storage is allowed. State its lifetime in the record.
- Link reports and evidence from the record. Do not keep competing summaries.
- Retain the candidate's content for follow-up diffs. The base and each tip are commits, so record their hashes.

**Mutation evidence.** [WORKFLOW.md](../../../WORKFLOW.md#tests) says when mutation evidence is required.

- The reviewer MAY also require it when ordinary tests give doubtful protection.
- One agent is the primary producer of mutation evidence for each candidate.
- The reviewer checks the producer's evidence: the identity of the source and the tests, the mutant, the command, the provenance and the behavioral failure.
- The reviewer MAY accept matching, reliable evidence without a rerun, and records what was checked.
- Rerun the affected cases if their validity cannot be established, a relevant input changed, or a concern needs reproduction.
- If the existing evidence cannot distinguish a suspected failure, add a different probe.
- A surviving mutant needs investigation. It is not a reason to remove coverage.
- If tests are consolidated, the retained tests must reject a representative regression of each distinct property.
- A mutant that bypasses validation or changes routing must still leave the tests in control of every resource. Inert configuration alone is not isolation.

**Closure.** The [task rules](../../../tasks/README.md#maintaining-tasks) own the completion record.

- Preserve the exact mutants, the identities of the candidate and the tests, the commands, the provenance and the relevant failure excerpts.
- For each accepted kill, the completion record holds the replacement, the failing test and the failure excerpt: the `mutant:`, `FAILED` and `BEHAVIORAL` lines of a `mutate.py` evidence file, or their equivalent. Give the candidate digest or the tip, and the command, once for each run. A reader on another machine can then trace each kill to the failure that caught it.
- A count of kills, or a `KILLED` mark alone, is not accepted evidence.
- Full passing logs and repeated tracebacks are optional. Keep raw output only if it explains a finding.
- Never retain secrets, ignored content, host data or copies of external resources.
