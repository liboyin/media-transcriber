#!/usr/bin/env python3
"""Install a release of the shared workflow into a project, or check that its synced files match it.

``sync.py PROJECT --ref TAG`` installs the release that the annotated tag names, fetched from GitHub.
``--source`` names another repository, as a URL or a local path, which may be relative to the current
directory. A local path without ``--ref`` installs that checkout's ``HEAD``, for testing an unreleased
version, and records the version that ``git describe`` gives. Files are read from Git objects, so their
bytes and modes are exactly the release's. The release's ``release.json`` lists the files that it
publishes, at their project paths.

An install writes only the paths that the release or the previous manifest names, and
``agent-workflow.json``. It refuses, before it writes anything, a project with uncommitted changes
that ``git status`` reports in those paths or in ``agent-workflow.json``, an untracked or ignored
file at a path that the release manages, and a path that a symlink, a directory or a file could
redirect. It replaces a tracked file at a path that the release manages, and removes each file that
the previous release synced and the new one dropped. It also replaces an edit that Git hides from
``git status``, such as one under ``git update-index --assume-unchanged`` or ``--skip-worktree``.
It then records the version, each path with the SHA-256 and the mode of its content, and a digest
of both, in the ``sync`` object of ``agent-workflow.json``. The project's other objects keep their
content and their order.

After an install, it lists the tracked files that still name a removed file, such as a build or CI
configuration that names a moved script. It then prints each section of the release's ``CHANGELOG.md``
after the previously installed version, up to the installed one, so that the project's own update
steps follow the diff. Both reports only read.

``sync.py [PROJECT] --check`` reads only that manifest, from the working tree, so it runs offline and
needs no checkout of the shared workflow. It fails if a synced file was edited, removed or replaced, if
its mode changed, or if the manifest no longer matches its version. It does not ask Git whether the
manifest or the files are committed. It then runs the rules of ``conformance.py`` on the project's own
files, and fails if one of them finds a problem.

The tool needs Python 3.9 or later on POSIX (Linux and macOS). An install also needs Git. It uses
only the standard library.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
# Write no bytecode beside the tools: a reviewer worktree that held .agents/tools/__pycache__ would
# hold an ignored file, which worktree_gates.py refuses to remove (T29). Only this import is affected.
_WROTE_BYTECODE, sys.dont_write_bytecode = sys.dont_write_bytecode, True
try:
    import common  # noqa: E402
    import conformance  # noqa: E402
finally:
    sys.dont_write_bytecode = _WROTE_BYTECODE

CONFIG_FILE = common.CONFIG_FILE
RELEASE_FILE = 'release.json'
DEFAULT_SOURCE = 'https://github.com/liboyin/agent-workflow-common.git'
CHANGELOG_FILE = 'CHANGELOG.md'
MODES = {'100644': '644', '100755': '755'}
_VERSION = re.compile(r'v(\d+)\.(\d+)\.(\d+)')
_SECTION = re.compile(r'^## (v\d+\.\d+\.\d+|Unreleased)[ \t]*$', re.MULTILINE)


class Refusal(Exception):
    """A reason that the command cannot run, which ``main`` reports with exit status 2."""


@dataclass(frozen=True)
class Release:
    """The content of one release.

    Attributes:
        version: The tag, or what ``git describe`` gives for an unreleased commit.
        files: Each published path, mapped to its content and its mode, ``644`` or ``755``.
        changelog: The text of the release's ``CHANGELOG.md``, or None if it has none.
    """

    version: str
    files: dict[str, tuple[bytes, str]]
    changelog: str | None = None


def _git(directory: Path, *arguments: str, data: bytes | None = None, own: bool = False) -> bytes:
    """Return the output of a git command run in ``directory``, without prompting for credentials.

    Args:
        directory: Where git runs.
        arguments: The git arguments.
        data: The command's standard input; without it, standard input is closed.
        own: Whether ``directory`` is a temporary repository that the sync made; disables system
            and global Git configuration so no hook runs there.

    Raises:
        Refusal: If git fails, with its message.
    """
    done = common.run_git(directory, *arguments, data=data, no_global=own, no_prompt=True, check=False)
    if done.returncode != 0:
        message = os.fsdecode(done.stderr).strip() or f'exit status {done.returncode}'
        raise Refusal(f'git {" ".join(arguments[:2])} failed: {message}')
    return done.stdout


def canonical(name: object) -> bool:
    """Return whether a path is a relative POSIX path in its normal spelling, outside ``.git``.

    Only such a path can be a synced file: any other spelling could name a file twice, leave the
    project, or reach Git's own data.
    """
    if not isinstance(name, str) or not name or '\\' in name or '\0' in name:
        return False
    path = PurePosixPath(name)
    return (
        path.as_posix() == name and not path.is_absolute() and '..' not in path.parts and '.git' not in path.parts
        and name != CONFIG_FILE
    )


def fetch(source: str, ref: str | None, work: Path) -> Release:
    """Fetch a release from ``source`` into the empty repository ``work`` and read its files.

    With ``ref``, the release is that annotated tag. Without it, ``source`` must be a local checkout,
    whose ``HEAD`` is read.

    Raises:
        Refusal: If the source or the tag cannot be fetched, the tag is not annotated, or the release's
            file list is invalid.
    """
    _git(work, 'init', '-q', '--bare', '--template=', own=True)
    if ref is None:
        local = Path(source)
        if not local.is_dir():
            raise Refusal(f'{source} is not a local checkout; name a release with --ref')
        _git(work, 'fetch', '-q', '--no-tags', str(local.resolve()), 'HEAD', own=True)
        commit = _git(work, 'rev-parse', 'FETCH_HEAD', own=True).decode().strip()
        version = _git(local, 'describe', '--tags', '--always', 'HEAD').decode().strip()
        print(f'sync: installing the commit at HEAD of {source}; uncommitted changes there are not installed',
              file=sys.stderr)
    else:
        if not ref or ref.startswith('-') or not _git_ref_name_ok(work, ref):
            raise Refusal(f'{ref!r} is not a tag name')
        # Git runs the fetch in ``work``, so a relative local path must be resolved here first.
        remote = str(Path(source).resolve()) if Path(source).is_dir() else source
        _git(work, 'fetch', '-q', '--no-tags', remote, f'refs/tags/{ref}:refs/tags/{ref}', own=True)
        if _git(work, 'cat-file', '-t', f'refs/tags/{ref}', own=True).decode().strip() != 'tag':
            raise Refusal(f'{ref} is not an annotated tag, so it is not a release')
        commit = _git(work, 'rev-parse', f'refs/tags/{ref}^{{commit}}', own=True).decode().strip()
        version = ref
    return Release(version, read_files(work, commit), read_changelog(work, commit))


def read_changelog(work: Path, commit: str) -> str | None:
    """Return the text of the commit's ``CHANGELOG.md``, or None if the commit has no such file."""
    if not _git(work, 'ls-tree', commit, '--', CHANGELOG_FILE, own=True).strip():
        return None
    return _git(work, 'cat-file', 'blob', f'{commit}:{CHANGELOG_FILE}', own=True).decode(errors='replace')


def _version_key(version: str) -> tuple[int, int, int] | None:
    """Return the numbers of the ``vX.Y.Z`` that ``version`` starts with, or None if it starts with none."""
    match = _VERSION.match(version)
    return None if match is None else (int(match[1]), int(match[2]), int(match[3]))


def update_notes(changelog: str, previous: str, installed: str) -> list[str]:
    """Return each section of ``changelog`` after ``previous``, up to ``installed``, oldest first.

    An installed version that is not exactly a tag, such as a ``git describe`` of an unreleased commit,
    sets no upper bound, and its ``## Unreleased`` section comes last, so the steps in preparation are included.
    A previous version that names no release, such as a commit ID, selects only that section.
    """
    unreleased = (sys.maxsize,) * 3
    low = _version_key(previous) or tuple(number - 1 for number in unreleased)
    high = _version_key(installed) if _VERSION.fullmatch(installed) else None
    headings = list(_SECTION.finditer(changelog))
    sections = []
    for index, heading in enumerate(headings):
        # An unreleased section sorts after every release, so a tag's upper bound leaves it out.
        key = _version_key(heading[1]) or unreleased
        if key > low and (high is None or key <= high):
            end = headings[index + 1].start() if index + 1 < len(headings) else len(changelog)
            sections.append((key, changelog[heading.start():end].strip()))
    return [text for _, text in sorted(sections)]


def references(project: Path, removed: list[str], managed: list[str]) -> dict[str, list[str]]:
    """Return, for each removed path, the tracked files outside the release that still contain its file name.

    The search reads only the index and the working tree, and ignores the synced files and the configuration.
    """
    project = project.resolve()
    excluded = [f':(exclude,literal){name}' for name in [*managed, CONFIG_FILE]]
    found = {}
    for name in removed:
        # -z prints each name as it is, where Git would otherwise quote a name that is not ASCII.
        done = common.run_git(
            project, 'grep', '-l', '-z', '-I', '-F', '-e', PurePosixPath(name).name, '--', '.', *excluded,
            check=False,
        )
        if done.returncode not in (0, 1):
            raise Refusal(f'git grep failed: {os.fsdecode(done.stderr).strip()}')
        hits = sorted(os.fsdecode(item) for item in done.stdout.split(b'\0') if item)
        if hits:
            found[name] = hits
    return found


def _git_ref_name_ok(work: Path, ref: str) -> bool:
    """Return whether git accepts ``ref`` as the name of a tag."""
    try:
        _git(work, 'check-ref-format', f'refs/tags/{ref}', own=True)
    except Refusal:
        return False
    return True


def read_files(work: Path, commit: str) -> dict[str, tuple[bytes, str]]:
    """Return each file that the commit's ``release.json`` lists, with its content and its mode.

    Raises:
        Refusal: If the list is missing or invalid, or a listed path is not a regular file in the commit.
    """
    try:
        listing = json.loads(_git(work, 'show', f'{commit}:{RELEASE_FILE}', own=True))
    except json.JSONDecodeError as error:
        raise Refusal(f'the release has an invalid {RELEASE_FILE}: {error}') from None
    names = listing.get('files') if isinstance(listing, dict) else None
    if not isinstance(names, list) or not names:
        raise Refusal(f'the release has an invalid {RELEASE_FILE}: it lists no files')
    invalid = [name for name in names if not canonical(name)]
    if invalid or len(set(names)) != len(names):
        raise Refusal(f'the release lists invalid or repeated paths: {invalid or sorted(names)}')
    files = {}
    for name in names:
        listed = _git(work, '--literal-pathspecs', 'ls-tree', '-z', commit, '--', name, own=True).rstrip(b'\0')
        mode, kind, rest = listed.split(b' ', 2) if listed.count(b' ') >= 2 else (b'', b'', b'')
        if kind != b'blob' or mode.decode() not in MODES:
            raise Refusal(f'the release lists {name}, which is not a regular file in it')
        files[name] = (_git(work, 'cat-file', 'blob', rest.split(b'\t', 1)[0].decode(), own=True), MODES[mode.decode()])
    return files


def entry(content: bytes, mode: str) -> dict[str, str]:
    """Return the manifest entry of a file: the SHA-256 of its content, and its mode."""
    return {'sha256': hashlib.sha256(content).hexdigest(), 'mode': mode}


def digest(version: str, files: dict[str, dict[str, str]]) -> str:
    """Return the SHA-256 of the version and the files of a manifest, in a canonical encoding."""
    encoded = json.dumps({'version': version, 'files': files}, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(encoded.encode()).hexdigest()


def load_config(project: Path) -> dict[str, object]:
    """Return the project's ``agent-workflow.json`` as an object, or an empty one if it has none.

    Raises:
        Refusal: If the file is a symlink or not a regular file, is not valid JSON, or is not an object.
    """
    try:
        return common.load_json_object(project / CONFIG_FILE, missing_ok=True, refuse_symlink=True)
    except ValueError as error:
        raise Refusal(str(error)) from None


def manifest(config: dict[str, object]) -> tuple[str, dict[str, dict[str, str]], str] | None:
    """Return the version, the files and the digest of the ``sync`` object, or None if the project has none.

    Raises:
        Refusal: If the object does not have the shape that this tool writes, or a path is not canonical.
    """
    if 'sync' not in config:
        return None
    table = config['sync']
    if isinstance(table, dict):
        version, files, recorded = table.get('version'), table.get('files'), table.get('digest')
        if isinstance(version, str) and isinstance(recorded, str) and isinstance(files, dict) and all(
            canonical(name) and isinstance(value, dict) and set(value) == {'sha256', 'mode'}
            and all(isinstance(field, str) for field in value.values())
            for name, value in files.items()
        ):
            return version, files, recorded
    raise Refusal(f'the sync object of {CONFIG_FILE} is not a manifest that this tool wrote; restore it from Git')


def _refuse_redirected(project: Path, names: list[str]) -> None:
    """Raise Refusal if a path could lead outside the project, or something not a file stands in its way.

    A symlink at a path or above it would carry a write or a removal elsewhere. A directory at a path,
    or a file where a parent directory belongs, holds content that the release does not manage, and so
    does a parent that is another Git repository, such as a submodule.
    """
    for name in names:
        for parent in reversed(list(PurePosixPath(name).parents)[:-1]):
            path = project / parent
            if path.is_symlink() or (path.exists() and not path.is_dir()):
                raise Refusal(f'{name}: {parent} is a symlink or not a directory, so the sync could leave its path')
            if os.path.lexists(path / '.git'):
                raise Refusal(f'{name}: {parent} is another Git repository, such as a submodule, which the project '
                              'does not own')
        path = project / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise Refusal(f'{name} is a symlink or not a regular file, so the sync would replace what it does not own')


def _ignore_case(project: Path) -> bool:
    """Return whether Git treats paths in ``project`` case-insensitively."""
    done = common.run_git(project, 'config', '--bool', '--get', 'core.ignorecase', check=False)
    return done.returncode == 0 and done.stdout.strip() == b'true'


def _refuse_unclean(project: Path, names: list[str]) -> None:
    """Raise Refusal if Git reports any change, untracked file or ignored file at the named paths.

    Git holds a copy only of tracked, unchanged content, so only such a file may be replaced or removed.
    When ``core.ignorecase`` is enabled, pathspecs match case-insensitively so a case-variant on a
    case-insensitive volume cannot be overwritten. Any existing file on disk at a managed path must
    also be tracked at that exact spelling.
    """
    prefix = ':(literal,icase)' if _ignore_case(project) else ':(literal)'
    specs = [f'{prefix}{name}' for name in names]
    output = _git(
        project, 'status', '--porcelain=v1', '-z', '--untracked-files=all',
        '--ignored=matching', '--no-renames', '--', *specs,
    )
    entries = [line.decode(errors='replace') for line in output.split(b'\0') if line]
    unmanaged = sorted(line[3:] for line in entries if line[:2] in ('??', '!!'))
    changed = sorted(line[3:] for line in entries if line[:2] not in ('??', '!!'))
    if unmanaged:
        raise Refusal(f'untracked or ignored files stand at paths that the release manages: {unmanaged}')
    if changed:
        raise Refusal(f'commit or discard the changes in these paths first: {changed}')
    existing = [name for name in names if os.path.lexists(project / name)]
    if existing:
        listed = _git(project, '--literal-pathspecs', 'ls-files', '-z', '--', *existing)
        tracked = {os.fsdecode(item) for item in listed.split(b'\0') if item}
        untracked = sorted(set(existing) - tracked)
        if untracked:
            raise Refusal(f'untracked or ignored files stand at paths that the release manages: {untracked}')


def _mode(path: Path) -> str:
    """Return a file's mode as Git records it: ``755`` if its owner may execute it, otherwise ``644``."""
    return '755' if path.stat().st_mode & stat.S_IXUSR else '644'


def _state(path: Path) -> dict[str, str] | None:
    """Return the manifest entry of the regular file at ``path``, or None if there is none."""
    if path.is_symlink() or not path.is_file():
        return None
    return entry(path.read_bytes(), _mode(path))


def install(project: Path, release: Release) -> dict[str, list[str]]:
    """Install ``release`` into ``project``; return the paths that were added, replaced and removed.

    Every check runs before the first write.

    Raises:
        Refusal: If the project is not the root of a Git working tree, its configuration or manifest is
            invalid or inconsistent, or a check refuses a path.
    """
    project = project.resolve()
    root = Path(_git(project, 'rev-parse', '--show-toplevel').decode().strip()).resolve()
    if root != project:
        raise Refusal(f'{project} is not the root of its Git working tree, {root}')
    config = load_config(project)
    previous = manifest(config)
    if previous is not None and previous[2] != digest(previous[0], previous[1]):
        raise Refusal(f'the sync manifest in {CONFIG_FILE} does not match version {previous[0]}, so it cannot decide '
                      'which files to remove; restore it from Git')
    old = sorted(previous[1]) if previous else []
    dropped = sorted(set(old) - set(release.files))
    names = sorted(set(old) | set(release.files))
    _refuse_redirected(project, names)
    _refuse_unclean(project, [*names, CONFIG_FILE])
    files = {name: entry(content, mode) for name, (content, mode) in release.files.items()}
    config['sync'] = {'version': release.version, 'files': files, 'digest': digest(release.version, files)}
    text = (json.dumps(config, indent=2, ensure_ascii=False) + '\n').encode()
    changes: dict[str, list[str]] = {'added': [], 'replaced': [], 'removed': []}
    for name, (content, mode) in sorted(release.files.items()):
        current = _state(project / name)
        if current != files[name]:
            changes['added' if current is None else 'replaced'].append(name)
            common.write_atomic(project / name, content, common.checkout_permissions(mode), prefix='.sync-')
    for name in dropped:
        path = project / name
        if path.is_file():
            path.unlink()
            changes['removed'].append(name)
            _remove_empty_parents(project, path.parent)
    common.write_atomic(project / CONFIG_FILE, text, _config_mode(project), prefix='.sync-')
    return changes


def _config_mode(project: Path) -> int:
    """Return the permission bits that ``agent-workflow.json`` keeps: its own if it exists, else a checkout's."""
    path = project / CONFIG_FILE
    return stat.S_IMODE(path.stat().st_mode) if path.is_file() else common.checkout_permissions('644')


def _remove_empty_parents(project: Path, directory: Path) -> None:
    """Remove ``directory`` and each parent below ``project`` while it is empty."""
    while directory != project and not any(directory.iterdir()):
        directory.rmdir()
        directory = directory.parent


def check(project: Path) -> list[str]:
    """Return a problem for each synced file that no longer matches the manifest, and for a broken manifest.

    The problems of the conformance rules follow, each prefixed with its rule.

    Raises:
        Refusal: If the project has no manifest, or its configuration cannot be read.
    """
    project = project.resolve()
    config = load_config(project)
    found = manifest(config)
    if found is None:
        raise Refusal(f'{CONFIG_FILE} records no release; install one with sync.py PROJECT --ref TAG')
    version, files, recorded = found
    problems = []
    if recorded != digest(version, files):
        problems.append(f'{CONFIG_FILE}: the sync manifest does not match version {version}; restore it from Git')
    for name, expected in sorted(files.items()):
        path = project / name
        if common.has_symlink_parent(project, name):
            problems.append(f'{name}: lies below a symlink')
        elif path.is_symlink() or (path.exists() and not path.is_file()):
            problems.append(f'{name}: is not a regular file')
        elif not path.exists():
            problems.append(f'{name}: missing')
        else:
            current = entry(path.read_bytes(), _mode(path))
            if current['sha256'] != expected['sha256']:
                problems.append(f'{name}: edited; its content differs from version {version}')
            elif current['mode'] != expected['mode']:
                problems.append(f"{name}: mode {current['mode']}, but version {version} has {expected['mode']}")
    return problems + [f'conformance: {problem}' for problem in conformance.check(project, config)]


def main(argv: list[str] | None = None) -> int:
    """Install a release, or check the synced files.

    Args:
        argv: CLI arguments, defaulting to the process arguments.

    Returns:
        Zero on success, one when ``--check`` finds a problem, two when the command cannot run.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('project', type=Path, nargs='?', default=Path('.'), help='the project; default: .')
    parser.add_argument('--check', action='store_true', help='check the synced files against the manifest')
    parser.add_argument('--ref', help='the release tag to install, such as v1.2.3')
    parser.add_argument(
        '--source', help=f'the repository to install from, a URL or a local path; default: {DEFAULT_SOURCE}',
    )
    args = parser.parse_args(argv)
    if args.check and (args.ref or args.source):
        parser.error('--check takes no --ref or --source')
    if not args.check and not args.ref and not args.source:
        parser.error('name a release with --ref, or a local checkout with --source')
    try:
        if args.check:
            problems = check(args.project)
            for problem in problems:
                print(f'sync: {problem}', file=sys.stderr)
            if not problems:
                print('sync: every synced file matches its release, and the project conforms to it')
            return 1 if problems else 0
        with tempfile.TemporaryDirectory(prefix='sync-') as work:
            release = fetch(args.source or DEFAULT_SOURCE, args.ref, Path(work))
        previous = manifest(load_config(args.project))
        changes = install(args.project, release)
    except (Refusal, OSError) as error:
        print(f'sync: {error}', file=sys.stderr)
        return 2
    for kind, names in changes.items():
        for name in names:
            print(f'{kind} {name}')
    unchanged = len(release.files) - len(changes['added']) - len(changes['replaced'])
    print(f'sync: installed {release.version}; {unchanged} files unchanged. Review the diff, run the gates and commit.')
    report(args.project, release, None if previous is None else previous[0], changes['removed'])
    return 0


def report(project: Path, release: Release, previous: str | None, removed: list[str]) -> None:
    """Print the files that still name a removed file, and the release notes since the previous version.

    The install has already succeeded, so a failed search is reported and does not change the exit status.
    """
    try:
        found = references(project, removed, sorted(release.files))
    except (Refusal, OSError) as error:
        print(f'sync: could not search for references to the removed files: {error}', file=sys.stderr)
        found = {}
    for name, hits in found.items():
        base = PurePosixPath(name).name
        where = '' if base == name else f' at {name}'
        print(f'sync: these tracked files still name {base}, which the release removed{where}. '
              'Update each reference to a moved file:')
        for hit in hits:
            print(f'  {hit}')
    if previous is None or release.changelog is None:
        return
    if _version_key(previous) is None:
        print(f'sync: the previous version {previous} names no release, so read the sections of {CHANGELOG_FILE} '
              'that apply to it at the installed commit')
    notes = update_notes(release.changelog, previous, release.version)
    if not notes:
        return
    print(f'sync: the {CHANGELOG_FILE} of {release.version} since {previous} follows. Make the project\'s own '
          'changes that its update steps name:')
    for note in notes:
        print(f'\n{note}')


if __name__ == '__main__':
    sys.exit(main())
