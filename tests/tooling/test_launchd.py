"""Checks of the launchd agent of the Mac deployment. The dev container has no launchd, so T2 has the host checks."""

import inspect
import plistlib
import re
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

import media_transcriber.__main__ as entrypoint
from media_transcriber import worker
from media_transcriber.api import _DATABASE_CHECK_SECONDS
from media_transcriber.config import Settings
from media_transcriber.mlx_whisper_adapter import BASELINE_PROFILE

REPO = Path(__file__).parents[2]
TEMPLATE = REPO / 'deploy/media-transcriber.plist'
README = (REPO / 'README.md').read_text()


@pytest.fixture
def agent() -> dict[str, Any]:
    """Return the agent's file as README's `sed` command writes it."""
    text = TEMPLATE.read_text()
    values = {'$PWD': '/Users/me/media-transcriber', '$HOME': '/Users/me', '$STAGING': '/Volumes/share/staging'}
    commands = re.findall(r'-e "s\|(__\w+__)\|(\$\w+)\|"', README)
    assert len(commands) == len(values)
    for placeholder, variable in commands:
        # Without the flag `g`, sed replaces the first match of each line only.
        text = '\n'.join(line.replace(placeholder, values[variable], 1) for line in text.split('\n'))
    return plistlib.loads(text.encode())


def test_the_agent_starts_the_service_with_valid_settings(agent: dict[str, Any]) -> None:
    """The arguments and the environment are what the entry point accepts, with local paths outside the share."""
    environ = agent['EnvironmentVariables']
    settings = Settings.from_environ(environ, platform='darwin')
    python, module_flag, module, *arguments = agent['ProgramArguments']
    assert (python, module_flag, module) == ('/Users/me/media-transcriber/.venv/bin/python3', '-m', 'media_transcriber')
    with patch.object(entrypoint.uvicorn, 'run') as run, patch.object(entrypoint, 'create_app'), \
            patch.object(entrypoint.logging, 'basicConfig'), \
            patch.object(entrypoint.Settings, 'from_environ', return_value=settings):
        entrypoint.main(environ, arguments)
    run.assert_called_once()
    assert settings.staging_dir == Path('/Volumes/share/staging')
    assert settings.profiles.profiles == {BASELINE_PROFILE.name: BASELINE_PROFILE}
    assert '/opt/homebrew/bin' in environ['PATH'].split(':')
    assert not re.search(r'__|~|\$', str(agent))  # launchd expands nothing


def test_readme_creates_every_directory_that_the_agent_needs(agent: dict[str, Any]) -> None:
    """The agent creates no directory for a log, and the service creates none for its database."""
    [created] = re.findall(r'mkdir -p (.+)', README)
    directories = {Path(name.replace('~', '/Users/me')) for name in created.split()}
    environ = agent['EnvironmentVariables']
    weights = Path(environ['TRANSCRIBER_WEIGHTS_DIR'])
    assert weights in directories
    assert Path(environ['TRANSCRIBER_DATABASE']).parent == weights.parent
    assert {Path(agent[key]).parent for key in ('StandardOutPath', 'StandardErrorPath')} <= directories
    assert f'--cache-dir {str(weights).replace("/Users/me", "~")}\n' in README
    assert BASELINE_PROFILE.model in README and BASELINE_PROFILE.revision in README


def test_the_agent_restarts_the_service_and_lets_it_stop(agent: dict[str, Any]) -> None:
    """Every exit leads to a restart, and launchd sends SIGKILL only after the longest orderly shutdown (DESIGN 5.9)."""
    assert agent['KeepAlive'] is True and agent['RunAtLoad'] is True
    grace = inspect.signature(Settings).parameters['shutdown_grace'].default
    longest = (entrypoint.REQUEST_SHUTDOWN_SECONDS + grace + worker.ABANDON_WAIT_SECONDS
               + 2 * _DATABASE_CHECK_SECONDS)
    assert agent['ExitTimeOut'] > longest
    assert agent['ProcessType'] == 'Interactive'  # otherwise launchd throttles a transcription
