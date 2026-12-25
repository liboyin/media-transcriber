# Python guide

This guide applies to a project whose `languages` list in `agent-workflow.json` names `python`, or that has no such list. It is synced from `agent-workflow-common`, so do not edit it in a project. [WORKFLOW.md](../../WORKFLOW.md) owns the rules, and [.agents/README.md](../README.md) describes the shared tools.

## Setup

- The project has one package at the root of the repository. A `src/` layout is not supported.
- The `package` key of `agent-workflow.json` names the package. It equals the `pyproject.toml` project name with dashes replaced by underscores. A project whose package is `backend/` therefore has the project name `backend`.
- `.python-version` pins the project's Python, 3.11 or later.
- `pyproject.toml` excludes `.agents` from Ruff, with `extend-exclude = [".agents"]` under `[tool.ruff]`. It sets `branch = true` under `[tool.coverage.run]`.
- The development dependencies include pytest, pytest-cov, pytest-randomly, mypy and Ruff.

## Gates

Add these commands to [`scripts/run-gates.sh`](../README.md#run-gatessh), and replace `<package>` with the `package` key:

```sh
ruff check .
mypy <package>
.agents/tools/check_coverage.py
```

## Coverage

The metrics are statement coverage and branch coverage. [check_coverage.py](#check_coveragepy) is the gate. `COVERAGE_THRESHOLD` replaces the 90% with one other threshold, for each file and for the project alike. A project that needs a different threshold for the two adds a gate that checks each metric of the total. pytest's `--cov-fail-under` is no such gate, because it combines statements and branches into one percentage, which can hide low branch coverage.

## check_coverage.py

`.agents/tools/check_coverage.py [pytest options...]` runs `sys.executable -m pytest` from the project's root and enforces the coverage policy.

- Statement coverage and branch coverage must each reach the threshold, for every measured file and for the project. The default is 90.
- `COVERAGE_THRESHOLD` sets another threshold, from 0 to 100, for a project whose existing coverage is lower. pytest's own `--cov-fail-under`, where a project sets it, still floors the total, so lower both together.
- It refuses a running Python interpreter that does not match `.python-version`.
- It derives the package from the `pyproject.toml` project name, with dashes replaced by underscores. It refuses a package that resolves outside the working directory.
- If `agent-workflow.json` has a `package` key, the key must name the same package. The gate refuses a different key, a symlink and a file that is not a JSON object, before pytest runs.
- It refuses a report without branch data. Set `branch = true` under `[tool.coverage.run]`.
- It always measures the package: it passes `--cov=<package>` to pytest, and the sources that the project's own options name stay measured too.
- It fails when the report lacks a module of the package. A bare `--cov`, an `omit` pattern or `--cov-reset` can drop one, and so can a directory of the package without `__init__.py`.
- It refuses a symlinked directory in the package, a symlink whose target it cannot inspect, and a directory of the package that it cannot list. A module there could go unmeasured.
- Pass pytest options, not test paths. A selection of tests makes the per-file check meaningless.

## Updating dependencies

`pyproject.toml` declares the dependencies, and `uv.lock` pins the full resolution. The lock changes only through deliberate commands: `uv lock`, `scripts/update-dependencies.sh` or `uv add`.

```sh
scripts/update-dependencies.sh             # move every package to the newest version pyproject.toml allows
scripts/update-dependencies.sh requests    # move only the named packages
```

- The script locks, and then applies the new lock to the venv with `uv sync --locked`.
- It selects no index. uv's own settings, such as `UV_DEFAULT_INDEX`, `uv.toml` and `[tool.uv]` in `pyproject.toml`, choose where the lock resolves.
- A lock resolved through a mirror records the mirror's URLs. A project that needs a direct connection to PyPI keeps the mirror out of uv's settings when it runs the script.
- After an update, review the `uv.lock` diff, run the gates, and commit `pyproject.toml` and `uv.lock` together.

## Mutation testing

[mutate.py](../skills/adversarial-review/references/mutate.py) is the scratch runner, and its `--help` text describes it. Run it with the project's Python and pass the reviewer worktree with `--repo`.

- `KILLED` is a mechanical result. Before it counts as evidence, read its `BEHAVIORAL` line. The tool treats only `SyntaxError`, `ImportError` and `NameError` as broken code.
- If a `TypeError` or an `AttributeError` starts in the mutated file, the tool keeps `KILLED` and adds a `WARNING` line. Unless that exception is the behavior under test, change the mutant until the code runs. The tool does not warn of another exception type, or of an exception that starts in another file.
- If tracked files have uncommitted edits, a `WARNING` line under the `CANDIDATE` line names them. Such a run is not evidence for a commit.
- The tool marks a run that is not evidence INVALID, or exits with status 2, and writes an `advice:` line. Follow the advice.

### Limits of the provenance check

The tool checks module locations in the pytest process, at the end of the session.

- The check does not cover a child process that a test starts. Add a location check inside each child with `--add`.
- If a test unloads or replaces a module, check the location immediately after the import that the test controls.
