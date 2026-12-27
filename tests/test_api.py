"""Tests for the HTTP API and the service's composition, with fake adapters (DESIGN 5.1, 5.3, 5.8, 5.11, section 6).

The application's lifespan starts a real worker thread on test-owned staging and database. Each test leaves
the client's context, which stops and joins that thread, and the fixture asserts that it has ended.
"""

import asyncio
import builtins
import importlib.metadata
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from conftest import ProcessExits, ThreadOwner
from fake_azure_speech import FakeSpeechSdk
from fake_engine import FakeAdapter, FakeModel
from fastapi.testclient import TestClient
from helpers import wait_until as poll_until
from helpers import write_constant_wav

import media_transcriber.api as testee
import media_transcriber.store as store_module
from media_transcriber import azure_speech_adapter, faster_whisper_adapter, mlx_whisper_adapter
from media_transcriber.audio import DecodingStoppedError, decode_waveform
from media_transcriber.config import ProfileSet, Settings
from media_transcriber.engine import Profile, Segment
from media_transcriber.staging import MARKER_NAME
from media_transcriber.store import Store
from media_transcriber.whisper_languages import WHISPER_LANGUAGES

PROFILE = Profile(name='p', engine='fake', model='org/model', revision='r1', precision='float32')
OTHER = Profile(name='q', engine='fake', model='org/other', revision='r2', precision='float16', decoding={'beam': 5})
WAIT_SECONDS = 10.0
STALE_LIMIT = 120.0
WORKER = 'transcriber-worker'


class ManualClock:
    """A monotonic clock that only the test advances."""

    def __init__(self) -> None:
        """Start at a fixed time."""
        self.now = 1000.0

    def __call__(self) -> float:
        """Return the current time."""
        return self.now


@dataclass
class Harness:
    """Test-owned storage, fakes and settings for one application."""

    tmp_path: Path
    adapter: FakeAdapter = field(default_factory=lambda: FakeAdapter(model=FakeModel([Segment(0.0, 0.1, 'hi')])))
    clock: ManualClock = field(default_factory=ManualClock)
    sleeps: list[float] = field(default_factory=list)
    exits: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Create the staging root with its marker."""
        self.root = self.tmp_path / 'staging'
        self.root.mkdir()
        (self.root / MARKER_NAME).touch()
        self.settings = Settings(
            staging_dir=self.root, database=self.tmp_path / 'db.sqlite3', weights_dir=self.tmp_path / 'weights',
            profiles=ProfileSet({PROFILE.name: PROFILE, OTHER.name: OTHER}, PROFILE.name),
            shutdown_grace=WAIT_SECONDS, staging_health_max_age=STALE_LIMIT, idle_wait=1e6, pause_wait=1e6,
        )

    def components(self, settings: Settings) -> testee.Components:
        """Build the fake components that the lifespan composes."""
        return testee.Components(
            adapters={'fake': self.adapter}, monotonic=self.clock, sleep=self.sleeps.append,
            exit_process=self.exits.append,
        )

    def media(self, name: str = 'video.wav') -> str:
        """Write a short WAV clip into staging and return its relative path."""
        write_constant_wav(self.root / name)
        return name


@dataclass
class Api:
    """A running application and its harness."""

    client: TestClient
    harness: Harness

    def runtime(self) -> Any:
        """Return the application's runtime."""
        return self.client.app.state.runtime  # type: ignore[attr-defined]

    def wait_until(self, condition: Callable[[], bool], description: str) -> None:
        """Poll a condition that the worker brings about, failing after a bound."""
        poll_until(condition, description, timeout=WAIT_SECONDS)

    def wait_for_first_check(self) -> None:
        """Wait until the worker has published its first marker check."""
        self.wait_until(lambda: self.runtime().worker.staging_check is not None, 'the first marker check')

    def job(self, job_id: str) -> dict[str, Any]:
        """Return one job."""
        response = self.client.get(f'/jobs/{job_id}')
        assert response.status_code == 200
        body: dict[str, Any] = response.json()
        return body

    def finished(self, job_id: str) -> dict[str, Any]:
        """Wait until a job has ended and return it."""
        self.wait_until(lambda: self.job(job_id)['state'] in ('done', 'failed'), 'the job to end')
        return self.job(job_id)

    def submit(self, path: str, **body: object) -> dict[str, Any]:
        """Submit a job that must be accepted, and return it."""
        response = self.client.post('/jobs', json={'path': path, 'language': 'en-GB', **body})
        assert response.status_code == 202, response.text
        job: dict[str, Any] = response.json()
        return job

    def health(self) -> tuple[int, dict[str, Any]]:
        """Return the status and body of `/health`."""
        response = self.client.get('/health')
        return response.status_code, response.json()


def run_api(harness: Harness, prepare: Callable[[Harness], None] = lambda harness: None) -> Iterator[Api]:
    """Run the application on a harness until the test ends, then require that its worker thread has ended."""
    prepare(harness)
    app = testee.create_app(harness.settings, harness.components)
    with TestClient(app) as client:
        api = Api(client, harness)
        thread = api.runtime().worker_thread
        try:
            yield api
        finally:
            harness.adapter.model.on_transcribe.clear()
    thread.join(WAIT_SECONDS)
    assert not thread.is_alive()


@pytest.fixture
def harness(tmp_path: Path) -> Harness:
    """Provide test-owned storage and fakes."""
    return Harness(tmp_path)


@pytest.fixture
def api(harness: Harness) -> Iterator[Api]:
    """Provide a running application whose worker has made its first marker check."""
    for running in run_api(harness):
        running.wait_for_first_check()
        yield running


# Submission


def test_submit_accepts_a_job_that_the_worker_then_transcribes(api: Api) -> None:
    """A valid submission returns 202 with a queued job, which the worker runs to `done` (DESIGN 5.1, 5.5)."""
    job = api.submit(api.harness.media('a/video.wav'))
    assert (job['state'], job['path'], job['language'], job['engine_language'], job['profile']) == (
        'queued', 'a/video.wav', 'en-GB', 'en', 'p')
    done = api.finished(job['id'])
    assert (done['state'], done['outcome'], done['srt_path']) == ('done', 'transcribed', 'a/video.srt')
    assert (api.harness.root / 'a/video.srt').read_text() == '1\n00:00:00,000 --> 00:00:00,100\nhi\n'


def test_submit_normalizes_the_path_and_runs_the_named_profile(api: Api) -> None:
    """The stored path is normalized, and a named profile overrides the default."""
    job = api.submit('a//b/./video.wav', profile='q', language='zh-Hant-TW')
    assert (job['path'], job['profile'], job['engine_language']) == ('a/b/video.wav', 'q', 'zh')


SUBMISSION_ID = '0c0f7b1e-6d0a-4f53-9a51-3f2f8f6c9d27'


@pytest.mark.parametrize('sent', [SUBMISSION_ID, SUBMISSION_ID.upper(), SUBMISSION_ID.replace('-', '')])
def test_a_submission_id_finds_the_job_in_its_canonical_form(api: Api, sent: str) -> None:
    """Every representation of the job shows the caller's label, so a caller without the answer can find it (M37)."""
    job = api.submit('one.wav', submission_id=sent)
    assert job['submission_id'] == SUBMISSION_ID
    assert api.job(job['id'])['submission_id'] == SUBMISSION_ID
    other = api.submit('one.wav')
    assert other['submission_id'] is None
    listed = api.client.get('/jobs').json()['jobs']
    assert [entry['id'] for entry in listed if entry['submission_id'] == SUBMISSION_ID] == [job['id']]


@pytest.mark.parametrize('body', [
    pytest.param({'path': '', 'language': 'en'}, id='empty-path'),
    pytest.param({'path': '/abs/video.wav', 'language': 'en'}, id='absolute'),
    pytest.param({'path': '../video.wav', 'language': 'en'}, id='parent'),
    pytest.param({'path': 'a/.hidden/video.wav', 'language': 'en'}, id='hidden'),
    pytest.param({'path': 'a\\video.wav', 'language': 'en'}, id='backslash'),
    pytest.param({'path': 'video.srt', 'language': 'en'}, id='srt-suffix'),
    pytest.param({'path': 'a/video.SRT', 'language': 'en'}, id='upper-srt-suffix'),
    pytest.param({'path': 'video.wav', 'language': 'en_US'}, id='malformed-tag'),
    pytest.param({'path': 'video.wav', 'language': 'tlh'}, id='unsupported-language'),
    pytest.param({'path': 'video.wav', 'language': 'en', 'profile': 'nope'}, id='unknown-profile'),
    pytest.param({'path': 'video.wav', 'language': 'en', 'priority': 1}, id='extra-field'),
    pytest.param({'path': 'video.wav', 'language': 'en', 'submission_id': 'job-1'}, id='malformed-submission-id'),
    pytest.param({'path': 'video.wav', 'language': 'en', 'submission_id': ''}, id='empty-submission-id'),
    pytest.param({'path': 'video.wav'}, id='no-language'),
])
def test_submit_refuses_an_invalid_request_without_creating_a_job(api: Api, body: dict[str, object]) -> None:
    """Each invalid submission returns 422, and no job exists afterwards (DESIGN 5.1)."""
    response = api.client.post('/jobs', json=body)
    assert response.status_code == 422, response.text
    assert api.client.get('/jobs').json() == {'jobs': []}


def test_a_profile_whose_engine_has_no_adapter_is_refused(harness: Harness) -> None:
    """A profile whose engine the deployment cannot load refuses submissions."""
    orphan = Profile(name='orphan', engine='gone', model='m', revision='r', precision='float32')
    harness.settings = replace(harness.settings, profiles=ProfileSet({orphan.name: orphan}, orphan.name))
    for running in run_api(harness):
        response = running.client.post('/jobs', json={'path': 'video.wav', 'language': 'en'})
        assert response.status_code == 422
        assert "does not support the language 'en'" in response.text


# Reading jobs and profiles


def test_jobs_are_listed_in_submission_order_and_unknown_jobs_are_404(api: Api) -> None:
    """`GET /jobs` lists every retained job; an unknown ID is 404 (section 6)."""
    first, second = api.submit('one.wav'), api.submit('two.wav')
    assert [job['id'] for job in api.client.get('/jobs').json()['jobs']] == [first['id'], second['id']]
    assert api.client.get('/jobs/unknown').status_code == 404


def test_profiles_lists_settings_default_and_languages(api: Api) -> None:
    """`GET /profiles` reports each profile, which one is the default, and its engine's languages (DESIGN 5.3)."""
    profiles = api.client.get('/profiles').json()['profiles']
    languages = sorted(WHISPER_LANGUAGES)
    assert profiles == [
        {'name': 'p', 'engine': 'fake', 'model': 'org/model', 'revision': 'r1', 'precision': 'float32',
         'decoding': {}, 'default': True, 'languages': languages},
        {'name': 'q', 'engine': 'fake', 'model': 'org/other', 'revision': 'r2', 'precision': 'float16',
         'decoding': {'beam': 5}, 'default': False, 'languages': languages},
    ]
    assert api.harness.adapter.loads == []


def test_profiles_of_an_engine_without_adapter_list_no_languages(harness: Harness) -> None:
    """A profile whose engine has no adapter is still listed, with no languages."""
    orphan = Profile(name='orphan', engine='gone', model='m', revision='r', precision='float32')
    harness.settings = replace(harness.settings, profiles=ProfileSet({orphan.name: orphan}, orphan.name))
    for running in run_api(harness):
        [listed] = running.client.get('/profiles').json()['profiles']
        assert (listed['name'], listed['languages']) == ('orphan', [])


# Azure Speech


AZURE_KEY = 'synthetic-key-0123'


@pytest.fixture
def azure_api(harness: Harness, azure_sdk: FakeSpeechSdk) -> Iterator[Api]:
    """Provide a running Azure deployment: the real composition and adapter, on a fake SDK."""
    profile = Profile(name='azure-speech', engine=azure_speech_adapter.ENGINE)
    harness.settings = replace(
        harness.settings, profiles=ProfileSet({profile.name: profile}, profile.name), weights_dir=None,
        azure=azure_speech_adapter.AzureCredentials(AZURE_KEY, 'nowhere'),
    )
    fakes = harness.components
    harness.components = lambda settings: replace(  # type: ignore[method-assign]
        fakes(settings), adapters=testee.default_components(settings).adapters,
    )
    for running in run_api(harness):
        running.wait_for_first_check()
        yield running


def test_an_azure_deployment_transcribes_through_the_same_endpoints(
    azure_api: Api, azure_sdk: FakeSpeechSdk,
) -> None:
    """The caller names no profile, and sees which engine runs. The model fields are null."""
    azure_sdk.results = [(0, 20_000_000, 'Hello.')]
    [profile] = azure_api.client.get('/profiles').json()['profiles']
    assert profile == {
        'name': 'azure-speech', 'engine': 'azure-speech', 'model': None, 'revision': None, 'precision': None,
        'decoding': {}, 'default': True, 'languages': ['en-US', 'zh-CN'],
    }
    status, health = azure_api.health()
    assert (status, [engine['name'] for engine in health['engines']]) == (200, ['azure-speech'])
    done = azure_api.finished(azure_api.submit(azure_api.harness.media(), language='en-us')['id'])
    assert (done['state'], done['engine_language']) == ('done', 'en-US')
    assert (azure_api.harness.root / 'video.srt').read_text() == '1\n00:00:00,000 --> 00:00:02,000\nHello.\n'
    refused = azure_api.client.post('/jobs', json={'path': 'other.wav', 'language': 'en'})
    assert refused.status_code == 422


def test_an_interrupted_azure_job_fails_on_the_next_start(azure_api: Api, azure_sdk: FakeSpeechSdk) -> None:
    """The submission saved that the engine bills each run, so recovery does not send the audio again (M33)."""
    entered, release = threading.Event(), threading.Event()

    def hold(recognizer: object) -> None:
        entered.set()
        release.wait(WAIT_SECONDS)

    azure_sdk.on_start = hold
    job = azure_api.submit(azure_api.harness.media(), language='en-US')
    try:
        assert entered.wait(WAIT_SECONDS)
        with closing(Store(azure_api.harness.settings.database, time.time)) as store:
            store.recover()  # what a new process does first
            recovered = store.get_job(job['id'])
    finally:
        release.set()
    assert recovered is not None and recovered['state'] == 'failed'
    assert 'can have charged' in str(recovered['failure'])


@pytest.mark.parametrize(('code', 'category'), [
    ('AuthenticationFailure', 'authentication'), ('ServiceError', 'service'),
])
def test_the_azure_key_appears_nowhere(
    azure_api: Api, azure_sdk: FakeSpeechSdk, caplog: pytest.LogCaptureFixture, code: str, category: str,
) -> None:
    """The SDK repeats the key in its events and errors. No response, log line or database file does (M33)."""
    azure_sdk.error_code, azure_sdk.error_details = code, f'refused {AZURE_KEY}'
    azure_sdk.stop_error = RuntimeError(f'closing {AZURE_KEY}')
    with caplog.at_level(logging.DEBUG):
        by_event = azure_api.finished(azure_api.submit(azure_api.harness.media('a.wav'), language='en-US')['id'])
        azure_sdk.start_error = RuntimeError(f'starting {AZURE_KEY}')
        by_error = azure_api.finished(azure_api.submit(azure_api.harness.media('b.wav'), language='en-US')['id'])
    assert (by_event['failure']['phase'], by_event['failure']['category']) == ('transcription', category)
    assert (by_error['failure']['phase'], by_error['failure']['category']) == ('transcription', 'service')
    paths = ('/jobs', '/failures', '/profiles', '/health', '/openapi.json')
    pages = [azure_api.client.get(path).text for path in paths]
    assert azure_sdk.keys == {AZURE_KEY}  # the fake did get it
    assert not any(AZURE_KEY in page for page in (*pages, caplog.text))
    databases = list(azure_api.harness.tmp_path.glob('db.sqlite3*'))
    assert databases and not any(AZURE_KEY.encode() in path.read_bytes() for path in databases)


# Failures


def test_failures_are_listed_embedded_and_cleared(api: Api) -> None:
    """A failed job's failure is listed and embedded; clearing one or all removes them (DESIGN 5.8)."""
    first = api.finished(api.submit('absent-1.wav')['id'])
    second = api.finished(api.submit('absent-2.wav')['id'])
    assert (first['failure']['phase'], first['failure']['category']) == ('staging', 'missing')
    failures = api.client.get('/failures').json()['failures']
    assert failures == [first['failure'], second['failure']]

    cleared = api.client.delete(f'/failures/{first["failure"]["id"]}')
    assert cleared.json() == first['failure']
    assert api.client.delete(f'/failures/{first["failure"]["id"]}').status_code == 404
    assert api.job(first['id'])['failure'] is None

    assert api.client.delete('/failures').json() == {'failures': [second['failure']]}
    assert api.client.get('/failures').json() == {'failures': []}


# Health


def test_health_is_200_with_the_full_report_when_everything_works(api: Api) -> None:
    """A healthy service reports its database, staging, worker, profiles and engines (DESIGN 5.11)."""
    status, body = api.health()
    assert status == 200, body
    assert body['healthy'] is True
    assert body['database'] == {'ok': True, 'error': None}
    assert body['staging'] == {'ok': True, 'marker_present': True, 'checked_seconds_ago': 0.0, 'paused': False,
                               'stale': False}
    assert body['worker'] == {'alive': True, 'activity': 'idle', 'job_id': None, 'touches_share': True,
                              'activity_seconds': 0.0, 'progress_seconds_ago': 0.0, 'resident_profile': None}
    assert (body['profiles'], body['default_profile']) == (['p', 'q'], 'p')
    assert body['engines'] == [{'name': 'fake', 'version': None, 'accelerator_available': True}]


def test_health_reports_a_stale_check_while_the_worker_is_idle(api: Api) -> None:
    """An idle worker touches the share, so a marker check older than the limit is unhealthy (M17)."""
    api.harness.clock.now += STALE_LIMIT + 1
    status, body = api.health()
    assert status == 503
    assert body['staging']['stale'] is True and body['staging']['ok'] is False
    assert body['staging']['marker_present'] is True


def test_health_does_not_call_a_long_transcription_stale(api: Api) -> None:
    """During transcription the share is not in use, so an old check stays healthy (M17)."""
    entered, release = threading.Event(), threading.Event()
    api.harness.adapter.model.on_transcribe.append(lambda: (entered.set(), release.wait(WAIT_SECONDS)))
    job = api.submit(api.harness.media())
    try:
        assert entered.wait(WAIT_SECONDS)
        api.harness.clock.now += STALE_LIMIT * 10
        status, body = api.health()
        assert status == 200, body
        assert body['worker']['activity'] == 'transcribing'
        assert (body['worker']['job_id'], body['worker']['touches_share']) == (job['id'], False)
        assert body['worker']['activity_seconds'] == STALE_LIMIT * 10
        assert body['worker']['resident_profile'] == 'p'
        assert body['staging']['checked_seconds_ago'] > STALE_LIMIT
    finally:
        release.set()
    assert api.finished(job['id'])['state'] == 'done'


def test_health_reports_a_paused_worker(harness: Harness) -> None:
    """A missing marker pauses the worker, and health reports it as 503 (DESIGN 5.10)."""
    for running in run_api(harness, lambda harness: (harness.root / MARKER_NAME).unlink()):
        running.wait_for_first_check()
        status, body = running.health()
        assert status == 503
        assert body['staging'] == {'ok': False, 'marker_present': False, 'checked_seconds_ago': 0.0, 'paused': True,
                                   'stale': False}
        assert body['worker']['activity'] == 'paused'


def test_health_reports_a_database_that_cannot_be_written(api: Api) -> None:
    """A failing database check is unhealthy, with its error."""
    with patch.object(Store, 'check', side_effect=sqlite3.OperationalError('database is locked')):
        status, body = api.health()
    assert status == 503
    assert body['database'] == {'ok': False, 'error': 'database is locked'}


def test_health_reports_a_database_with_another_schema_version(api: Api) -> None:
    """A store that cannot open because of a schema mismatch is a 503 with its error, not a 500."""
    with patch.object(Store, 'check', side_effect=RuntimeError('schema version 9, expected 1')):
        status, body = api.health()
    assert status == 503
    assert body['database'] == {'ok': False, 'error': 'schema version 9, expected 1'}


def test_health_write_lock_timeout_leaves_read_endpoints_responsive_and_avoids_stacking(
    harness: Harness, owned_threads: ThreadOwner,
) -> None:
    """A blocked `/health` DB probe neither stalls read endpoints nor stacks concurrent probes (M31)."""
    entered, release = threading.Event(), threading.Event()
    checks = 0
    real_check = Store.check

    def slow_check(store: Store) -> None:
        nonlocal checks
        checks += 1
        entered.set()
        release.wait(WAIT_SECONDS)
        real_check(store)

    first_status: list[int] = []
    with patch.object(testee, '_DATABASE_CHECK_SECONDS', 0.05):
        for running in run_api(harness):
            running.wait_for_first_check()
            job = running.finished(running.submit(harness.media())['id'])
            assert job['state'] == 'done'

            with patch.object(Store, 'check', slow_check):
                try:
                    first_thread = owned_threads.start(
                        lambda current=running: first_status.append(current.health()[0]),
                    )
                    assert entered.wait(WAIT_SECONDS)
                    # While health-db is blocked inside Store.check, read endpoints on api-db still answer at once,
                    # and a second /health shares the single in-flight probe instead of queueing another check.
                    assert running.client.get('/jobs').status_code == 200
                    assert running.client.get(f'/jobs/{job["id"]}').status_code == 200
                    assert running.client.get('/failures').status_code == 200
                    second_status, second_body = running.health()
                    first_thread.join(WAIT_SECONDS)
                    assert first_status == [503]
                    assert second_status == 503
                    assert second_body['database']['ok'] is False
                finally:
                    release.set()

                probe = running.runtime()._health_probe
                running.wait_until(probe.done, 'the in-flight health probe to finish')
                assert checks == 1

            status, body = running.health()
            assert status == 200, body
            assert body['database'] == {'ok': True, 'error': None}


def test_health_uses_a_short_sqlite_busy_timeout_under_real_write_lock(harness: Harness) -> None:
    """When a writer holds `BEGIN IMMEDIATE`, `/health` and its native check fail quickly while reads succeed (M31)."""
    with (
        patch.object(testee, '_DATABASE_CHECK_SECONDS', 0.05),
        patch.object(store_module, '_BUSY_TIMEOUT_SECONDS', 2.0),
    ):
        for running in run_api(harness):
            running.wait_for_first_check()
            with closing(sqlite3.connect(harness.settings.database, autocommit=True)) as writer:
                writer.execute('BEGIN IMMEDIATE')
                try:
                    started = time.perf_counter()
                    status, body = running.health()
                    assert status == 503
                    assert body['database']['ok'] is False
                    assert running.client.get('/jobs').status_code == 200
                    # Prove the native SQLite check itself honored the short timeout while the write lock is still held.
                    probe = running.runtime()._health_probe
                    poll_until(probe.done, 'the native health SQLite check to abort on its short timeout', timeout=0.5)
                    assert time.perf_counter() - started < 0.5
                finally:
                    writer.execute('ROLLBACK')
            assert running.health()[0] == 200


def test_a_failed_worker_is_unhealthy_and_ends_the_process(harness: Harness) -> None:
    """An error that ends the worker leads to the pause and the exit with status 1 (DESIGN 5.9)."""
    with patch.object(Store, 'recover', side_effect=sqlite3.OperationalError('disk I/O error')):
        for running in run_api(harness):
            running.wait_until(lambda: harness.exits == [1], 'the fatal exit')
            status, body = running.health()
            assert status == 503
            assert body['worker']['alive'] is False
    assert harness.sleeps == [harness.settings.fatal_pause]


@pytest.mark.parametrize('cause', ['unavailable', 'raises'])
def test_an_unavailable_accelerator_is_unhealthy(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, cause: str,
) -> None:
    """An unavailable accelerator, or a failed check of one, is logged and makes health 503 (DESIGN 5.11)."""
    if cause == 'unavailable':
        harness.adapter.accelerator = False
    else:
        harness.adapter.accelerator_available = lambda: (_ for _ in ()).throw(RuntimeError('driver'))  # type: ignore[method-assign]
    # The expected error log is checked here and kept from pytest's report, so that a failure below is the
    # only output; the review's mutation tool reads a reported ERROR line as an errored test.
    messages: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: messages.append(record.getMessage())  # type: ignore[method-assign]
    monkeypatch.setattr(testee.logger, 'propagate', False)
    monkeypatch.setattr(testee.logger, 'handlers', [handler])
    for running in run_api(harness):
        running.wait_for_first_check()
        expected = 'Checking the accelerator of fake failed' if cause == 'raises' else 'accelerator of fake is not'
        assert any(expected in message for message in messages), messages
        status, body = running.health()
        assert status == 503
        assert body['engines'] == [{'name': 'fake', 'version': None, 'accelerator_available': False}]


def test_an_engine_without_adapter_is_reported_unavailable(harness: Harness) -> None:
    """A profile's engine with no adapter has no accelerator either."""
    orphan = Profile(name='orphan', engine='gone', model='m', revision='r', precision='float32')
    harness.settings = replace(harness.settings, profiles=ProfileSet({orphan.name: orphan}, orphan.name))
    for running in run_api(harness):
        assert running.health()[1]['engines'] == [{'name': 'gone', 'version': None, 'accelerator_available': False}]


def test_health_reports_each_adapter_library_version(harness: Harness) -> None:
    """Each engine entry in `/health` caches its adapter's `library_version` once at startup (DESIGN M28)."""
    calls = 0

    def version() -> str:
        nonlocal calls
        calls += 1
        return '1.2.3'

    harness.adapter.library_version = version  # type: ignore[method-assign]
    for running in run_api(harness):
        for _ in range(3):
            assert running.health()[1]['engines'] == [{'name': 'fake', 'version': '1.2.3',
                                                       'accelerator_available': True}]
    assert calls == 1


# Isolation from the share (DESIGN 5.1)


def test_no_request_touches_the_share(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every filesystem access under the staging root comes from the worker thread, never a request (DESIGN 5.1).

    The probe records Python-level stat, listing and open calls. ffmpeg's own reads are a child process.
    """
    media = harness.media('kept.wav')  # written by the test itself, before the probe records
    accesses: list[tuple[str, str]] = []
    root = str(harness.root)

    def recording[F: Callable[..., Any]](function: F) -> F:
        def wrapper(path: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(path, str | os.PathLike) and os.fspath(path).startswith(root):
                accesses.append((threading.current_thread().name, os.fspath(path)))
            return function(path, *args, **kwargs)

        return wrapper  # type: ignore[return-value]

    for module, name in [(os, 'stat'), (os, 'lstat'), (os, 'scandir'), (os, 'listdir'), (os, 'open'),
                         (os, 'access'), (builtins, 'open')]:
        monkeypatch.setattr(module, name, recording(getattr(module, name)))

    for running in run_api(harness):
        running.wait_for_first_check()
        done = running.finished(running.submit(media)['id'])
        failed = running.finished(running.submit('absent.wav')['id'])
        running.client.get('/jobs')
        running.client.get(f'/jobs/{done["id"]}')
        running.client.get('/profiles')
        running.client.get('/failures')
        running.client.get('/health')
        running.client.delete(f'/failures/{failed["failure"]["id"]}')
        running.client.delete('/failures')

    # The worker's accesses show that the probe sees real staging calls.
    assert {thread for thread, _ in accesses} == {WORKER}


# Composition


def test_default_components_offer_each_engine_that_the_settings_allow(harness: Harness) -> None:
    """The real composition has an adapter for each engine, each reading the configured weights directory."""
    adapters = dict(testee.default_components(harness.settings).adapters)
    assert adapters.pop(azure_speech_adapter.ENGINE).repeatable is False
    assert sorted(adapters) == [faster_whisper_adapter.ENGINE, mlx_whisper_adapter.ENGINE]
    assert all(adapter.weights_dir == harness.settings.weights_dir for adapter in adapters.values())  # type: ignore[attr-defined]
    without_weights = testee.default_components(replace(harness.settings, weights_dir=None)).adapters
    assert list(without_weights) == [azure_speech_adapter.ENGINE]
    app = testee.create_app(harness.settings, harness.components)
    assert app.version == importlib.metadata.version('media-transcriber')


def test_the_fatal_exit_happens_even_when_the_pause_fails(harness: Harness) -> None:
    """Nothing that the pause raises can keep a process without its worker alive (DESIGN 5.9)."""
    exits: list[int] = []

    def failing_sleep(seconds: float) -> None:
        raise RuntimeError('interrupted pause')

    runtime = testee._Runtime(harness.settings, testee.Components(
        adapters={'fake': harness.adapter}, sleep=failing_sleep, exit_process=exits.append))
    with pytest.raises(RuntimeError, match='interrupted pause'):
        runtime._fatal(sqlite3.OperationalError('broken'))
    assert exits == [1]
    runtime._api_db.stop(0.1)
    runtime._health_db.stop(0.1)


def test_stop_during_fatal_pause_wakes_promptly_without_exiting_process(
    harness: Harness, caplog: pytest.LogCaptureFixture,
) -> None:
    """Graceful shutdown interrupts an active `_fatal` wait promptly and skips `exit_process(1)` (DESIGN 5.9)."""
    harness.settings = replace(harness.settings, fatal_pause=30.0, shutdown_grace=10.0)
    exits: list[int] = []
    entered_wait = threading.Event()

    class SignallingEvent(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            entered_wait.set()
            return super().wait(timeout)

    components = testee.Components(adapters={'fake': harness.adapter}, exit_process=exits.append)
    stopped = False
    with patch.object(Store, 'recover', side_effect=sqlite3.OperationalError('disk I/O error')):
        runtime = testee._Runtime(harness.settings, components)
        runtime._shutting_down = SignallingEvent()
        runtime.start()
        try:
            assert entered_wait.wait(WAIT_SECONDS)
            assert runtime.worker.failed
            started = time.perf_counter()
            with caplog.at_level(logging.WARNING, logger=testee.__name__):
                runtime.stop()
                stopped = True
            elapsed = time.perf_counter() - started
        finally:
            if not stopped:
                runtime.stop()
            runtime.worker_thread.join(WAIT_SECONDS)
            assert not runtime.worker_thread.is_alive()
    # Well below both the 10-second grace and 30-second fatal pause; proves `_shutting_down.wait` woke at once.
    assert elapsed < 1.0
    assert exits == []
    assert 'did not stop within the shutdown grace' not in caplog.text


def test_the_default_exit_ends_the_process_at_once(process_exits: ProcessExits) -> None:
    """The real exit calls `os._exit`, which the test suite refuses and records."""
    with pytest.raises(AssertionError, match='status 1'):
        testee._exit_now(1)
    assert process_exits.take() == [1]


def test_shutdown_abandons_a_job_that_outlasts_the_grace_without_poisoning_another_app(
    tmp_path: Path, harness: Harness, caplog: pytest.LogCaptureFixture,
) -> None:
    """Abandoning one runtime closes its `DecoderGroup`, while another runtime in the same process still works (M29)."""
    harness.settings = replace(harness.settings, shutdown_grace=0.05)
    entered, release = threading.Event(), threading.Event()
    harness.adapter.model.on_transcribe.append(lambda: (entered.set(), release.wait(WAIT_SECONDS)))
    app = testee.create_app(harness.settings, harness.components)
    media_file = harness.root / harness.media()
    try:
        with TestClient(app) as client:
            abandoned_runtime = app.state.runtime
            thread = abandoned_runtime.worker_thread
            response = client.post('/jobs', json={'path': media_file.name, 'language': 'en'})
            assert response.status_code == 202
            assert entered.wait(WAIT_SECONDS)
        assert 'did not stop within the shutdown grace' in caplog.text
        with pytest.raises(DecodingStoppedError):
            decode_waveform(media_file, decoders=abandoned_runtime.decoders)
        assert thread.is_alive()
    finally:
        release.set()
    thread.join(WAIT_SECONDS)
    assert not thread.is_alive()
    # The late inference stopped before publication, and nothing was recorded: recovery will repeat it.
    assert not (harness.root / 'video.srt').exists()
    with Store(harness.settings.database, lambda: 0.0) as store:
        job = store.get_job(str(response.json()['id']))
    assert job is not None and (job['state'], job['failure']) == ('running', None)

    second_dir = tmp_path / 'second'
    second_dir.mkdir()
    second = Harness(second_dir)
    for running in run_api(second):
        running.wait_for_first_check()
        done = running.finished(running.submit(second.media())['id'])
        assert (done['state'], done['outcome']) == ('done', 'transcribed')


def test_stop_bounds_waiting_on_a_wedged_database_executor(
    harness: Harness, caplog: pytest.LogCaptureFixture,
) -> None:
    """Shutdown abandons a wedged database thread after the check timeout instead of hanging (M31)."""
    runtime = testee._Runtime(harness.settings, harness.components(harness.settings))
    runtime.start()
    entered, release = threading.Event(), threading.Event()
    loop = asyncio.new_event_loop()
    try:
        wedged = runtime._health_db.submit(lambda _store: (entered.set(), release.wait(WAIT_SECONDS)), loop)
        assert entered.wait(WAIT_SECONDS)
        with (
            patch.object(testee, '_DATABASE_CHECK_SECONDS', 0.02),
            caplog.at_level(logging.WARNING, logger=testee.__name__),
        ):
            runtime.stop()
        assert 'Timed out closing database thread health-db during shutdown' in caplog.text
    finally:
        release.set()
        runtime._health_db._thread.join(WAIT_SECONDS)
        loop.run_until_complete(asyncio.sleep(0))
        assert wedged.done()
        loop.close()
    runtime.worker_thread.join(WAIT_SECONDS)
    assert not runtime.worker_thread.is_alive()


def test_database_thread_cleans_up_when_opening_its_store_fails(harness: Harness) -> None:
    """A database thread whose `open_store` raises still stops cleanly without an open connection."""
    db_thread = testee._DatabaseThread('failing-db', lambda: (_ for _ in ()).throw(RuntimeError('bad schema')))
    loop = asyncio.new_event_loop()
    try:
        with pytest.raises(RuntimeError, match='bad schema'):
            loop.run_until_complete(db_thread.submit(Store.check, loop))
    finally:
        db_thread.stop(WAIT_SECONDS)
        loop.close()
    assert not db_thread._thread.is_alive()


def test_cancelled_queued_database_operation_never_executes(harness: Harness) -> None:
    """Cancelling a queued request before `api-db` dequeues it skips its write (DESIGN 5.7, M31)."""
    runtime = testee._Runtime(harness.settings, harness.components(harness.settings))
    runtime.start()
    loop = asyncio.new_event_loop()
    entered, release = threading.Event(), threading.Event()
    try:
        job = loop.run_until_complete(runtime._api_db.submit(
            lambda store: store.submit(
                path='absent.wav', language='en', engine_language='en', profile='p', retention_seconds=100.0,
            ),
            loop,
        ))
        runtime.worker.wake()
        poll_until(
            lambda: loop.run_until_complete(runtime._api_db.submit(Store.list_failures, loop)) != [],
            'the missing-media failure to be recorded',
        )

        blocker = runtime._api_db.submit(lambda _store: (entered.set(), release.wait(WAIT_SECONDS)), loop)
        assert entered.wait(WAIT_SECONDS)
        queued_delete = runtime._api_db.submit(Store.clear_failures, loop)
        assert queued_delete.cancel()
        release.set()
        loop.run_until_complete(blocker)
        with pytest.raises(asyncio.CancelledError):
            loop.run_until_complete(queued_delete)
        remaining = loop.run_until_complete(runtime._api_db.submit(Store.list_failures, loop))
        assert [failure['job_id'] for failure in remaining] == [job['id']]
    finally:
        release.set()
        runtime.stop()
        loop.close()


@pytest.mark.parametrize('outcome', ['value', 'error'])
def test_late_database_completion_after_event_loop_closes_raises_no_thread_exception(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, outcome: str,
) -> None:
    """An abandoned database operation finishing after its event loop closed does not crash the daemon thread."""
    unhandled: list[BaseException] = []
    monkeypatch.setattr(threading, 'excepthook', lambda args: unhandled.append(args.exc_value))
    store_module.initialize(harness.settings.database)
    db_thread = testee._DatabaseThread('late-db', lambda: Store(harness.settings.database, lambda: 0.0))
    entered, release = threading.Event(), threading.Event()

    def slow_operation(store: Store) -> int:
        store.check()
        entered.set()
        release.wait(WAIT_SECONDS)
        if outcome == 'error':
            raise sqlite3.OperationalError('late failure')
        return 1

    loop = asyncio.new_event_loop()
    try:
        db_thread.submit(slow_operation, loop)
        assert entered.wait(WAIT_SECONDS)
        db_thread.stop(0.01)
    finally:
        loop.close()
        release.set()
        db_thread._thread.join(WAIT_SECONDS)
    assert not db_thread._thread.is_alive()
    assert unhandled == []
