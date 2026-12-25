# Scratch Testing Recipe

Read this recipe before the first scratch run of a review.

The scratch runner does the mechanical work. This recipe covers what every runner owes, and the choices that no runner can make. The project's [review profile](../../../review-profile.md) adds its own scratch-copy safety rules, which apply to every run.

## The scratch runner

The [guide](../../../README.md#language-guides) of the mutated code's language names the runner, such as [mutate.py](mutate.py) for Python. If the review profile names another one for that language, use that one. Every runner, and every run by hand, meets this contract:

1. It tests a copy of the reviewer worktree's tracked files, outside the repository, and never writes to the repository.
2. It runs the selected tests without a mutant first, under the same settings, and they pass.
3. It starts each mutant from the unchanged candidate, in a new test process.
4. It shows that the code under test came from the copy.
5. It records the candidate, each exact replacement, the tests, and each failing test with its failure.
6. It counts no kill for a failed build, a missing test, a timeout or a failure that names no test.
7. It stops every process that it started.

### Run mutants by hand

If the project has no runner for a language, make the copy with Git. Clone the reviewer worktree, so that the copy holds the tip and no ignored file:

```sh
copy="$(mktemp -d)/copy"
git clone --quiet --no-hardlinks <reviewer worktree> "$copy"
git -C "$copy" remote remove origin
git -C "$copy" rev-parse HEAD   # must print the tip
```

1. Install the dependencies in the copy, as the guide describes. If the tests need a guard or a probe, add it and commit it in the copy, so that step 5 keeps it. Save that commit's diff.
2. Run the selected tests without a mutant.
3. Apply one mutant, and save `git -C "$copy" diff` as its exact replacement.
4. Run the same tests, and save the command and its output.
5. Restore the copy with `git -C "$copy" restore .`, and check that `git -C "$copy" status --porcelain` prints nothing. Repeat from step 3.
6. Delete the copy after you save the evidence.

## Choose the tests

- Select the narrowest tests that observe the protected invariant, for each mutant.
- If you probe premature acknowledgement or publication, make the mutant perform that side effect. A mutant that only prepares the operation proves nothing, unless the preparation is the protected invariant.
- A kill that a runner reports is a mechanical result. Before it counts as evidence, read the failure. The guide says what the runner cannot tell apart.
- If you show that a new test fails on the code before the change, the test MUST NOT use names that the change introduces. Give the test its own copies of those values.

## Contain the side effects

A mutant can reach code that the passing test never ran. For example, a mutant that bypasses validation can reach the creation of a resource.

- Before the run, inspect the failure paths and routing paths that the mutant changes.
- The selected tests must own every side effect that the mutant can reach.
- If a path is not owned, supply a service double or a guard. Add it to the scratch copy, never to the repository.
- When adding a probe or guard, preserve the existing test bootstrap, fixtures and hooks. This includes each shared setup file, such as `conftest.py`.
- If the probe intentionally changes a safeguard, record that change and contain its side effects separately.
- If you add a guard, preserve the import lifecycle under test.
- A mutant that weakens a guard removes that guard's protection. Its probes MUST reach nothing outside the selected tests' ownership. The review profile names the project's guards and how to keep a probe contained.

## Mutants that break a stop signal

A mutant that breaks a stop signal or a shutdown signal can leave threads alive. The evidence lists them.

- Record the leaked threads as the mutant's behavioral effect.
- Give that mutant only the test that observes the invariant, so that the leaked work cannot reach another test.
- After the run, verify that the process exited and that no owned process remains.
- A run in which leaked work could reach another test is invalid evidence. Repeat it with the narrower selection.

## If a run is not evidence

A run that breaks the [contract](#the-scratch-runner) is not evidence. A runner can also mark a run as invalid.

- Correct the cause that the runner names, and run it again. Do not reclassify the run by hand.

If a run escaped the tests' ownership:

1. Stop the probe and wait until the owned work is quiet.
2. Correct the containment or the test selection before you retry.
3. Record briefly what escaped, what it accessed and what you cleaned up. Do not record secrets.
4. Rerun only the affected cases, as [Evidence Retention](../SKILL.md#evidence-retention) describes.
