# Review Profile

This file names the review focus areas and the scratch-copy safety rules of this project. The [review skill](skills/adversarial-review/SKILL.md) tells the reviewer to read it. It is local to this project, and a sync never touches it.

## Focus areas

- SQLite queue transactions and retention deletes.
- The API's isolation from the staging share and from the worker thread.
- Restart recovery and the staging marker.
- Atomic publication under the `NEVER` policy.
- Model residency, and ffmpeg child processes and their cleanup.
- Ownership of resources and of concurrent work.
- Paths, and their resolution inside the staging root.
- Engine-adapter fakes that stand in for real engines, and whether they can pass for the wrong reason.

## Risk appetite

Classify findings against realistic use of this project:

- A finding is Blocking only if realistic use can corrupt data, break a public contract, weaken security or certify the wrong work.
- A finding that needs an unusual environment outside this project's documented assumptions is at most Non-blocking.
- A visible failure that stops clearly and succeeds on a retry after a fix is at most Non-blocking.

## Scratch-copy safety

- A scratch copy does not isolate settings, services or host data. The safety rules of [AGENTS.md](../AGENTS.md#safety) apply to every scratch run.
- A scratch run never loads a real model, uses an accelerator, or reads the staging share, the model weights or the video library.
- A mutant that weakens the network guard removes its protection. Its probes MUST target destinations that reach nothing, as the [network conventions](../tests/README.md#network) describe.
