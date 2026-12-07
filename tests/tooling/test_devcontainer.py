"""Exercise the devcontainer's creation hook with owned paths and stubs, and check its mounts."""

import json
import shlex
import shutil
from pathlib import Path

import pytest

DEVCONTAINER = Path(__file__).resolve().parents[2] / '.devcontainer'


@pytest.fixture
def hook(run_shell_script):
    """Provide owned copies of the hook's scripts, and stubs that cannot reach GitHub or install software."""
    runner = run_shell_script
    scripts = runner.cwd / '.devcontainer'
    scripts.mkdir()
    for name in ('setup-github-ssh.sh', 'postCreateCommand.sh'):
        shutil.copy2(DEVCONTAINER / name, scripts / name)
    bin_dir = runner.cwd / 'bin'
    bin_dir.mkdir()
    calls = runner.cwd / 'calls'
    # Each stub records its call. curl serves owned GitHub metadata and exits with META_STATUS
    # afterwards, as when a transfer fails late. sudo and git are stubbed so that a call fails the test.
    stubs = {
        'uv': 'exit 0\n',
        'sudo': 'exit 97\n',
        'git': 'exit 98\n',
        'curl': 'case "$*" in *api.github.com/meta*) echo \'{"ssh_keys":["owned-key"]}\'; exit "$META_STATUS";; esac\n',
    }
    for name, body in stubs.items():
        stub = bin_dir / name
        stub.write_text(f'#!/bin/bash\nset -eu\nprintf "%s %s\\n" {name} "$*" >> {shlex.quote(str(calls))}\n{body}')
        stub.chmod(0o755)
    return runner, scripts, bin_dir, calls


def run_hook(hook, *, meta_status=0):
    """Run the creation hook with owned state directories and the stubs on ``PATH``.

    Args:
        hook: The ``hook`` fixture's values.
        meta_status: curl's exit status after it has printed valid metadata.

    Returns:
        The completed hook.
    """
    runner, scripts, bin_dir, _ = hook
    return runner(scripts / 'postCreateCommand.sh', path_dirs=(bin_dir,), env={
        'CLAUDE_CONFIG_DIR': str(runner.home / 'persist/claude'),
        'CODEX_HOME': str(runner.home / 'persist/codex'),
        'META_STATUS': str(meta_status),
    })


def test_post_create_records_host_keys_without_sudo_or_git(hook):
    """The hook records GitHub's host keys, and neither changes ownership nor clones anything."""
    runner, _, _, calls = hook
    result = run_hook(hook)
    assert result.returncode == 0, result.stderr
    assert (runner.home / '.ssh/known_hosts').read_text() == 'github.com owned-key\n'
    names = [line.split()[0] for line in calls.read_text().splitlines()]
    assert 'sudo' not in names and 'git' not in names
    assert (runner.home / 'persist/claude').is_dir() and (runner.home / 'persist/codex').is_dir()


def test_post_create_stops_when_the_host_key_fetch_fails(hook):
    """A failed metadata transfer stops the hook before the installers, even after valid output."""
    _, _, _, calls = hook
    result = run_hook(hook, meta_status=22)
    assert result.returncode == 22
    assert [line.split()[0] for line in calls.read_text().splitlines()] == ['uv', 'curl']


def devcontainer_config():
    """Return ``devcontainer.json`` parsed as JSON, without its whole-line ``//`` comments."""
    text = '\n'.join(line for line in (DEVCONTAINER / 'devcontainer.json').read_text().splitlines()
                     if not line.lstrip().startswith('//'))
    return json.loads(text)


def test_devcontainer_runs_the_creation_hook():
    """A new container runs the creation hook, which records the host keys and installs the agents."""
    assert devcontainer_config()['postCreateCommand'].endswith('&& ./.devcontainer/postCreateCommand.sh')


def test_devcontainer_mounts_no_host_data():
    """Only the workspace, Git config and named dev volumes are mounted; real data is host-check only (DESIGN 9)."""
    sources = sorted(mount.split(',')[0] for mount in devcontainer_config()['mounts'])
    assert sources == ['source=${localEnv:HOME}/.gitconfig', 'source=${localWorkspaceFolder}']
    compose = (DEVCONTAINER / 'docker-compose.devcontainer.yaml').read_text().splitlines()
    entries = [line.strip() for line in compose if line.lstrip().startswith('- ')]
    assert entries == ['- dev_db:/var/lib/media-transcriber', '- dev_persist:/home/ubuntu/persist']
