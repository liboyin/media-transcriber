"""Check that a project's own files meet the requirements of the installed release.

``sync.py --check`` runs these rules after it checks the synced files. Each rule checks one requirement on the
end state of a project's own files, so a project that skipped releases needs no history to find what it lacks.
Each problem names its rule and its fix. A project skips a rule only through the ``conformance`` object of
``agent-workflow.json``, with a reason::

    {"conformance": {"skip": {"todo-sections": "This project keeps its tasks in an issue tracker."}}}

The top-level ``languages`` list of the same file names the project's languages, such as ``["python", "typescript"]``.
Without it, the project counts as Python. ``.agents/languages/`` holds a guide for each language. A top-level key
that no tool reads is a problem too, because a misspelled key would leave its setting at the default.

The rules read only the files that they name, and run no Git command. A file that is a symlink, or lies below
one, counts as missing. Code in Markdown does not count. The gate script runs the sync check as its first
command, after only the preamble of the default script. The
checklist of requirements that need judgment is in ``.agents/README.md``, under "Conform to the release".

The module runs on Python 3.9 or later using only the standard library, on POSIX platforms (Linux and macOS).
"""

from __future__ import annotations

import os
import posixpath
import re
import stat
import sys
from pathlib import Path
from typing import Callable
from urllib.parse import unquote

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
# Write no bytecode beside the tools, as check_docs.py explains (T29).
_WROTE_BYTECODE, sys.dont_write_bytecode = sys.dont_write_bytecode, True
try:
    import check_docs  # noqa: E402
    import common  # noqa: E402
finally:
    sys.dont_write_bytecode = _WROTE_BYTECODE

GATE_SCRIPT = 'scripts/run-gates.sh'
SYNC_CHECK = '.agents/tools/sync.py --check'
TODO_FILE = 'tasks/TODO.md'
TODO_SECTIONS = ('## Open tasks', '## Deferred findings')
AGENTS_FILE = 'AGENTS.md'
WORKFLOW_FILE = 'WORKFLOW.md'
# The preamble of the default script, the only lines allowed before the sync check. Each is a fixed form that
# opens no quote, no here-document and no compound command, so the next line is a command of its own, as Bash
# reads it. The shebang takes no option, such as -n, and the set line is required, so a failed check stops the
# script: no other set line can turn execution or the stop on failure off.
_SHEBANGS = frozenset({'#! /bin/bash', '#!/bin/bash', '#!/usr/bin/env bash'})
_DEFAULT_SET = 'set -euo pipefail'
_DEFAULT_CD = 'CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."'
# The sync check on a line of its own, with an optional comment after it. Only a space or a tab separates the
# comment, as in Bash.
_SYNC_LINE = re.compile(r'(?:\./)?\.agents/tools/sync\.py --check(?:[ \t]+#.*)?')
# Files that name commands and paths for people and builds. Completion records are history, so they are left out.
REFERENCE_FILES = ('AGENTS.md', 'README.md', '.dockerignore', 'Dockerfile')
WORKFLOW_DIRECTORY = '.github/workflows'
# The dev container's files, such as its creation hook, call scripts and set up tools too.
DEVCONTAINER_DIRECTORY = '.devcontainer'
# Every top-level key of the configuration that a tool reads or writes.
CONFIG_KEYS = ('check_docs', 'conformance', 'dispatch', 'languages', 'package', 'sync', 'worktree_gates')
# The languages that a project can list, each with a guide in .agents/languages/.
LANGUAGES = ('python', 'swift', 'typescript')
DEFAULT_LANGUAGES = ('python',)
# A retired path that is a current one in a project of the named language, whose own coverage gate has that name.
CURRENT_IN = {'check-coverage.sh': 'swift'}
# Each retired path, the pattern that finds a mention of it, and where it lives now.
RETIRED_PATHS = (
    ('run-gates.sh at the root', re.compile(r'(?<![\w./-])(?:\./)?run-gates\.sh'), GATE_SCRIPT),
    ('update-dependencies.sh at the root', re.compile(r'(?<![\w./-])(?:\./)?update-dependencies\.sh'),
     'scripts/update-dependencies.sh'),
    ('check-coverage.sh', re.compile(r'check-coverage\.sh'), '.agents/tools/check_coverage.py'),
    ('the tools of an agent-workflow-common checkout', re.compile(r'agent-workflow-common/tools/'),
     '.agents/tools/ in the project'),
    ('a clone of agent-workflow-common',
     re.compile(r'git clone\b.*(?<![\w.-])agent-workflow-common(?:\.git)?(?![\w.-])'),
     'the synced release, so remove the clone'),
)

Rule = Callable[[Path, dict[str, object]], list[str]]


def _text(project: Path, name: str) -> str | None:
    """Return the UTF-8 text of a regular file below ``project``, or None if it is missing or not a regular file.

    A file that is a symlink, or lies below one, counts as missing, so no rule reads outside the project. Line
    endings are kept as written, so a rule sees a carriage return as Bash does.
    """
    path = project / name
    if common.has_symlink_parent(project, name) or path.is_symlink() or not path.is_file():
        return None
    with path.open(encoding='utf-8', errors='replace', newline='') as handle:
        return handle.read()


def gate_script(project: Path, config: dict[str, object]) -> list[str]:
    """Require the one gate command, executable, and running the check of the synced files as its first command.

    A static reading of a shell script cannot tell in general whether a line runs, so the rule asks for the
    form of the default script, which it can decide: the sync check on a line of its own, after only the
    preamble. A project with another form skips the rule with a reason.
    """
    path = project / GATE_SCRIPT
    text = _text(project, GATE_SCRIPT)
    if text is None:
        return [f'{GATE_SCRIPT} is missing; write it from the default script in .agents/README.md']
    problems = []
    if not os.stat(path).st_mode & stat.S_IXUSR:
        problems.append(f'{GATE_SCRIPT} is not executable; run chmod +x {GATE_SCRIPT}')
    if not _SYNC_LINE.fullmatch(_first_command(text) or ''):
        problems.append(f'{GATE_SCRIPT} does not run {SYNC_CHECK} as its first command; make it the first gate, '
                        'on a line of its own after the preamble of the default script, with its shebang and its '
                        f'"{_DEFAULT_SET}" line')
    return problems


def _first_command(text: str) -> str | None:
    """Return the first line of a gate script after the default script's preamble, or None if it has none.

    The preamble is a plain Bash shebang, then comments, blank lines, the default ``set`` line and the default
    ``cd`` line. A script without that shebang, or whose first command comes before the ``set`` line, has none.
    """
    # Bash ends a line only at a newline, so a carriage return or a Unicode line separator stays inside its line, as
    # in a comment. A line with a carriage return at its end matches no line of the preamble, so it fails closed.
    lines = text.split('\n')
    if not lines or lines[0].strip(' \t') not in _SHEBANGS:
        return None
    stops_on_failure = False
    for line in lines[1:]:
        stripped = line.strip(' \t')
        if not stripped or stripped.startswith('#') or stripped == _DEFAULT_CD:
            continue
        if stripped == _DEFAULT_SET:
            stops_on_failure = True
            continue
        return stripped if stops_on_failure else None
    return None


def todo_sections(project: Path, config: dict[str, object]) -> list[str]:
    """Require the two indexes of ``tasks/TODO.md``, the open tasks and the deferred findings, outside code."""
    text = _text(project, TODO_FILE)
    if text is None:
        return [f'{TODO_FILE} is missing; create it from the template of agent-workflow-common']
    headings = {line.rstrip() for _, kind, line in check_docs.classify(text) if kind != 'skip'}
    return [f'{TODO_FILE} lacks the heading "{section}"; add the section, as tasks/README.md describes'
            for section in TODO_SECTIONS if section not in headings]


def agents_link(project: Path, config: dict[str, object]) -> list[str]:
    """Require AGENTS.md to link to WORKFLOW.md, which every agent must read, in a link outside code."""
    text = _text(project, AGENTS_FILE)
    if text is None:
        return [f'{AGENTS_FILE} is missing; create it from the template of agent-workflow-common']
    if not any(_names_workflow(value) for _, kind, value in check_docs.links(text) if kind in ('inline', 'reference')):
        return [f'{AGENTS_FILE} does not link to WORKFLOW.md; add the template\'s first bullet, which tells '
                'every agent to read it']
    return []


def _names_workflow(destination: str) -> bool:
    """Return whether a link destination of AGENTS.md at the root names WORKFLOW.md at the root."""
    value = destination[1:-1] if destination.startswith('<') and destination.endswith('>') else destination
    path = value.partition('#')[0]
    return bool(path) and posixpath.normpath(unquote(path)) == WORKFLOW_FILE


def _directory_files(project: Path, directory: str, suffixes: tuple[str, ...] | None) -> list[str]:
    """Return the names of the files directly in ``directory`` that end in one of ``suffixes``, or all if None.

    A directory that is a symlink, or lies below one, counts as missing, so no rule reads outside the project.
    An environment file, such as ``.env``, ``.env.local`` or ``dev.env``, is never listed, because it can hold
    secrets that no agent may read.
    """
    path = project / directory
    if not path.is_dir() or path.is_symlink() or common.has_symlink_parent(project, directory):
        return []
    return sorted(f'{directory}/{entry.name}' for entry in path.iterdir()
                  if not _is_environment_file(entry.name) and (suffixes is None or entry.suffix in suffixes))


def _is_environment_file(name: str) -> bool:
    """Return whether ``name`` is an environment file: ``.env``, ``.env.<anything>`` or ``<anything>.env``."""
    return name.startswith('.env.') or name.endswith('.env')


def languages(config: dict[str, object]) -> tuple[tuple[str, ...], list[str]]:
    """Return the project's languages, and a problem if the configured list is invalid.

    An invalid list counts as the default, so it relaxes no rule.
    """
    value = config.get('languages', list(DEFAULT_LANGUAGES))
    if isinstance(value, list) and value and all(value.count(item) == 1 and item in LANGUAGES for item in value):
        return tuple(value), []
    return DEFAULT_LANGUAGES, [f'agent-workflow.json: languages must list one or more of {", ".join(LANGUAGES)}, each '
                               'once']


def unknown_keys(config: dict[str, object]) -> list[str]:
    """Return a problem for each top-level key that no tool reads, such as a misspelled one."""
    return [f'agent-workflow.json: unknown key {key!r}; the keys are {", ".join(CONFIG_KEYS)}'
            for key in sorted(set(config) - set(CONFIG_KEYS))]


def retired_paths(project: Path, config: dict[str, object]) -> list[str]:
    """Report each mention of a retired path in the files that name commands and paths."""
    used, _ = languages(config)
    retired = [entry for entry in RETIRED_PATHS if CURRENT_IN.get(entry[0]) not in used]
    names = list(REFERENCE_FILES)
    names += _directory_files(project, WORKFLOW_DIRECTORY, ('.yml', '.yaml'))
    names += _directory_files(project, DEVCONTAINER_DIRECTORY, None)
    problems = []
    for name in names:
        text = _text(project, name)
        if text is None:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for what, pattern, now in retired:
                if pattern.search(line):
                    problems.append(f'{name}:{number} names {what}; it is {now} now')
    return problems


RULES: dict[str, Rule] = {
    'gate-script': gate_script,
    'todo-sections': todo_sections,
    'agents-link': agents_link,
    'retired-paths': retired_paths,
}


def skipped(config: dict[str, object]) -> tuple[dict[str, str], list[str]]:
    """Return the rules that the configuration skips, with their reasons, and a problem for each invalid entry."""
    table = config.get('conformance', {})
    if not isinstance(table, dict) or set(table) - {'skip'}:
        return {}, ['agent-workflow.json: conformance must be an object with only a skip object']
    skip = table.get('skip', {})
    if not isinstance(skip, dict):
        return {}, ['agent-workflow.json: conformance.skip must map each rule to its reason']
    valid: dict[str, str] = {}
    problems = []
    for rule, reason in skip.items():
        if rule not in RULES:
            problems.append(f'agent-workflow.json: conformance.skip names {rule!r}, which is no rule; '
                            f'the rules are {", ".join(RULES)}')
        elif not isinstance(reason, str) or not reason.strip():
            problems.append(f'agent-workflow.json: conformance.skip gives {rule} no reason; state why it is skipped')
        else:
            valid[rule] = reason
    return valid, problems


def check(project: Path, config: dict[str, object]) -> list[str]:
    """Return a problem for each invalid setting, and for each rule that the project fails, with the rule's name."""
    skip, problems = skipped(config)
    problems += languages(config)[1] + unknown_keys(config)
    for name, rule in RULES.items():
        if name not in skip:
            problems += [f'{name}: {problem}' for problem in rule(project, config)]
    return problems
