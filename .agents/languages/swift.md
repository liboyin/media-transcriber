# Swift guide

This guide applies to a project whose `languages` list in `agent-workflow.json` names `swift`. It is synced from `agent-workflow-common`, so do not edit it in a project. [WORKFLOW.md](../../WORKFLOW.md) owns the rules, and [.agents/README.md](../README.md) describes the shared tools.

## Setup

- The project needs macOS with Xcode. The shared tools run on the Python 3.9 that Xcode provides, and the project needs no Python package.
- The tests live in `tests/`, in lower case, beside `tests/README.md`. A usual macOS volume cannot hold both `Tests/` and `tests/`, and a link to the wrong one fails the documentation check. To rename `Tests/`, run `git mv Tests tests-new` and then `git mv tests-new tests`, and update the project's configuration. If a case-sensitive volume already holds both directories, move the files of `Tests/` into `tests/` instead.
- `agent-workflow.json` sets no `package` key, unless the project also lists `python`.
- `scripts/update-dependencies.sh` updates Python packages only, so this project does not run it.

## Gates

Add the project's commands to [`scripts/run-gates.sh`](../README.md#run-gatessh), such as these:

```sh
xcodegen generate
swiftlint --strict
scripts/check-coverage.sh
```

- The review runs the gates in a fresh worktree, which holds tracked files only. If the Xcode project is generated and not tracked, the script generates it first.
- The project owns its coverage script. The name `check-coverage.sh` is allowed in a Swift project, at the root or in `scripts/`.

## Coverage

The metric is line coverage, because the coverage report of Xcode counts lines only. The coverage script MUST do the following:

1. Run the tests with `xcodebuild test`, `-enableCodeCoverage YES` and a new `-resultBundlePath`.
2. Read the report with `xcrun xccov view --report --json <bundle>`.
3. Compare the measured files with the Swift sources on disk, and fail if a source is missing. A report can leave out a target, or measure nothing, while both commands exit with status 0.
4. Apply the threshold to each file and to the project.
5. Fail if the report is missing or cannot be read.

List each source without executable lines, and each excluded platform adapter, in the script with its reason.

## Mutation testing

This guide names no shared scratch runner. If the project has its own, the [review profile](../review-profile.md) names it and it follows the [contract](../skills/adversarial-review/references/scratch-testing.md#the-scratch-runner). Otherwise, use the [manual procedure](../skills/adversarial-review/references/scratch-testing.md#run-mutants-by-hand).

- Run the selected tests with `xcodebuild test -only-testing:<bundle>/<suite>/<test>`.
- Keep the derived data inside the scratch copy with `-derivedDataPath`, so that the tested bundle comes from the copy.
- Generate the Xcode project again in the copy if it is not tracked.
- Accept a kill only if the log names a failing test and its assertion. A nonzero exit status is not enough, because a failed build gives one too.
- A sandbox that denies `testmanagerd` can make hosted tests fail. Report it as a blocked environment, not as a kill.
