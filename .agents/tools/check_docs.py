#!/usr/bin/env python3
r"""Check the Markdown documentation: links, task files and the style rules that a tool can check.

Run it from the repository before every commit that touches a Markdown file. It prints one line for
each problem, as ``path:line: rule: message``.

Links: each relative link resolves inside the repository, and each anchor exists in its target file,
as a heading or as an HTML anchor tag such as ``<a id="d54"></a>``. A link spells its path in the case that Git
lists, because Linux tells ``Tests/`` from ``tests/`` and a usual macOS volume does not.

Tasks: each file in ``tasks/open/`` has one line in the index of ``tasks/TODO.md``, no ID is both open
and closed, the name of a task file is a task ID, and its title starts with that ID.

Style: the rules of STYLE.md that need no judgment. Every sentence in prose or a list item has a limit
of 35 words. Code, tables, headings, block quotes and
YAML front matter are exempt. In the files that the configuration names as not rewritten as a whole,
only changed lines are checked: lines that ``git diff <base>`` adds, and every line of an untracked
file. Pass ``--base COMMIT`` to check committed edits against a base commit. Without it, the base is the
environment variable ``CHECK_DOCS_BASE`` if it is set and not empty, and otherwise ``HEAD``.
``worktree_gates.py prepare`` sets that variable to the candidate's base when it runs the gates, so committed
edits stay in scope without a change to ``scripts/run-gates.sh``. A CI job can set it to its own base.
A line whose only change is the destination of a link does not count as changed, so that a moved file
does not bring the old text that links to it back into scope. A label that is only a Markdown file's name,
such as ``AGENTS.md``, may change with it, as ``relink.py`` changes it.

Configuration: the optional ``check_docs`` object of ``agent-workflow.json`` at the root of the
repository. Every key is optional.

    {"check_docs": {
        "changed_lines_only": ["DESIGN.md", "tasks/closed/"],
        "tasks": {
            "id": "T\\d+",
            "title_separators": [":"],
            "exempt": ["tasks/closed/an-old-record.md"]
        }
    }}

``changed_lines_only`` lists path prefixes, and its default is none. ``tasks.id`` is a regular
expression that matches a whole task ID, and ``tasks.title_separators`` lists each text that may follow
the ID in a title. The values above are their defaults. ``tasks.exempt`` lists the task files that the
task rules skip, and its default is none.

The tool needs Python 3.9 or later and Git. It uses only the standard library.

With ``--references``, it runs no check. It lists each line that links to a file, a directory or a
heading, for example ``--references AGENTS.md`` or ``--references 'WORKFLOW.md#governance-files'``. The
path is relative to the root of the repository. A file query includes the links to its headings.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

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
INDEX_FILE = 'tasks/TODO.md'
SENTENCE_WORDS, PARAGRAPH_SENTENCES = 35, 7

_ITEM = re.compile(r'\s*(?:[-*+]|\d+\.)\s+')
_FENCE = re.compile(r'\s*(`{3,}|~{3,})(.*)')
_QUOTE = re.compile(r' {0,3}> ?')
_ATX_HEADING = re.compile(r' {0,3}#{1,6}(?:\s|$)')
_CODE = re.compile(r'`[^`]*`')
# A destination is in angle brackets, or it has no spaces and at most one level of balanced parentheses.
_DESTINATION = r'(<[^<>]*>|(?:[^()\s]|\([^()\s]*\))*)'
_TITLE = r"""(?:\s+(?:"[^"]*"|'[^']*'|\([^()]*\)))?"""
_LINK = re.compile(r'\[([^\]]*)\]\(\s*' + _DESTINATION + _TITLE + r'\s*\)')
_REFERENCE = re.compile(r'\[([^\]]+)\]\[([^\]]*)\]')
_DEFINITION = re.compile(r'\s{0,3}\[([^\]]+)\]:\s*' + _DESTINATION + _TITLE + r'\s*$')
_SCHEME = re.compile(r'[A-Za-z][A-Za-z0-9+.-]*:')
# A sentence ends at a full stop, a question mark or an exclamation mark, also inside closing markup.
_SENTENCE_END = re.compile(r'[.!?]["\')*_\]]*\s+')
_SLASH = re.compile(r'(?<![\w/.:-])[A-Za-z][\w-]*/[A-Za-z][\w-]*(?![\w/.-])')
_HEADING = re.compile(r'#+\s+(.*)')
# A link label that is only a Markdown file's name, in code or not.
_FILE_LABEL = re.compile(r'(`?)[\w.-]+\.md\1')
# An HTML anchor such as <a id="d54"></a> defines the anchor its id or name gives, unchanged.
_HTML_ANCHOR = re.compile(r'''<a\s(?:[^>]*\s)?(?:id|name)\s*=\s*(?:"([^"]*)"|'([^']*)')''', re.IGNORECASE)
_HUNK = re.compile(r'@@ -\S+ \+(\d+)(?:,(\d+))? @@')


@dataclass(frozen=True, order=True)
class Problem:
    """One violation, located by file and line."""

    path: str
    line: int
    rule: str
    message: str

    def __str__(self) -> str:
        """Return the problem as ``path:line: rule: message``."""
        return f'{self.path}:{self.line}: {self.rule}: {self.message}'


@dataclass(frozen=True)
class Config:
    """The settings of one repository.

    Attributes:
        changed_lines_only: Path prefixes of the files whose style is checked on changed lines only.
        task_id: A regular expression that matches a whole task ID.
        title_separators: Each text that may follow the ID in the title of a task file.
        exempt: The task files that the task rules skip.
    """

    changed_lines_only: tuple[str, ...] = ()
    task_id: str = r'T\d+'
    title_separators: tuple[str, ...] = (':',)
    exempt: frozenset[str] = frozenset()


def git(repo: Path, *arguments: str) -> str:
    """Return the output of a git command run in ``repo``, with paths printed unquoted."""
    return os.fsdecode(common.run_git(repo, '-c', 'core.quotePath=false', *arguments).stdout)


def read(repo: Path, name: str) -> str:
    """Return the text of a file after resolving its path inside the repository.

    Raises:
        ValueError: If the resolved path leaves the repository or the file is not UTF-8 text.
    """
    target = (repo / name).resolve()
    if not target.is_relative_to(repo.resolve()):
        raise ValueError(f'{name} resolves outside the repository')
    try:
        return target.read_text(encoding='utf-8')
    except UnicodeDecodeError as error:
        raise ValueError(f'{name} is not UTF-8 text') from error


class _Cache:
    """Cache file texts and parsed anchor sets for one documentation check or reference query."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self._texts: dict[str, str] = {}
        self._anchors: dict[str, set[str]] = {}
        self._paths: set[str] | None = None

    def paths(self) -> set[str]:
        """Return every path that Git tracks or could add, and each of their directories, caching the result."""
        if self._paths is None:
            listed = git(self.repo, 'ls-files', '-z', '--cached', '--others', '--exclude-standard')
            names = {PurePosixPath(name) for name in listed.split('\0') if name}
            self._paths = {path.as_posix() for name in names for path in (name, *name.parents)}
        return self._paths

    def read(self, name: str) -> str:
        """Return ``read(self.repo, name)``, caching each path's text."""
        if name not in self._texts:
            self._texts[name] = read(self.repo, name)
        return self._texts[name]

    def anchors(self, name: str) -> set[str]:
        """Return ``anchors(...)`` of ``name``, caching each path's anchor set."""
        if name not in self._anchors:
            self._anchors[name] = anchors(self.read(name))
        return self._anchors[name]


def _strings(table: dict[str, object], key: str, default: tuple[str, ...], name: str) -> tuple[str, ...]:
    """Remove the list of strings at ``key`` and return it, or the default if the key is absent.

    Raises:
        ValueError: If the value is not a list of strings. The message calls the key ``name``.
    """
    value = table.pop(key, list(default))
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f'{CONFIG_FILE}: {name} is not a list of strings')
    return tuple(value)


def load_config(repo: Path) -> Config:
    """Return the settings in the repository's configuration file, or the defaults if it has none.

    The other objects of the file belong to other tools, and they are not read.

    Raises:
        ValueError: If the file is a symlink or not a regular file, is not valid JSON, or a key is unknown
            or has the wrong type.
    """
    document = common.load_json_object(repo / CONFIG_FILE, missing_ok=True, refuse_symlink=True)
    table = document.get('check_docs', {})
    tasks = table.pop('tasks', {}) if isinstance(table, dict) else None
    if not isinstance(table, dict) or not isinstance(tasks, dict):
        raise ValueError(f'{CONFIG_FILE}: check_docs or check_docs.tasks is not an object')
    changed = _strings(table, 'changed_lines_only', (), 'changed_lines_only')
    task_id = tasks.pop('id', Config.task_id)
    separators = _strings(tasks, 'title_separators', Config.title_separators, 'tasks.title_separators')
    exempt = _strings(tasks, 'exempt', (), 'tasks.exempt')
    if unknown := [*table, *(f'tasks.{key}' for key in tasks)]:
        raise ValueError(f'{CONFIG_FILE}: unknown key {unknown[0]}')
    if not isinstance(task_id, str):
        raise ValueError(f'{CONFIG_FILE}: tasks.id is not a string')
    if not separators:
        raise ValueError(f'{CONFIG_FILE}: tasks.title_separators is empty')
    try:
        re.compile(task_id)
    except re.error as error:
        raise ValueError(f'{CONFIG_FILE}: tasks.id is not a regular expression: {error}') from error
    return Config(changed, task_id, separators, frozenset(exempt))


def markdown_files(repo: Path) -> list[str]:
    """Return the tracked and the untracked, non-ignored Markdown files that exist as regular files."""
    listed = git(repo, 'ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', '*.md')
    names = sorted({name for name in listed.split('\0') if name})
    return [name for name in names if (repo / name).is_file() and not (repo / name).is_symlink()]


def changed_lines(repo: Path, base: str = 'HEAD') -> tuple[dict[str, set[int]], set[str]]:
    """Return the lines that the working tree adds to each file since ``base``, and the untracked files.

    A file that ``git mv`` moved keeps its unchanged lines out of the result, because the diff detects
    renames. The similarity threshold is low, so that a moved file still pairs with its origin after
    it has grown to many times its size, as a task file does when it becomes a completion record.

    An added line that equals a line removed in the same hunk, apart from link destinations, is left
    out: fixing the links to a moved file changes no text that the style rules judge. A hunk can hold
    unchanged context lines despite ``--unified=0``, when Git's ``diff.interHunkContext`` joins nearby
    changes, so context lines advance the line number too.
    """
    try:
        commit = git(repo, 'rev-parse', '--verify', '--quiet', '--end-of-options', f'{base}^{{commit}}').strip()
    except subprocess.CalledProcessError:
        raise ValueError(f'{base} names no commit') from None
    diff = git(repo, 'diff', commit, '--find-renames=1%', '--unified=0', '--no-color', '--no-ext-diff', '--', '*.md')
    added: dict[str, set[int]] = {}
    current: set[int] = set()
    removed: Counter[str] = Counter()
    number = 0
    in_hunk = False
    for line in diff.splitlines():
        if line.startswith('diff --git '):
            in_hunk = False
        elif not in_hunk and line.startswith('+++ b/'):
            # Git ends the name with a tab when the name holds a space.
            name = line[len('+++ b/'):]
            current = added.setdefault(name[:-1] if ' ' in name and name.endswith('\t') else name, set())
        elif match := _HUNK.match(line):
            in_hunk, number, removed = True, int(match[1]), Counter()
        elif in_hunk and line.startswith('-'):
            removed[_without_destinations(line[1:])] += 1
        elif in_hunk and line.startswith(' '):
            number += 1
        elif in_hunk and line.startswith('+'):
            text = _without_destinations(line[1:])
            if removed[text]:
                removed[text] -= 1
            else:
                current.add(number)
            number += 1
    untracked = git(repo, 'ls-files', '-z', '--others', '--exclude-standard', '--', '*.md')
    return added, {name for name in untracked.split('\0') if name}


def _without_destinations(line: str) -> str:
    """Return a line with the destination of each inline link and link definition removed.

    A label that is only a Markdown file's name, such as ``AGENTS.md`` in code or not, is removed too, so that
    repointing a link to another file with ``relink.py`` changes no text that the style rules judge.
    """
    definition = _DEFINITION.match(line)
    if definition:
        return f'[{definition[1]}]:'
    return _LINK.sub(lambda match: '[]()' if _FILE_LABEL.fullmatch(match[1]) else f'[{match[1]}]()', line)


def classify(text: str) -> list[tuple[int, str, str]]:
    """Return each line as its number, its kind and its text.

    The kinds are ``item`` for a list item, ``prose`` for other running text, ``quiet`` for a line with
    links but no style rules (a table row, a heading, a block quote or a link definition) and ``skip``
    for code, YAML front matter and blank lines. A fenced code block ends only at a fence of the character
    that opened it, at least as long, with nothing after it, at the block-quote depth where it opened. It
    also ends where that block quote ends. A quote marker inside the block is text.

    An indented code block, as in CommonMark, is indented four columns past the content of the list item
    that holds it, or past the margin outside a list. It cannot interrupt a paragraph, so it follows a blank
    line, a heading or other code, or it starts on a list marker's line. It ends at a line indented less.
    Both kinds of code count inside a block quote too. In a block quote that a list item holds, fences and
    indented code are followed, but not lists. The model is an approximation of CommonMark's containers.
    """
    lines = text.splitlines()
    result = []
    fence, fence_depth, fence_lead = '', 0, 0
    # The content columns of the open list items, innermost last, and the column of an open indented block.
    items: list[int] = []
    indented: int | None = None
    # Whether the previous line ends no paragraph, so that indented code may start on this one.
    open_line, depth = True, 0
    # Whether the previous line was in a block quote that a list item holds, and whether code may start after it.
    nested, nested_open = False, True
    front = bool(lines) and lines[0] == '---'
    for number, line in enumerate(lines, start=1):
        if front:
            front = number == 1 or line != '---'
            result.append((number, 'skip', line))
            continue
        if fence:
            # A line indented less than the list item that holds the fence ends the item, and the fence with it.
            within = _width(line) >= fence_lead or not line.strip() and not fence_depth
            content, quotes = _unquote(line.expandtabs(4)[fence_lead:], fence_depth)
            if within and quotes == fence_depth:
                marker = _FENCE.match(content)
                if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                    fence = ''
                result.append((number, 'skip', line))
                continue
            fence = ''
        lead = items[-1] if items and _width(line) >= items[-1] else 0
        content, quotes = _unquote(line.expandtabs(4)[lead:])
        if lead and quotes:
            # A block quote inside a list item: its fences and its indented code are followed, and its other
            # lines are quiet.
            marker = _FENCE.match(content)
            nested_open = nested_open or not nested
            if marker:
                fence, fence_depth, fence_lead = marker[1], quotes, lead
            code = marker or not content.strip() or nested_open and _width(content) >= 4
            result.append((number, 'skip' if code else 'quiet', line))
            nested, nested_open, open_line = True, bool(code or _ATX_HEADING.match(content)), True
            continue
        nested = False
        content, quotes = _unquote(line)
        blank = not content.strip()
        if quotes < depth and not open_line and not blank and not _starts_block(content):
            # A lazy continuation of a quoted paragraph stays in the quote.
            result.append((number, 'quiet', line))
            continue
        if quotes != depth:
            # A block quote that opens or closes ends the lists and the code of the level that it leaves.
            items, indented, open_line, depth = [], None, True, quotes
        width = _width(content)
        heading = False
        if blank:
            kind = 'skip'
        elif indented is not None and width >= indented:
            kind = 'skip'
        else:
            indented = None
            marker = _FENCE.match(content)
            item = _ITEM.match(content)
            # A heading's indent counts from the content of the list item that holds it.
            column = items[-1] if items and width >= items[-1] else 0
            heading = bool(_ATX_HEADING.match(content.expandtabs(4)[column:]))
            if open_line or marker or item or heading:
                # Only a paragraph's lazy continuation stays in a list item while it is indented less.
                while items and width < items[-1]:
                    items.pop()
            margin = items[-1] if items else 0
            if open_line and width >= margin + 4:
                indented, kind = margin + 4, 'skip'
            elif marker:
                fence, fence_depth, fence_lead, kind = marker[1], quotes, 0, 'skip'
            elif quotes or content.lstrip().startswith(('#', '|')) or _DEFINITION.match(content):
                kind = 'quiet'
            else:
                kind = 'item' if item else 'prose'
            if item and kind != 'skip':
                column, code = _content_column(item[0].expandtabs(4))
                items.append(column)
                inner, inner_quotes = _unquote(content[item.end():])
                inner_fence = _FENCE.match(inner) if inner_quotes else None
                if code and content[item.end():].strip():
                    # Five spaces after the marker start indented code on the marker's own line.
                    indented, kind = column + 4, 'skip'
                elif inner_fence:
                    # A block quote that opens on the marker's line, with a fence.
                    fence, fence_depth, fence_lead, kind = inner_fence[1], inner_quotes, column, 'skip'
        open_line = kind == 'skip' or heading
        result.append((number, kind, line))
    return result


def _width(line: str) -> int:
    """Return a line's indent in columns, with a tab stop every four columns."""
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip(' '))


def _starts_block(content: str) -> bool:
    """Return whether a line opens a block that cannot continue a paragraph lazily."""
    return bool(_FENCE.match(content) or _ITEM.match(content) or _ATX_HEADING.match(content))


def _unquote(line: str, limit: int | None = None) -> tuple[str, int]:
    """Return a line without its block-quote markers, at most ``limit`` of them, and how many it had."""
    depth = 0
    while limit is None or depth < limit:
        match = _QUOTE.match(line)
        if not match:
            break
        line, depth = line[match.end():], depth + 1
    return line, depth


def _content_column(marker: str) -> tuple[int, bool]:
    """Return the column where a list item's content starts, and whether indented code starts there.

    As in CommonMark, five or more spaces after the marker count as one, because the rest begins indented code.
    """
    stripped = marker.rstrip(' ')
    spaces = len(marker) - len(stripped)
    return len(stripped) + (1 if spaces > 4 else spaces), spaces > 4


def anchors(text: str) -> set[str]:
    """Return the anchors that a Markdown text defines.

    A heading defines the anchor that GitHub derives from its title. An HTML anchor tag, such as
    ``<a id="d54"></a>``, defines its ``id`` or ``name`` as written. Neither counts in code.
    """
    seen: Counter[str] = Counter()
    result: set[str] = set()
    for _, kind, line in classify(text):
        if kind != 'skip':
            result.update(match[1] or match[2] for match in _HTML_ANCHOR.finditer(_CODE.sub('', line)))
        match = _HEADING.match(line.lstrip()) if kind == 'quiet' else None
        if match:
            title = _LINK.sub(r'\1', match[1]).strip().lower()
            slug = re.sub(r'[^\w\- ]', '', title).replace(' ', '-')
            result.add(f'{slug}-{seen[slug]}' if seen[slug] else slug)
            seen[slug] += 1
    return result


def links(text: str) -> list[tuple[int, str, str]]:
    """Return each link of a Markdown text as its line, its kind and its value.

    The kinds are ``inline`` for an inline link, ``definition`` for a link definition, ``reference``
    for a use of a defined label and ``undefined`` for a use of a label that has no definition. The
    value is the destination, or the label for ``undefined``. A reference carries the destination of
    the first definition of its label. A link in a code block or in inline code is not a link.
    """
    lines = [(number, _CODE.sub('', line)) for number, kind, line in classify(text) if kind != 'skip']
    definitions: dict[str, str] = {}
    for _, line in lines:
        if match := _DEFINITION.match(line):
            definitions.setdefault(match[1].lower(), match[2])
    result = []
    for number, line in lines:
        if match := _DEFINITION.match(line):
            result.append((number, 'definition', match[2]))
            continue
        result += [(number, 'inline', match[2]) for match in _LINK.finditer(line)]
        for match in _REFERENCE.finditer(_LINK.sub('', line)):
            label = (match[2] or match[1]).lower()
            defined = label in definitions
            result.append((number, 'reference' if defined else 'undefined', definitions[label] if defined else label))
    return result


def locate(repo: Path, name: str, link: str) -> tuple[Path, str, bool] | None:
    """Return the target of a link destination in the file ``name``, or None if it is not a local link.

    The result is the resolved path, the fragment and whether the destination is a relative path that
    stays in the repository. Symbolic links are resolved first, so a link through one that leaves the
    repository is not inside. A destination with a URL scheme and an empty destination are not local.
    Split the literal fragment separator before decoding, so an encoded hash stays in the filename.
    """
    link = link[1:-1] if link.startswith('<') else link
    if not link or _SCHEME.match(link):
        return None
    path, _, fragment = link.partition('#')
    path, fragment = unquote(path), unquote(fragment)
    target = ((repo / name).parent / path).resolve() if path else (repo / name).resolve()
    return target, fragment, not path.startswith('/') and target.is_relative_to(repo)


def other_spelling(paths: set[str], path: str) -> str | None:
    """Return the member of ``paths`` that differs from ``path`` only in case, or None if there is none.

    A path that ``paths`` holds exactly has no other spelling, and neither does one that Git does not list.
    """
    if path in paths:
        return None
    return min((name for name in paths if name.casefold() == path.casefold()), default=None)


def link_problem(cache: _Cache, name: str, link: str) -> str | None:
    """Return what is wrong with one link destination in the file ``name``, or None.

    A destination with a URL scheme is not checked.
    """
    located = locate(cache.repo, name, link)
    if located is None:
        return None
    link = link[1:-1] if link.startswith('<') else link
    target, fragment, inside = located
    if not inside:
        return f'{link} is not a relative path in the repository'
    if not target.exists():
        return f'{link} does not exist'
    # The path as the link spells it, because resolving a path on macOS keeps a wrong case.
    written = posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(link.partition('#')[0])))
    if spelling := other_spelling(cache.paths(), written):
        return f'{link} exists only as {spelling}, in another case, which Linux does not find'
    if fragment and target.suffix == '.md' and target.is_file():
        if fragment not in cache.anchors(str(target.relative_to(cache.repo))):
            return f'{link} names no heading in its target'
    return None


def check_links(cache: _Cache, files: list[str]) -> list[Problem]:
    """Return a problem for each relative link that does not resolve inside the repository.

    Inline links, link definitions and references to a definition are checked. The destination of a
    definition is checked once, at the definition.
    """
    problems = []
    for name in files:
        for number, kind, value in links(cache.read(name)):
            if kind == 'undefined':
                problems.append(Problem(name, number, 'link', f'[{value}] has no link definition'))
            elif kind != 'reference' and (message := link_problem(cache, name, value)):
                problems.append(Problem(name, number, 'link', message))
    return problems


def references(cache: _Cache, files: list[str], query: str) -> tuple[str, list[tuple[str, int]]]:
    """Return the normalized query, and the file and line of each line that links to its target.

    The query is a path from the root of the repository, with an optional ``#fragment``. Without a
    fragment, links to the target and to each of its headings match. With one, only links to that
    heading match. A use of a defined label counts at the line of the use, and a definition does not
    count. A line appears once, and the result is sorted.

    Raises:
        ValueError: If the query names no file or directory in the repository, or no heading in it.
    """
    repo = cache.repo
    path, _, fragment = query.partition('#')
    target = (repo / path).resolve()
    if not path or path.startswith('/') or not target.is_relative_to(repo) or not target.exists():
        raise ValueError(f'{query} names no file or directory in the repository')
    name = target.relative_to(repo).as_posix()
    if fragment and not (target.suffix == '.md' and target.is_file() and fragment in cache.anchors(name)):
        raise ValueError(f'{query} names no heading in {name}')
    found = set()
    for source in files:
        for number, kind, value in links(cache.read(source)):
            located = locate(repo, source, value) if kind in ('inline', 'reference') else None
            if located and located[2] and located[0] == target and fragment in ('', located[1]):
                found.add((source, number))
    return (f'{name}#{fragment}' if fragment else name), sorted(found)


def check_tasks(cache: _Cache, files: list[str], config: Config) -> list[Problem]:
    """Return a problem for each inconsistency between the task files and the index in ``tasks/TODO.md``.

    A repository without ``tasks/TODO.md`` has no task rules to check. An index line whose file is
    missing is a broken link, which ``check_links`` reports. The exempt files are skipped.
    """
    index_file = INDEX_FILE
    if index_file not in files:
        return []
    problems = []
    task_id = re.compile(config.task_id)
    # Parse the index before applying the configured pattern, whose captures and anchors are local.
    index = re.compile(r'- \[([^\]]*)\]\(open/([^/)]*)\.md\)')
    states: dict[str, dict[str, str]] = {'open': {}, 'closed': {}}
    for state, found in states.items():
        for name in files:
            if name.startswith(f'tasks/{state}/') and name not in config.exempt:
                if task_id.fullmatch(Path(name).stem):
                    found[Path(name).stem] = name
                else:
                    problems.append(Problem(name, 1, 'tasks', f'the file name {Path(name).stem} is not a task ID'))
    indexed: Counter[str] = Counter()
    for number, line in enumerate(cache.read(index_file).splitlines(), start=1):
        if (match := index.match(line)) and task_id.fullmatch(match[1]) and task_id.fullmatch(match[2]):
            indexed[match[2]] += 1
            if match[1] != match[2]:
                problems.append(Problem(index_file, number, 'tasks', f'the label {match[1]} links to {match[2]}'))
            if indexed[match[2]] == 2:
                problems.append(Problem(index_file, number, 'tasks', f'{match[2]} has more than one index line'))
    for task, name in states['open'].items():
        if not indexed[task]:
            problems.append(Problem(name, 1, 'tasks', f'{task} has no line in the index of {index_file}'))
        if task in states['closed']:
            problems.append(Problem(name, 1, 'tasks', f'{task} is both open and closed'))
    for task, name in (states['open'] | states['closed']).items():
        first = cache.read(name).split('\n', 1)[0]
        titles = [f'# {task}{separator}' for separator in config.title_separators]
        if not first.startswith(tuple(titles)):
            expected = ' or '.join(f'"{title}"' for title in titles)
            problems.append(Problem(name, 1, 'tasks', f'the title does not start with {expected}'))
    return problems


def line_problems(line: str) -> list[tuple[str, str]]:
    """Return the style rule and the message for each violation in one item or prose line."""
    text = _REFERENCE.sub(r'\1', _LINK.sub(r'\1', _CODE.sub('code', line)))
    found = []
    if ';' in text:
        found.append(('semicolon', 'a semicolon chains clauses; write two sentences'))
    if match := _SLASH.search(text):
        found.append(('slash', f'"{match[0]}" joins alternatives with a slash'))
    marker = _ITEM.match(text)
    sentences = [sentence for sentence in _SENTENCE_END.split(text[marker.end():] if marker else text) if sentence]
    for sentence in sentences:
        words = len(sentence.split())
        if words > SENTENCE_WORDS:
            found.append((
                'sentence', f'{words} words in one sentence; the limit is {SENTENCE_WORDS}: "{sentence[:40]}..."',
            ))
    if len(sentences) > PARAGRAPH_SENTENCES:
        found.append(('paragraph', f'{len(sentences)} sentences in one paragraph; the limit is {PARAGRAPH_SENTENCES}'))
    return found


def check_style(
    cache: _Cache, files: list[str], added: dict[str, set[int]], untracked: set[str], config: Config,
) -> list[Problem]:
    """Return a problem for each violation of a style rule in the lines that are in scope.

    Every line of a file is in scope, except in the files that the configuration names as checked on
    changed lines only: there, only the added lines are in scope, or every line if the file is untracked.
    """
    problems = []
    for name in files:
        partial = name.startswith(config.changed_lines_only) and name not in untracked
        scope = added.get(name, set()) if partial else None
        previous = 'skip'
        for number, kind, line in classify(cache.read(name)):
            if kind in ('item', 'prose') and (scope is None or number in scope):
                if kind == 'prose' and previous == 'prose':
                    problems.append(Problem(name, number, 'line', 'a paragraph continues on a second source line'))
                problems += [Problem(name, number, rule, message) for rule, message in line_problems(line)]
            previous = kind
    return problems


def main(argv: list[str] | None = None) -> int:
    """Check the documentation of a repository and print each problem, or print a reference report.

    Args:
        argv: CLI arguments, defaulting to the process arguments.

    Returns:
        Zero when there is no problem, one when there is at least one, two when the check cannot run.
        For a reference report: zero when it is complete, also with no match, and two otherwise.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--repo', type=Path, default=Path.cwd(), help='the repository; default: the working directory')
    parser.add_argument(
        '--base', default=os.environ.get('CHECK_DOCS_BASE') or 'HEAD',
        help='base revision for changed_lines_only diffs; default: $CHECK_DOCS_BASE if set, else HEAD',
    )
    parser.add_argument('--references', metavar='TARGET', help='run no check; list the lines that link to this '
                        'file, directory or FILE#heading, as a path from the root of the repository')
    args = parser.parse_args(argv)
    try:
        repo = Path(git(args.repo, 'rev-parse', '--show-toplevel').strip()).resolve()
        files = markdown_files(repo)
        cache = _Cache(repo)
        if args.references is not None:
            target, found = references(cache, files, args.references)
            print(f'References to {target}:')
            for name, number in found:
                print(f'{name}:{number}')
            print(f'\n{len(found)} reference{"" if len(found) == 1 else "s"} found.')
            return 0
        config = load_config(repo)
        added, untracked = changed_lines(repo, args.base)
        problems = check_links(cache, files) + check_tasks(cache, files, config)
        style = check_style(cache, files, added, untracked, config)
        problems += style
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        detail: object = (
            os.fsdecode(error.stderr).strip() if isinstance(error, subprocess.CalledProcessError) else error
        )
        print(f'check_docs: cannot check the documentation: {detail}', file=sys.stderr)
        return 2
    for problem in sorted(problems):
        print(problem)
    old_files = {problem.path for problem in style if problem.path.startswith(config.changed_lines_only)}
    for name in sorted(old_files - untracked):
        print(f'check_docs: {name} is checked on changed lines only, and a line that a change touches is checked '
              'whole. Split or rewrite each flagged paragraph in this change (STYLE.md, Scope).', file=sys.stderr)
    print(f'check_docs: files checked: {len(files)}, problems: {len(problems)}')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
