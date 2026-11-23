#!/usr/bin/env python3
r"""Run tests, with or without mutants, against an isolated scratch copy of the repository's candidate.

Every scratch run of the review goes through this tool. Give it a mutants file to run mutants, or
``--tests`` to run tests against the unmutated copy. ``--add SOURCE=PATH`` puts a probe file, such as
a new test, into the copy, so that a probe never needs a write to the repository.

A mutants file is a Python file defining ``MUTANTS``, a list of tuples:
``(name, invariant, root-relative path, old text, new text, [pytest arguments])``. The old and new
text match the file's bytes literally, line endings included, so a multiline snippet for a CRLF file
spells each line ending as ``\r\n``. Each mutant's
pytest arguments are the narrowest tests that observe its invariant, run in a fresh process with
every path, the home directory and the temporary directory inside the copy. The copy holds the
tracked files and only the untracked files named with ``--untracked``. A plugin outside the copy
checks that application modules came from the copy and none from the original repository, records
why each test failed and lists live threads.

A mutant counts as killed only if tests failed through their assertions rather than through broken
code, none errored, and provenance was verified. Any other failing run is INVALID, and the evidence
says why and what to change.
"""

import argparse
import contextlib
import hashlib
import importlib.util
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

_PLUGIN_NAME = 'review_provenance'
_PROVENANCE_MARK = 'ACTUAL_IMPORT_PROVENANCE'
_DETAIL_MARK = 'FAILURE_DETAIL '
# Results come from pytest's reports through the plugin, never from its output: captured logs and prints can
# contain any line, including one that looks like `ERROR tests/x.py::t`.
_RESULT_MARK = 'TEST_RESULT '
# Fixed so that a run can be reproduced from its evidence.
_RANDOM_SEED = 20261108
_PLUGIN = '''"""Verify that no module came from the original repository, and record why each test failed."""
import os
import sys
import threading
from pathlib import Path

import pytest

_DETAILS = []
_RESULTS = []


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Record why each test failed, marking broken code as non-behavioral."""
    outcome = yield
    report = outcome.get_result()
    if report.failed and call.excinfo is not None:
        broken = isinstance(call.excinfo.value, (SyntaxError, ImportError, NameError))
        kind = 'NON_BEHAVIORAL' if broken else 'BEHAVIORAL'
        _DETAILS.append(f'{kind} {item.nodeid}: {call.excinfo.exconly()[:300]!r}')


def pytest_runtest_logreport(report):
    """Record each failed phase as FAILED (the test body) or ERROR (setup or teardown).

    This hook sees each report as pytest logs it, after every makereport wrapper, including a project's own,
    has had its say on the outcome.
    """
    if report.failed:
        _RESULTS.append(f'{"FAILED" if report.when == "call" else "ERROR"} {report.nodeid}')


def pytest_collectreport(report):
    """Record a collection failure as ERROR."""
    if report.failed:
        _RESULTS.append(f'ERROR {report.nodeid}')


def pytest_sessionfinish(session, exitstatus):
    """Fail the run if a module escaped the copy; write this run's own evidence file otherwise.

    A file, not stdout: a nested pytest's output can appear in a failure report after this one's.
    """
    root = Path(os.environ['MUTATE_SCRATCH']).resolve()
    repo = Path(os.environ['MUTATE_REPO']).resolve()
    modules = list(sys.modules.items())
    files = {name: Path(module.__file__).resolve() for name, module in modules if getattr(module, '__file__', None)}
    application = {name: file for name, file in files.items() if name.split('.')[0] == 'media_transcriber'}
    escaped = [str(file) for file in files.values() if file.is_relative_to(repo)]
    escaped += [str(file) for file in application.values() if not file.is_relative_to(root)]
    if escaped:
        raise pytest.UsageError(f'Import escaped scratch: {escaped}')
    alive = [thread.name for thread in threading.enumerate() if thread is not threading.main_thread()]
    copied = sum(file.is_relative_to(root) for file in files.values())
    lines = [*(f'TEST_RESULT {result}' for result in _RESULTS), *(f'FAILURE_DETAIL {detail}' for detail in _DETAILS)]
    lines.append(f'ACTUAL_IMPORT_PROVENANCE scratch={root} modules={copied} threads={alive}')
    Path(os.environ['MUTATE_REPORT']).write_text('\\n'.join(lines) + '\\n', encoding='utf-8')
'''


@dataclass(frozen=True)
class Mutant:
    """One mutation and the tests that observe it."""

    name: str
    invariant: str
    path: str
    old: str
    new: str
    tests: list[str]


@dataclass(frozen=True)
class Run:
    """What one pytest process reported; ``exit_code`` is None when it timed out."""

    exit_code: int | None
    summary: str
    provenance: str | None
    failed: tuple[str, ...]
    details: tuple[str, ...] = ()


@dataclass(frozen=True)
class Scratch:
    """An owned copy of the candidate, the directories its test runs use, and its evidence header."""

    tree: Path
    owned: Path
    plugin: Path
    repo: Path
    identity: str


def _listed(repo: Path, *options: str) -> set[str]:
    """Return the paths ``git ls-files`` lists with the given options."""
    output = subprocess.run(['git', 'ls-files', '-z', *options], cwd=repo, check=True, capture_output=True).stdout
    return {raw.decode() for raw in output.split(b'\0') if raw}


def candidate_files(repo: Path, untracked: frozenset[str]) -> list[str]:
    """Return the tracked paths that exist, plus the explicitly named untracked ones.

    Raises:
        ValueError: If a named path is ignored or absent, which must never be copied.
    """
    tracked = _listed(repo, '--cached')
    unknown = untracked - tracked - _listed(repo, '--others', '--exclude-standard')
    if unknown:
        raise ValueError(f'Not untracked, non-ignored files: {sorted(unknown)}')
    return [name for name in sorted(tracked | untracked) if (repo / name).is_symlink() or (repo / name).is_file()]


def copy_candidate(repo: Path, tree: Path, names: list[str]) -> None:
    """Copy the named files into ``tree``, keeping modes and recreating repository-relative symlinks.

    ``follow_symlinks=False`` protects only the final path component, so symlinked parents are refused.
    Each copied link is checked again in the copy, once every file is in place: a relative link with
    more ``..`` components than its depth stops at ``/`` in the repository but not in the deeper copy,
    so it could resolve inside the repository and still lead from the copy back to the original.

    Raises:
        ValueError: If a path lies below a symlink, or a symlink is absolute or leaves the repository
            or the copy; the copy could not contain either.
    """
    for name in names:
        if any((repo / parent).is_symlink() for parent in PurePosixPath(name).parents):
            raise ValueError(f'{name} lies below a symlink')
        source = repo / name
        if source.is_symlink() and (source.readlink().is_absolute() or not source.resolve().is_relative_to(repo)):
            raise ValueError(f'{name} is a symlink out of the repository')
        target = tree / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target, follow_symlinks=False)
    root = tree.resolve()
    for name in names:
        if (tree / name).is_symlink() and not (tree / name).resolve().is_relative_to(root):
            raise ValueError(f'{name} is a symlink out of the copy')


def mutation_target(tree: Path, name: str) -> Path:
    """Return the file in the copy that a mutant of ``name`` changes.

    Raises:
        ValueError: If the path is absolute, climbs out of the copy, lies below a symlink or is a
            symlink, so that a mutant could read or write a file outside the copy.
    """
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError(f'{name} is not a relative path inside the copy')
    if any((tree / parent).is_symlink() for parent in path.parents) or (tree / name).is_symlink():
        raise ValueError(f'{name} is or lies below a symlink in the copy')
    return tree / name


def _target_state(file: Path) -> tuple[str, int] | None:
    """Return a mutation target's text, with its line endings untranslated, and mode, or None if it is no longer a file.

    ``newline=''`` here and in ``replace_text`` keeps CRLF endings, so a mutant changes only its own text.
    """
    if not file.is_file():
        return None
    with file.open(encoding='utf-8', newline='') as handle:
        return handle.read(), stat.S_IMODE(file.stat().st_mode)


def replace_text(tree: Path, name: str, text: str, mode: int) -> None:
    """Replace a file in the copy with a new file holding ``text`` and ``mode``, never writing through it.

    A test may have replaced the file with a symlink or a hard link to a file outside the copy, so the
    text goes to a new file in the same directory, which then replaces the path atomically. The old
    inode, wherever else it is linked, keeps its content.

    Raises:
        ValueError: If a parent is a symlink, so that the path no longer leads into the copy.
    """
    if any((tree / parent).is_symlink() for parent in PurePosixPath(name).parents):
        raise ValueError(f'{name}: a parent became a symlink during the run, so the copy cannot be restored')
    target = tree / name
    descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix='.mutate-')
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='') as handle:
            handle.write(text)
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def parse_additions(values: list[str]) -> list[tuple[Path, str]]:
    """Return each ``SOURCE=PATH`` value as a source file and a root-relative path in the copy.

    The value is split at its first ``=``.

    Raises:
        ValueError: If a value is malformed, the source is not a regular file, or the path could
            leave the copy.
    """
    additions = []
    for value in values:
        source, _, name = value.partition('=')
        path = PurePosixPath(name)
        if not source or not name or path.is_absolute() or '..' in path.parts:
            raise ValueError(f'{value}: expected SOURCE=PATH with a relative path inside the copy')
        if Path(source).is_symlink() or not Path(source).is_file():
            raise ValueError(f'{source} is not a regular file')
        additions.append((Path(source), name))
    return additions


def add_file(tree: Path, source: Path, name: str) -> str:
    """Copy ``source`` to ``name`` in the copy, replacing a file there; return its evidence line.

    Raises:
        ValueError: If the path lies below a symlink, which could lead out of the copy.
    """
    if any((tree / parent).is_symlink() for parent in PurePosixPath(name).parents):
        raise ValueError(f'{name} lies below a symlink')
    target = tree / name
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        target.unlink()
    shutil.copy2(source, target)
    return f'ADDED {name} sha256={hashlib.sha256(target.read_bytes()).hexdigest()}'


def candidate_digest(tree: Path, names: list[str]) -> str:
    """Return a SHA-256 of the copy's paths, kinds, modes and contents, which identifies the tested candidate.

    Each field is prefixed with its length, so no two different candidates share an encoding.
    """
    digest = hashlib.sha256()
    for name in names:
        path = tree / name
        if path.is_symlink():
            kind, content = b'link', os.fsencode(path.readlink())
        else:
            kind, content = b'file %o' % stat.S_IMODE(path.stat().st_mode), path.read_bytes()
        for field in (os.fsencode(name), kind, content):
            digest.update(b'%d:' % len(field) + field)
    return digest.hexdigest()


def load_mutants(path: Path) -> list[Mutant]:
    """Load ``MUTANTS`` from a mutants file.

    Raises:
        ValueError: If the file cannot be loaded as a module.
    """
    spec = importlib.util.spec_from_file_location('review_mutants', path)
    if spec is None or spec.loader is None:
        raise ValueError(f'Cannot load mutants from {path}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return [Mutant(*entry) for entry in module.MUTANTS]


def run_tests(tree: Path, owned: Path, plugin: Path, repo: Path, tests: list[str], timeout: float) -> Run:
    """Run pytest in a fresh process whose environment is built from scratch rather than inherited."""
    report = owned / 'report.txt'
    report.unlink(missing_ok=True)
    env = {
        'PATH': os.environ['PATH'], 'HOME': str(owned), 'TMPDIR': str(owned), 'LC_ALL': 'C.UTF-8',
        'PYTHONPATH': os.pathsep.join((str(tree), str(plugin))), 'PYTHONDONTWRITEBYTECODE': '1',
        'MUTATE_SCRATCH': str(tree), 'MUTATE_REPO': str(repo), 'MUTATE_REPORT': str(report),
    }
    # --no-cov: the repository's coverage threshold applies to the whole suite, not to a selection.
    command = [
        sys.executable, '-m', 'pytest', *tests, '--no-cov', '-q', '-p', 'no:cacheprovider', '-p', _PLUGIN_NAME,
        f'--randomly-seed={_RANDOM_SEED}', f'--basetemp={owned / "pytest"}',
    ]
    try:
        done = subprocess.run(
            command, cwd=tree, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return Run(None, f'timed out after {timeout:g} s', None, ())
    lines = (done.stdout + done.stderr).splitlines()
    outcomes = [line for line in lines if re.search(r'\d+ (passed|failed|errors?)\b', line)]
    evidence = report.read_text(encoding='utf-8').splitlines() if report.exists() else []
    marks = [line for line in evidence if line.startswith(_PROVENANCE_MARK)]
    return Run(
        done.returncode, outcomes[-1] if outcomes else '\n'.join(lines[-3:]), marks[-1] if marks else None,
        tuple(line[len(_RESULT_MARK):] for line in evidence if line.startswith(_RESULT_MARK)),
        tuple(line[len(_DETAIL_MARK):] for line in evidence if line.startswith(_DETAIL_MARK)),
    )


def verdict(run: Run) -> str:
    """Return KILLED, SURVIVED or INVALID; a run without verified provenance is never evidence."""
    if run.provenance is None:
        return 'INVALID'
    if run.exit_code == 0:
        return 'SURVIVED'
    errored = any(line.startswith('ERROR') for line in run.failed)
    broken = any(line.startswith('NON_BEHAVIORAL') for line in run.details)
    return 'KILLED' if run.exit_code == 1 and run.failed and run.details and not errored and not broken else 'INVALID'


def advice(run: Run) -> str:
    """Return why a run is not evidence and what to change; the first reason that applies wins."""
    if run.exit_code is None:
        return (
            'the run timed out. Select only the narrowest tests that observe the invariant: a mutant that removes '
            'a wake-up, a cap or a stop signal can make every other test wait.'
        )
    if run.provenance is None:
        return (
            'provenance was not verified: an import escaped the copy, or pytest ended before it reported. Correct '
            'the containment or the test selection. Do not repeat the run unchanged.'
        )
    if run.exit_code != 1:
        return f'pytest exited with status {run.exit_code} and ran no failing test. Check the test selection.'
    if any(line.startswith('ERROR') for line in run.failed):
        return (
            'a test errored. If a fixture teardown error accompanies a genuine assertion failure, restructure the '
            'test so that the assertion is its only failure, for example by consuming the state in a finally. '
            'Then run a new baseline and the affected mutants. Do not reclassify this run by hand.'
        )
    if any(line.startswith('NON_BEHAVIORAL') for line in run.details):
        return 'the failure came from broken code, not from behavior. Change the mutant so that the code still runs.'
    return 'no failure reason was recorded for a failing test. Inspect the run by hand before you rely on it.'


@contextlib.contextmanager
def scratch_copy(repo: Path, untracked: frozenset[str], additions: list[tuple[Path, str]]) -> Iterator[Scratch]:
    """Yield an owned copy of the candidate with the additions applied; delete it on exit.

    Raises:
        ValueError: If a path cannot be copied safely.
    """
    with tempfile.TemporaryDirectory(prefix='mutate-') as owned_root:
        root = Path(owned_root).resolve()
        tree, owned, plugin = root / 'tree', root / 'owned', root / 'plugin'
        for directory in (tree, owned, plugin):
            directory.mkdir()
        (plugin / f'{_PLUGIN_NAME}.py').write_text(_PLUGIN, encoding='utf-8')
        names = candidate_files(repo, untracked)
        copy_candidate(repo, tree, names)
        lines = [f'CANDIDATE sha256={candidate_digest(tree, names)} files={len(names)} randomly-seed={_RANDOM_SEED}']
        lines += [add_file(tree, source, name) for source, name in additions]
        yield Scratch(tree, owned, plugin, repo, '\n'.join(lines) + '\n')


def run_focused(
    tests: list[str], repo: Path, untracked: frozenset[str], additions: list[tuple[Path, str]], evidence: Path,
    timeout: float,
) -> int:
    """Run tests against the unmutated copy and write the evidence.

    Returns:
        Zero when the tests passed, one when a test failed, two when the run is not evidence.
    """
    with scratch_copy(repo, untracked, additions) as scratch:
        run = run_tests(scratch.tree, scratch.owned, scratch.plugin, scratch.repo, tests, timeout)
        valid = run.provenance is not None and run.exit_code in (0, 1)
        lines = [f'FOCUSED {tests} exit={run.exit_code} {run.summary}', f'{run.provenance}', *run.failed[:8]]
        lines += [*run.details[:8], *([] if valid else [f'advice: {advice(run)}'])]
        report = '\n  '.join(lines)
        evidence.write_text(f'{scratch.identity}{report}\n', encoding='utf-8')
    print(report, flush=True)
    return run.exit_code if valid and run.exit_code is not None else 2


def run_mutants(
    mutants: list[Mutant], repo: Path, untracked: frozenset[str], additions: list[tuple[Path, str]], evidence: Path,
    timeout: float,
) -> int:
    """Run every mutant in one owned copy, restoring it after each; return how many were not killed.

    Evidence is appended as each mutant finishes, so an interrupted batch keeps what it produced.

    Raises:
        ValueError: If a mutant's target is not a regular file or its old text does not occur exactly once,
            the baseline fails, or a test changed a target's text or mode, so that the next mutant would
            not apply to the candidate.
    """
    with scratch_copy(repo, untracked, additions) as scratch:
        tree = scratch.tree
        candidate: dict[str, tuple[str, int]] = {}
        for mutant in mutants:
            state = _target_state(mutation_target(tree, mutant.path))
            if state is None:
                raise ValueError(f'{mutant.name}: {mutant.path} is not a regular file in the copy')
            candidate[mutant.path] = state
            count = state[0].count(mutant.old)
            if count != 1:
                raise ValueError(f'{mutant.name}: the old text occurs {count} times in {mutant.path}')
        selected = sorted({test for mutant in mutants for test in mutant.tests})
        baseline = run_tests(tree, scratch.owned, scratch.plugin, repo, selected, timeout)
        if baseline.exit_code != 0 or baseline.provenance is None:
            fails = baseline.exit_code == 1 and baseline.provenance is not None
            remedy = 'a selected test fails with no mutant. Correct the candidate or the selection.' if fails else (
                advice(baseline)
            )
            raise ValueError(
                f'Baseline did not pass cleanly: {baseline.summary}; {baseline.failed}. advice: {remedy}',
            )
        evidence.write_text(
            f'{scratch.identity}BASELINE {selected}: {baseline.summary}\n  {baseline.provenance}\n', encoding='utf-8',
        )
        not_killed = 0
        for mutant in mutants:
            original, mode = candidate[mutant.path]
            # A test may have rewritten the target in an earlier run; the mutant could then miss its old text
            # and a failure caused by the rewrite would count as a kill of a mutant that was never applied.
            if _target_state(mutation_target(tree, mutant.path)) != (original, mode):
                raise ValueError(
                    f'{mutant.name}: a test changed {mutant.path} in the copy, so the mutant would not apply to '
                    'the candidate. Make the selected tests leave the copy unchanged.',
                )
            replace_text(tree, mutant.path, original.replace(mutant.old, mutant.new), mode)
            try:
                run = run_tests(tree, scratch.owned, scratch.plugin, repo, mutant.tests, timeout)
            finally:
                replace_text(tree, mutant.path, original, mode)
            result = verdict(run)
            not_killed += result != 'KILLED'
            report = '\n  '.join((
                f'{mutant.name} [{result}] {mutant.invariant}',
                f'mutant: {mutant.path}: {mutant.old!r} -> {mutant.new!r}',
                f'tests: {mutant.tests} exit={run.exit_code} {run.summary}', f'{run.provenance}', *run.failed[:8],
                *run.details[:8], *([f'advice: {advice(run)}'] if result == 'INVALID' else []),
            ))
            with evidence.open('a', encoding='utf-8') as handle:
                handle.write(report + '\n')
            print(report, flush=True)
    return not_killed


def main(argv: list[str] | None = None) -> int:
    """Run a mutants file, or the tests named with ``--tests``.

    Args:
        argv: CLI arguments, defaulting to the process arguments.

    Returns:
        Zero when every mutant was killed or the tests passed, one when a mutant was not killed or a
        test failed, two when the run could not be made or is not evidence.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('mutants', type=Path, nargs='?', help='the mutants file; omit it with --tests')
    parser.add_argument('--tests', action='append', default=[], help='a test to run with no mutant; repeatable')
    parser.add_argument(
        '--add', action='append', default=[], metavar='SOURCE=PATH',
        help='copy a probe file into the copy at a root-relative path; repeatable',
    )
    parser.add_argument('--evidence', type=Path, required=True, help='where to write the evidence')
    parser.add_argument('--repo', type=Path, default=Path.cwd(), help='the repository; default: the working directory')
    parser.add_argument('--untracked', action='append', default=[], help='an in-scope untracked path; repeatable')
    parser.add_argument('--timeout', type=float, default=280.0, help='seconds allowed for each pytest process')
    args = parser.parse_args(argv)
    if (args.mutants is None) == (not args.tests):
        parser.error('give either a mutants file or --tests')
    repo, untracked = args.repo.resolve(), frozenset(args.untracked)
    try:
        additions = parse_additions(args.add)
        if args.tests:
            return run_focused(args.tests, repo, untracked, additions, args.evidence, args.timeout)
        not_killed = run_mutants(load_mutants(args.mutants), repo, untracked, additions, args.evidence, args.timeout)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f'mutate: {error}', file=sys.stderr)
        return 2
    print(f'Not killed: {not_killed}')
    return 1 if not_killed else 0


if __name__ == '__main__':
    sys.exit(main())
