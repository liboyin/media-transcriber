#!/usr/bin/env python3
"""Prepare a committed candidate for review, check a reviewer worktree, and land the reviewed commit.

The candidate is the range of commits from a base to a tip. ``prepare`` runs the gates on the tip and
gives the reviewer a fresh worktree at the same commit:

1. It refuses a source checkout with an uncommitted change or a new file that Git does not ignore, unless
   the path is one that ``worktree_gates.local_only`` declares. The tip is the checkout's ``HEAD``, and the
   base is its merge base with ``main`` unless ``--base`` names it. The base must be an ancestor of the tip,
   and the range must not be empty.
2. It creates a gate worktree at the tip in a temporary directory. It refuses a gitlink and a symlink that
   resolves outside the worktree, before any gate runs.
3. It runs ``scripts/run-gates.sh`` there, with ``PYTHONPATH`` set to the worktree, so ``check_coverage.py``
   measures that checkout. ``CHECK_DOCS_BASE`` names the base, so ``check_docs.py`` checks the style of
   every line that the range changes. A gate that moves ``HEAD`` or leaves a change that ``git status``
   shows fails the preparation, even when it exits 0. The gate worktree is then removed, with every ignored output.
4. It creates the reviewer worktree at the tip. Its record, in the worktree's own Git directory, holds the
   worktree's root, the base and the tip.

A follow-up names the reviewer worktree of the previous assessment with ``--previous``. That worktree must be
marked as reviewed, and its tip must be a strict ancestor of the new tip. Both preparations must have the same base.
A changed base needs a first assessment against the new destination history. The new
record holds that tip as the previous tip, so the delta of the follow-up starts where the reviewer stopped.

Neither worktree runs repository checkout hooks or system and global Git hooks: each is created without a
checkout and filled by ``git read-tree``.

``verify`` checks that a reviewer worktree is still a clean checkout of its tip at the recorded root. With
``--unfinished``, it also refuses a worktree that already holds a finished review. It prints
the root, the base, the tip and, for a follow-up, the previous tip. A subdirectory resolves to the root, and
every reviewer path uses the printed root. ``start`` verifies the worktree immediately before the reviewer
starts and marks it as started. ``finish`` verifies it again before the main agent accepts the verdict. It takes
the root, the base and the tip that ``start`` printed. It refuses another worktree, another candidate or a
worktree that was never started, and marks it as reviewed. Both print the same lines as ``verify``. ``remove``
removes a reviewer worktree that passes ``verify``. It refuses one with an ignored file, which could be
someone's only copy.

``land`` brings the reviewed change to a branch. It takes the base and the tip from the reviewer worktree of the
final review, which ``finish`` must have marked. The evidence commit must have that tip as its sole parent, and its
tree must equal the tip's tree, apart from an append to each named completion record, ``tasks/closed/<ID>.md``,
which keeps its mode and its reviewed bytes. It needs at least one record. The branch must still be at the reviewed
base, unless it already points to the evidence commit. The evidence commit's own ``.agents/tools/check_docs.py``
must pass on it, in a temporary worktree, with the reviewed base as its base, because the gates never saw the
appended text. ``land`` then fast-forwards the branch to exactly that commit.
It moves only the branch, never a checkout, so it refuses a branch that a worktree has checked out. Switch that
checkout to another branch, such as the work branch, first.

Configuration: the optional ``worktree_gates`` object of ``agent-workflow.json`` in the source checkout.

    {"worktree_gates": {"local_only": [".devcontainer/docker-compose.devcontainer.yaml"]}}

``local_only`` lists root-relative paths whose local changes the preparation expects and prints. An entry
also covers every path below it. The default is none.

Agentic operations are sequential, as WORKFLOW.md requires, and the tool assumes an ordinary repository. It
refuses a wrong input on which Git would succeed, if the result could certify or land the wrong work or lose
unique data. Examples are a follow-up from the tip itself, whose diff is empty, and a landing on a branch that
lacks the base. A visible failure that a rerun repairs, such as a Git error, stops it with Git's message.

The tool needs Python 3.9 or later and Git. It uses only the standard library.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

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
RECORD = 'worktree-gates.json'
NO_HOOKS = ('-c', f'core.hooksPath={os.devnull}')
NO_GLOBAL_CONFIG = common.NO_GLOBAL_CONFIG
# The project's one gate command, as WORKFLOW.md names it.
GATES = 'scripts/run-gates.sh'
CHECK_DOCS = '.agents/tools/check_docs.py'


class Changed(ValueError):
    """A worktree or a candidate that no longer matches what was gated or reviewed."""


@dataclass(frozen=True)
class Review:
    """The identity of one reviewer worktree, as its record holds it.

    Attributes:
        root: The worktree's root, as Git resolved it at the preparation.
        base: The base commit of the candidate.
        tip: The tip commit of the candidate, which the worktree checks out.
        previous: The tip of the previous assessment for a follow-up, or None.
    """

    root: str
    base: str
    tip: str
    previous: str | None = None

    def lines(self) -> str:
        """Return the lines that ``verify``, ``start`` and ``finish`` print, which ``dispatch.py`` parses."""
        previous = '' if self.previous is None else f'PREVIOUS {self.previous}\n'
        return f'ROOT {self.root}\nBASE {self.base}\nTIP {self.tip}\n{previous}'


def _git(root: Path, *arguments: str, no_global: bool = False) -> str:
    """Return the output of a git command run in ``root``."""
    return os.fsdecode(_git_bytes(root, *arguments, no_global=no_global))


def _git_bytes(root: Path, *arguments: str, no_global: bool = False) -> bytes:
    """Return the raw output of a git command run in ``root``."""
    return common.run_git(root, *arguments, no_global=no_global).stdout


def _checked_out(repo: Path, branch: str) -> list[str]:
    """Return the path of each worktree that has the local ``branch`` checked out."""
    path, found = '', []
    # Like every Git command of land, it reads no system or global configuration.
    for line in _git(repo, 'worktree', 'list', '--porcelain', no_global=True).splitlines():
        if line.startswith('worktree '):
            path = line.split(' ', 1)[1]
        elif line == f'branch refs/heads/{branch}':
            found.append(path)
    return found


def _is_ancestor(root: Path, ancestor: str, descendant: str) -> bool:
    """Return whether ``ancestor`` is an ancestor of ``descendant``, or the same commit."""
    command = ['git', '-C', str(root), 'merge-base', '--is-ancestor', ancestor, descendant]
    return subprocess.run(command, capture_output=True, check=False).returncode == 0


def _commit(root: Path, name: str) -> str:
    """Return the full hash of the commit that ``name`` names.

    Raises:
        ValueError: If ``name`` names no commit.
    """
    try:
        return _git(root, 'rev-parse', '--verify', '--quiet', f'{name}^{{commit}}').strip()
    except subprocess.CalledProcessError:
        raise ValueError(f'{name} names no commit') from None


def check_contained(worktree: Path, tip: str) -> None:
    """Raise ValueError if the tip holds a gitlink, or a symlink that resolves outside the worktree.

    A submodule's content is in no reviewed tree, and a link out of the tree lets a gate or the reviewer read
    files that no review sees.
    """
    entries = [entry.split('\t', 1) for entry in _git(worktree, 'ls-tree', '-r', '-z', tip).split('\0') if entry]
    gitlinks = [name for meta, name in entries if meta.startswith('160000 ')]
    if gitlinks:
        raise ValueError(f'{gitlinks} are gitlinks, such as submodules, whose content the review cannot see')
    root = worktree.resolve()
    escaping = [
        name for meta, name in entries
        if meta.startswith('120000 ') and not (worktree / name).resolve().is_relative_to(root)
    ]
    if escaping:
        raise ValueError(f'{escaping} are symlinks that resolve outside the worktree')


def changes(worktree: Path, tip: str) -> str:
    """Return how the worktree differs from a clean checkout of ``tip``, as git status shows it; empty if not.

    A change of a file's executable mode always counts. With ``core.filemode`` off, git status would hide it,
    and the reviewed or landed tree would then differ from the one that the gates and the reviewer saw.
    """
    moved = '' if _commit(worktree, 'HEAD') == tip else f'HEAD moved from {tip}\n'
    return moved + _git(worktree, '-c', 'core.filemode=true', 'status', '--porcelain', '--untracked-files=all')


def load_local_only(repo: Path) -> list[str]:
    """Return the paths that ``worktree_gates.local_only`` declares in the source checkout's configuration.

    Raises:
        ValueError: If the configuration is not valid UTF-8 JSON, or ``worktree_gates`` or ``local_only``
            does not have its expected shape.
    """
    config = common.load_json_object(repo / CONFIG_FILE, missing_ok=True)
    section = config.get('worktree_gates', {})
    local_only = section.get('local_only', []) if isinstance(section, dict) else None
    if not isinstance(local_only, list) or not all(isinstance(item, str) for item in local_only):
        raise ValueError(f'{CONFIG_FILE}: worktree_gates.local_only must be a list of strings')
    return list(local_only)


def dirty_paths(repo: Path) -> list[str]:
    """Return every path of the source checkout that differs from ``HEAD`` or is new and not ignored."""
    status = _git(repo, 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--no-renames')
    # Each entry is two status letters, a space and the path.
    return sorted(entry[3:] for entry in status.split('\0') if entry)


def _is_local(name: str, local_only: list[str]) -> bool:
    """Return whether ``name`` is a declared local path or lies below one."""
    for raw in local_only:
        path = raw.rstrip('/')
        if path and (name == path or name.startswith(f'{path}/')):
            return True
    return False


def resolve_range(repo: Path, base: str | None) -> tuple[str, str]:
    """Return the full hashes of the base and the tip, the source checkout's ``HEAD``.

    Raises:
        ValueError: If no base can be found, the base is not an ancestor of the tip, or the range is empty.
    """
    tip = _commit(repo, 'HEAD')
    if base is None:
        try:
            # The branch, not a tag that is also called main.
            base = _git(repo, 'merge-base', 'refs/heads/main', tip).strip()
        except subprocess.CalledProcessError:
            raise ValueError('the tip has no merge base with main; name the base with --base') from None
    else:
        base = _commit(repo, base)
    if not _is_ancestor(repo, base, tip):
        raise ValueError(f'the base {base} is not an ancestor of the tip {tip}')
    if base == tip:
        raise ValueError(f'the range from the base to the tip {tip} is empty; commit the candidate on a work branch')
    return base, tip


def _add_worktree(repo: Path, worktree: Path, tip: str) -> None:
    """Create a detached worktree at ``tip`` without running checkout or global Git hooks.

    ``git worktree add`` runs the post-checkout hook only when it checks files out, and ``git read-tree``
    runs none. Isolating system and global Git configuration also stops Git 2.56 ``hook.<name>.command``
    hooks configured there.
    """
    _git(repo, *NO_HOOKS, 'worktree', 'add', '--detach', '--no-checkout', str(worktree), tip, no_global=True)
    _git(worktree, *NO_HOOKS, 'read-tree', '--reset', '-u', tip, no_global=True)


def _record_path(worktree: Path) -> Path:
    """Return where the record of a reviewer worktree lives: its own git directory, outside its files."""
    return Path(_git(worktree, 'rev-parse', '--absolute-git-dir').strip()) / RECORD


def _toplevel(worktree: Path) -> str:
    """Return the root of the worktree that holds ``worktree``, as Git resolves it."""
    return _git(worktree, 'rev-parse', '--show-toplevel').strip()


def _read(worktree: Path) -> dict[str, object]:
    """Return the record of a reviewer worktree.

    Raises:
        ValueError: If the path is in no worktree, the worktree has no record of this tool, or the record is
            damaged. A damaged record stops the command, and the worktree is kept.
    """
    try:
        path = _record_path(worktree)
        data = path.read_bytes()
    except (OSError, subprocess.CalledProcessError):
        raise ValueError(f'{worktree} is not a reviewer worktree that this tool prepared') from None
    try:
        # UnicodeDecodeError and JSONDecodeError are both ValueErrors, so either damage reaches the message below.
        record = json.loads(data.decode('utf-8'))
    except ValueError:
        record = None
    names = ('root', 'base', 'tip')
    if (
        not isinstance(record, dict)
        or not all(isinstance(record.get(name), str) for name in names)
        or not isinstance(record.get('previous'), (str, type(None)))
    ):
        raise ValueError(f'{path} is damaged; prepare a fresh reviewer worktree')
    return record


def _write(worktree: Path, record: dict[str, object]) -> None:
    """Write the record of a reviewer worktree."""
    _record_path(worktree).write_text(json.dumps(record), encoding='utf-8')


def run_gates(worktree: Path, base: str) -> bool:
    """Run ``scripts/run-gates.sh`` in the worktree and return whether it passed.

    ``PYTHONPATH`` names the worktree, and ``CHECK_DOCS_BASE`` names the base of the candidate, so that a
    ``changed_lines_only`` file is style-checked on every line that the range changes, not only on uncommitted
    lines, of which a clean worktree has none.

    Raises:
        ValueError: If the tip has no ``scripts/run-gates.sh``. A project that still keeps the script at the root
            learns where it moved.
    """
    if not (worktree / GATES).is_file():
        hint = ''
        if (worktree / 'run-gates.sh').exists():
            hint = '; the gate command moved there from the root, so git mv it and make it cd to its parent directory'
        raise ValueError(f'the tip has no {GATES}{hint}')
    env = {**os.environ, 'PYTHONPATH': str(worktree), 'CHECK_DOCS_BASE': base}
    status = subprocess.run([GATES], cwd=worktree, env=env, stdin=subprocess.DEVNULL).returncode
    print(f"{'PASSED' if status == 0 else 'FAILED'} {GATES}", flush=True)
    return status == 0


def gate(repo: Path, base: str, tip: str) -> bool:
    """Run the gates for ``base..tip`` in a temporary worktree at ``tip``, then remove it; return whether they passed.

    Raises:
        ValueError: If the worktree is not contained, as ``check_contained`` checks.
        Changed: If the gates moved ``HEAD`` or left a change that git status shows.
    """
    with tempfile.TemporaryDirectory(prefix='worktree-gates-') as parent:
        worktree = Path(parent) / 'gates'
        _add_worktree(repo, worktree, tip)
        try:
            check_contained(worktree, tip)
            if not run_gates(worktree, base):
                return False
            changed = changes(worktree, tip)
            if changed:
                raise Changed(f'the gates changed the gate worktree:\n{changed}')
            return True
        finally:
            # Nothing that the gates leave is reviewed, so the worktree goes with every ignored file.
            _git(repo, *NO_HOOKS, 'worktree', 'remove', '--force', str(worktree), no_global=True)


def prepare(repo: Path, worktree: Path, base: str | None, previous: Path | None = None) -> Review | None:
    """Gate the candidate and create the reviewer worktree; return its identity, or None on a failed gate.

    Args:
        repo: The source checkout, whose ``HEAD`` is the tip.
        worktree: A new path for the reviewer worktree.
        base: The base commit, or None for the merge base with ``main``.
        previous: For a follow-up, the reviewer worktree of the previous assessment, or None.

    Raises:
        ValueError: If ``worktree`` lies inside or contains ``repo`` or is occupied, the source checkout is
            dirty outside its declared local paths, the range is unusable, the previous worktree was not reviewed or
            its tip is no strict ancestor of the tip, or the gate worktree is not contained.
        Changed: If the gates changed their worktree, or the previous worktree changed after its preparation.
    """
    repo = Path(_toplevel(repo)).resolve()
    resolved_worktree = worktree.resolve()
    if resolved_worktree.is_relative_to(repo) or repo.is_relative_to(resolved_worktree):
        raise ValueError(f'reviewer worktree {worktree} must lie outside the repository {repo}')
    # Git refuses such a path too, but only after the gates ran. It accepts an empty directory.
    if worktree.exists() and not (worktree.is_dir() and not any(worktree.iterdir())):
        raise ValueError(f'{worktree} already exists; name a new path for the reviewer worktree')
    local_only = load_local_only(repo)
    dirty = dirty_paths(repo)
    forgotten = [name for name in dirty if not _is_local(name, local_only)]
    if forgotten:
        raise ValueError(f'{forgotten} are not committed; commit them, or declare a local-only path')
    for name in dirty:
        print(f'worktree_gates: the local change in {name} stays out of the review, as local_only declares')
    base, tip = resolve_range(repo, base)
    earlier = None if previous is None else reviewed(previous)
    # A follow-up from the tip itself, or from a tip off the branch, would show the reviewer a wrong delta.
    if earlier is not None and (earlier.tip == tip or not _is_ancestor(repo, earlier.tip, tip)):
        raise ValueError(f'the previous tip {earlier.tip} is not a strict ancestor of the tip {tip}')
    # A merge can discard a change on the new base without changing the previous tip's tree.
    if earlier is not None and earlier.base != base:
        raise ValueError(
            f'the base changed from {earlier.base} to {base}; prepare without --previous for a full assessment',
        )
    if not gate(repo, base, tip):
        return None
    _add_worktree(repo, worktree, tip)
    review = Review(_toplevel(worktree), base, tip, None if earlier is None else earlier.tip)
    _write(worktree, {'root': review.root, 'base': base, 'tip': tip, 'previous': review.previous})
    return review


def verify(worktree: Path, *, unfinished: bool = False) -> Review:
    """Return the identity of a reviewer worktree, after checking that it is a clean checkout of its tip.

    ``worktree`` may be a subdirectory. The returned root is the worktree's, which every reviewer path uses.
    With ``unfinished``, a worktree that already holds a finished review is refused.

    Raises:
        ValueError: If the path is in no reviewer worktree that this tool prepared.
        Changed: If the worktree's root moved, its ``HEAD`` moved, git status shows a change, or
            ``unfinished`` is set and the worktree already holds a finished review.
    """
    record = _read(worktree)
    previous = record.get('previous')
    review = Review(
        str(record['root']), str(record['base']), str(record['tip']), None if previous is None else str(previous),
    )
    root = _toplevel(worktree)
    if root != review.root:
        raise Changed(f'the reviewer worktree was prepared at {review.root}, not at {root}')
    changed = changes(Path(root), review.tip)
    if changed:
        raise Changed(f'the reviewer worktree changed after the preparation:\n{changed}')
    if unfinished and record.get('reviewed'):
        raise Changed('this worktree already holds a finished review; prepare a fresh worktree for another review')
    return review


def start(worktree: Path) -> Review:
    """Verify an unfinished reviewer worktree immediately before dispatch, and mark it as started.

    Raises:
        ValueError: If the path is in no reviewer worktree that this tool prepared.
        Changed: If the worktree changed after the preparation or already has a finished review.
    """
    review = verify(worktree, unfinished=True)
    _write(worktree, {**_read(worktree), 'started': True})
    return review


def finish(worktree: Path, root: str, base: str, tip: str) -> Review:
    """Verify a reviewer worktree before the verdict is accepted, and mark it as reviewed.

    ``root``, ``base`` and ``tip`` are what ``start`` printed and the reviewer was given. A worktree that was
    substituted for the one that the reviewer started in has another root, holds another candidate, or has a
    record without the mark of ``start``.

    Raises:
        ValueError: If the path is in no reviewer worktree that this tool prepared, or a revision names no commit.
        Changed: If the worktree changed, is another worktree, holds another candidate, or was never started.
    """
    review = verify(worktree)
    if os.path.realpath(root) != review.root:
        raise Changed(f'the reviewer worktree is at {review.root}, not at {root}, where the reviewer started')
    given = _commit(Path(review.root), base), _commit(Path(review.root), tip)
    if given != (review.base, review.tip):
        raise Changed(
            f'the reviewer worktree holds the candidate from {review.base} to {review.tip}, not the one from '
            f'{given[0]} to {given[1]} that the reviewer was given',
        )
    record = _read(worktree)
    if not record.get('started'):
        raise Changed(f'the reviewer worktree at {review.root} was never started, so no reviewer assessed it')
    _write(worktree, {**record, 'reviewed': True})
    return review


def reviewed(worktree: Path) -> Review:
    """Return the identity of a reviewer worktree that ``finish`` marked as reviewed.

    Raises:
        ValueError: If the path is in no reviewer worktree that this tool prepared, or it was not reviewed.
        Changed: If the worktree changed after the preparation.
    """
    review = verify(worktree)
    if not _read(worktree).get('reviewed'):
        raise ValueError(f'no reviewer assessed the reviewer worktree at {review.root}; finish marks a review')
    return review


def _refuse_ignored(worktree: Path) -> None:
    """Raise Changed if ``worktree`` holds any ignored file, which ``git worktree remove`` would delete."""
    status = _git(worktree, 'status', '--porcelain=v1', '-z', '--ignored', '--untracked-files=all')
    ignored = sorted(entry[3:] for entry in status.split('\0') if entry.startswith('!! '))
    if ignored:
        raise Changed(f'the reviewer worktree holds the ignored files {ignored}, which git would delete')


def remove(repo: Path, worktree: Path) -> None:
    """Remove a reviewer worktree that passes ``verify`` and holds no ignored file, which git would delete.

    Raises:
        ValueError: If the worktree has no record of this tool.
        Changed: If it changed after the preparation, or holds an ignored file.
    """
    verify(worktree)
    _refuse_ignored(worktree)
    _git(repo, *NO_HOOKS, 'worktree', 'remove', str(worktree), no_global=True)


def evidence_doc_problems(repo: Path, base: str, commit: str) -> list[str]:
    """Run the evidence commit's ``check_docs.py`` in a temporary worktree at it; return why it failed, if it did.

    The base is the reviewed base, as the gates had it, so each appended line of a record under
    ``changed_lines_only`` is checked too. The worktree goes afterwards, with every ignored output.

    Raises:
        ValueError: If the worktree is not contained, as ``check_contained`` checks.
    """
    with tempfile.TemporaryDirectory(prefix='worktree-gates-') as parent:
        worktree = Path(parent) / 'evidence'
        _add_worktree(repo, worktree, commit)
        try:
            check_contained(worktree, commit)
            if not (worktree / CHECK_DOCS).is_file():
                return [f'{commit} has no {CHECK_DOCS}, which checks the appended evidence']
            result = subprocess.run(
                [sys.executable, CHECK_DOCS, '--base', base], cwd=worktree, capture_output=True, text=True,
                stdin=subprocess.DEVNULL,
            )
        finally:
            _git(repo, *NO_HOOKS, 'worktree', 'remove', '--force', str(worktree), no_global=True)
    if result.returncode == 0:
        return []
    report = (result.stdout + result.stderr).strip()
    return [f'{CHECK_DOCS} fails on {commit}; fix the record and amend the evidence commit:\n{report}']


def merge_problems(repo: Path, reviewed: str, commit: str, records: list[str]) -> list[str]:
    """Return why ``commit`` holds more than the reviewed tip plus an append to each named record.

    Each named record must be a regular file in both trees, with the same mode, whose reviewed bytes are
    a strict prefix of its new bytes. Every other path must be identical, so a removed or renamed record,
    a rewritten acceptance criterion and any other edit are reported.
    """
    problems = []
    raw = _git(repo, 'diff-tree', '-r', '-z', '--no-renames', reviewed, commit)
    fields = [field for field in raw.split('\0') if field]
    # Each change is a header ':old-mode new-mode old-blob new-blob status' and a path.
    changed = {name: header[1:].split(' ') for header, name in zip(fields[0::2], fields[1::2])}
    for name, (old_mode, new_mode, old_blob, new_blob, status) in sorted(changed.items()):
        if name not in records:
            problems.append(f'{name} differs from the reviewed tip')
        elif status != 'M' or old_mode != new_mode or old_mode not in ('100644', '100755'):
            problems.append(f'{name} is not the same regular file, with the same mode, as at the reviewed tip')
        elif not _git_bytes(repo, 'cat-file', 'blob', new_blob).startswith(
            _git_bytes(repo, 'cat-file', 'blob', old_blob),
        ):
            problems.append(f'{name} does not keep its reviewed bytes; only an append is allowed')
    problems += [f'{name} gains no verdict or evidence' for name in records if name not in changed]
    return problems


def land(
    repo: Path, worktree: Path, commit: str, records: list[str], branch: str, *, remove_worktree: bool = False,
) -> list[str]:
    """Fast-forward ``branch`` to ``commit``, the evidence commit on the tip of the final review.

    Every check runs before the ref moves, so a refusal leaves the branch where it was. A new landing also
    runs the evidence commit's ``check_docs.py``, which the gates never ran on the appended text. When
    ``remove_worktree`` is true, the reviewer worktree is also checked for ignored files before
    moving the branch and removed after landing.

    Returns:
        The problems that stopped the landing; the branch moved only if there are none.

    Raises:
        ValueError: If no record is named, a name is not a completion record, the worktree was not reviewed,
            a revision names no commit, or the evidence commit's worktree is not contained.
        Changed: If the reviewer worktree changed after the preparation, or ``remove_worktree`` is true
            and it holds an ignored file.
    """
    if not records:
        raise ValueError('name the completion record of each task with --record; each one gains the verdict')
    others = [name for name in records if not re.fullmatch(r'tasks/closed/[^/]+\.md', name)]
    if others:
        raise ValueError(f'{others} are no completion records; a record is tasks/closed/<ID>.md')
    review = reviewed(worktree)
    commit = _commit(repo, commit)
    # Comparing hashes refuses a rewritten tip with the reviewed tree, and a merge that brings other commits.
    parents = _git(repo, 'rev-list', '--parents', '-n', '1', commit).split()[1:]
    if parents != [review.tip]:
        return [f'{commit} has the parents {parents}; the evidence commit needs the reviewed tip {review.tip} alone']
    problems = merge_problems(repo, review.tip, commit, records)
    if problems:
        return problems
    old = _commit(repo, f'refs/heads/{branch}')
    # An already landed evidence commit is a safe retry. Any new landing must use the exact reviewed base.
    if old != commit:
        if not _is_ancestor(repo, old, commit):
            return [
                f'{branch} moved to {old}, which {commit} does not contain; integrate it and obtain a full assessment',
            ]
        if old != review.base:
            if _is_ancestor(repo, old, review.base):
                return [
                    f'{branch} is at {old}, not the reviewed base {review.base}; '
                    'land the prerequisite change below it first',
                ]
            return [
                f'{branch} is at {old}, not the reviewed base {review.base}; '
                'integrate the destination and obtain a full assessment against its current tip',
            ]
        holders = _checked_out(repo, branch)
        if holders:
            return [
                f'{branch} is checked out in {", ".join(holders)}; switch that checkout to another branch, '
                'such as the work branch, and land again',
            ]
        problems = evidence_doc_problems(repo, review.base, commit)
        if problems:
            return problems
    if remove_worktree:
        _refuse_ignored(worktree)
    if old != commit:
        # Git also refuses a branch that a worktree uses, so no checkout changes. It moves only the ref.
        _git(repo, *NO_HOOKS, 'branch', '--force', branch, commit, no_global=True)
    if remove_worktree:
        _git(repo, *NO_HOOKS, 'worktree', 'remove', str(worktree), no_global=True)
    return []


def main(argv: list[str] | None = None) -> int:
    """Run one subcommand.

    Args:
        argv: CLI arguments, defaulting to the process arguments.

    Returns:
        Zero on success. One when a gate failed, a worktree or a candidate changed, or the landing was refused.
        Two when the command could not run, such as for a dirty checkout, an unusable range or a git error.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        '--repo', type=Path, default=Path.cwd(), help='the source checkout; default: the working directory',
    )
    commands = parser.add_subparsers(dest='command', required=True)
    preparing = commands.add_parser('prepare', help='gate the tip and create the reviewer worktree')
    preparing.add_argument('worktree', type=Path, help='a new path outside the repository, for the reviewer worktree')
    preparing.add_argument('--base', help="the base commit; default: the merge base of main and the tip")
    preparing.add_argument(
        '--previous', type=Path, metavar='WORKTREE',
        help='for a follow-up: the reviewer worktree of the previous assessment, which finish marked',
    )
    verifying = commands.add_parser('verify', help='check a reviewer worktree and print its root, base and tip')
    verifying.add_argument('worktree', type=Path)
    verifying.add_argument(
        '--unfinished', action='store_true', help='refuse a worktree that already holds a finished review',
    )
    starting = commands.add_parser(
        'start', help='verify a reviewer worktree immediately before the reviewer starts, and mark it as started',
    )
    starting.add_argument('worktree', type=Path)
    finishing = commands.add_parser(
        'finish', help='verify a started reviewer worktree before the verdict is accepted, and mark it as reviewed',
    )
    finishing.add_argument('worktree', type=Path)
    finishing.add_argument('--root', required=True, help='the root that start printed')
    finishing.add_argument('--base', required=True, help='the base that the reviewer was given')
    finishing.add_argument('--tip', required=True, help='the tip that the reviewer was given')
    removing = commands.add_parser('remove', help='remove a reviewer worktree that prepare made')
    removing.add_argument('worktree', type=Path)
    landing = commands.add_parser('land', help='check the evidence commit and fast-forward the branch to it')
    landing.add_argument('worktree', type=Path, help='the reviewer worktree of the final review')
    landing.add_argument('commit', help='the evidence commit, whose sole parent is the reviewed tip')
    landing.add_argument(
        '--record', action='append', required=True, help='a completion record that gains evidence; repeatable',
    )
    landing.add_argument('--branch', default='main', help='the branch to fast-forward; default: main')
    landing.add_argument(
        '--remove', action='store_true',
        help='also remove the reviewer worktree after landing (refused before landing if it holds an ignored file)',
    )
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    try:
        if args.command == 'prepare':
            previous = None if args.previous is None else args.previous.resolve()
            review = prepare(repo, args.worktree.resolve(), args.base, previous)
            if review is None:
                return 1
            print(f'{review.lines()}REVIEWER WORKTREE {review.root}')
        elif args.command == 'verify':
            print(verify(args.worktree.resolve(), unfinished=args.unfinished).lines(), end='')
        elif args.command == 'start':
            print(start(args.worktree.resolve()).lines(), end='')
        elif args.command == 'finish':
            print(finish(args.worktree.resolve(), args.root, args.base, args.tip).lines(), end='')
        elif args.command == 'remove':
            remove(repo, args.worktree.resolve())
        else:
            commit = _commit(repo, args.commit)
            problems = land(
                repo, args.worktree.resolve(), commit, args.record, args.branch, remove_worktree=args.remove,
            )
            for problem in problems:
                print(f'worktree_gates: {problem}', file=sys.stderr)
            if problems:
                return 1
            print(f'LANDED {args.branch} {commit}')
    except Changed as error:
        print(f'worktree_gates: {error}', file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as error:
        print(f'worktree_gates: {os.fsdecode(error.stderr or b"").strip() or error}', file=sys.stderr)
        return 2
    except (OSError, ValueError) as error:
        print(f'worktree_gates: {error}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
