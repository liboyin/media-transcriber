# Evidence Reuse

Read this file if you want to reuse mutation evidence. `worktree_gates.py prepare` runs the gates for each new tip. The reviewer relies on the gate results for the prepared tip.

A verdict is never reused. It covers only the tip that it assessed, and `worktree_gates.py land` accepts only that tip as the parent of the evidence commit, as [Land](../SKILL.md#5-land-main-agent) describes.

## Rules for every reuse

- Record the provenance that [What to record](#what-to-record) lists.
- If a relevant input changed, or you do not know whether it changed, run the affected mutants again.
- Identical tested content MAY support reuse after a change of commit metadata if the affected tests do not depend on that metadata.

## After a cosmetic fix

A fix gives the candidate a new tip, so it needs a follow-up review before it lands. `worktree_gates.py prepare --previous` runs the gates on the new tip, and the follow-up covers the delta, as [Review Scope](../SKILL.md#review-scope) says.

- The follow-up MAY reuse mutation evidence whose inputs the fix did not change, under [Rules for every reuse](#rules-for-every-reuse).
- A change is cosmetic only if it cannot affect any item in the [definition of a non-trivial change](../../../../WORKFLOW.md#validation-and-review). Removal of blank lines at the end of a file is usually cosmetic. Whitespace in strings or configuration is not automatically cosmetic, and neither is a comment that a tool reads as a directive.
- A documentation-only edit, which [WORKFLOW.md](../../../../WORKFLOW.md#validation-and-review) exempts from the review, MAY instead follow the landing as a commit of its own.

## What to record

Record these items in the working record:

- The revision that was tested originally, the commands, the results and the location of the evidence.
- A comparison of the relevant inputs: implementation, tests, dependencies on the call path, configuration, file modes, symlink targets and environment.
- The fingerprints of the tested inputs.
- The environment evidence that shows equivalence, without secrets. Include tool versions and dependency versions where they are relevant.

Never read ignored content or secrets to build this provenance.
