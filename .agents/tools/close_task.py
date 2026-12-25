#!/usr/bin/env python3
"""Close a task's file: move it to tasks/closed/, drop its index line, and fix every link that the move broke.

``close_task.py ID`` does the mechanical steps of closing a task under the task rules (tasks/README.md):

1. Move ``tasks/open/ID.md`` to ``tasks/closed/ID.md``.
2. Remove the task's line from the index of ``tasks/TODO.md``.
3. Rewrite each relative link that the move changed. Inside the record, a link to a sibling open task becomes
   ``../open/<ID>.md``, and a link to a closed task becomes ``<ID>.md``. In every other Markdown file, a link
   to the task points to its closed file. A link in code is left alone, and a link keeps its fragment.

It stages nothing: the Git index stays as it was, so no other commit takes a part of the closing along. Stage
both paths of the move and each file that it names with the closing commit.

It prints each file that it changed, and the steps that are left to the agent: the Outcome line, the record's
sections, the documents that the task made stale and the staging. It changes nothing when a check refuses: an
ID that is not a task ID, a task with no open file, a task that is already closed, or a file that Git would not
move, such as an untracked one.

The tool needs Python 3.9 or later and Git. It uses only the standard library.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable
from urllib.parse import quote, unquote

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

OPEN, CLOSED = 'tasks/open', 'tasks/closed'
# A code span opens and closes with backtick runs of the same length, as in CommonMark.
_CODE_SPAN = re.compile(r'(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)')


def _rewrite_destination(destination: str, old_dir: str, new_dir: str, moved: bool, old: str, new: str) -> str:
    """Return a link destination as seen from ``new_dir``, or unchanged when the move does not affect it.

    ``old_dir`` is the directory the destination was written from. A destination with a scheme, an absolute
    path or only a fragment is left alone. Paths are compared lexically, as Markdown resolves them.
    """
    bracketed = destination.startswith('<') and destination.endswith('>')
    value = destination[1:-1] if bracketed else destination
    path, hash_mark, fragment = value.partition('#')
    if not path or path.startswith('/') or check_docs._SCHEME.match(path):
        return destination
    target = os.path.normpath(os.path.join(old_dir, unquote(path)))
    if target == old:
        target = new
    elif not moved:
        return destination
    relative = os.path.relpath(target, new_dir or '.')
    if relative == os.path.normpath(unquote(path)):
        return destination
    # A destination that was percent-encoded stays encoded.
    rewritten = (quote(relative, safe='/') if '%' in path else relative) + hash_mark + fragment
    return f'<{rewritten}>' if bracketed else rewritten


def rewrite_links(text: str, rewrite: Callable[[str, str], tuple[str, str]]) -> tuple[str, int]:
    """Rewrite the inline links and link definitions of a Markdown text; return it and the count of changes.

    ``rewrite`` takes a link's label and destination, and returns them, changed or not. A definition's label
    names a reference, so only its destination changes. Lines in code blocks, and code spans within a line,
    are left alone.
    """
    lines = text.split('\n')
    count = 0

    def definition(match: re.Match[str]) -> str:
        nonlocal count
        _, rewritten = rewrite(match[1], match[2])
        if rewritten == match[2]:
            return match[0]
        count += 1
        return match[0][:match.start(2) - match.start()] + rewritten + match[0][match.end(2) - match.start():]

    for number, kind, _ in check_docs.classify(text):
        if kind == 'skip':
            continue
        line = lines[number - 1]
        if check_docs._DEFINITION.match(line):
            lines[number - 1] = check_docs._DEFINITION.sub(definition, line)
            continue
        # Code spans are masked, with their length kept, so that a link inside one is not found. A link whose
        # label holds code is still found, and the edit applies to the original line at the same offsets.
        masked = _CODE_SPAN.sub(lambda span: '\0' * len(span[0]), line)
        edited, last = [], 0
        for match in check_docs._LINK.finditer(masked):
            old_label, old_destination = line[slice(*match.span(1))], line[slice(*match.span(2))]
            label, destination = rewrite(old_label, old_destination)
            if (label, destination) == (old_label, old_destination):
                continue
            count += 1
            edited += [line[last:match.start(1)], label, line[match.end(1):match.start(2)], destination]
            last = match.end(2)
        lines[number - 1] = ''.join(edited) + line[last:]
    return '\n'.join(lines), count


def _rewrite_text(text: str, old_dir: str, new_dir: str, moved: bool, old: str, new: str) -> tuple[str, int]:
    """Rewrite the destinations that the move of ``old`` to ``new`` changed; return the text and the count."""
    return rewrite_links(
        text, lambda label, destination: (label, _rewrite_destination(destination, old_dir, new_dir, moved, old, new)),
    )


def close(repo: Path, task: str) -> list[str]:
    """Move the task's file, drop its index line and rewrite the links; return a line for each change.

    The edits stay in the working tree. The Git index is not changed.

    Raises:
        ValueError: If ``task`` is not a task ID, has no open file, or is already closed.
        subprocess.CalledProcessError: If Git would refuse to move the file.
        OSError: If the move or an edit fails.
    """
    config = check_docs.load_config(repo)
    if not re.fullmatch(config.task_id, task):
        raise ValueError(f'{task} is not a task ID')
    old, new = f'{OPEN}/{task}.md', f'{CLOSED}/{task}.md'
    if not (repo / old).is_file():
        raise ValueError(f'{old} does not exist')
    if (repo / new).exists():
        raise ValueError(f'{new} already exists')
    index = repo / check_docs.INDEX_FILE
    # A link could carry the edit to a file that this checkout's history cannot restore.
    if index.is_symlink() or common.has_symlink_parent(repo, check_docs.INDEX_FILE):
        raise ValueError(f'{check_docs.INDEX_FILE} is a symlink or lies below one; edit it by hand')
    # The move comes first: if it is refused or fails, no file has been edited yet. ``git mv`` would stage the
    # move without the edits below, so Git only checks it (T77).
    check_docs.git(repo, 'mv', '--dry-run', old, new)
    # Listed before the move, because an ignore rule can hide the moved file, which is not tracked yet.
    names = [new if name == old else name for name in check_docs.markdown_files(repo)]
    (repo / old).rename(repo / new)
    changes = [f'moved {old} to {new}']
    if index.is_file():
        lines = index.read_text(encoding='utf-8').split('\n')
        pattern = re.compile(r'- \[' + re.escape(task) + r'\]\(open/' + re.escape(task) + r'\.md\)')
        kept = [line for line in lines if not pattern.match(line)]
        if len(kept) != len(lines):
            index.write_text('\n'.join(kept), encoding='utf-8')
            changes.append(f'removed the index line from {check_docs.INDEX_FILE}')
    for name in names:
        if common.has_symlink_parent(repo, name):
            changes.append(f'skipped {name}, which lies below a symlink')
            continue
        moved = name == new
        directory = os.path.dirname(name)
        text = (repo / name).read_text(encoding='utf-8')
        rewritten, count = _rewrite_text(text, OPEN if moved else directory, directory, moved, old, new)
        if count:
            (repo / name).write_text(rewritten, encoding='utf-8')
            changes.append(f'rewrote {count} link{"" if count == 1 else "s"} in {name}')
    return changes


def main(argv: list[str] | None = None) -> int:
    """Close one task's file.

    Args:
        argv: CLI arguments, defaulting to the process arguments.

    Returns:
        Zero when the file was moved, two when a check refused or Git failed.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('task', help='the task ID, such as T12')
    parser.add_argument('--repo', type=Path, default=Path.cwd(), help='the repository; default: the working directory')
    args = parser.parse_args(argv)
    try:
        repo = Path(check_docs.git(args.repo, 'rev-parse', '--show-toplevel').strip()).resolve()
        changes = close(repo, args.task)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        detail = os.fsdecode(error.stderr).strip() if isinstance(error, subprocess.CalledProcessError) else error
        print(f'close_task: {detail}', file=sys.stderr)
        return 2
    for change in changes:
        print(change)
    print(
        'close_task: left to you: replace the priority line with an **Outcome:** line, append the closed sections, '
        'update the documents that the task made stale, stage both paths of the move and each file named above, '
        'and run .agents/tools/check_docs.py.',
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
