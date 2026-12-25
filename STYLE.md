# Style

This file owns the rules for writing documentation and the glossary of process terms. [WORKFLOW.md](WORKFLOW.md) owns the rules for messages to the user and for changes to governance files. This file is synced from `agent-workflow-common`, so do not edit it in a project.

The rules follow ASD-STE100 and ISO 24495-1 loosely. Full compliance with either standard is not required.

## Scope

- Apply these rules to all documentation text that you add or change, and to messages to the user.
- Code, commands, quoted output and tables of data are exempt.
- The completion records in [tasks/closed/](tasks/closed/) stay as written. Do not rewrite them to meet these rules.
- The files that `check_docs.changed_lines_only` names in `agent-workflow.json` predate these rules, and they are not rewritten as a whole. Apply the rules to the text that a change touches.
- The [documentation check](.agents/README.md#check_docspy) checks the rules that need no judgment.

## Structure

1. Each list item or sentence states one rule.
2. A paragraph has one topic and at most seven sentences.
3. State the condition first, then the instruction: "If X, do Y."
4. Use a numbered list for steps and a bullet list for other items.
5. Each rule lives in one file. Other files link to it and do not restate it.
6. A rare path goes in its own reference file. The main file names the trigger and links to that file.
7. Use one source line for each prose paragraph. Keep the line breaks that Markdown structure needs.

## Wording

1. A sentence has at most 35 words.
2. Use the active voice and name the actor: the main agent, the reviewer or the user.
3. Use one term for one concept. Define each process term in the [glossary](#glossary).
4. Do not join alternatives with a slash. Write "the model and the effort", not `model/effort`.
5. Do not chain clauses with semicolons. Write two sentences.
6. Explain an ID at its first use in a file, for example "T2 (review tools)".
7. Use the capitalized requirement words, such as MUST and MAY, only for requirements.

## Glossary

- **Base:** the commit from which a candidate starts. The candidate holds the commits after it, up to the tip. The destination must be at the base when the candidate lands.
- **Boundary:** the statement of a change's intent, dependencies, non-goals, validation and done criteria.
- **Candidate:** the range of commits on a work branch, from a base to a tip, that the gates and the review assess.
- **Completion record:** the committed file in `tasks/closed/` that records a finished change and its evidence.
- **Deferral:** the decision to leave a finding or a task open. It records a reason and a revisit trigger.
- **Disposition:** the main agent's recorded decision on a finding: fix it, defer it, or accept it without change.
- **Finding:** a defect that the reviewer reports. Its class is Blocking, Non-blocking or Nit.
- **Gate:** one of the required checks that `scripts/run-gates.sh` runs and AGENTS.md describes, under the rules in [WORKFLOW.md](WORKFLOW.md#validation-and-review).
- **Governance file:** a file that tells agents how to work. [WORKFLOW.md](WORKFLOW.md#governance-files) lists them.
- **Handoff:** the main agent's final message to the user about a change.
- **Host check:** a check that needs what the development environment lacks, such as a Docker daemon, a real accelerator or real host data. AGENTS.md defines the project's host checks.
- **Language guide:** the file under `.agents/languages/` that holds the setup, the gates, the coverage and the mutation testing of one language.
- **Main agent:** the agent that implements the change and reports to the user.
- **Mutant:** a deliberate defect placed in a scratch copy to show that a test fails when a property breaks.
- **Mutation evidence:** the record of mutants, the tests that ran against them, and the results.
- **Previous tip:** the tip of the previous assessment. A follow-up reviews the delta from it to the new tip.
- **Probe:** a small experiment in a scratch copy that tests one suspected failure.
- **Provenance:** the evidence that a result belongs to a stated revision, environment and set of files. For a scratch run, it shows that the modules came from the scratch copy.
- **Review profile:** the local file `.agents/review-profile.md`, which names the project's review focus areas and its scratch-copy safety rules.
- **Reviewer:** the independent agent that assesses a candidate and does not edit the repository.
- **Reviewer worktree:** the fresh Git worktree at the tip that `worktree_gates.py prepare` creates for the reviewer. Its root is its top-level directory, which every reviewer path uses.
- **Revisit trigger:** the event that makes an agent reconsider a deferral.
- **Scratch copy:** a disposable copy of the reviewer worktree, outside the repository, for tests and mutants.
- **Scratch runner:** the tool that runs tests and mutants in a scratch copy, such as `mutate.py` for Python.
- **Synced file:** a file that `.agents/tools/sync.py` installs from a release of `agent-workflow-common`. It changes only through a new release.
- **Task group:** related tasks that one agent implements and reviews together.
- **Test-owned:** created by a test, and removed or restored by the same test.
- **Tip:** the last commit of a candidate, which the gates and the reviewer assess.
- **Verdict:** the reviewer's conclusion: no blocking findings, a number of blocking findings, or `Review blocked`.
- **Working record:** the machine-local record of evidence that the main agent keeps during a review.
