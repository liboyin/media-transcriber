#!/usr/bin/env python3
"""Run the test suite and enforce the per-file and project-total coverage policy.

Statement and branch coverage must each reach the threshold for every measured file and for the
project as a whole. ``COVERAGE_THRESHOLD`` sets the minimum percentage (0 to 100, default 90). A project with lower
existing coverage sets it lower, together with any ``--cov-fail-under`` of its own, which floors the total.

The gate runs ``sys.executable -m pytest`` with ``--cov=<package>`` and requires every module of
``<package>`` in the coverage report, plus branch measurement (``branch = true`` under
``[tool.coverage.run]``). The package is the ``pyproject.toml`` project name with dashes replaced by
underscores, and ``agent-workflow.json``'s ``package`` key (when set) must agree.

Extra arguments are forwarded to pytest. Pass pytest options (such as ``-x`` or ``-q``), not test
paths. Run from the repository root on the Python version pinned in ``.python-version``.

Needs Python 3.11 or later, with pytest and pytest-cov. Supports POSIX (Linux and macOS).
"""

from __future__ import annotations

import importlib
import importlib.machinery
import importlib.util
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

if sys.version_info < (3, 11):
    raise SystemExit('check-coverage: requires Python 3.11 or later')

import tomllib  # noqa: E402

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


class GateFailure(Exception):
    """A coverage-gate refusal or failure reported on stderr with exit status 1."""


def parse_threshold(raw: str | None) -> float:
    """Return ``raw`` as a finite float in ``[0, 100]``, defaulting to ``90.0`` when unset or empty."""
    text = '90' if not raw else raw
    try:
        threshold = float(text)
    except ValueError:
        threshold = float('nan')
    if not 0.0 <= threshold <= 100.0:
        raise GateFailure(f'check-coverage: COVERAGE_THRESHOLD must be a number from 0 to 100, got {text!r}')
    return threshold


def check_python_version(root: Path, actual: str | None = None) -> None:
    """Verify the running Python version matches ``.python-version`` under ``root``."""
    try:
        lines = (root / '.python-version').read_text(encoding='utf-8').splitlines()
    except OSError as error:
        raise GateFailure(
            f'check-coverage: cannot read .python-version ({error.strerror}); run the gate from the repository root',
        ) from None
    pins = [line.strip() for line in lines if line.strip() and not line.lstrip().startswith('#')]
    if not pins:
        raise GateFailure('check-coverage: .python-version names no Python version')
    pin = pins[0]
    current = platform.python_version() if actual is None else actual
    if current != pin and not current.startswith(f'{pin}.'):
        raise GateFailure(
            f'check-coverage: running Python {current}, but .python-version pins {pin}; '
            'switch to or rebuild the environment so its venv uses the pinned interpreter',
        )


def resolve_package(root: Path) -> str:
    """Return the package name after checking ``pyproject.toml``, ``agent-workflow.json`` and import resolution."""
    resolved_root = root.resolve()
    try:
        with (resolved_root / 'pyproject.toml').open('rb') as handle:
            name = tomllib.load(handle)['project']['name']
    except OSError as error:
        raise GateFailure(
            f'check-coverage: cannot read pyproject.toml ({error.strerror}); run the gate from the repository root',
        ) from None
    except (tomllib.TOMLDecodeError, KeyError, TypeError):
        raise GateFailure(
            'check-coverage: pyproject.toml names no project; the package comes from [project] name',
        ) from None
    if not isinstance(name, str):
        raise GateFailure('check-coverage: pyproject.toml names no project; the package comes from [project] name')
    package = name.replace('-', '_')
    config_path = resolved_root / common.CONFIG_FILE
    try:
        configuration = common.load_json_object(config_path, missing_ok=True, refuse_symlink=True)
    except ValueError as error:
        raise GateFailure(f'check-coverage: {error}') from None
    if 'package' in configuration and configuration['package'] != package:
        raise GateFailure(
            f"check-coverage: agent-workflow.json names the package {configuration['package']!r}, but the "
            f'pyproject.toml project name {name!r} gives {package!r}; the supported layout is one package at the '
            'root, and both must name it',
        )
    expected = resolved_root / package
    spec = _find_package_spec(package)
    origin = None if spec is None else spec.origin
    actual = None if origin is None else Path(origin).resolve().parent
    if actual is not None and actual == expected.resolve() and not actual.is_relative_to(resolved_root):
        raise GateFailure(
            f'check-coverage: {package} is a symlink to {actual}, outside the working directory; '
            'the gate measures only a package inside the tree',
        )
    if actual is None or actual != expected.resolve():
        raise GateFailure(
            f'check-coverage: {package} resolves to {actual}, not {expected}; '
            "set PYTHONPATH to this tree's root so the gate measures this tree",
        )
    return package


def _find_package_spec(package: str) -> importlib.machinery.ModuleSpec | None:
    """Resolve ``package`` from ``sys.meta_path``, excluding ``''`` and this tool's directory from ``sys.path``."""
    saved = list(sys.path)
    try:
        sys.path[:] = [entry for entry in saved if entry not in ('', _TOOLS_DIR)]
        importlib.invalidate_caches()
        for finder in sys.meta_path:
            spec = finder.find_spec(package, None)
            if spec is not None:
                return spec
        return None
    finally:
        sys.path[:] = saved


def package_modules(root: Path, directory: Path, package: str) -> set[Path]:
    """Return the resolved path of every module under ``directory``.

    Refuses symlinked subdirectories, uninspectable symlinks and unreadable directories, because a
    module behind any of them could go unmeasured.
    """
    def cannot_list(error: OSError) -> None:
        rel = os.path.relpath(error.filename, root) if error.filename else str(directory)
        raise GateFailure(
            f'check-coverage: cannot list {rel} ({error.strerror}); the gate must see every module of {package}',
        )

    modules: set[Path] = set()
    for parent, directories, names in os.walk(directory, onerror=cannot_list):
        directories[:] = [name for name in directories if name.isidentifier()]
        for name in directories:
            if Path(parent, name).is_symlink():
                rel = os.path.relpath(Path(parent, name), root)
                raise GateFailure(
                    f'check-coverage: {rel} is a symlinked directory in {package}, and coverage.py finds no module '
                    'behind it; replace it with the directory',
                )
        for name in names:
            path = Path(parent, name)
            if name.endswith('.py') and name[:-3].isidentifier():
                modules.add(path.resolve())
            elif name.isidentifier() and path.is_symlink() and not os.path.isfile(path):
                rel = os.path.relpath(path, root)
                raise GateFailure(
                    f'check-coverage: {rel} is a symlink in {package} whose target the gate cannot inspect, and it '
                    'could hide a module; replace it with what it links to',
                )
    return modules


def evaluate_report(report: dict[str, object], root: Path, package: str, threshold: float) -> bool:
    """Check missing package modules and the shared per-file and total thresholds; return whether all pass.

    ``common.coverage_shortfalls`` owns the calculation. This gate adds the package's source selection: every
    module of ``package`` must be in the report.
    """
    try:
        failures, total = common.coverage_shortfalls(report, threshold)
    except ValueError as error:
        raise GateFailure(f'check-coverage: {error}') from None
    resolved_root = root.resolve()
    files = report['files']
    assert isinstance(files, dict)
    measured = {(resolved_root / str(path)).resolve() for path in files}
    unmeasured = sorted(package_modules(resolved_root, (resolved_root / package).resolve(), package) - measured)
    if unmeasured:
        print(f'\ncheck-coverage: the coverage report lacks these modules of {package}:', file=sys.stderr)
        for missing_path in unmeasured:
            print(f'  {os.path.relpath(missing_path, resolved_root)}', file=sys.stderr)
        print(
            'Measure the whole package: remove a bare --cov, an omit pattern or --cov-reset that drops them, '
            'and give each directory of the package an __init__.py.',
            file=sys.stderr,
        )
    if failures:
        print(f'\nCoverage below {threshold:g}% (statement/branch):', file=sys.stderr)
        for path, statement, branch in failures:
            print(f'  {path}: {common.format_percent(statement)} / {common.format_percent(branch)}', file=sys.stderr)
    if failures or unmeasured:
        return False
    print(
        f'\nCoverage gate passed: every file and the total reach {threshold:g}% '
        f'(total {common.format_percent(total[1])} statement / {common.format_percent(total[2])} branch).',
    )
    return True


def main(argv: list[str] | None = None) -> int:
    """Run pytest with coverage and enforce the per-file and total thresholds.

    Args:
        argv: Extra arguments forwarded to pytest; defaults to ``sys.argv[1:]``.

    Returns:
        Zero when tests and coverage pass, pytest's non-zero status when tests fail, or one on a
        gate refusal or coverage failure.
    """
    args = sys.argv[1:] if argv is None else list(argv)
    root = Path.cwd()
    try:
        threshold = parse_threshold(os.environ.get('COVERAGE_THRESHOLD'))
        check_python_version(root)
        package = resolve_package(root)
    except GateFailure as error:
        print(error, file=sys.stderr)
        return 1
    descriptor, raw_report = tempfile.mkstemp(prefix='coverage-', suffix='.json')
    os.close(descriptor)
    report_path = Path(raw_report)
    try:
        pytest_status = subprocess.run(
            [sys.executable, '-m', 'pytest', f'--cov-report=json:{report_path}', f'--cov={package}', *args],
            check=False,
        ).returncode
        if not report_path.exists() or report_path.stat().st_size == 0:
            print(f'check-coverage: pytest produced no coverage report (exit {pytest_status})', file=sys.stderr)
            return 1
        try:
            data = common.load_json_object(report_path)
            passed = evaluate_report(data, root, package, threshold)
        except (GateFailure, ValueError) as error:
            prefix = '' if isinstance(error, GateFailure) else 'check-coverage: '
            print(f'{prefix}{error}', file=sys.stderr)
            return pytest_status if pytest_status != 0 else 1
    finally:
        report_path.unlink(missing_ok=True)
    if pytest_status != 0:
        return pytest_status
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
