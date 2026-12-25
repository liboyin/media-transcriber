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
tracked files as they are in the working tree. If some have uncommitted edits, the evidence and the
standard error name them on a WARNING line, because the run then describes content that no commit
holds. The baseline and each mutant
run in their own new copy of the candidate, with new home and temporary directories, so nothing that
one run leaves behind reaches another. Each pytest process runs in a process group of its own, which
is killed when the run ends or times out, before its copy is removed. A watcher process in the group
kills it as soon as the tool itself dies. A process that starts a session or group of its own escapes
this. A plugin outside the copy
checks that application modules came from the copy and none from the original repository, records
why each test failed and lists live threads.

A mutant reads KILLED when a selected test failed in its body, none errored, no failure was a
SyntaxError, ImportError or NameError, and provenance was verified. Any other failing run is INVALID,
and the evidence says why and what to change. A mutant whose old text does not occur exactly once in its
file reads STALE and does not run, usually because a fix rewrote that line; the other mutants still run,
and the run exits 1, so a stale mutant is never evidence.

KILLED is a mechanical result, not yet accepted evidence. Another exception that the mutated code
itself raises also reads KILLED. If a TypeError or an AttributeError starts in the mutated file, a
WARNING line says so, because the code may have crashed. The verdict stays, because such an exception
can also be the behavior that the test protects. Read each kill's BEHAVIORAL line, the test and
the failure, and accept the kill only if that failure shows the protected invariant breaking. The
evidence file holds, for each mutant, the replacement, the failing tests and that line, which is what a
durable record keeps.

Configuration: the top-level ``package`` key of ``agent-workflow.json`` at the root of the repository
names the application package whose modules must come from the copy, for example
``{"package": "media_transcriber"}``. The tool needs the project's Python, 3.11 or later, with pytest,
pytest-cov and pytest-randomly.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import fcntl
import hashlib
import importlib.util
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

_TOOLS_DIR = str(Path(__file__).resolve().parents[3] / 'tools')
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
DEFAULT_JOBS = min(4, os.cpu_count() or 1)
# Linux ioctl request code for copy-on-write reflinks (Btrfs, XFS); fails with OSError elsewhere.
_FICLONE = 0x40049409
_PLUGIN_NAME = 'review_provenance'
_PROVENANCE_MARK = 'ACTUAL_IMPORT_PROVENANCE'
_DETAIL_MARK = 'FAILURE_DETAIL '
# Results come from pytest's reports through the plugin, never from its output: captured logs and prints can
# contain any line, including one that looks like `ERROR tests/x.py::t`.
_RESULT_MARK = 'TEST_RESULT '
# Fixed so that a run can be reproduced from its evidence.
_RANDOM_SEED = 20261108
# Leads a run's process group and kills it when the read reaches the end of the pipe, which happens only
# once the runner, the sole holder of its write end, closes it or dies.
_WATCHER = 'import os, signal, sys\nos.read(int(sys.argv[1]), 1)\nos.killpg(os.getpgrp(), signal.SIGKILL)\n'
_PLUGIN = '''"""Verify that no module came from the original repository, and record why each test failed."""
import os
import sys
import threading
from pathlib import Path

import pytest

_DETAILS = []
_RESULTS = []
_WORKERS_STARTED = set()
_WORKER_PROVENANCE = {}
_WORKER_ERRORS = {}
# Read once, before a test can change the environment. Without a mutant, this is the copy itself, which is no file.
_COPY = Path(os.environ['MUTATE_SCRATCH'])
_MUTATED_FILE = (_COPY / os.environ['MUTATE_TARGET']).resolve()


def _crash_line(excinfo):
    """Return the line of the mutated file that raised a TypeError or an AttributeError, else None.

    Neither the type nor the place proves a crash, so the result supports a warning and never a verdict.
    """
    if not isinstance(excinfo.value, (TypeError, AttributeError)):
        return None
    frame = excinfo.tb
    while frame.tb_next is not None:
        frame = frame.tb_next
    # A relative name, such as that of a script that a test runs, starts where pytest runs. Joining an absolute one
    # to the copy leaves it as it is.
    file = _COPY / frame.tb_frame.f_code.co_filename
    return frame.tb_lineno if file.resolve() == _MUTATED_FILE else None


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node):
    """Record every xdist worker started by the controller."""
    _WORKERS_STARTED.add(node.gateway.id)


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error):
    """Collect each xdist worker's provenance and note any worker error."""
    worker_id = node.gateway.id
    if error is not None:
        _WORKER_ERRORS[worker_id] = str(error)
        return
    _WORKER_PROVENANCE[worker_id] = node.workeroutput.get('mutate_provenance')


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Record why each test failed, marking broken code as non-behavioral and warning of a possible crash."""
    outcome = yield
    report = outcome.get_result()
    if report.failed and call.excinfo is not None:
        broken = isinstance(call.excinfo.value, (SyntaxError, ImportError, NameError))
        kind = 'NON_BEHAVIORAL' if broken else 'BEHAVIORAL'
        _DETAILS.append(f'{kind} {item.nodeid}: {call.excinfo.exconly()[:300]!r}')
        line = _crash_line(call.excinfo)
        if line is not None:
            error = type(call.excinfo.value).__name__
            _DETAILS.append(
                f'WARNING {item.nodeid}: line {line} of the mutated file raised the {error}. '
                'Unless that exception is the behavior under test, change the mutant until the code runs.'
            )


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


def _inspect_process():
    """Return ``(scratch_root, escaped_files, copied_module_count, alive_threads)`` for this process."""
    root = Path(os.environ['MUTATE_SCRATCH']).resolve()
    repo = Path(os.environ['MUTATE_REPO']).resolve()
    venv = Path(sys.prefix).resolve() if sys.prefix != sys.base_prefix else None
    modules = list(sys.modules.items())
    files = {name: Path(module.__file__).resolve() for name, module in modules if getattr(module, '__file__', None)}
    package = os.environ['MUTATE_PACKAGE']
    application = {name: file for name, file in files.items() if name.split('.')[0] == package}
    escaped = [
        str(file) for file in files.values()
        if file.is_relative_to(repo) and (venv is None or not file.is_relative_to(venv))
    ]
    escaped += [str(file) for file in application.values() if not file.is_relative_to(root)]
    alive = [thread.name for thread in threading.enumerate() if thread is not threading.main_thread()]
    copied = sum(file.is_relative_to(root) for file in files.values())
    return root, escaped, copied, alive


def pytest_sessionfinish(session, exitstatus):
    """Fail the run if a module escaped the copy in any process; write this run's evidence file otherwise.

    Under pytest-xdist, workers return their provenance and failure details through ``workeroutput`` and the
    controller writes the evidence only after every started worker reports clean provenance.
    """
    root, escaped, copied, alive = _inspect_process()
    if hasattr(session.config, 'workerinput'):
        session.config.workeroutput['mutate_provenance'] = {
            'escaped': escaped, 'modules': copied, 'threads': alive, 'details': list(_DETAILS),
        }
        return
    if escaped:
        raise pytest.UsageError(f'Import escaped scratch: {escaped}')
    details = list(_DETAILS)
    worker_note = ''
    if _WORKERS_STARTED or getattr(session.config.option, 'numprocesses', None):
        if not _WORKERS_STARTED:
            raise pytest.UsageError('xdist started no workers; provenance unverified')
        workers = sorted(_WORKERS_STARTED)
        for worker_id in workers:
            if worker_id in _WORKER_ERRORS:
                raise pytest.UsageError(f'Worker {worker_id} failed: {_WORKER_ERRORS[worker_id]}')
            info = _WORKER_PROVENANCE.get(worker_id)
            if not isinstance(info, dict):
                raise pytest.UsageError(f'Worker {worker_id} reported no provenance')
            if info['escaped']:
                raise pytest.UsageError(f'Import escaped scratch in {worker_id}: {info["escaped"]}')
            details.extend(info['details'])
            copied += info['modules']
            alive.extend(f'{worker_id}:{name}' for name in info['threads'])
        worker_note = f' workers={workers}'
    lines = [*(f'TEST_RESULT {result}' for result in _RESULTS), *(f'FAILURE_DETAIL {detail}' for detail in details)]
    lines.append(f'ACTUAL_IMPORT_PROVENANCE scratch={root} modules={copied} threads={alive}{worker_note}')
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
    """An owned copy of the candidate that no test runs in, the plugin directory, and the evidence header.

    Attributes:
        root: The owned directory that holds everything below; each run's copy is made inside it.
        candidate: The candidate with the additions applied. Runs get copies of it and never change it.
        plugin: The directory of the provenance plugin.
        repo: The original repository.
        package: The application package whose modules must come from the copy.
        identity: The evidence header that identifies the candidate.
        names: The candidate's root-relative paths.
    """

    root: Path
    candidate: Path
    plugin: Path
    repo: Path
    package: str
    identity: str
    names: tuple[str, ...]


def load_package(repo: Path) -> str:
    """Return the application package that ``agent-workflow.json`` at the root of ``repo`` names.

    Raises:
        ValueError: If the file is missing or is not JSON, or its ``package`` is not a Python identifier.
    """
    path = repo / CONFIG_FILE
    config = common.load_json_object(path)
    package = config.get('package')
    if not isinstance(package, str) or not package.isidentifier():
        raise ValueError(f'{path} must name the package as a Python identifier, such as {{"package": "my_app"}}')
    return package


def _copy_file(src: str, dst: str, *, follow_symlinks: bool = True) -> str:
    """Copy ``src`` to ``dst`` using a copy-on-write reflink when supported, else ``shutil.copy2``.

    Reflinks share storage blocks on CoW filesystems while allocating a distinct inode, so an
    in-place write to ``dst`` never mutates ``src``.
    """
    if not follow_symlinks and os.path.islink(src):
        return shutil.copy2(src, dst, follow_symlinks=False)
    try:
        with open(src, 'rb') as src_handle, open(dst, 'wb') as dst_handle:
            fcntl.ioctl(dst_handle.fileno(), _FICLONE, src_handle.fileno())
    except OSError:
        Path(dst).unlink(missing_ok=True)
        return shutil.copy2(src, dst, follow_symlinks=follow_symlinks)
    shutil.copystat(src, dst, follow_symlinks=follow_symlinks)
    return dst


def candidate_files(repo: Path) -> list[str]:
    """Return the tracked paths that exist in ``repo``."""
    output = subprocess.run(['git', 'ls-files', '-z', '--cached'], cwd=repo, check=True, capture_output=True).stdout
    tracked = sorted({raw.decode() for raw in output.split(b'\0') if raw})
    return [name for name in tracked if (repo / name).is_symlink() or (repo / name).is_file()]


def uncommitted_warning(repo: Path) -> str | None:
    """Return a warning that names the tracked files with uncommitted edits, or None if there are none.

    It is no refusal, so that a developer can probe an edit before its commit. ``git status`` compares
    without the optional lock, so that it does not rewrite the repository's index.
    """
    status = common.run_git(
        repo, '--no-optional-locks', 'status', '--porcelain=v1', '-z', '--untracked-files=no', '--no-renames',
    ).stdout
    # Each entry is two status letters, a space and the path.
    names = [os.fsdecode(entry[3:]) for entry in status.split(b'\0') if entry]
    if not names:
        return None
    more = f' and {len(names) - 8} more' if len(names) > 8 else ''
    return (
        f'WARNING uncommitted edits to tracked files: {", ".join(map(repr, names[:8]))}{more}. The copy holds them, '
        'so this run is not evidence for a commit.'
    )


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
        if common.has_symlink_parent(repo, name):
            raise ValueError(f'{name} lies below a symlink')
        source = repo / name
        if source.is_symlink() and (source.readlink().is_absolute() or not source.resolve().is_relative_to(repo)):
            raise ValueError(f'{name} is a symlink out of the repository')
        target = tree / name
        target.parent.mkdir(parents=True, exist_ok=True)
        _copy_file(str(source), str(target), follow_symlinks=False)
    _refuse_links_out_of(tree, names)


def _refuse_links_out_of(tree: Path, names: list[str] | tuple[str, ...]) -> None:
    """Raise ValueError if a named path in ``tree`` is a symlink that resolves outside it.

    A copy at another depth resolves the same relative link elsewhere, so every new copy is checked.
    """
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
    if common.has_symlink_parent(tree, name) or (tree / name).is_symlink():
        raise ValueError(f'{name} is or lies below a symlink in the copy')
    return tree / name


def _target_state(file: Path) -> tuple[str, int] | None:
    """Return a mutation target's text, with its line endings untranslated, and mode, or None if it is no longer a file.

    ``newline=''`` here and raw UTF-8 encoding in ``replace_text`` keep CRLF endings, so a mutant
    changes only its own text.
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
        ValueError: If a parent is a symlink, so that the path could lead out of the copy. Each run's copy
            is checked when it is made, so this guards against a change to that check.
    """
    if common.has_symlink_parent(tree, name):
        raise ValueError(f'{name} lies below a symlink in the copy, so the write could leave it')
    common.write_atomic(tree / name, text.encode('utf-8'), mode, prefix='.mutate-')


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
    if common.has_symlink_parent(tree, name):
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
            # Path.readlink() drops a trailing slash, which can change how a link resolves.
            kind, content = b'link', os.readlink(os.fsencode(path))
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


def run_tests(
    scratch: Scratch, tree: Path, owned: Path, tests: list[str], timeout: float, *, exitfirst: bool = False,
    mutated: str = '',
) -> Run:
    """Run pytest in a fresh process whose environment is built from scratch rather than inherited.

    ``mutated`` is the root-relative path of the file that a mutant changed, so that the plugin can warn
    of an exception that starts there. It is empty for a run without a mutant.

    The process joins a process group that a watcher process leads, and the group is killed before this
    returns, after a timeout as after an exit, so that no process of the run outlives it. The watcher
    kills the group itself if this process dies first, because a signal to this process's group no
    longer reaches the run. The test process holds no thread or file of the watch.
    """
    report = owned / 'report.txt'
    report.unlink(missing_ok=True)
    env = {
        'PATH': os.environ['PATH'], 'HOME': str(owned), 'TMPDIR': str(owned), 'LC_ALL': common.utf8_locale(),
        'PYTHONUTF8': '1', 'PYTHONPATH': os.pathsep.join((str(tree), str(scratch.plugin))),
        'PYTHONDONTWRITEBYTECODE': '1', 'MUTATE_SCRATCH': str(tree), 'MUTATE_REPO': str(scratch.repo),
        'MUTATE_REPORT': str(report), 'MUTATE_PACKAGE': scratch.package,
        'MUTATE_TARGET': mutated,
    }
    # --no-cov: the repository's coverage threshold applies to the whole suite, not to a selection.
    command = [
        sys.executable, '-m', 'pytest', *tests, '--no-cov', '-q', *(['-x'] if exitfirst else []),
        '-p', 'no:cacheprovider', '-p', _PLUGIN_NAME, f'--randomly-seed={_RANDOM_SEED}',
        f'--basetemp={owned / "pytest"}',
    ]
    watcher, wake = _start_watcher()
    try:
        with subprocess.Popen(
            command, cwd=tree, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, process_group=watcher.pid,
        ) as process:
            try:
                stdout, stderr = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                # The finally stops the group before leaving the block waits for pytest. Leaving it closes
                # the pipes unread, so a process that escaped the group and holds a pipe cannot hang the runner.
                return Run(None, f'timed out after {timeout:g} s', None, ())
            finally:
                _stop_group(watcher.pid)
    finally:
        # Only the watcher can be left if pytest never started; this reaps it either way.
        watcher.kill()
        watcher.wait()
        os.close(wake)
    lines = (stdout + stderr).splitlines()
    outcomes = [line for line in lines if re.search(r'\d+ (passed|failed|errors?)\b', line)]
    evidence = report.read_text(encoding='utf-8').splitlines() if report.exists() else []
    marks = [line for line in evidence if line.startswith(_PROVENANCE_MARK)]
    return Run(
        process.returncode, outcomes[-1] if outcomes else '\n'.join(lines[-3:]), marks[-1] if marks else None,
        tuple(line[len(_RESULT_MARK):] for line in evidence if line.startswith(_RESULT_MARK)),
        tuple(line[len(_DETAIL_MARK):] for line in evidence if line.startswith(_DETAIL_MARK)),
    )


def _start_watcher() -> tuple[subprocess.Popen[bytes], int]:
    """Start the watcher that leads a new process group for one run; return it and the pipe's write end.

    The write end is not inheritable, so no other child holds it, and the watcher's read reaches the end
    only when this process closes it or dies.
    """
    read, wake = os.pipe()
    try:
        watcher = subprocess.Popen(
            [sys.executable, '-I', '-c', _WATCHER, str(read)], pass_fds=(read,), process_group=0,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except BaseException:
        os.close(wake)
        raise
    finally:
        os.close(read)
    return watcher, wake


def _stop_group(group: int) -> None:
    """Kill every process left in the process group ``group``, which a run's watcher leads.

    A test's child joins its parent's group unless it starts a session or group of its own, so this
    stops what the test left behind. The watcher is not yet reaped, so the ID still names this group.
    ProcessLookupError means that none of its processes is left.
    """
    with contextlib.suppress(ProcessLookupError):
        os.killpg(group, signal.SIGKILL)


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
def scratch_copy(repo: Path, additions: list[tuple[Path, str]]) -> Iterator[Scratch]:
    """Yield an owned copy of the candidate with the additions applied; delete it on exit.

    A warning of uncommitted edits goes to the evidence header and to the standard error.

    Raises:
        ValueError: If the configuration names no package, or a path cannot be copied safely.
    """
    package = load_package(repo)
    with tempfile.TemporaryDirectory(prefix='mutate-') as owned_root:
        root = Path(owned_root).resolve()
        candidate, plugin = root / 'candidate', root / 'plugin'
        for directory in (candidate, plugin):
            directory.mkdir()
        (plugin / f'{_PLUGIN_NAME}.py').write_text(_PLUGIN, encoding='utf-8')
        names = candidate_files(repo)
        copy_candidate(repo, candidate, names)
        digest = candidate_digest(candidate, names)
        lines = [f'CANDIDATE sha256={digest} files={len(names)} randomly-seed={_RANDOM_SEED}']
        warning = uncommitted_warning(repo)
        if warning is not None:
            print(f'mutate: {warning}', file=sys.stderr)
            lines.append(warning)
        lines += [add_file(candidate, source, name) for source, name in additions]
        yield Scratch(root, candidate, plugin, repo, package, '\n'.join(lines) + '\n', tuple(names))


def fresh_run(scratch: Scratch) -> tuple[Path, Path]:
    """Return a new copy of the candidate and a new owned directory, for one pytest run.

    Files that an earlier run left in its copy, its home or its temporary directory cannot reach this
    run, so a failure is caused by this run's mutant or by nothing. The copies are deleted with the scratch.

    Raises:
        ValueError: If a symlink resolves outside the new copy.
    """
    run = Path(tempfile.mkdtemp(prefix='run-', dir=scratch.root))
    tree, owned = run / 'tree', run / 'owned'
    shutil.copytree(scratch.candidate, tree, symlinks=True, copy_function=_copy_file)
    owned.mkdir()
    _refuse_links_out_of(tree, scratch.names)
    return tree, owned


def run_focused(
    tests: list[str], repo: Path, additions: list[tuple[Path, str]], evidence: Path, timeout: float,
    workers: str | None = None,
) -> int:
    """Run tests against the unmutated copy and write the evidence.

    With ``workers`` set, passes ``-n <workers>`` to pytest for parallel execution under pytest-xdist.

    Returns:
        Zero when the tests passed, one when a test failed, two when the run is not evidence.
    """
    selected = ['-n', workers, *tests] if workers else tests
    with scratch_copy(repo, additions) as scratch:
        tree, owned = fresh_run(scratch)
        run = run_tests(scratch, tree, owned, selected, timeout)
        valid = run.provenance is not None and run.exit_code in (0, 1)
        lines = [f'FOCUSED {selected} exit={run.exit_code} {run.summary}', f'{run.provenance}', *run.failed[:8]]
        lines += [*run.details[:8], *([] if valid else [f'advice: {advice(run)}'])]
        report = '\n  '.join(lines)
        evidence.write_text(f'{scratch.identity}{report}\n', encoding='utf-8')
    print(report, flush=True)
    return run.exit_code if valid and run.exit_code is not None else 2


def run_mutants(
    mutants: list[Mutant], repo: Path, additions: list[tuple[Path, str]], evidence: Path, timeout: float,
    jobs: int = DEFAULT_JOBS,
) -> int:
    """Run the baseline and every mutant, each in a new copy of the candidate; return how many were not killed.

    Up to ``jobs`` mutants execute concurrently in separate scratch copies while evidence is appended
    in deterministic mutant order. A mutant whose old text does not occur exactly once is STALE: it is
    reported in its place, counts as not killed, and the other mutants still run.

    Raises:
        ValueError: If ``jobs`` is below 1, a mutant's target is not a regular file, the baseline
            fails, or a copy cannot be made safely.
    """
    if jobs < 1:
        raise ValueError(f'--jobs must be at least 1, got {jobs}')
    with scratch_copy(repo, additions) as scratch:
        candidate: dict[str, tuple[str, int]] = {}
        # Keyed by position, so that two entries with the same name are judged apart.
        stale: dict[int, str] = {}
        for position, mutant in enumerate(mutants):
            state = _target_state(mutation_target(scratch.candidate, mutant.path))
            if state is None:
                raise ValueError(f'{mutant.name}: {mutant.path} is not a regular file in the copy')
            candidate[mutant.path] = state
            count = state[0].count(mutant.old)
            if count != 1:
                # Usually a fix rewrote the line; the mutant needs new text, and the rest are still worth a run.
                stale[position] = f'the old text occurs {count} times in {mutant.path}'
        if len(stale) == len(mutants):
            evidence.write_text(f'{scratch.identity}BASELINE none: every mutant is stale\n', encoding='utf-8')
            for position, mutant in enumerate(mutants):
                _report(evidence, f'{mutant.name} [STALE] {mutant.invariant}\n  {stale[position]}')
            return len(mutants)
        selected = sorted({
            test for position, mutant in enumerate(mutants) if position not in stale for test in mutant.tests
        })
        tree, owned = fresh_run(scratch)
        try:
            baseline = run_tests(scratch, tree, owned, selected, timeout, exitfirst=True)
        finally:
            shutil.rmtree(tree.parent, ignore_errors=True)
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

        def execute(entry: tuple[int, Mutant]) -> tuple[int, Mutant, Run | None]:
            position, mutant = entry
            if position in stale:
                return position, mutant, None
            original, mode = candidate[mutant.path]
            run_tree, run_owned = fresh_run(scratch)
            try:
                replace_text(run_tree, mutant.path, original.replace(mutant.old, mutant.new), mode)
                return position, mutant, run_tests(
                    scratch, run_tree, run_owned, mutant.tests, timeout, exitfirst=True, mutated=mutant.path,
                )
            finally:
                shutil.rmtree(run_tree.parent, ignore_errors=True)

        workers = min(jobs, len(mutants))
        not_killed = 0
        with contextlib.ExitStack() as stack:
            if workers > 1:
                pool = stack.enter_context(concurrent.futures.ThreadPoolExecutor(max_workers=workers))
                outcomes: Iterator[tuple[int, Mutant, Run | None]] = pool.map(execute, enumerate(mutants))
            else:
                outcomes = (execute(entry) for entry in enumerate(mutants))
            for position, mutant, run in outcomes:
                if run is None:
                    not_killed += 1
                    _report(evidence, f'{mutant.name} [STALE] {mutant.invariant}\n  {stale[position]}')
                    continue
                result = verdict(run)
                not_killed += result != 'KILLED'
                _report(evidence, '\n  '.join((
                    f'{mutant.name} [{result}] {mutant.invariant}',
                    f'mutant: {mutant.path}: {mutant.old!r} -> {mutant.new!r}',
                    f'tests: {mutant.tests} exit={run.exit_code} {run.summary}', f'{run.provenance}', *run.failed[:8],
                    *run.details[:8], *([f'advice: {advice(run)}'] if result == 'INVALID' else []),
                )))
    return not_killed


def _report(evidence: Path, report: str) -> None:
    """Append one mutant's report to the evidence file and print it."""
    with evidence.open('a', encoding='utf-8') as handle:
        handle.write(report + '\n')
    print(report, flush=True)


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
    parser.add_argument('--timeout', type=float, default=280.0, help='seconds allowed for each pytest process')
    parser.add_argument(
        '--jobs', type=int, default=DEFAULT_JOBS,
        help=f'number of mutants to run concurrently; default: {DEFAULT_JOBS}',
    )
    parser.add_argument(
        '--workers', metavar='N',
        help='pytest-xdist worker count for --tests runs, such as auto or 4; not used with a mutants file',
    )
    args = parser.parse_args(argv)
    if (args.mutants is None) == (not args.tests):
        parser.error('give either a mutants file or --tests')
    if args.jobs < 1:
        parser.error('--jobs must be at least 1')
    if args.workers is not None:
        if not args.tests:
            parser.error('--workers applies only with --tests; use --jobs for mutants')
        if not args.workers.strip() or args.workers.startswith('-'):
            parser.error('--workers expects a pytest-xdist worker count such as auto or 4')
    repo = args.repo.resolve()
    try:
        additions = parse_additions(args.add)
        if args.tests:
            return run_focused(args.tests, repo, additions, args.evidence, args.timeout, args.workers)
        not_killed = run_mutants(load_mutants(args.mutants), repo, additions, args.evidence, args.timeout, args.jobs)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f'mutate: {error}', file=sys.stderr)
        return 2
    print(f'Not killed: {not_killed}')
    print('KILLED is mechanical: read each BEHAVIORAL line before you accept the kill as evidence.')
    return 1 if not_killed else 0


if __name__ == '__main__':
    sys.exit(main())
