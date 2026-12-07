---
name: project-review
description: Conduct a whole-repository review before a release or milestone, surfacing cross-cutting defects, hidden assumptions, duplication, overengineering, speed bottlenecks and documentation ergonomics without editing the repository.
---

# Project Review

Use this skill for a whole-repository assessment of `HEAD`, such as before a release or after a major milestone. For a single branch or task candidate, use the [adversarial review skill](../adversarial-review/SKILL.md) instead.

The review is read-only on the repository. Run any probe or experiment that needs writable state through [mutate.py](../adversarial-review/references/mutate.py) in an isolated scratch copy, under the safety rules of [AGENTS.md](../../../AGENTS.md) and the [review profile](../../review-profile.md).

## Single vs multiple reviewers

The project review is a read-only assessment, which [WORKFLOW.md](../../../WORKFLOW.md#validation-and-review) exempts from the formal review. The rule that every formal review uses Codex does not apply to it.

- The main agent is the reviewer, in its own session. If its harness has subagents, it MAY give a lens to one of them.
- The main agent dispatches another harness, such as Codex, only if the user asks for it.

- **Default (one reviewer):** Use one reviewer whenever the repository fits comfortably in one thorough pass. The highest-value findings in a full project review are cross-cutting across code, tests, tooling and documentation, which one reviewer synthesizes directly.
- **Large repositories (2 to 3 broad lenses plus synthesis):** Split the review only when repository size prevents one reviewer from reading everything deeply. Group related concerns into two or three complementary lenses rather than one reviewer for each question, then run one synthesis pass to deduplicate and connect findings:
  1. **Correctness, consistency and assumptions:** code, tests, public contracts, configuration and open tasks against [DESIGN.md](../../../DESIGN.md) and the docs.
  2. **Architecture, proportion and speed:** duplication, over-defensiveness, assumption-changing simplifications and gate or runtime bottlenecks.
  3. **Ergonomics and documentation:** onboarding, clarity, conciseness, stale wording, progressive disclosure, governance friction and procedures that could become scripts or skills.

## Procedure

### 1. Open exploration first

Before consulting the lenses below, read [AGENTS.md](../../../AGENTS.md), [WORKFLOW.md](../../../WORKFLOW.md), [DESIGN.md](../../../DESIGN.md), the [review profile](../../review-profile.md), the tooling, the tests and the active documentation. Record your unprompted surprises, biggest risks, sharpest friction points and structural smells first so the checklist never narrows what you notice.

### 2. Sweep the review lenses

Then sweep the repository with these open questions. They set the minimum coverage, not the scope of the review. Report any issue that none of them names, and call out the highest-impact risk or simplification outside the list.

1. **Internal consistency:** Where do code, tests, templates, configuration, [DESIGN.md](../../../DESIGN.md) and documentation disagree or drift from each other?
2. **Duplication:** Where do rules, prose, tools, helpers or tests repeat each other and risk drifting apart?
3. **Proportion:** Where is a guard, layer, option, workflow step or test heavier than the realistic risk it addresses?
4. **Undocumented assumptions:** Which implicit assumptions about platforms, environments, layouts, tool versions or external dependencies are unstated?
5. **Simplification:** If you are allowed to make reasonable changes to current assumptions, what parts of the repository or workflow would become significantly simpler?
6. **Speed:** Where can code, gates, mutation runs or review loops be accelerated without weakening core guarantees?
7. **Ergonomics:** Which documents, CLI messages or workflow steps can be rewritten for greater clarity, simplicity and conciseness?
8. **Progressive disclosure:** Does each document that every agent reads hold only what every task needs, and route to the owner of each activity, such as testing, a review or a release? Which text loads into an agent's context before its work needs it, and where should it move?
9. **Written procedures:** Which written procedures would work better as a script or skill? What would the script or skill improve?
10. **Open tasks:** Does each [open task](../../../tasks/open/) still address a current need, and does its proposed approach still fit? Which tasks should the user revise, combine, defer or close?

### 3. Verify and classify

- Run targeted scratch probes through [mutate.py](../adversarial-review/references/mutate.py) to falsify suspected defects rather than guessing.
- Keep concrete **Findings** (current defects and risks) separate from **Strategic proposals** (assumption changes, simplifications and ergonomic rewrites).
- Classify each finding using the [adversarial review severity rules](../adversarial-review/SKILL.md#3-investigate-and-report-reviewer) and the project's risk appetite in the [review profile](../../review-profile.md).
- A proposal from a lens, such as a simpler design or a faster workflow, follows the same rules. It is Blocking only if current behavior meets the Blocking rule.
- Clean up all disposable scratch directories and processes you started, and verify the repository stayed clean.

## Report

Do not write a mandatory line for every lens. Report only real findings, concrete proposals and what you actually checked, omitting empty sections.

```markdown
## Project Review

**Target:** `<commit>` on `<branch>` (whole repository)
**Reviewer:** <session or agent, model and effort>
**Summary:** <two or three sentences: overall health, release readiness and biggest takeaway>

### Findings

- **<Blocking, Non-blocking or Nit> — <short title>:** `path:line` — <defect, evidence and impact>

### Strategic proposals

1. **<Proposal title>:** <what changes, which assumption or bottleneck it addresses, and the expected payoff>

### Verification and limits

<What you read, which probes or gates you ran, what remained unchecked, and scratch cleanup status.>
```

The user decides which findings to fix now, which to defer as open tasks, and which proposals to accept into [DESIGN.md](../../../DESIGN.md).
