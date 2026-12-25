# TypeScript and JavaScript guide

This guide applies to a project whose `languages` list in `agent-workflow.json` names `typescript`, which covers JavaScript too. It is synced from `agent-workflow-common`, so do not edit it in a project. [WORKFLOW.md](../../WORKFLOW.md) owns the rules, and [.agents/README.md](../README.md) describes the shared tools.

## Setup

- The code MAY live at the root or in a directory, such as `frontend/`. This guide calls it `<directory>`, which is `.` for the root.
- `package.json` in that directory defines the scripts `lint` and `test:coverage`, and `package-lock.json` is tracked.
- The shared tools need Python 3.9 or later, so a Node.js container needs a Python too.
- `agent-workflow.json` sets no `package` key, unless the project also lists `python`.
- `scripts/update-dependencies.sh` updates Python packages only. Update npm packages with npm.

## Gates

Add these commands to [`scripts/run-gates.sh`](../README.md#run-gatessh), and replace `<directory>`:

```sh
[ -d <directory>/node_modules ] || npm ci --prefix <directory>
npm --prefix <directory> run lint
npm --prefix <directory> run test:coverage
```

- The review runs the gates in a fresh worktree, which holds no `node_modules`, so the script installs it.
- A project with a production build adds `npm --prefix <directory> run build`.
- If the project has TypeScript files that neither the build nor the linter type-checks, define a `typecheck` script in `package.json` as `tsc --noEmit`. Add `npm --prefix <directory> run typecheck`, which uses the configuration and the compiler of `<directory>`.

## Coverage

The metrics are statement, branch, function and line coverage. The test runner enforces the threshold for each file. If every file reaches it, the project does too.

**Vitest.** Set `perFile`, and name every source file in `include`. Without `include`, newer versions leave out a file that no test imports.

```js
coverage: {
  include: ['src/**/*.{js,jsx,ts,tsx}'],
  thresholds: { perFile: true, statements: 90, branches: 90, functions: 90, lines: 90 },
}
```

**Jest.** Set the threshold on a glob, which applies it to each file. Name every source file in `collectCoverageFrom`. Without it, Jest passes a project that has a source file without any test.

```js
collectCoverageFrom: ['src/**/*.{js,jsx,ts,tsx}', '!src/**/*.test.*'],
coverageThreshold: {
  './src/**/*.{js,jsx,ts,tsx}': { statements: 90, branches: 90, functions: 90, lines: 90 },
},
```

## Mutation testing

This guide names no shared scratch runner. If the project has its own, the [review profile](../review-profile.md) names it and it follows the [contract](../skills/adversarial-review/references/scratch-testing.md#the-scratch-runner). Otherwise, use the [manual procedure](../skills/adversarial-review/references/scratch-testing.md#run-mutants-by-hand).

- Install the dependencies in the copy with `npm ci`. Do not link `node_modules` from another checkout, because a linked package can load code from there.
- Run the selected tests from the copy's `<directory>`, with `npx vitest run <test file>` or `npx jest <test file>`.
- Check the root of the run. Vitest prints it on its `RUN` line, and `npx jest --showConfig` prints it as `rootDir`.
- Accept a kill only if the output names a failing test and its assertion. A file that does not compile fails without running a test, so it is not a kill.
