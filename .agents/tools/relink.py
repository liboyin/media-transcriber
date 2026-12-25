#!/usr/bin/env python3
"""Repoint every Markdown link to a moved file or heading.

``relink.py OLD NEW`` rewrites each relative link whose target is ``OLD`` so that it points to ``NEW``. Both
are paths from the repository's root, each with an optional ``#fragment``:

- ``relink.py AGENTS.md#tests WORKFLOW.md#tests`` repoints the links to one heading.
- ``relink.py docs/old.md docs/new.md`` repoints every link to the file, and each link keeps its fragment.
- ``relink.py AGENTS.md#tests docs/tests.md`` repoints the links to a heading that became a whole file. They lose
  the fragment.

A link's label changes too when it is exactly the old file's name, such as ``AGENTS.md`` or ```AGENTS.md```.
It becomes the new file's name. ``check_docs.py`` counts neither change as a changed line, so a line that the
tool edits brings no old text into the scope of the style rules. Any other label stays as it is.

A link to the old heading from inside its own file, such as ``[the tests](#tests)``, is repointed too. When
a whole file moves, such a link keeps its target. A new
destination with a space or a parenthesis is written in angle brackets, so it stays a link.

The tool reads the Markdown files that ``check_docs.py`` checks, leaves links in code alone and skips a file
below a symlink. It replaces each file atomically and keeps its mode, so a failed write leaves the file whole.
It prints each file that it changed. Run ``check_docs.py`` afterwards: it reports a link
that still names a missing heading.

The exit status is 0 on success, 2 for invalid arguments or a failed Git command. The tool needs Python 3.9 or
later and Git. It uses only the standard library.
"""

from __future__ import annotations

import argparse
import functools
import os
import posixpath
import re
import stat
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote, unquote

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
# Write no bytecode beside the tools, as check_docs.py explains (T29).
_WROTE_BYTECODE, sys.dont_write_bytecode = sys.dont_write_bytecode, True
try:
    import check_docs  # noqa: E402
    import close_task  # noqa: E402
    import common  # noqa: E402
finally:
    sys.dont_write_bytecode = _WROTE_BYTECODE


def _target(value: str) -> tuple[str, str | None]:
    """Split a root-relative ``PATH#fragment`` argument into its normalized path and its fragment, or None.

    Raises:
        ValueError: If the path is empty, absolute, or leaves the repository.
    """
    path, hash_mark, fragment = value.partition('#')
    normal = posixpath.normpath(path) if path else ''
    if not normal or normal.startswith('/') or normal == '..' or normal.startswith('../'):
        raise ValueError(f'{value} is not a path inside the repository')
    return normal, fragment if hash_mark else None


# A character that ends a destination outside angle brackets.
_NEEDS_BRACKETS = re.compile(r'[\s()]')


def _label(label: str, old: str, new: str) -> str:
    """Return the label with the new file's name when it is exactly the old file's name, plain or in code."""
    old_name, new_name = posixpath.basename(old), posixpath.basename(new)
    for form in ('{}', '`{}`'):
        if label == form.format(old_name):
            return form.format(new_name)
    return label


def rewrite(name: str, label: str, destination: str, old: tuple[str, str | None],
            new: tuple[str, str | None]) -> tuple[str, str]:
    """Return a link's label and destination, repointed if the link in the file ``name`` targets ``old``.

    A destination with a scheme or an absolute path is left alone. A destination of only a fragment targets
    the file ``name`` itself. Paths are compared lexically, as Markdown resolves them.
    """
    bracketed = destination.startswith('<') and destination.endswith('>')
    value = destination[1:-1] if bracketed else destination
    path, hash_mark, fragment = value.partition('#')
    if path.startswith('/') or check_docs._SCHEME.match(path) or not (path or hash_mark):
        return label, destination
    directory = posixpath.dirname(name)
    target = posixpath.normpath(posixpath.join(directory, unquote(path))) if path else name
    old_path, old_fragment = old
    if not path and old_fragment is None:
        return label, destination
    if target != old_path or (old_fragment is not None and (not hash_mark or fragment != old_fragment)):
        return label, destination
    new_path, new_fragment = new
    relative = '' if new_path == name else posixpath.relpath(new_path, directory or '.')
    if '%' in path:
        relative = quote(relative, safe='/')
    # A link keeps its own fragment only when a whole file moves. A heading that became a file left it behind.
    whole_file = old_fragment is None and hash_mark
    kept = new_fragment if new_fragment is not None else (fragment if whole_file else None)
    if kept is None:
        # Without a fragment, a link inside its own file would be empty, so it names the file.
        rewritten = relative or posixpath.basename(name)
    else:
        rewritten = f'{relative}#{kept}'
    label = _label(label, old_path, new_path) if old_path != new_path else label
    return label, f'<{rewritten}>' if bracketed or _NEEDS_BRACKETS.search(rewritten) else rewritten


def _rewrite_in(name: str, old: tuple[str, str | None], new: tuple[str, str | None], label: str,
                destination: str) -> tuple[str, str]:
    """Return ``rewrite`` for one link of the file ``name``, in the argument order of ``rewrite_links``."""
    return rewrite(name, label, destination, old, new)


def relink(repo: Path, old: str, new: str) -> list[str]:
    """Repoint the links to ``old`` in every Markdown file of ``repo``; return a line for each changed file.

    Raises:
        ValueError: If an argument is not a path inside the repository, or only ``old`` names a fragment.
    """
    old_target, new_target = _target(old), _target(new)
    if old_target[1] is None and new_target[1] is not None:
        raise ValueError('name a fragment in OLD too, or in neither: a whole file cannot move to one heading')
    changes = []
    for name in check_docs.markdown_files(repo):
        if common.has_symlink_parent(repo, name):
            changes.append(f'skipped {name}, which lies below a symlink')
            continue
        text = (repo / name).read_text(encoding='utf-8')
        rewritten, count = close_task.rewrite_links(text, functools.partial(_rewrite_in, name, old_target, new_target))
        if count:
            path = repo / name
            common.write_atomic(path, rewritten.encode('utf-8'), stat.S_IMODE(path.stat().st_mode), prefix='.relink-')
            changes.append(f'rewrote {count} link{"" if count == 1 else "s"} in {name}')
    return changes


def main(argv: list[str] | None = None) -> int:
    """Repoint the links to one file or heading.

    Args:
        argv: CLI arguments, defaulting to the process arguments.

    Returns:
        Zero on success, two for invalid arguments or a failed Git command.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('old', help='the old target, a root-relative PATH or PATH#fragment')
    parser.add_argument('new', help='the new target, in the same form')
    parser.add_argument('--repo', type=Path, default=Path.cwd(), help='the repository; default: the working directory')
    args = parser.parse_args(argv)
    try:
        repo = Path(check_docs.git(args.repo, 'rev-parse', '--show-toplevel').strip()).resolve()
        changes = relink(repo, args.old, args.new)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        detail = os.fsdecode(error.stderr).strip() if isinstance(error, subprocess.CalledProcessError) else error
        print(f'relink: {detail}', file=sys.stderr)
        return 2
    for change in changes:
        print(change)
    changed = sum(change.startswith('rewrote') for change in changes)
    print(f'relink: {changed} files changed; run .agents/tools/check_docs.py')
    return 0


if __name__ == '__main__':
    sys.exit(main())
