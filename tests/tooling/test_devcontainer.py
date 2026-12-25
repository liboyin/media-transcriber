"""Exercise the devcontainer's creation hook with owned paths and stubs, and check its mounts."""

import json
import os
import shlex
import shutil
import subprocess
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
        'curl': (
            'case "$*" in\n'
            '  *api.github.com/meta*) echo \'{"ssh_keys":["owned-key"]}\'; exit "$META_STATUS";;\n'
            '  *claude.ai/install.sh*) echo \'printf claude > "$CLAUDE_CONFIG_DIR/installed"\';;\n'
            '  *chatgpt.com/codex/install.sh*)\n'
            '    echo \'[ "${CODEX_NON_INTERACTIVE:-}" = 1 ] && printf codex > "$CODEX_HOME/installed"\';;\n'
            '  *antigravity.google/cli/install.sh*)\n'
            '    echo \'mkdir -p "$HOME/.gemini" && printf agy > "$HOME/.gemini/installed"\';;\n'
            'esac\n'
        ),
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
    """The hook records GitHub's host keys, persists all three CLIs, and neither chowns nor clones."""
    runner, _, _, calls = hook
    result = run_hook(hook)
    assert result.returncode == 0, result.stderr
    assert (runner.home / '.ssh/known_hosts').read_text() == 'github.com owned-key\n'
    lines = calls.read_text().splitlines()
    names = [line.split()[0] for line in lines]
    assert 'sudo' not in names and 'git' not in names
    for url in (
        'https://claude.ai/install.sh',
        'https://chatgpt.com/codex/install.sh',
        'https://antigravity.google/cli/install.sh',
    ):
        assert any(url in line for line in lines), url
    assert (runner.home / 'persist/claude/installed').read_text() == 'claude'
    assert (runner.home / 'persist/codex/installed').read_text() == 'codex'
    assert (runner.home / 'persist/gemini/installed').read_text() == 'agy'
    assert (runner.home / '.gemini').is_symlink()
    assert (runner.home / '.gemini').resolve() == (runner.home / 'persist/gemini').resolve()


def test_post_create_preserves_an_existing_real_gemini_directory(hook):
    """Re-running the hook when ~/.gemini is already a directory keeps its files intact."""
    runner, _, _, _ = hook
    existing = runner.home / '.gemini'
    existing.mkdir()
    marker = existing / 'kept.json'
    marker.write_text('{}')
    result = run_hook(hook)
    assert result.returncode == 0, result.stderr
    assert not existing.is_symlink() and marker.read_text() == '{}'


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
    """A new container runs the executable creation hook directly."""
    assert devcontainer_config()['postCreateCommand'] == './.devcontainer/postCreateCommand.sh'
    assert (DEVCONTAINER / 'postCreateCommand.sh').stat().st_mode & 0o100


def test_devcontainer_compose_config_is_valid(tmp_path: Path):
    """The devcontainer Compose file validates cleanly without `.env` or a Docker daemon."""
    compose_bin = shutil.which('docker-compose')
    assert compose_bin is not None, (
        'docker-compose must be installed on PATH in the devcontainer (Dockerfile dev stage)'
    )
    shutil.copy2(DEVCONTAINER.parent / 'Dockerfile', tmp_path / 'Dockerfile')
    compose_dir = tmp_path / '.devcontainer'
    compose_dir.mkdir()
    compose_file = compose_dir / 'docker-compose.devcontainer.yaml'
    shutil.copy2(DEVCONTAINER / 'docker-compose.devcontainer.yaml', compose_file)
    clean_env = {'PATH': os.environ['PATH'], 'HOME': str(tmp_path), 'TMPDIR': str(tmp_path), 'LC_ALL': 'C.UTF-8'}
    done = subprocess.run(
        [compose_bin, '-f', str(compose_file), 'config'],
        cwd=tmp_path, env=clean_env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
    )
    assert done.returncode == 0, done.stderr
    assert 'target: dev' in done.stdout


def test_devcontainer_mounts_no_host_data():
    """Only the workspace, Git config and named dev volumes are mounted; real data is host-check only (DESIGN 9)."""
    sources = sorted(mount.split(',')[0] for mount in devcontainer_config()['mounts'])
    assert sources == ['source=${localEnv:HOME}/.gitconfig', 'source=${localWorkspaceFolder}']
    compose = (DEVCONTAINER / 'docker-compose.devcontainer.yaml').read_text().splitlines()
    entries = [line.strip() for line in compose if line.lstrip().startswith('- ')]
    assert entries == ['- dev_db:/var/lib/media-transcriber', '- dev_persist:/home/ubuntu/persist']
