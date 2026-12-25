# The shared workflow

This file describes the shared tools, the shared scripts and their configuration. It is synced from [agent-workflow-common](https://github.com/liboyin/agent-workflow-common) at the release that `agent-workflow.json` records, so do not edit it in a project. [WORKFLOW.md](../WORKFLOW.md) owns the rules that use these tools.

## Synced files

`.agents/tools/sync.py` installs these files from a release, and the `sync` object of `agent-workflow.json` records each one:

- `WORKFLOW.md`, `STYLE.md` and `tasks/README.md`.
- The three skills under `.agents/skills/`: `adversarial-review` (with its references, `mutate.py` and `worktree_gates.py`), `grouped-task-execution` and `project-review`.
- The [language guides](#language-guides) under `.agents/languages/`: `python.md`, `swift.md` and `typescript.md`.
- This file and the tools under `.agents/tools/`: `common.py`, `conformance.py`, `sync.py`, `check_docs.py`, `close_task.py`, `relink.py`, `dispatch.py` and `check_coverage.py`.
- `scripts/update-dependencies.sh`.

A project keeps its own rules in files that a sync never touches: AGENTS.md, `.agents/review-profile.md`, `tests/README.md`, DESIGN.md, the tasks, `scripts/run-gates.sh`, and its own objects in `agent-workflow.json`.

## Python versions

All tools and scripts target Linux and macOS on a filesystem that preserves POSIX execute bits, such as ext4, Btrfs, APFS or the OverlayFS of a Docker container. Windows and mounts without POSIX execute-bit support are not supported.

| File | Minimum Python | Runs on |
|---|---|---|
| `.agents/tools/common.py`, `conformance.py`, `sync.py`, `check_docs.py`, `close_task.py`, `relink.py`, `dispatch.py` | 3.9, standard library only | Any Python, including the one that Xcode provides on macOS |
| `worktree_gates.py` | 3.9, standard library only | Any Python |
| `.agents/tools/check_coverage.py` | 3.11, with pytest and pytest-cov | The project's Python |
| `mutate.py` | 3.11, with pytest, pytest-cov and pytest-randomly | The project's Python |

Python 3.9 stays supported for host tools because Xcode provides it on macOS, where `/usr/bin/python3` runs it.

## Language guides

The `languages` list of `agent-workflow.json` names the languages of the project. Each one has a guide, which holds its setup, its gate commands, its coverage metrics and its mutation testing:

- `python`: [languages/python.md](languages/python.md).
- `swift`: [languages/swift.md](languages/swift.md).
- `typescript`: [languages/typescript.md](languages/typescript.md), which covers JavaScript too.

Every release installs every guide, and an agent reads only the guides of the listed languages. A project in several languages follows each of their guides, such as a Python backend with a JavaScript frontend. List a language if the project's gates measure its code. A helper script in another language needs no entry.

## Configuration

A project configures the tools in `agent-workflow.json`, at the root of its repository. Each tool reads only its own part. Every key is optional, except the reviewer's model and effort and, for a Python project, the package.

```json
{
  "languages": ["python"],
  "package": "my_app",
  "check_docs": {
    "changed_lines_only": ["DESIGN.md", "tasks/closed/"],
    "tasks": {
      "id": "(?:T|NB)\\d+",
      "title_separators": [":", " —"],
      "exempt": ["tasks/closed/an-old-record.md"]
    }
  },
  "dispatch": {
    "model": "gpt-6.2-sol",
    "effort": "high",
    "skill": ".agents/skills/adversarial-review/SKILL.md",
    "safety": "Never contact the live service, and never read .env."
  },
  "worktree_gates": {
    "local_only": [".devcontainer/docker-compose.devcontainer.yaml"]
  },
  "conformance": {
    "skip": {"todo-sections": "This project keeps its tasks in an issue tracker."}
  }
}
```

- `languages` lists the project's languages: `python`, `swift` and `typescript`, each at most once. The default is `["python"]`. An unknown language or an empty list fails `sync.py --check`.
- `package` names the application package of a Python project. `mutate.py` checks that its modules come from the scratch copy. It equals the `pyproject.toml` project name with dashes replaced by underscores, and `check_coverage.py` refuses a key that differs.
- `check_docs.changed_lines_only` lists path prefixes of the files whose style is checked on changed lines only. The default is none.
- A line whose only change is a link destination does not count as changed. Repointing the links to a moved file then brings no old text into scope.
- `check_docs.tasks.id` is a regular expression that matches a whole task ID. The default is `T\d+`.
- `check_docs.tasks.title_separators` lists each text that may follow the ID in the title of a task file. The default is a colon.
- `check_docs.tasks.exempt` lists the task files that the task rules skip. The default is none.
- `dispatch.model` and `dispatch.effort` name the reviewer's model and reasoning effort. Both are required and must not be blank, because no tool or skill names a model.
- `dispatch.skill` is the review skill that the reviewer reads, relative to the root. The example shows the default.
- `dispatch.safety` is a project rule that the first prompt states. The default is none.
- `worktree_gates.local_only` lists the paths whose local changes the review's preparation accepts, such as a file that must never be committed. An entry also covers the paths below it, with or without a trailing slash. The default is none. Where it can, a project moves such content into an ignored file instead.
- `conformance.skip` maps each [conformance rule](#the-conformance-rules) that the project skips to its reason. A skip without a reason, or of a rule that does not exist, fails the check. The default is none.
- `sync` is the manifest that `sync.py` writes. Never edit it by hand.
- Any other top-level key, such as a misspelled one, fails `sync.py --check`.

## common.py

`.agents/tools/common.py` is a standard-library helper module shared by the other tools. It provides Git execution with hook isolation, JSON configuration loading, parent-symlink checks, checkout permission calculation and atomic file replacement. It has no CLI.

## sync.py

`sync.py` installs a release into a project, and checks that a project's synced files match their release.

```sh
.agents/tools/sync.py --check                 # the gate: run from the project's root
.agents/tools/sync.py PROJECT --ref v5.8.0    # install a release from GitHub
.agents/tools/sync.py PROJECT --source ../agent-workflow-common --ref v5.8.0  # install a tag from that checkout
```

The [shared workflow release policy](../WORKFLOW.md#shared-workflow-releases) covers project installs. To test an unreleased candidate in a disposable checkout, pass `--source ../agent-workflow-common` without `--ref`. The installer uses the source checkout's committed `HEAD` and reports that choice.

- `--check` compares the working files with the manifest in the working tree's `agent-workflow.json`. It needs no network and no checkout of `agent-workflow-common`.
- It does not ask Git whether the manifest or the synced files are committed. CI and `worktree_gates.py prepare` run it on a checkout of a commit, which settles that.
- It fails if a synced file was edited, removed or replaced, if its mode changed, or if the manifest no longer matches its version.
- It then runs the [conformance rules](#the-conformance-rules) on the project's own files, and fails if one of them finds a problem.
- An install fetches the release into a temporary bare repository with no Git template. Git reads none of the caller's system or global configuration there, so no hook runs. The fetch takes a proxy or a CA certificate only from the environment, such as `https_proxy` or `GIT_SSL_CAINFO`.
- An install reads each file from the release's Git objects, so the bytes are exactly the release's. Like a Git checkout, it applies the umask to each file's mode.
- It removes each file that the previous release synced and the new one dropped. It refuses a previous manifest that no longer matches its digest, because that manifest decides the removals.
- It never touches a file outside the release and the previous manifest.
- Every safety check runs before the first write.
  - It refuses uncommitted changes in managed paths or `agent-workflow.json`, and an untracked or ignored file at a path that the release manages.
  - It refuses a symlink or non-regular file at a managed path, a symlink or non-directory parent, and a parent that is another Git repository, such as a submodule.
  - It sees only the changes that `git status` reports. It replaces an edit that Git hides, and Git then holds no copy of that edit.
- Before an install, find hidden edits at managed paths. `git ls-files -v` marks a path under `git update-index --assume-unchanged` with a lowercase letter, and one under `--skip-worktree` with `S`. Clear the flag, then commit or discard the edit.
- It replaces a tracked, unchanged file at a path that the release newly manages, such as a project's old copy at the first sync.
- `agent-workflow.json` must be a regular file, not a symlink. An install keeps its permissions.
- A relative `--source` path is resolved from the current directory.
- It prints what it added, replaced and removed. Review the diff, run the gates, and commit the files with `agent-workflow.json`.
- For each file that it removed, it lists the tracked files that still contain the removed file's name. The synced files and `agent-workflow.json` are left out. The list can name a moved script in a build or CI file.
- It then prints each section of the release's `CHANGELOG.md` after the previously installed version, up to the new one. A first install prints none. These reports only read, and a failed search does not change the exit status.
- The exit status is 0 on success, 1 when `--check` finds a difference, and 2 when the command cannot run.

## Conform to the release

This section owns what a project does to install a release, to update to one and to conform to it. It describes the installed release. Before an update, read this section at the destination tag, at `https://github.com/liboyin/agent-workflow-common/blob/<tag>/.agents/README.md`.

### Install or update

1. On a work branch, with a clean working tree in the paths that the release manages, run `.agents/tools/sync.py . --ref <tag>`. A first install has no `sync.py` yet. It runs one from a disposable checkout of the tag, and names the project. The fetch names the tag's full reference, so a branch of the same name cannot stand in for it. The subshell stops at the first failure, because an empty `bootstrap` would make Git act on the project itself:

   ```sh
   (
       set -eu
       : "${TAG:?set TAG to the release tag}"
       bootstrap="$(mktemp -d)"
       git -C "$bootstrap" init --quiet
       git -C "$bootstrap" fetch --quiet --depth 1 https://github.com/liboyin/agent-workflow-common.git "refs/tags/$TAG:refs/tags/$TAG"
       git -C "$bootstrap" -c advice.detachedHead=false checkout --quiet "refs/tags/$TAG"
       "$bootstrap/.agents/tools/sync.py" . --ref "$TAG"
       rm -rf "$bootstrap"
   )
   ```
2. Run `.agents/tools/sync.py --check`. Fix each problem of a conformance rule that it reports.
3. Work through the [checklist](#the-checklist). An update after a long gap takes it whole. A short update MAY take only the items that the update steps of `CHANGELOG.md` cite.
4. Run `.agents/tools/check_docs.py` and `scripts/run-gates.sh`. Commit the change as one change, under the rules of [WORKFLOW.md](../WORKFLOW.md#validation-and-review).

### The conformance rules

`sync.py --check` runs the rules of `.agents/tools/conformance.py` on the project's own files, after it checks the synced files. Each rule checks the end state that the installed release requires, so its result does not depend on the version that the project held before.

- `gate-script`: `scripts/run-gates.sh` is a regular executable file. Its first command is `.agents/tools/sync.py --check`, on a line of its own, after only the preamble of the default script. That preamble is a Bash shebang without options, comments, blank lines, the required `set -euo pipefail` line and the default `cd` line. No other `set` line may come first, so a failed check always stops the script. A static reading cannot tell in general whether another line of a shell script runs, so a project with another form skips the rule with a reason.
- `todo-sections`: `tasks/TODO.md` has the headings `## Open tasks` and `## Deferred findings`, outside code.
- `agents-link`: AGENTS.md links to WORKFLOW.md, outside code.
- `retired-paths`: AGENTS.md, README.md, `.dockerignore`, `Dockerfile`, the workflows under `.github/workflows/` and the files directly in `.devcontainer/` name no path that a release retired, and clone no agent-workflow-common. In a project that lists `swift`, `check-coverage.sh` is no retired path, because it can be the project's own gate. Each problem names the line and the current path. The rule never opens an environment file there, such as `.env`, `.env.local` or `dev.env`.

Each problem names its rule and its fix. A project skips a rule only in `agent-workflow.json`, with its reason, as [Configuration](#configuration) shows. The rules read only the files that they name, and run no Git command. A file that is a symlink, or lies below one, counts as missing.

### The checklist

These items need judgment, so no rule checks them. Each change to them adds a line to the update steps that cite the item by its number.

1. **AGENTS.md** keeps only the project's own sections, as the template of agent-workflow-common shows. They name the environment, the further documents, the public interfaces and the external services that no test reaches. Each section is a heading, as in the template, so a link to one, such as `AGENTS.md#safety`, resolves.
2. **AGENTS.md** also names the high-impact invariants, the main harness and the user's acceptance of unsandboxed dispatch, the host data and the actions that need the user's authorization. Its Gates line names only what the project adds to the default script or changes in it.
3. **`.agents/review-profile.md`** names the review focus areas and the scratch-copy safety rules. It says that a scratch copy does not isolate settings, services or host data.
4. **`agent-workflow.json`** sets `languages`, `package` for a Python project, and the reviewer's `dispatch` model and effort. It holds no key that [Configuration](#configuration) does not list. A project with older records sets `check_docs` too, as [Configuration](#configuration) describes.
5. **Each language** that the project lists is set up as the Setup section of its [guide](#language-guides) says, and its coverage gate follows the Coverage section. AGENTS.md records each override of the 90% threshold, with its reason.
6. **A first install over old copies** replaces each old copy at a published path. Read the diff of each replaced copy with `git diff HEAD`, and move the project's own rules into its local files first.
7. **A first install over old copies** leaves the old copies that the release no longer publishes. Delete each one after you confirm that it copies a file of agent-workflow-common. Never delete a project's own file or an ignored file. Remove a step that clones agent-workflow-common, such as in a dev container's creation hook, because the synced release replaces the clone. Remove only the tests of the clone, and keep the checks of the hook's other behavior, such as its mounts.
8. **A first install over old copies** leaves the project's tests of the shared tools. Before you delete them, run `scripts/audit_tests.py` on them from a checkout of agent-workflow-common at the release, which maps each test to a test of the release or to a rename or retirement in `tests/lineage.json`. Check each `SAME` row's tool, and find the test for each `AMBIGUOUS` row. Probe the release for the guard of each unmatched test, and record the probe in the completion record. A gap that the probe confirms, or that a lineage note names, is reported as a task in agent-workflow-common. Land the switch-over only on a release that fixes it, unless the user accepts the gap as a deferred finding. Until the fix, keep the old test if it still runs against the synced tool, and otherwise name it and the gap in the record.
9. **Every install** can leave references to a file that a release moved, and links to a heading that it renamed or removed. A first install over old copies leaves the links to the headings that the reduced AGENTS.md lost, and `v5.4.0` removed `.agents/README.md#update-to-a-release`. Search every file of the project for the callers of a moved script, such as a Makefile target, because the rule of retired paths reads only the files that it names. `check_docs.py` lists the broken links, and [relink.py](#relinkpy) repoints each one, such as `relink.py AGENTS.md#tests WORKFLOW.md#tests`.
10. **Before the first review**, check that `codex exec --help` lists `--effort`, and update the Codex CLI if it does not. Then check the reviewer's prompt with `dispatch.py --dry-run` on a prepared reviewer worktree.

## check_docs.py

Run `.agents/tools/check_docs.py` from a repository.

- It checks that each relative link resolves inside the repository. Each anchor must be a heading or an HTML anchor tag, such as `<a id="d54"></a>`, in its target.
- A link spells its path in the case that Git lists. Linux tells `Tests/` from `tests/`, and a usual macOS volume does not.
- It checks the task files under `tasks/open/` and `tasks/closed/` against the index in `tasks/TODO.md`.
- It checks the style rules that need no judgment: sentence length, paragraph length, semicolons, alternatives joined by a slash, and one source line for each paragraph.
- Pass `--base COMMIT` to diff `changed_lines_only` files against `COMMIT` instead of `HEAD`, so committed edits in a branch stay in scope.
- Without `--base`, the base is `CHECK_DOCS_BASE` if it is set and not empty, and otherwise `HEAD`. `worktree_gates.py prepare` sets it to the candidate's base when it runs `scripts/run-gates.sh`, so the gates check every committed line of the range.
- A project with `changed_lines_only` sets `CHECK_DOCS_BASE` in its CI job too, such as to the base commit of a pull request, in a checkout whose history holds that commit. Without it, CI checks only a clean checkout against `HEAD`, which leaves its committed lines out of the style check.
- It prints each problem as `path:line: rule: message`.
- When a style rule flags a file under `changed_lines_only`, it also prints, on standard error, how to fix it: a touched line is checked whole, so split or rewrite its paragraph in the same change.
- The exit status is 0 without problems, 1 with problems, and 2 if the check cannot run.

`check_docs.py --references TARGET` runs no check. It lists each line that links to a file, a directory or a `FILE#heading`.

## close_task.py

`.agents/tools/close_task.py <ID>` does the mechanical steps of [closing a task](../tasks/README.md#close-a-task).

- It moves `tasks/open/<ID>.md` to `tasks/closed/<ID>.md` first, so a failed move edits nothing. It then removes the task's line from the index of `tasks/TODO.md`.
- It rewrites each relative link that the move changed: in the record, and in every other Markdown file that links to it. A link in code keeps its text, and a link keeps its fragment. It skips a file below a symlink.
- It stages nothing, so no other commit takes a part of the closing along. Stage both paths of the move and each file that it names before you run `check_docs.py`. Until then, the check reads the moved record as a new file, and checks the style of every line, also under `changed_lines_only`.
- It refuses an ID that is not a task ID, a task with no open file, a task that is already closed, and an index that is a symlink or lies below one. It also refuses a task file that Git would not move, such as an untracked one. A refusal changes nothing.
- It prints each file that it changed, and what is left: the Outcome line, the record's sections, the documents that the task made stale and the staging.
- The exit status is 0 when the file moved, and 2 when a check refused, or the move or an edit failed.

## relink.py

`.agents/tools/relink.py OLD NEW` repoints every link to a moved file or heading. `OLD` and `NEW` are paths from the root, each with an optional `#fragment`.

- `relink.py AGENTS.md#tests WORKFLOW.md#tests` repoints the links to one heading. `relink.py docs/a.md docs/b.md` repoints the links to a file, and each keeps its fragment. `relink.py AGENTS.md#tests docs/tests.md` repoints the links to a heading that became a whole file, without the fragment.
- A label that is exactly the old file's name, such as `AGENTS.md` in code or not, becomes the new file's name. Any other label stays.
- `check_docs.py` counts neither change as a changed line, so the edit brings no old text into the scope of the style rules.
- A link to the old heading from inside its own file, such as `[the tests](#tests)`, follows the heading. When a whole file moves, such a link stays.
- A new destination with a space or a parenthesis is written in angle brackets, so it stays a link.
- It reads the Markdown files that `check_docs.py` checks, leaves links in code alone and skips a file below a symlink. It replaces each file atomically and keeps its mode, so a failed write leaves the file whole. It prints each file that it changed.
- It refuses a path outside the repository, and a file moved to one heading. The exit status is 0 on success and 2 on a refusal or a failed Git command.

## dispatch.py

`.agents/tools/dispatch.py` writes the reviewer's prompt, runs the Codex CLI with closed standard input, and prints the session ID and the report.

- `--target` names the reviewer worktree that `worktree_gates.py prepare` made. The tool runs `worktree_gates.py verify` on it first. The configuration, the prompt and the reviewer's working directory use the root that it prints.
- The prompt names the base and the tip of the worktree's record. It also tells the reviewer not to rerun passing gates or hash-matched mutation evidence without a specific failure hypothesis.
- A first assessment needs `--record`, `--log`, `--boundary` and `--purpose`.
- A task group passes `--boundary` once for each task, and the prompt names every boundary.
- A follow-up needs `--record`, `--log`, `--resume SESSION` and `--delta`, and a worktree that `prepare --previous` made. The prompt names the delta as the diff from the previous tip of the record to the new tip.
- The tool runs `worktree_gates.py start` immediately before the CLI. After a report, it runs `verify` again, and refuses a root, a base or a tip that differs from the prompt's.
- `--model` and `--effort` replace the configured values for one run, when the user selects another reviewer. Repeat them for each follow-up of that review. The tool prints the values that it used on a `REVIEWER` line.
- The tool never reads the verdict and never runs `finish`. It prints the `finish` command for the worktree on a `FINISH` line.
- The main agent runs that command only after a verdict that assesses the candidate. After `Review blocked`, the worktree stays unmarked, so no follow-up starts from it.
- The exit status is the CLI's status. It is 1 for a run without a report, and for a worktree that changed during the review.
- It is 2 for an invalid, changed or finished reviewer worktree, a follow-up without a previous tip, a missing CLI, a missing login or an invalid configuration.
- The tool runs the CLI with `--dangerously-bypass-approvals-and-sandbox`. Use it only where the user accepts that.
- `--dry-run` prints the prompt of a first assessment or a follow-up, and exits 0. It runs `verify --unfinished` and reads the configuration, so it also refuses a finished worktree, but it never runs `start` or any command of the Codex CLI.
- Conflicting mode flags, such as `--resume` with `--boundary`, `--purpose` or `--scope`, or `--delta` without `--resume`, stop with exit 2.
- A dry run marks nothing and needs no `--log`. It leaves the login unchecked, so a real dispatch can still stop at the login check.

## The review tools

The [review skill](skills/adversarial-review/SKILL.md) says when to use them. Each one's `--help` text describes its arguments.

- [mutate.py](skills/adversarial-review/references/mutate.py) runs tests and mutants in isolated scratch copies, and checks that application modules came from the copy. It ignores third-party dependencies in the active virtual environment so an in-repo `.venv` works. Mutant batches run up to `--jobs` workers in parallel (default up to 4) and stop pytest on the first failure (`-x`), while focused `--tests` runs accept `--workers N` (such as `auto`) for pytest-xdist. Each run clones the candidate with copy-on-write reflinks when supported, and evidence stays in mutant order. Each pytest process runs in a process group of its own, which the tool kills when the run ends or times out. A watcher process in that group kills it when the tool itself dies, such as when a harness kills the tool's group. A process that starts its own session or process group escapes this.
  - The copy holds the tracked files as they are in the working tree. If some have uncommitted edits, the run goes on, and a `WARNING` line in the evidence and on the standard error names them.
  - A kill whose `TypeError` or `AttributeError` starts in the mutated file gets a `WARNING` line, because the mutated code may have crashed. The verdict stays `KILLED`.
  - A mutant whose old text no longer occurs exactly once reads `STALE` in `mutate.py`'s evidence and does not run. The other mutants still run, and the batch fails.
- [worktree_gates.py](skills/adversarial-review/references/worktree_gates.py) prepares a committed candidate for review and lands it.
  - `prepare PATH [--base COMMIT] [--previous EARLIER_PATH]` refuses uncommitted work outside `worktree_gates.local_only`, and a `PATH` that already holds something. It runs `scripts/run-gates.sh` on the tip in a temporary worktree, with `CHECK_DOCS_BASE` set to the base, and then creates the reviewer worktree at `PATH`. The base defaults to the merge base with the branch `main`.
  - For a follow-up, `--previous` names the reviewer worktree of the previous assessment. Its review must be finished, and its tip must be a strict ancestor of the new tip. Both preparations must have the same base. A changed base needs a full assessment.
  - `verify PATH [--unfinished]` checks that the reviewer worktree is still a clean checkout of the gated tip at its recorded root. A change of a file's executable mode counts, even where Git configures `core.filemode` off, assuming a POSIX filesystem that preserves execute bits. With `--unfinished`, it also refuses a finished worktree. It prints the root, the base, the tip and, for a follow-up, the previous tip.
  - `start PATH` refuses a finished reviewer worktree. For a new assessment, prepare a fresh worktree. It verifies the worktree immediately before the reviewer starts, and marks it as started.
  - `finish PATH --root ROOT --base BASE --tip TIP` verifies a started worktree against the values that `start` printed, and marks it as reviewed.
  - `land PATH COMMIT --record RECORD... [--remove]` takes the base and the tip from the final reviewer worktree, which `finish` marked. The commit's sole parent must be that tip, and it may only append evidence to each record, a `tasks/closed/<ID>.md`. With `--remove`, it also removes that worktree after verifying it holds no ignored files.
  - `land` fast-forwards the destination from the exact reviewed base. It refuses a branch that a worktree has checked out, and names that worktree. Switch it to another branch, such as the work branch, first. Git also refuses a branch during a rebase. Before the branch moves, it runs the commit's own `check_docs.py` in a temporary worktree, with the reviewed base, because the gates never saw the appended evidence. A retry at the same evidence commit succeeds because the branch already points there.
  - `remove PATH` removes a reviewer worktree that passes `verify`. It refuses one with an ignored file, which could be someone's only copy.

## Project scripts

A project keeps its scripts in `scripts/`. Each one changes into the root of the repository first, so it runs from any working directory. It clears `CDPATH` for that `cd`, because an exported `CDPATH` would resolve the relative `scripts/..` elsewhere.

- `scripts/run-gates.sh` is the project's own gate command, which the next section describes.
- `scripts/update-dependencies.sh` is synced, and the [Python guide](languages/python.md#updating-dependencies) describes it. It updates Python packages only, so a project without Python leaves it unused.
- A project MAY add its own scripts there.

## run-gates.sh

`scripts/run-gates.sh` is the project's one gate command, under the rules in [WORKFLOW.md](../WORKFLOW.md#validation-and-review). The project owns it, and a sync never touches it. Every project's script starts like this:

```sh
#! /bin/bash
# The gates: CI, the main agent and the review procedure run this script and nothing else.
set -euo pipefail
CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
.agents/tools/sync.py --check
.agents/tools/check_docs.py
```

- Then add the commands of the Gates section of each [language guide](#language-guides) that the project lists.
- A project MAY add gates. It MUST keep `sync.py --check` as the first gate. AGENTS.md names only what the project adds to this script or changes in it.

### Check GitHub CI

On projects using GitHub Actions, agents can use `gh pr checks <PR>` to see the latest checks for a pull request. To find the latest run of a workflow for a specific pushed commit, use its full SHA and workflow filename:

```sh
gh run list --workflow <workflow-file> --commit <sha> --limit 1 --json databaseId,headSha,status,conclusion,url
gh run view <run-id> --json jobs,url
```

If the run succeeded for the revision and jobs you need, cite its URL instead of repeating those checks just to learn their status. A pending run can be checked again. A missing run gives no evidence for that commit.
