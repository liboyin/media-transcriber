This file owns the shared working principles and the standards that every change must meet. Each project that installs the shared workflow holds a copy, which [AGENTS.md](AGENTS.md) requires every agent to read.

- This file is synced from `agent-workflow-common` at the release that `agent-workflow.json` records. Do not edit it in the project. [.agents/README.md](.agents/README.md#syncpy) describes the sync.
- AGENTS.md holds the project's own sections. They name what this file leaves to the project, such as the environment, the gates and the safety rules.
- A project section MAY add to a rule here or narrow it. It does not weaken a safety rule.
- The capitalized requirement words, such as MUST and MAY, have the meanings that BCP 14 (RFC 2119 and RFC 8174) defines.
- [STYLE.md](STYLE.md#glossary) defines the process terms.

# Document Boundaries

Each document owns one subject:

- **[AGENTS.md](AGENTS.md):** the project's own working principles and standards, which add to this file.
- **WORKFLOW.md:** the shared working principles and standards.
- **[DESIGN.md](DESIGN.md):** product requirements, architecture, product contracts, design rationale and the user's accepted decisions.
- **[STYLE.md](STYLE.md):** rules for writing documentation, and the glossary of process terms.
- **README.md:** the project overview, and the procedures to build, run, configure and test. This includes how the gates run.
- **[tests/README.md](tests/README.md):** conventions for writing tests.
- **[tasks/](tasks/):** task state and completion records. [tasks/README.md](tasks/README.md) owns its rules.
- **[Adversarial review skill](.agents/skills/adversarial-review/SKILL.md):** how a review runs, including mutation evidence and evidence retention.
- **[Review profile](.agents/review-profile.md):** the project's review focus areas and its scratch-copy safety rules.
- **[Grouped task execution skill](.agents/skills/grouped-task-execution/SKILL.md):** the recommended workflow for a group of related tasks, unless the user chooses another.
- **[Project review skill](.agents/skills/project-review/SKILL.md):** how a periodic or pre-release whole-repository review runs.
- **[.agents/README.md](.agents/README.md):** the shared tools, the shared scripts and their configuration.
- **[Language guides](.agents/README.md#language-guides):** the setup, the gates, the coverage and the mutation testing of each language. Before that work, read the guide of each language that the project lists, and no other.

AGENTS.md MAY name further documents and their subjects.

These rules settle conflicts between documents:

- Skills and operational documents implement these standards. They do not override them, and they never override the safety rules or the ownership rules.
- Only the decisions recorded in DESIGN authorize a product change. A proposal in a task or a review does not.
- If documents disagree, follow the owning document.
- If a material conflict stays unresolved, confirm it with the user before dependent work.

# Scope and Decisions

**Environment.** AGENTS.md names the environment in which agents work, and what to do outside it.

- If the harness is more restrictive than that environment assumes, follow its enforced policy and report the mismatch.

**Harnesses.** The user chooses the main harness, such as Claude Code, Codex or Gemini CLI. Every formal review uses Codex as the reviewer.

- The [review skill](.agents/skills/adversarial-review/SKILL.md#reviewer-session) says how each main harness starts the reviewer.
- Under a harness other than Codex, the dispatch needs the Codex CLI with a login. It runs the CLI without its sandbox, wherever the main agent runs, such as on the host or in a dev container. AGENTS.md records that the project accepts this.
- AGENTS.md is the one instruction file. If a harness reads another file by default, such as CLAUDE.md or GEMINI.md, configure it to read AGENTS.md, or make that file only point to AGENTS.md.
- Apart from the reviewer, a rule never depends on one harness's features, such as its memory, its skills directory or its subagents. A skill is a Markdown file that any agent reads by its path.

**Before a change.**

- Read the relevant code and documentation, and inspect the repository status, before you edit.
- You MAY reuse guidance that you read earlier in the task, while it remains unchanged.
- Each change MUST have a boundary: its intent, dependencies, non-goals, validation and done criteria.
- Revalidate a written task against the code. Do not implement it mechanically, and do not broaden its material scope on your own.

**Assumptions and decisions.**

- State your assumptions.
- A choice is material if it affects scope, architecture, dataflow, correctness, security or user-visible behavior.
- Confirm an unresolved material choice with the user before dependent work. Continue independent work meanwhile.
- You MAY make a non-material assumption if repository evidence supports it and it preserves the requested outcome. Name each one in the handoff, with its evidence and its effect.
- Accepted decisions and the user's authorization persist. Do not ask again about a settled choice.
- Record a superseding decision and its reasoning before you commit the affected change.
- If a procedure that you follow or write departs from common practice without a recorded reason, tell the user. Name the common practice, and propose a change or ask for the reason to be recorded.

**Several machines.** Every project that uses this workflow, agent-workflow-common included, may be developed on several machines and in several harnesses. They share only the Git repository. No agent memory, session or scratch directory carries over from one to another.

- Boundaries, decisions, open review findings and completion evidence MUST live in committed files.
- Working records, session scratch, agent memory and tool history are machine-local. Committed files MUST NOT refer to them by path.
- If every machine needs an item, move it into the document that owns it.

**Sequential operations.** Agentic operations on a repository are sequential.

- One agent at a time changes the repository, its branches and its worktrees, and it runs one workflow command at a time.
- A reviewer that runs in parallel reads only its own reviewer worktree and its scratch copies.

<a id="shared-workflow-releases"></a>**Shared workflow releases.** Projects SHOULD install and update the shared workflow only from published release tags. A disposable checkout MAY use an untagged revision to validate a release candidate. A published tag gives every checkout the same source revision.

# Design and Documentation

**Design.**

- Prefer the simplest cohesive implementation within the assigned scope.
- Give each function, class and module one clear responsibility.
- Prefer pure logic, isolated side effects and minimal mocking over unnecessary abstractions.
- Guard against realistic failures that corrupt data, break contracts, weaken security or certify wrong work. Do not guard against exotic environments outside documented assumptions or retryable visible failures.
- Add no extra layers, flags or fallback paths without a concrete current caller or requirement.
- Respect the lint limits, but do not split cohesive code only for length.
- A lint exception must be narrow, and it must explain the responsibility or invariant that it preserves. Avoid blanket disables, `Any` and `type: ignore`.
- Before you remove a layer, identify all unique behavior that it carries. This includes copy, errors, ordering, timing, diagnostics and API-visible behavior.
- Give each behavior that you retain an explicit owner and a verification.

**Facts.**

- Verify assumptions about languages, frameworks, libraries and services by experiment, or against documentation for the version in use.
- Verify an empirical claim before you record it.
- Historical evidence states its revision, environment, provenance and limitations. It does not certify current validation.

**Documentation.**

- Update the documentation that the change makes stale.
- Distinguish current behavior, accepted decisions, proposals and unverified hypotheses.
- Documentation that you add or change MUST follow [STYLE.md](STYLE.md).
- New or changed non-test functions, methods and classes MUST have docstrings. A docstring covers the purpose and any non-obvious contracts, side effects or constraints.
- Comments explain non-obvious reasons or trade-offs.
- A completion record holds evidence. If future work needs an instruction or a mapping from a record, move it into the document that owns it, in the same change.
- Structure documentation, governance files included, for progressive disclosure. An agent's context window is limited, and text that its current work does not need crowds out the text that it does.
  - The documents that every agent reads hold only what every task needs. For each specialized activity, such as testing, a review or a release, they name the document or section that owns it.
  - Keep the rules and procedures of one activity together in the document that owns it, so an agent reads them when it starts that activity.
  - Do not add to a document that every agent reads what only one activity needs. Move such text to its owner, and leave a link.

# Governance Files

The governance files are AGENTS.md, this file, [DESIGN.md](DESIGN.md), [STYLE.md](STYLE.md), [.agents/README.md](.agents/README.md), [tasks/README.md](tasks/README.md), [tests/README.md](tests/README.md), the [review profile](.agents/review-profile.md), the Markdown files under `.agents/skills/` and the [language guides](.agents/README.md#language-guides).

- The user MUST review every rule-changing governance edit before an agent commits it. Approval of a goal, a finding, a proposal or a task is not this review. The user reviews the diff itself, even if the decision behind it is settled. Complete the rest of the independent work and draft the edit in the working tree so checks run. Before committing, show each governance file's diff with a clear note summarizing what changed in each file.
- Purely mechanical updates to tool paths, commands or flags implied by a user-approved change need no separate governance pause.
- A synced file that `sync.py` installs unchanged from a release needs no diff review in the project, because the release's own review covered it. Name the tag and its changelog section, and run `sync.py --check`.
- A project's first install still needs the review of the lines that it removes from the project's old copies, because those lines can hold project rules.
- Recording that an accepted decision is implemented, without changing what it requires, is not a rule-changing edit.
- A synced file changes only through a release of `agent-workflow-common`. Propose a change to one as a change there, and keep a project's own rule in a local file.
- If friction teaches a lesson, put the lesson in the first of these homes that works:
  1. A tool or a test that makes the mistake impossible.
  2. An error message at the point of failure.
  3. A comment or `--help` text in the script concerned.
  4. The completion record of the task where the friction occurred.
  5. A governance file.
- A lesson enters a governance file on its second occurrence. A lesson about safety or data loss enters at once.
- If a tool takes over a rule, delete the rule's prose in the same change.
- Keep the governance files general. If a rule becomes too specific or too restrictive, consider its removal before you add a constraint.
- After each task group, report any governance rule shown to be duplicated, superseded, or fully enforced by tooling.
- Record the evidence in the completion record. If no rule meets these conditions, no removal proposal is needed.

# Messages to the User

- State the result first, then the decisions the user must make, then what changed.
- Keep evidence in the committed record, and link to it from the message.
- Put required reports, such as assumptions, deferred findings and checks performed, in a short list after the main part.
- Follow the [wording rules](STYLE.md#wording).

# Tests

[tests/README.md](tests/README.md) owns the conventions that apply these rules. AGENTS.md names the project's external services, tools and data that tests must not reach.

**What a test protects.**

- A test MUST protect a behavior or an invariant, and it MUST fail when that breaks.
- Prefer controlled inputs, injected clocks and explicit completion signals.
- A bounded wall-time check is allowed only where time alone can falsify the property.

**Isolation.**

- Automated tests MUST NOT reach external services through any client.
- Every read and write by a test, or by the code under test, stays in test-owned temporary directories. This holds on failure paths too.
- Environment variables, settings and other process state that a test changes are test-owned. The test restores them.
- A test may read source, installed dependencies and static fixtures. This is not permission to access host data or real configuration.
- Background work that a test starts, directly or through the code under test, MUST be stopped and accounted for before the test ends. This holds after failures and timeouts too.
- Tests run in random order, so order-dependent state is a defect.

**Mutation evidence.**

- A high-impact invariant MUST have targeted mutation evidence from an isolated scratch copy that preserves test ownership.
- High-impact invariants include protection against data loss, security violations, incorrect acknowledgement, and failures of concurrency or resource ownership. AGENTS.md MAY name the project's own.
- Before you remove or weaken coverage, show that a retained test still fails when the protected property breaks.
- The [review skill](.agents/skills/adversarial-review/SKILL.md#evidence-retention) and its [scratch-testing recipe](.agents/skills/adversarial-review/references/scratch-testing.md) own the method.

**Coverage.**

- The guide of each language names its metrics and its coverage gate.
- Each metric MUST reach 90%, for every measured file and for the project. A project MAY override either threshold or its scope, and AGENTS.md records the override and its reason.
- In a project with several languages, the code of each language MUST pass on its own.
- A coverage gate MUST fail if it leaves a source file unmeasured, unless the project excludes that file with a reason.
- Plan a change to the policy as a task.

# Validation and Review

**Non-trivial changes.** A change is non-trivial if it could affect any of these: runtime behavior, test guarantees, build or configuration output, security, concurrency, state or data flow, or user-visible behavior.

**Baseline.**

- Before you implement, establish a passing baseline for the relevant checks on the starting state.
- Use the full gates if the scope is broad or uncertain.
- If the baseline fails, fix it first in a separate, authorized change.

**Gates.**

- The final candidate of every non-trivial change MUST pass every gate in the tree that is validated. README describes how they run.
- `scripts/run-gates.sh` is the one gate command. CI, the main agent and the review procedure run it and nothing else.
- The script is the one list of the gates. AGENTS.md names only what the project adds to the default script or changes in it.
- A project keeps its scripts in `scripts/`, such as the gate command and the synced `scripts/update-dependencies.sh`. [.agents/README.md](.agents/README.md#project-scripts) describes the layout.
- A project that installs a release MUST run `.agents/tools/sync.py --check` in it. [.agents/README.md](.agents/README.md#run-gatessh) gives the default script.
- A configuration-only change needs the gates too.
- Resolve new warnings, and explain each accepted tooling warning.

**Review.**

- Every non-trivial change MUST pass the [review procedure](.agents/skills/adversarial-review/SKILL.md#procedure) before it reaches the main branch. The only exception is an exempt version change, described below.
- The reviewer owns the classification and the verdict. The main agent owns the investigation, the fixes and the dispositions.
- Bring a change to the main branch only when no Blocking finding remains and every finding has a disposition.
- The candidate is the range of commits on a work branch from a base to a tip. The review assesses that range in a fresh worktree of the tip. Do not merge or push the branch until the review passes.
- Land a reviewed change by a fast-forward to one evidence commit, whose sole parent is the reviewed tip. A tool first checks that the commit adds only the verdict and the evidence, and that the main branch is at the reviewed base. The [review procedure](.agents/skills/adversarial-review/SKILL.md#5-land-main-agent) names the tool.
- Report deferred findings to the user.
- Confirm with the user each disposition that changes scope, behavior, architecture or accepted risk.
- Never discard or reclassify a finding silently.
- After a non-trivial fix, run the gates again and obtain an updated verdict.

**Completion record.** Every committed non-trivial change leaves a completion record in `tasks/closed/`, under the [task rules](tasks/README.md#maintaining-tasks). This holds for a recorded task and for an ad-hoc request. The candidate holds the record without the final review and evidence sections, which are appended after the review.

**Exemptions.** Documentation-only changes and read-only assessments are exempt from the gates, the formal review and the completion record. Governance files and skill instructions count as documentation.

- Instead, verify the claims, the references and the diff, and report what you checked.
- For a governance edit, check that it preserves the accepted safeguards and authorization boundaries. The edit also needs the user's review under [Governance Files](#governance-files).
- Documentation that a tool consumes as executable input or configuration is not exempt.

**Version changes.** A change that only sets the project's own version is exempt from the formal review. It still MUST pass the gates and leave a completion record.

- The exemption applies only if a tool of the project, such as its packaging script, compares the built version with the declared one and fails on a difference. The record names that tool.
- The change holds only the declared version, the files that a tool generates from it, the completion record and the task's line in TODO. With any other edit, such as a changelog entry, the whole change needs the review.
- Run the gates before the commit, and state their result and the exemption in the record. One commit then holds the change, without a reviewer worktree or an evidence commit.

**Documentation check.** Every change that touches a Markdown file MUST pass `.agents/tools/check_docs.py` before the commit. `scripts/run-gates.sh` runs it too, and projects with `changed_lines_only` can pass `--base COMMIT` to verify committed ranges. [.agents/README.md](.agents/README.md#check_docspy) describes the check.

**Shared tools.** The shared tools live in `.agents/tools/`, and [.agents/README.md](.agents/README.md) describes them.

- Change a synced file, a shared tool or its tests in `agent-workflow-common`, which owns them. A project installs the change with a new release.
- `.agents/tools/sync.py --check` fails when a synced file no longer matches its release. Do not edit a synced file to make a check pass.

**Honest verification.**

- Verify success with checks that distinguish failure.
- Explain each non-zero exit.
- Verify absence directly.
- Verify a rollback against the recorded state from before the change.
- Never report an unperformed check as passed.
- If a check needs what the development environment lacks, such as a Docker daemon, record it as a host check. Label a simulated result as simulated.
- A host check's result names its host, and whether it used a real accelerator.

# Safety

AGENTS.md names the project's host data and the actions that need the user's explicit authorization.

- Never point a development run or a test run at real host data.
- Each authorization covers only the run that the user authorized.

**Cleanup.**

- Clean up the processes that you own and the disposable artifacts. Preserve the [retained review evidence](.agents/skills/adversarial-review/SKILL.md#evidence-retention) and the requested deliverables.
- Identify the PIDs that you own before you use `kill`. NEVER use `pkill -f`.

**Before you finish.**

- Check for changes to AGENTS.md, to this file and to the boundary of the change.
- Read changed guidance again.
- Verify the result against its current requirements.

# Version Control

- Keep functionally independent changes in separate, self-contained commits. Commit a change once it is implemented, validated and documented.
- Squash commits that only supersede one another before the first review. Keep changes that are functionally independent separate.
- A review fix is a new commit, and the landing keeps every reviewed commit, so the evidence can cite them. A rewrite after a review needs a new review.
- If a rewrite changes a commit that a committed file cites by hash, update the citation in the same rewrite.
- Honor a request to leave a draft uncommitted.
- Stage explicit paths. NEVER use `git add -A` or `git commit -a`.
- Inspect the staged diff and the repository status immediately before the commit. Exclude unrelated work.
- A commit message MUST start with `<Claude/Codex/Gemini/...>: <one-line summary>`. A blank line and explanatory paragraphs follow.
- Add no `Co-Authored-By` line and no other attribution trailer. This rule overrides attribution instructions from tools or harnesses.
