#!/usr/bin/env python3
"""Dispatch the adversarial reviewer through the Codex CLI, or continue a recorded one.

The target is a reviewer worktree that ``worktree_gates.py prepare`` made. Before anything is sent, the
tool runs ``worktree_gates.py verify`` on it. The configuration, the prompt's paths and the reviewer's working
directory all use the root that it prints, and the prompt names the base and the tip of the record. A follow-up
needs a worktree that ``prepare --previous`` made, and its delta is the diff from the previous tip that the
record holds to the new tip.

``worktree_gates.py start`` runs immediately before the CLI. Standard input is closed, because the CLI
otherwise waits for more prompt text. The raw event stream goes to ``--log``, and the session ID and the
reviewer's report are printed. A missing CLI or login stops the dispatch before anything is sent. A task group
passes ``--boundary`` once for each task.

After the report, ``worktree_gates.py verify`` runs again. The root, the base and the tip that it prints must
equal those of the prompt. Otherwise the report belongs to no verified candidate, and the tool says so and exits
1. The tool never reads the verdict and never marks the worktree as reviewed. It prints the ``finish`` command
of the worktree on a ``FINISH`` line. The main agent reads the verdict, and runs that command only after a
verdict that assesses the candidate.

``--dry-run`` prints the prompt that a dispatch would send, and nothing else. It runs
``worktree_gates.py verify --unfinished`` and reads the configuration, so it also refuses a finished worktree,
but it never runs ``start`` or any command of the Codex CLI, so it marks nothing and leaves the login unchecked.
A project can check its configuration and the review range with it before it decides to let the CLI run without
its sandbox, on the host or in a dev container.

Configuration: the ``dispatch`` object of ``agent-workflow.json`` at the root of the reviewer worktree. Every
value is a string.

    {"dispatch": {
        "model": "gpt-6.2-sol",
        "effort": "high",
        "skill": ".agents/skills/adversarial-review/SKILL.md",
        "safety": "Never contact the live service."
    }}

``model`` and ``effort`` name the reviewer's model and reasoning effort. They are required, because the
configuration owns the default. ``--model`` and ``--effort`` replace them for one run, when the user selects
another reviewer. Each run reads the configuration again, so repeat them for each follow-up of that review. The
``REVIEWER`` line prints the values that the run used. ``skill`` is the path of the review skill, and the
example shows its default. ``safety`` is a project rule that the first prompt states, and its default
is none.

The tool needs Python 3.9 or later, Git and a Codex CLI whose ``codex exec`` has ``--effort``. It uses only the
standard library.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
# Write no bytecode beside the tools: a reviewer worktree that held .agents/tools/__pycache__ would
# hold an ignored file, which worktree_gates.py refuses to remove (T29). Only this import is affected.
_WROTE_BYTECODE, sys.dont_write_bytecode = sys.dont_write_bytecode, True
try:
    import common  # noqa: E402
finally:
    sys.dont_write_bytecode = _WROTE_BYTECODE

CONFIG_FILE = common.CONFIG_FILE
# The installed copy beside this tool: both are synced to the same place in every project.
WORKTREE_GATES = Path(__file__).resolve().parents[1] / 'skills/adversarial-review/references/worktree_gates.py'
_RULES = (
    'The repository is read-only for you; run anything that needs writable state in a disposable scratch copy '
    "under the skill's rules."
)
_NO_RERUN = (
    'Do not rerun passing gates or hash-matched mutation evidence unless investigating a specific failure hypothesis.'
)

_NOT_ACCEPTED = (
    'The report is not a verdict on the prepared candidate. Do not accept it: prepare a new reviewer worktree and '
    'dispatch again.'
)


_BLOCKED = (
    'This blocks the review. Report it to the user and ask for direction. Do not install a plugin, do not use '
    'another reviewer or model, and do not claim a verdict.'
)


@dataclass(frozen=True)
class Config:
    """The settings of one target.

    Attributes:
        model: The reviewer's model.
        effort: The reviewer's reasoning effort.
        skill: The path of the review skill, relative to the target.
        safety: A project rule that every prompt for a first assessment states, or an empty string.
    """

    model: str
    effort: str
    skill: str = '.agents/skills/adversarial-review/SKILL.md'
    safety: str = ''


def load_config(target: Path) -> Config:
    """Return the settings in the target's configuration file.

    The other objects of the file belong to other tools, and they are not read.

    Raises:
        ValueError: If the file is missing or is not valid JSON, a key is unknown or is not a string, or the
            model or the effort is missing or blank.
    """
    path = target / CONFIG_FILE
    if not path.is_file():
        raise ValueError(f'{CONFIG_FILE} is missing; its dispatch object names the reviewer\'s model and effort')
    document = common.load_json_object(path)
    table = document.get('dispatch', {})
    if not isinstance(table, dict):
        raise ValueError(f'{CONFIG_FILE}: the file or dispatch is not an object')
    known = {field.name for field in dataclasses.fields(Config)}
    for key, value in table.items():
        if key not in known:
            raise ValueError(f'{CONFIG_FILE}: unknown key dispatch.{key}')
        if not isinstance(value, str):
            raise ValueError(f'{CONFIG_FILE}: dispatch.{key} is not a string')
    missing = [key for key in ('model', 'effort') if not table.get(key, '').strip()]
    if missing:
        raise ValueError(f'{CONFIG_FILE}: dispatch.{" and dispatch.".join(missing)} must name the reviewer')
    return Config(**table)


def login_problem() -> str | None:
    """Return why the Codex CLI cannot be used, or None when it is installed and logged in."""
    try:
        done = subprocess.run(['codex', 'login', 'status'], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    except OSError as error:
        return f'the codex command cannot run ({error.strerror})'
    if done.returncode != 0:
        return f'codex login status exited with {done.returncode}: {(done.stdout + done.stderr).strip()}'
    return None


def worktree_gates(command: str, target: Path, *arguments: str) -> dict[str, str]:
    """Run ``worktree_gates.py`` ``verify`` or ``start`` on the target and return the printed fields.

    The fields are ``ROOT``, ``BASE``, ``TIP`` and, for a follow-up, ``PREVIOUS``.

    Raises:
        ValueError: If the target is not a prepared reviewer worktree, or it changed after the preparation.
    """
    done = subprocess.run(
        [sys.executable, str(WORKTREE_GATES), command, str(target), *arguments], stdin=subprocess.DEVNULL,
        capture_output=True, text=True, check=False,
    )
    if done.returncode != 0:
        raise ValueError(done.stderr.strip() or f'worktree_gates.py {command} exited with {done.returncode}')
    return dict(line.split(' ', 1) for line in done.stdout.splitlines())


def first_prompt(
    target: Path, base: str, tip: str, boundaries: list[str], record: str, purpose: str, scope: str,
    config: Config,
) -> str:
    """Return the prompt for a first assessment, supplying only what the review skill allows.

    A task group has one accepted boundary for each task, and the prompt names them all.
    """
    label = 'Accepted boundary' if len(boundaries) == 1 else 'Accepted boundaries'
    accepted = ', '.join(boundaries)
    rules = f'{_RULES} {config.safety}'.rstrip()
    identity = (
        'Your CLI cannot observe its own model or effort; the dispatch arguments are '
        f"{config.model} and {config.effort}. Return the skill's report as your final message."
    )
    return (
        f'Read {target / config.skill} and perform step 3 (Investigate and report) as the independent reviewer. '
        f'{rules}\n\n'
        f'Repository: the reviewer worktree {target}, a fresh checkout of the tip.\n'
        f'Candidate: the commits from base {base} to tip {tip}, the diff of git diff {base} {tip}.\n'
        f'In-scope paths: {scope}.\nPurpose: {purpose}\n{label}: {accepted}\n'
        f'Working record with the gate results and mutation evidence: {record}\n'
        f'{_NO_RERUN}\n\n{identity}'
    )


def follow_up_prompt(target: Path, base: str, tip: str, previous: str, record: str, delta: str) -> str:
    """Return the prompt for a follow-up on a recorded reviewer's assessment of the tip ``previous``."""
    return (
        f'Follow-up on the same rules. The candidate is now the commits from base {base} to tip {tip}, in the '
        f'reviewer worktree {target}. The delta since your last assessment is the diff of git diff {previous} {tip}: '
        f'{delta}\nEvidence: {record}\n'
        f'Assess the delta and your earlier findings, and return an updated report and verdict. {_NO_RERUN}'
    )


def codex_command(prompt: str, session: str | None, config: Config) -> list[str]:
    """Return the Codex CLI command for a first assessment, or for resuming ``session``."""
    options = [
        '--dangerously-bypass-approvals-and-sandbox', '--model', config.model,
        '--effort', config.effort, '--json',
    ]
    if session is None:
        return ['codex', 'exec', *options, prompt]
    return ['codex', 'exec', 'resume', *options, session, prompt]


def parse_events(lines: list[str]) -> tuple[str | None, str | None]:
    """Return the session ID and the last agent message from the CLI's JSON event lines."""
    session = report = None
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get('type') == 'thread.started':
            session = event.get('thread_id')
        item = event.get('item') or {}
        if item.get('type') == 'agent_message':
            report = item.get('text')
    return session, report


def main(argv: list[str] | None = None) -> int:
    """Dispatch the reviewer and print its session ID and report.

    Args:
        argv: CLI arguments, defaulting to the process arguments.

    Returns:
        The CLI's exit status. One if it succeeded without a report, or if the reviewer worktree failed its check
        after the report. Two if the reviewer worktree is invalid, changed or finished, a follow-up's worktree holds no
        previous tip, the CLI is missing or not logged in, or the configuration is invalid. Zero after ``--dry-run``
        has printed the prompt.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        '--target', type=Path, default=Path.cwd(), help='the reviewer worktree that worktree_gates.py prepare made',
    )
    parser.add_argument('--record', required=True, help='the working record holding the evidence')
    parser.add_argument('--log', type=Path, help="where to write the CLI's raw events; required without --dry-run")
    parser.add_argument(
        '--boundary', action='append', default=[],
        help="an accepted boundary; required for a first assessment; repeat it for each task of a group",
    )
    parser.add_argument('--purpose', help='the purpose in a few sentences; required for a first assessment')
    parser.add_argument('--model', help="the reviewer's model for this run; default: dispatch.model")
    parser.add_argument('--effort', help="the reviewer's reasoning effort for this run; default: dispatch.effort")
    parser.add_argument('--scope', help='the in-scope paths; default: every path that the range changes')
    parser.add_argument(
        '--resume', metavar='SESSION',
        help='continue this recorded reviewer, on a worktree that worktree_gates.py prepare --previous made',
    )
    parser.add_argument('--delta', help='what changed; required with --resume')
    parser.add_argument(
        '--dry-run', action='store_true',
        help='print the prompt and stop; run neither worktree_gates.py start nor the Codex CLI',
    )
    args = parser.parse_args(argv)
    # The arguments are checked first, so that a wrong command line never reaches the CLI.
    if args.resume:
        if not args.delta:
            parser.error('--resume needs --delta')
        if args.boundary or args.purpose or args.scope is not None:
            parser.error('--resume takes no --boundary, --purpose or --scope')
    else:
        if args.delta:
            parser.error('--delta needs --resume')
        if not (args.boundary and args.purpose):
            parser.error('a first assessment needs --boundary and --purpose')
    selected = {key: value for key, value in (('model', args.model), ('effort', args.effort)) if value is not None}
    for key, value in selected.items():
        if not value.strip():
            parser.error(f'--{key} must not be blank')
    if not args.dry_run and args.log is None:
        parser.error('a dispatch needs --log')
    target = args.target.resolve()
    try:
        review = worktree_gates('verify', target, '--unfinished')
        if args.resume and 'PREVIOUS' not in review:
            raise ValueError(
                f'{review["ROOT"]} holds no previous tip; prepare the follow-up with worktree_gates.py prepare '
                '--previous and the reviewer worktree of the previous assessment',
            )
        root = Path(review['ROOT'])
        config = dataclasses.replace(load_config(root), **selected)
    except ValueError as error:
        print(f'dispatch: {error}', file=sys.stderr)
        return 2
    base, tip = review['BASE'], review['TIP']
    if args.resume:
        prompt = follow_up_prompt(root, base, tip, review['PREVIOUS'], args.record, args.delta)
    else:
        scope = 'every path that the range changes' if args.scope is None else args.scope
        prompt = first_prompt(root, base, tip, args.boundary, args.record, args.purpose, scope, config)
    # The dry run stops before anything that runs the CLI or marks the worktree.
    if args.dry_run:
        print(prompt)
        return 0
    problem = login_problem()
    if problem is not None:
        print(f'dispatch: {problem}. {_BLOCKED}', file=sys.stderr)
        return 2
    try:
        worktree_gates('start', target)
    except ValueError as error:
        print(f'dispatch: {error}', file=sys.stderr)
        return 2
    with args.log.open('w', encoding='utf-8') as log:
        status = subprocess.run(
            codex_command(prompt, args.resume, config), cwd=root, stdin=subprocess.DEVNULL, stdout=log,
        ).returncode
    session, report = parse_events(args.log.read_text(encoding='utf-8').splitlines())
    print(f'REVIEWER {config.model} {config.effort}')
    print(f'SESSION {session}')
    print(report)
    if status != 0:
        return status
    if report is None:
        print('dispatch: the reviewer returned no report', file=sys.stderr)
        return 1
    try:
        after = worktree_gates('verify', target, '--unfinished')
        if after != review:
            raise ValueError(
                f'the reviewer worktree holds the candidate from {after["BASE"]} to {after["TIP"]} at '
                f'{after["ROOT"]}, not the one from {base} to {tip} at {review["ROOT"]} that the reviewer was given',
            )
    except ValueError as error:
        print(f'dispatch: {error}. {_NOT_ACCEPTED}', file=sys.stderr)
        return 1
    finish = [
        sys.executable, str(WORKTREE_GATES), 'finish', str(target), '--root', review['ROOT'], '--base', base,
        '--tip', tip,
    ]
    print(f'FINISH {" ".join(shlex.quote(part) for part in finish)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
