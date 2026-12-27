"""Tests for the settings and the profiles file (DESIGN 5.3, section 9, M24)."""

from pathlib import Path

import pytest

import media_transcriber.config as testee
from media_transcriber import faster_whisper_adapter, mlx_whisper_adapter
from media_transcriber.azure_speech_adapter import AzureCredentials
from media_transcriber.engine import Profile

REQUIRED = {
    'TRANSCRIBER_STAGING_DIR': '/staging', 'TRANSCRIBER_DATABASE': '/db/t.sqlite3', 'TRANSCRIBER_WEIGHTS_DIR': '/w',
}

REV_1 = '1' * 40
REV_2 = '2' * 40
REV_A = 'a' * 40

TWO_PROFILES = f'''
default = "fast"

[[profiles]]
name = "slow"
engine = "faster-whisper"
model = "org/slow"
revision = "{REV_1}"
precision = "float32"

[[profiles]]
name = "fast"
engine = "mlx-whisper"
model = "org/fast"
revision = "{REV_2}"
precision = "float16"
decoding = {{ beam_size = 5, temperature = 0.0, prompt = "x", fp16 = true }}
'''


def write(tmp_path: Path, text: str) -> Path:
    """Write a profiles file into test-owned storage."""
    path = tmp_path / 'profiles.toml'
    path.write_text(text)
    return path


def test_from_environ_reads_required_paths_and_defaults() -> None:
    """With only the required variables, every other setting takes its default and the baseline is offered."""
    settings = testee.Settings.from_environ(REQUIRED, platform='linux')
    assert (settings.staging_dir, settings.database, settings.weights_dir) == (
        Path('/staging'), Path('/db/t.sqlite3'), Path('/w'))
    assert (settings.host, settings.port) == ('0.0.0.0', 8000)
    assert settings.job_retention == 7 * 86400
    assert settings.shutdown_grace == 30.0
    baseline = faster_whisper_adapter.BASELINE_PROFILE
    assert settings.profiles == testee.ProfileSet({baseline.name: baseline}, baseline.name)
    # The idle worker must check the marker again before health would call its check stale.
    assert settings.idle_wait < settings.staging_health_max_age


def test_from_environ_reads_every_optional_variable(tmp_path: Path) -> None:
    """Each optional variable overrides its default."""
    environ = {
        **REQUIRED, 'TRANSCRIBER_PROFILES_FILE': str(write(tmp_path, TWO_PROFILES)),
        'TRANSCRIBER_HOST': '127.0.0.1', 'TRANSCRIBER_PORT': '9000', 'TRANSCRIBER_JOB_RETENTION_DAYS': '0.5',
        'TRANSCRIBER_SHUTDOWN_GRACE': '2.5',
    }
    settings = testee.Settings.from_environ(environ)
    assert (settings.host, settings.port, settings.job_retention, settings.shutdown_grace) == (
        '127.0.0.1', 9000, 43200.0, 2.5)
    assert list(settings.profiles.profiles) == ['slow', 'fast']


@pytest.mark.parametrize('name', sorted(REQUIRED))
@pytest.mark.parametrize('value', [None, ''])
def test_from_environ_requires_the_paths(name: str, value: str | None) -> None:
    """A missing or empty required variable fails at startup, naming it."""
    environ = {key: item for key, item in REQUIRED.items() if key != name}
    if value is not None:
        environ[name] = value
    with pytest.raises(testee.SettingsError, match=name):
        testee.Settings.from_environ(environ)


@pytest.mark.parametrize(('name', 'value'), [
    ('TRANSCRIBER_PORT', 'eighty'), ('TRANSCRIBER_PORT', '0'), ('TRANSCRIBER_PORT', '65536'),
    ('TRANSCRIBER_JOB_RETENTION_DAYS', 'week'), ('TRANSCRIBER_JOB_RETENTION_DAYS', '-1'),
    ('TRANSCRIBER_SHUTDOWN_GRACE', 'inf'), ('TRANSCRIBER_SHUTDOWN_GRACE', 'nan'),
])
def test_from_environ_rejects_invalid_values(name: str, value: str) -> None:
    """A malformed or out-of-range value fails at startup, naming its variable."""
    with pytest.raises(testee.SettingsError, match=name):
        testee.Settings.from_environ({**REQUIRED, name: value})


@pytest.mark.parametrize(('platform', 'expected'), [
    ('darwin', mlx_whisper_adapter.BASELINE_PROFILE), ('linux', faster_whisper_adapter.BASELINE_PROFILE),
])
def test_without_a_file_the_platform_baseline_is_the_only_profile(platform: str, expected: Profile) -> None:
    """The MLX baseline is offered on macOS, and the faster-whisper baseline elsewhere (M24)."""
    assert testee.load_profiles(None, platform) == testee.ProfileSet({expected.name: expected}, expected.name)


def test_load_profiles_reads_every_field_in_order(tmp_path: Path) -> None:
    """Profiles keep the file's order, their decoding settings and the named default."""
    profiles = testee.load_profiles(write(tmp_path, TWO_PROFILES), 'linux')
    assert profiles.default == 'fast'
    assert list(profiles.profiles.values()) == [
        Profile('slow', 'faster-whisper', 'org/slow', REV_1, 'float32'),
        Profile('fast', 'mlx-whisper', 'org/fast', REV_2, 'float16',
                {'beam_size': 5, 'temperature': 0.0, 'prompt': 'x', 'fp16': True}),
    ]


def test_load_profiles_defaults_to_the_first_profile(tmp_path: Path) -> None:
    """Without `default`, the first profile is the default."""
    profiles = testee.load_profiles(write(tmp_path, TWO_PROFILES.replace('default = "fast"', '')), 'linux')
    assert profiles.default == 'slow'


PROFILE = (
    f'[[profiles]]\nname = "a"\nengine = "faster-whisper"\nmodel = "m"\n'
    f'revision = "{REV_A}"\nprecision = "float32"\n'
)


@pytest.mark.parametrize(('text', 'message'), [
    ('this is not toml', 'cannot be read'),
    ('', 'at least one'),
    ('profiles = []', 'at least one'),
    ('profiles = "a"', 'at least one'),
    ('profiles = [1]', 'is not a table'),
    ('extra = 1\n' + PROFILE, 'unknown keys'),
    (PROFILE + 'colour = "red"\n', 'unknown keys'),
    (PROFILE.replace('model = "m"\n', ''), '`model`'),
    (PROFILE.replace('"float32"', '""'), '`precision`'),
    (PROFILE.replace('"float32"', '32'), '`precision`'),
    (PROFILE.replace('faster-whisper', 'whisper.cpp'), 'unknown engine'),
    (PROFILE.replace('"faster-whisper"', '["azure-speech"]'), '`engine`'),
    (PROFILE.replace('"faster-whisper"', '{ name = "azure-speech" }'), '`engine`'),
    (PROFILE.replace(REV_A, 'main'), '40-character lowercase hex commit hash'),
    (PROFILE.replace(REV_A, 'A' * 40), '40-character lowercase hex commit hash'),
    (PROFILE.replace(REV_A, '../outside'), '40-character lowercase hex commit hash'),
    (PROFILE + 'decoding = "greedy"\n', '`decoding`'),
    (PROFILE + 'decoding = { beams = [1, 2] }\n', '`decoding`'),
    (PROFILE + 'decoding = { temperature = nan }\n', 'finite numbers'),
    (PROFILE + 'decoding = { temperature = inf }\n', 'finite numbers'),
    (PROFILE + 'decoding = { temperature = -inf }\n', 'finite numbers'),
    (PROFILE + PROFILE, 'twice'),
    ('default = "b"\n' + PROFILE, "default 'b'"),
    ('default = ["a"]\n' + PROFILE, "default \\['a'\\]"),
])
def test_load_profiles_rejects_a_malformed_file(tmp_path: Path, text: str, message: str) -> None:
    """Every malformed file fails at startup with a message that names the problem and the file."""
    path = write(tmp_path, text)
    with pytest.raises(testee.SettingsError, match=message) as raised:
        testee.load_profiles(path, 'linux')
    assert str(path) in str(raised.value)


def test_load_profiles_reports_a_missing_file(tmp_path: Path) -> None:
    """A profiles file that does not exist fails at startup."""
    with pytest.raises(testee.SettingsError, match='cannot be read'):
        testee.load_profiles(tmp_path / 'absent.toml', 'linux')


def test_load_profiles_reports_a_non_utf8_file_as_settings_error(tmp_path: Path) -> None:
    """A profiles file encoded as UTF-16 raises SettingsError instead of an uncaught UnicodeDecodeError."""
    path = tmp_path / 'profiles.toml'
    path.write_bytes(PROFILE.encode('utf-16'))
    with pytest.raises(testee.SettingsError, match='cannot be read'):
        testee.load_profiles(path, 'linux')


@pytest.mark.parametrize('database', ['/staging/t.sqlite3', '/staging', '/staging/sub/../t.sqlite3'])
def test_from_environ_rejects_a_database_inside_the_staging_directory(database: str) -> None:
    """The SQLite database is never on the staging share, checked syntactically at startup (section 9, M27)."""
    with pytest.raises(testee.SettingsError, match='TRANSCRIBER_DATABASE'):
        testee.Settings.from_environ({**REQUIRED, 'TRANSCRIBER_DATABASE': database})


# Azure Speech

AZURE_PROFILE = '[[profiles]]\nname = "azure"\nengine = "azure-speech"\n'
AZURE_ENVIRON = {'TRANSCRIBER_AZURE_SPEECH_KEY': 'synthetic-key', 'TRANSCRIBER_AZURE_SPEECH_REGION': 'nowhere'}


def azure_environ(tmp_path: Path, profiles: str = AZURE_PROFILE) -> dict[str, str]:
    """Return the environment of an Azure deployment, which has no weights directory."""
    paths = {name: value for name, value in REQUIRED.items() if name != 'TRANSCRIBER_WEIGHTS_DIR'}
    return {**paths, **AZURE_ENVIRON, 'TRANSCRIBER_PROFILES_FILE': str(write(tmp_path, profiles))}


def test_an_azure_deployment_needs_credentials_and_no_weights(tmp_path: Path) -> None:
    """The cloud engine has no model, revision, precision or weights directory (M33)."""
    settings = testee.Settings.from_environ(azure_environ(tmp_path))
    assert settings.weights_dir is None
    assert settings.azure == AzureCredentials('synthetic-key', 'nowhere')
    assert settings.profiles.profiles == {'azure': Profile('azure', 'azure-speech')}
    assert 'synthetic-key' not in repr(settings)


@pytest.mark.parametrize('name', sorted(AZURE_ENVIRON))
def test_an_azure_deployment_does_not_start_without_its_credentials(tmp_path: Path, name: str) -> None:
    """The message names the missing variable, and never the value of the other one."""
    with pytest.raises(testee.SettingsError, match=name) as raised:
        testee.Settings.from_environ({**azure_environ(tmp_path), name: ''})
    assert not any(value in str(raised.value) for value in AZURE_ENVIRON.values())


def test_a_whisper_deployment_ignores_azure_credentials() -> None:
    """Only a deployment with an Azure profile holds the key."""
    assert testee.Settings.from_environ({**REQUIRED, **AZURE_ENVIRON}, platform='linux').azure is None


def test_a_deployment_with_both_kinds_of_engine_needs_a_weights_directory(tmp_path: Path) -> None:
    """The requirement follows the engines of the profiles."""
    with pytest.raises(testee.SettingsError, match='TRANSCRIBER_WEIGHTS_DIR'):
        testee.Settings.from_environ(azure_environ(tmp_path, AZURE_PROFILE + PROFILE))


@pytest.mark.parametrize('field', ['model', 'revision', 'precision'])
def test_an_azure_profile_takes_no_model_settings(tmp_path: Path, field: str) -> None:
    """A setting that would have no effect is refused instead of ignored."""
    with pytest.raises(testee.SettingsError, match=f'takes no {field}'):
        testee.load_profiles(write(tmp_path, f'{AZURE_PROFILE}{field} = "x"\n'), 'linux')
