"""Render the production Compose file with the standalone Compose CLI, which needs no Docker daemon."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from media_transcriber.config import Settings

ROOT = Path(__file__).resolve().parents[2]
ENV = (
    'STAGING_DIR=/owned/staging\nTRANSCRIBER_AZURE_SPEECH_KEY=synthetic-key\nTRANSCRIBER_AZURE_SPEECH_REGION=nowhere\n'
)


@pytest.fixture
def render(tmp_path):
    """Provide a function that renders a test-owned copy of the Compose file beside an ``.env``."""
    compose = shutil.which('docker-compose')
    assert compose is not None, 'docker-compose must be on PATH; the Dockerfile dev stage installs it'
    shutil.copy2(ROOT / 'docker-compose.yaml', tmp_path)

    def run(env):
        (tmp_path / '.env').write_text(env, encoding='utf-8')
        return subprocess.run(
            [compose, 'config', '--format', 'json'], cwd=tmp_path, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=30,
            env={'PATH': os.environ['PATH'], 'HOME': str(tmp_path), 'TMPDIR': str(tmp_path), 'LC_ALL': 'C.UTF-8'},
        )

    return run


def rendered(render, env=ENV):
    """Return the rendered configuration."""
    done = render(env)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_azure_service_starts_with_the_settings_that_compose_gives_it(render, tmp_path):
    """The service reads its settings and its profiles file as Compose renders them."""
    config = rendered(render)
    azure = config['services']['azure']
    [mounted] = azure['configs']
    environment = azure['environment']
    assert mounted['target'] == environment['TRANSCRIBER_PROFILES_FILE']
    profiles = tmp_path / 'profiles.toml'
    profiles.write_text(config['configs'][mounted['source']]['content'], encoding='utf-8')
    settings = Settings.from_environ({**environment, 'TRANSCRIBER_PROFILES_FILE': str(profiles)}, platform='linux')
    assert [profile.engine for profile in settings.profiles.profiles.values()] == ['azure-speech']
    assert settings.weights_dir is None
    assert settings.azure is not None and settings.azure.region == 'nowhere'
    assert [(port['published'], port['target']) for port in azure['ports']] == [('8003', settings.port)]
    share, database = azure['volumes']
    assert (share['source'], share['target']) == ('/owned/staging', str(settings.staging_dir))
    assert share['type'] == 'bind' and not share['bind'].get('create_host_path', False)
    assert (database['type'], database['target']) == ('volume', str(settings.database.parent))


def test_the_production_project_is_not_the_dev_containers(render):
    """A command for one project never touches the containers or volumes of the other."""
    dev = (ROOT / '.devcontainer/docker-compose.devcontainer.yaml').read_text()
    assert rendered(render)['name'] == 'media-transcriber-service'
    assert re.search(r'^name: media-transcriber$', dev, re.MULTILINE)


def test_compose_refuses_to_run_without_the_staging_share(render):
    """The message names the variable to set."""
    done = render('')
    assert done.returncode != 0 and 'set STAGING_DIR' in done.stderr


def test_the_azure_image_gets_the_azure_engine_only():
    """The stage that Compose builds takes its environment from the one that installs the azure extra."""
    stages = dict(re.findall(r'^FROM \S+ AS (\S+)\n(.*?)(?=^FROM |\Z)', (ROOT / 'Dockerfile').read_text(), re.M | re.S))
    assert 'COPY --from=azure-build /opt/venv /opt/venv' in stages['azure']
    assert re.findall(r'--extra (\S+)', stages['azure-build']) == ['azure']
    assert not any('--extra' in stages[name] for name in ('base', 'build', 'dev'))
