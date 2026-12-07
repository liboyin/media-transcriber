"""Shared helpers for the workflow tools and review scripts.

The module runs on Python 3.9 or later using only the standard library, on POSIX platforms
(Linux and macOS).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Optional

CONFIG_FILE = 'agent-workflow.json'
# Isolate system and global Git configuration: Git 2.56 runs hook.<name>.command despite core.hooksPath.
NO_GLOBAL_CONFIG: dict[str, str] = {'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull}


def run_git(
    directory: Path,
    *arguments: str,
    data: bytes | None = None,
    no_global: bool = False,
    no_prompt: bool = False,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    """Run ``git -C directory *arguments`` and return the completed process with raw byte streams.

    Args:
        directory: Directory passed to ``git -C``.
        *arguments: Git arguments.
        data: Optional standard input bytes; without it, standard input is closed.
        no_global: When true, disable system and global Git configuration.
        no_prompt: When true, set ``GIT_TERMINAL_PROMPT=0``.
        check: Forwarded to ``subprocess.run``.
    """
    env: dict[str, str] | None = None
    if no_global or no_prompt:
        env = dict(os.environ)
        if no_global:
            env.update(NO_GLOBAL_CONFIG)
        if no_prompt:
            env['GIT_TERMINAL_PROMPT'] = '0'
    command = ['git', '-C', str(directory), *arguments]
    if data is None:
        return subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, env=env, check=check)
    return subprocess.run(command, capture_output=True, input=data, env=env, check=check)


def load_json_object(path: Path, *, missing_ok: bool = False, refuse_symlink: bool = False) -> dict[str, object]:
    """Read a JSON object from ``path`` as UTF-8.

    Args:
        path: File to read.
        missing_ok: Return an empty dict when ``path`` does not exist.
        refuse_symlink: Reject a symlink or non-regular file before reading.

    Raises:
        ValueError: If the file is missing (unless ``missing_ok``), is a disallowed symlink or
            non-regular file, cannot be decoded as UTF-8 JSON, or is not a JSON object.
    """
    if refuse_symlink and (path.is_symlink() or (path.exists() and not path.is_file())):
        raise ValueError(f"{path.name} is a symlink or not a regular file; it must be the project's own file")
    if not path.exists():
        if missing_ok:
            return {}
        raise ValueError(f'{path.name} is missing')
    try:
        document = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ValueError(f'{path.name}: {error}') from None
    if not isinstance(document, dict):
        raise ValueError(f'{path.name} is not a JSON object')
    return document


# A file's or the total's path, statement % and branch %; None where nothing is measured. A runtime
# alias, so it uses Optional: Python 3.9 cannot evaluate ``float | None``.
CoverageRow = tuple[str, Optional[float], Optional[float]]


def _coverage_counter(summary: dict[str, object], key: str) -> int:
    """Return the integer counter ``key`` of a coverage.py summary.

    Raises:
        ValueError: If the counter is missing or not an integer.
    """
    value = summary.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f'invalid coverage report field {key!r}')
    return value


def coverage_percentages(summary: dict[str, object]) -> tuple[float | None, float | None]:
    """Return ``(statement %, branch %)`` of one coverage.py summary, with None where nothing is measured."""
    statements = _coverage_counter(summary, 'num_statements')
    covered_lines = _coverage_counter(summary, 'covered_lines')
    branches = _coverage_counter(summary, 'num_branches')
    covered_branches = _coverage_counter(summary, 'covered_branches')
    statement = None if statements == 0 else 100.0 * covered_lines / statements
    branch = None if branches == 0 else 100.0 * covered_branches / branches
    return statement, branch


def coverage_shortfalls(report: dict[str, object], threshold: float) -> tuple[list[CoverageRow], CoverageRow]:
    """Apply ``threshold`` to the statement and branch coverage of every file and of the total.

    Both coverage gates share this calculation, and each keeps its own selection of sources and its
    own threshold. A metric that measures nothing (None) never falls short.

    Returns:
        The rows below the threshold, files in path order and then ``TOTAL``, and the total's row.

    Raises:
        ValueError: If the JSON report lacks its totals, its files, a file's summary, an integer
            counter or branch data.
    """
    totals = report.get('totals')
    files = report.get('files')
    if not isinstance(totals, dict) or not isinstance(files, dict):
        raise ValueError('coverage report lacks totals or files')
    if 'num_branches' not in totals:
        raise ValueError(
            'the coverage report holds no branch data; set branch = true under [tool.coverage.run], '
            'because the gate checks branch coverage',
        )
    rows: list[CoverageRow] = []
    for path, entry in sorted(files.items()):
        if not isinstance(entry, dict) or not isinstance(entry.get('summary'), dict):
            raise ValueError(f'coverage report entry {path!r} lacks a summary')
        rows.append((str(path), *coverage_percentages(entry['summary'])))
    total: CoverageRow = ('TOTAL', *coverage_percentages(totals))
    short = [row for row in (*rows, total) if any(value is not None and value < threshold for value in row[1:])]
    return short, total


def format_percent(value: float | None) -> str:
    """Return ``value`` as a percentage with one decimal, or ``n/a`` where nothing is measured."""
    return 'n/a' if value is None else f'{value:.1f}%'


def utf8_locale(platform_name: str | None = None) -> str:
    """Return a UTF-8 locale name available on ``platform_name`` (Linux or macOS).

    macOS does not ship ``C.UTF-8``, so ``darwin`` uses ``en_US.UTF-8``.
    """
    target = sys.platform if platform_name is None else platform_name
    return 'en_US.UTF-8' if target == 'darwin' else 'C.UTF-8'


def has_symlink_parent(root: Path, relative: str) -> bool:
    """Return whether any parent directory of ``relative`` below ``root`` is a symlink."""
    return any((root / parent).is_symlink() for parent in list(PurePosixPath(relative).parents)[:-1])


def umask() -> int:
    """Return the process's current umask without changing it."""
    mask = os.umask(0)
    os.umask(mask)
    return mask


def checkout_permissions(mode: str) -> int:
    """Return the permission bits that a Git checkout gives a file of mode ``644`` or ``755``."""
    return (0o777 if mode == '755' else 0o666) & ~umask()


def write_atomic(path: Path, content: bytes, mode: int, *, prefix: str = '.tmp-') -> None:
    """Replace ``path`` atomically with ``content`` and permission bits ``mode``.

    A failed write leaves the existing file untouched and removes the temporary file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=prefix)
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(content)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
