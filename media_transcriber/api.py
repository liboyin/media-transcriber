"""The HTTP API and the service's composition (DESIGN 5.1, 5.3, 5.8, 5.9, 5.11 and section 6).

One process runs the HTTP server and the worker thread. Request handlers never touch the staging
share (DESIGN 5.1): the worker owns it, and handlers read the database and the values that the
worker publishes. Database calls run on one dedicated thread with its own connection, so the event
loop never blocks on SQLite. The design follows `youtube-collector`'s API (assumption A2).
"""

import asyncio
import contextlib
import importlib.metadata
import logging
import os
import queue
import sqlite3
import sys
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from media_transcriber import azure_speech_adapter, faster_whisper_adapter, mlx_whisper_adapter
from media_transcriber.audio import DecoderGroup
from media_transcriber.config import Settings
from media_transcriber.engine import EngineAdapter
from media_transcriber.languages import is_well_formed
from media_transcriber.responses import FailureList, FailureResponse, Health, JobList, JobResponse, ProfileList
from media_transcriber.staging import InvalidPathError, validate_request_path
from media_transcriber.store import Store, initialize
from media_transcriber.worker import Worker, staging_stale

__all__ = ['Components', 'create_app', 'default_components']

logger = logging.getLogger(__name__)

type Body = dict[str, object]

_DATABASE_CHECK_SECONDS = 5.0


def _exit_now(status: int) -> None:
    """End the process at once with `status`, skipping every shutdown handler (DESIGN 5.9).

    `os._exit` is looked up at each call rather than bound as a default, so that the test suite's
    guard can refuse it.
    """
    os._exit(status)


@dataclass
class Components:
    """The collaborators that the service composes. Tests substitute fakes for the adapters and clocks.

    Attributes:
        adapters: The engine adapters by engine name.
        clock: Wall-clock epoch seconds, for the store.
        monotonic: A monotonic clock, for the worker and `/health`.
        sleep: Waits out the pause before a fatal exit.
        exit_process: Ends the process at once with a status, without any shutdown (DESIGN 5.9).
    """

    adapters: Mapping[str, EngineAdapter]
    clock: Callable[[], float] = field(default=time.time)
    monotonic: Callable[[], float] = field(default=time.monotonic)
    sleep: Callable[[float], None] = field(default=time.sleep)
    exit_process: Callable[[int], object] = field(default=_exit_now)


def default_components(settings: Settings) -> Components:
    """Return the real adapters. The Whisper ones load from the weights directory, if there is one (M22)."""
    adapters: list[EngineAdapter] = [azure_speech_adapter.AzureSpeechAdapter(settings.azure)]
    if settings.weights_dir is not None:
        adapters += [
            faster_whisper_adapter.FasterWhisperAdapter(settings.weights_dir),
            mlx_whisper_adapter.MlxWhisperAdapter(settings.weights_dir),
        ]
    return Components(adapters={adapter.name: adapter for adapter in adapters})


class _JobRequest(BaseModel):
    """The body of `POST /jobs` (DESIGN 5.1). Every check is syntactic and never touches the share."""

    model_config = ConfigDict(extra='forbid')

    path: str = Field(description='The media file relative to the staging root, with `/` as the separator.')
    language: str = Field(description='The source language as a BCP 47 tag, such as `zh-CN` (DESIGN 5.4).')
    profile: str | None = Field(default=None, description="A profile's name. Absent means the default profile.")
    submission_id: uuid.UUID | None = Field(default=None, description=(
        'A label that the caller chooses, such as to find its job in `GET /jobs` after a lost answer. '
        'The same label twice makes two jobs.'
    ))

    @field_validator('path')
    @classmethod
    def _relative(cls, path: str) -> str:
        """Reject a path that is empty, absolute, or has a `..` or hidden component; return it normalized."""
        try:
            return str(validate_request_path(path))
        except InvalidPathError as error:
            raise ValueError(str(error)) from None

    @field_validator('language')
    @classmethod
    def _well_formed(cls, language: str) -> str:
        """Reject a tag that is not a well-formed BCP 47 tag."""
        if not is_well_formed(language):
            raise ValueError(f'Not a well-formed BCP 47 language tag: {language!r}')
        return language


def _retrieve_exception(future: asyncio.Future[None]) -> None:
    """Mark a background health probe's exception retrieved when its caller already timed out."""
    with contextlib.suppress(BaseException):
        future.result()


def _set_result[T](future: asyncio.Future[T], value: T) -> None:
    """Resolve `future` unless its caller already cancelled it."""
    with contextlib.suppress(asyncio.InvalidStateError):
        future.set_result(value)


def _set_exception[T](future: asyncio.Future[T], error: BaseException) -> None:
    """Fail `future` with `error` unless its caller already cancelled it."""
    with contextlib.suppress(asyncio.InvalidStateError):
        future.set_exception(error)


class _DbFuture[T](asyncio.Future[T]):
    """An `asyncio.Future` that flags cancellation immediately so queued DB work is skipped."""

    def __init__(self, *, loop: asyncio.AbstractEventLoop) -> None:
        """Bind `loop` and start uncancelled."""
        super().__init__(loop=loop)
        self.aborted = threading.Event()

    def cancel(self, msg: Any = None) -> bool:
        """Mark the operation aborted before cancelling the future."""
        self.aborted.set()
        return super().cancel(msg)


class _DatabaseThread:
    """One dedicated daemon thread owning a SQLite `Store` (DESIGN 5.9, 5.11, M31).

    Unlike `ThreadPoolExecutor`, a daemon `threading.Thread` is not joined unconditionally by
    `concurrent.futures.thread._python_exit` at interpreter exit. Normal shutdown closes the store
    and joins the thread within `timeout`, while a wedged database call can be abandoned after
    `timeout` without keeping the process alive on `SIGINT` or `SIGTERM`.
    """

    def __init__(self, name: str, open_store: Callable[[], Store]) -> None:
        """Prepare the work queue; the daemon thread starts on its first submitted operation."""
        self._open_store = open_store
        self._store: Store | None = None
        self._work: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._loop, name=name, daemon=True)
        self._started = False
        self._lock = threading.Lock()

    def _loop(self) -> None:
        """Run submitted tasks in order until `stop` sends `None`, then close the thread's store."""
        try:
            while (task := self._work.get()) is not None:
                task()
        finally:
            if self._store is not None:
                self._store.close()
                self._store = None

    def _store_instance(self) -> Store:
        """Return this thread's store, opening it lazily inside an operation so errors report cleanly."""
        if self._store is None:
            self._store = self._open_store()
        return self._store

    def submit[T](self, operation: Callable[[Store], T], loop: asyncio.AbstractEventLoop) -> asyncio.Future[T]:
        """Queue `operation` on this thread and return an `asyncio.Future` resolved on `loop`.

        Cancelling the future before the thread dequeues `operation` skips it, so a request that
        Uvicorn cancels while it waits never writes. An operation already running completes, and its
        result is dropped. A result that arrives after `loop` has closed is discarded silently.
        """
        future = _DbFuture[T](loop=loop)

        def run() -> None:
            if future.aborted.is_set():
                return
            try:
                value = operation(self._store_instance())
            except Exception as error:
                with contextlib.suppress(RuntimeError):  # the loop may already have closed after abandonment
                    loop.call_soon_threadsafe(_set_exception, future, error)
            else:
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(_set_result, future, value)

        with self._lock:
            if not self._started:
                self._started = True
                self._thread.start()
        self._work.put(run)
        return future

    def stop(self, timeout: float) -> None:
        """Ask the thread to close its store and exit within `timeout`, abandoning it if wedged."""
        with self._lock:
            if not self._started:
                return
        self._work.put(None)
        self._thread.join(timeout)
        if self._thread.is_alive():
            logger.warning(
                'Timed out closing database thread %s during shutdown; abandoning its daemon thread',
                self._thread.name,
            )


class _Runtime:
    """Everything the service starts: the worker thread and the API and health database threads."""

    def __init__(self, settings: Settings, components: Components) -> None:
        """Create the database if needed, check each engine's accelerator once, and build the worker.

        Nothing runs until `start`.
        """
        self.settings = settings
        self.components = components
        initialize(settings.database)
        engines = dict.fromkeys(profile.engine for profile in settings.profiles.profiles.values())
        self.accelerators = {engine: self._accelerator(engine) for engine in engines}
        self.engine_versions = {
            engine: None if (adapter := components.adapters.get(engine)) is None else adapter.library_version()
            for engine in engines
        }
        self.decoders = DecoderGroup()
        self._shutting_down = threading.Event()
        self.worker = Worker(
            open_store=self._open_store, staging_root=settings.staging_dir, profiles=settings.profiles.profiles,
            adapters=components.adapters, monotonic=components.monotonic, on_fatal=self._fatal,
            marker_check_interval=settings.marker_check_interval, idle_wait=settings.idle_wait,
            pause_wait=settings.pause_wait, decoders=self.decoders,
        )
        self.worker_thread = threading.Thread(target=self.worker.run, name='transcriber-worker', daemon=True)
        self._api_db = _DatabaseThread('api-db', self._open_store)
        self._health_db = _DatabaseThread('health-db', self._open_health_store)
        self._health_probe: asyncio.Future[None] | None = None

    def _accelerator(self, engine: str) -> bool:
        """Return whether an engine's accelerator is available, treating a failed check as unavailable."""
        adapter = self.components.adapters.get(engine)
        if adapter is None:
            logger.error('No adapter exists for the engine %s', engine)
            return False
        try:
            available = adapter.accelerator_available()
        except Exception:
            logger.exception('Checking the accelerator of %s failed', engine)
            return False
        if not available:
            logger.error('The accelerator of %s is not available; its jobs will fail', engine)
        return available

    def _pause_before_exit(self, seconds: float) -> None:
        """Wait out the fatal pause, waking at once if graceful shutdown begins meanwhile."""
        if self.components.sleep is time.sleep:
            self._shutting_down.wait(seconds)
        else:
            self.components.sleep(seconds)

    def _fatal(self, error: BaseException) -> None:
        """End the process with status 1 after the fatal pause, for the supervisor to restart it (DESIGN 5.9).

        Runs on the worker thread once its run has ended on `error`. There is no graceful shutdown,
        because the fault is typically a broken database, on which the API's database thread can
        block without a bound. The API keeps serving during the pause, and `/health` reports the
        failed worker. If graceful shutdown (`stop`) starts during the pause, `_fatal` wakes and
        returns without calling `exit_process` so shutdown can finish cleanly. Otherwise the exit
        is the contract and the diagnostics are best effort: nothing that the pause or a flush
        raises can prevent it, because a process left alive without its worker is never restarted.
        """
        try:
            logger.critical(
                'The worker failed (%s); exiting with status 1 in %s seconds for the supervisor to restart the service',
                type(error).__name__, self.settings.fatal_pause,
            )
            self._pause_before_exit(self.settings.fatal_pause)
            if self._shutting_down.is_set():
                return
            logger.critical('Exiting with status 1')
            for flush in (*(handler.flush for handler in logging.getLogger().handlers), sys.stdout.flush,
                          sys.stderr.flush):
                with contextlib.suppress(Exception):  # a lost log line must not keep the process alive
                    flush()
        finally:
            if not self._shutting_down.is_set():
                self.components.exit_process(1)

    def _open_store(self) -> Store:
        """Open a store with the default busy timeout for the calling thread."""
        return Store(self.settings.database, self.components.clock)

    def _open_health_store(self) -> Store:
        """Open a short-timeout store for `/health` writability checks (M31)."""
        return Store(self.settings.database, self.components.clock, timeout=_DATABASE_CHECK_SECONDS)

    async def db[T](self, operation: Callable[[Store], T]) -> T:
        """Run a store operation on the API's database thread."""
        return await self._api_db.submit(operation, asyncio.get_running_loop())

    async def check_database(self) -> None:
        """Check database writability on the dedicated health thread without stacking probes (M31)."""
        probe = self._health_probe
        if probe is None or probe.done():
            probe = self._health_db.submit(Store.check, asyncio.get_running_loop())
            probe.add_done_callback(_retrieve_exception)
            self._health_probe = probe
        await asyncio.wait_for(asyncio.shield(probe), _DATABASE_CHECK_SECONDS)

    def start(self) -> None:
        """Start the worker thread."""
        self.worker_thread.start()

    def stop(self) -> None:
        """Ask the worker to stop, wait up to the shutdown grace for it, then close the database threads.

        The grace bounds waiting, not execution. A worker still busy when it ends is abandoned: it
        records nothing more, its ffmpeg decoder is killed so that none outlives the process, and
        inference that cannot be interrupted runs on until the process exits. Restart recovery
        requeues the job (DESIGN 5.9).
        """
        self._shutting_down.set()
        self.worker.stop()
        self.worker_thread.join(self.settings.shutdown_grace)
        if self.worker_thread.is_alive():
            self.worker.abandon()
            killed = self.decoders.kill()
            logger.warning('%s did not stop within the shutdown grace; abandoning it and killing %d decoders',
                           self.worker_thread.name, killed)
        try:
            self._api_db.stop(_DATABASE_CHECK_SECONDS)
        finally:
            self._health_db.stop(_DATABASE_CHECK_SECONDS)


def create_app(
    settings: Settings, components_factory: Callable[[Settings], Components] = default_components,
) -> FastAPI:
    """Build the FastAPI application. Its lifespan starts and stops the worker thread.

    Args:
        settings: The service settings.
        components_factory: Builds the adapters and clocks at startup.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Build the runtime and run the worker for the application's lifetime."""
        runtime = _Runtime(settings, components_factory(settings))
        runtime.start()
        app.state.runtime = runtime
        try:
            yield
        finally:
            await asyncio.to_thread(runtime.stop)

    app = FastAPI(
        title='media-transcriber', version=importlib.metadata.version('media-transcriber'), lifespan=lifespan,
        description='Transcribes media on a staging share into SRT subtitles. LAN-only and unauthenticated; '
                    'see DESIGN.md.',
    )

    def runtime(request: Request) -> _Runtime:
        """Return the running service."""
        current: _Runtime = request.app.state.runtime
        return current

    service = Annotated[_Runtime, Depends(runtime)]

    @app.post('/jobs', status_code=status.HTTP_202_ACCEPTED, summary='Submit a transcription job',
              response_model=JobResponse)
    async def submit(body: _JobRequest, rt: service) -> Body:
        """Queue one media file for transcription and wake the worker (DESIGN 5.1).

        422 for an invalid path, tag or submission ID, an unknown profile, or a language that the profile's engine
        does not support. The share is not touched, so a missing file fails the job later as `missing`.
        """
        profiles = rt.settings.profiles
        name = body.profile if body.profile is not None else profiles.default
        profile = profiles.profiles.get(name)
        if profile is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                f'Unknown profile {name!r}; known: {list(profiles.profiles)}')
        adapter = rt.components.adapters.get(profile.engine)
        engine_language = None if adapter is None else adapter.engine_language(body.language)
        if adapter is None or engine_language is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                f'Profile {name!r} does not support the language {body.language!r}')
        job = await rt.db(lambda store: store.submit(
            path=body.path, language=body.language, engine_language=engine_language, profile=name,
            submission_id=None if body.submission_id is None else str(body.submission_id),
            repeatable=adapter.repeatable, retention_seconds=rt.settings.job_retention,
        ))
        rt.worker.wake()
        return job

    @app.get('/jobs', summary='Every retained job', response_model=JobList)
    async def list_jobs(rt: service) -> Body:
        """Every retained job with its uncleared failure, in submission order (DESIGN 5.8)."""
        return {'jobs': await rt.db(lambda store: store.list_jobs())}

    @app.get('/jobs/{job_id}', summary='One job', response_model=JobResponse)
    async def get_job(job_id: str, rt: service) -> Body:
        """One job with its uncleared failure. Poll this to follow it (DESIGN 5.8).

        404 for an unknown job and for one past its retention.
        """
        job = await rt.db(lambda store: store.get_job(job_id))
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f'Unknown job {job_id}')
        return job

    @app.get('/profiles', summary="The deployment's profiles", response_model=ProfileList)
    async def list_profiles(rt: service) -> Body:
        """Each profile's settings and supported languages, without loading a model (DESIGN 5.3)."""
        profiles = rt.settings.profiles
        listed = []
        for profile in profiles.profiles.values():
            adapter = rt.components.adapters.get(profile.engine)
            languages = [] if adapter is None else sorted(adapter.supported_languages())
            listed.append({
                'name': profile.name, 'engine': profile.engine, 'model': profile.model,
                'revision': profile.revision, 'precision': profile.precision, 'decoding': dict(profile.decoding),
                'default': profile.name == profiles.default, 'languages': languages,
            })
        return {'profiles': listed}

    @app.get('/failures', summary='Uncleared failures', response_model=FailureList)
    async def list_failures(rt: service) -> Body:
        """Every uncleared failure, oldest first (DESIGN 5.8)."""
        return {'failures': await rt.db(lambda store: store.list_failures())}

    @app.delete('/failures', summary='Clear all failures', response_model=FailureList)
    async def clear_failures(rt: service) -> Body:
        """Clear every failure and return the cleared records."""
        return {'failures': await rt.db(lambda store: store.clear_failures())}

    @app.delete('/failures/{failure_id}', summary='Clear one failure', response_model=FailureResponse)
    async def clear_failure(failure_id: str, rt: service) -> Body:
        """Clear one failure and return it. 404 when it is unknown or already cleared."""
        cleared = await rt.db(lambda store: store.clear_failure(failure_id))
        if cleared is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f'Unknown failure {failure_id}')
        return cleared

    @app.get(
        '/health', summary='Service health', response_model=Health,
        responses={503: {'model': Health, 'description': 'Unhealthy; same body.'}},
    )
    async def health(rt: service) -> JSONResponse:
        """Database, staging, worker, profiles and engines, without touching the share (DESIGN 5.11).

        Staging is judged from the worker's last marker check. Its age counts only while the worker
        is idle or in an activity that touches the share (M17). 200 when healthy, 503 otherwise,
        with the same body.
        """
        database_error = None
        try:
            await rt.check_database()
        except (sqlite3.Error, RuntimeError, TimeoutError) as error:
            # RuntimeError: opening the health store found another schema version.
            database_error = str(error) or type(error).__name__
        worker = rt.worker
        check, activity = worker.staging_check, worker.activity
        now = rt.components.monotonic()
        stale = staging_stale(check, activity, now, rt.settings.staging_health_max_age)
        staging_ok = check is not None and check.marker_present and not stale
        # A failed worker's thread lives on only to pause before the process exits (DESIGN 5.9).
        alive = rt.worker_thread.is_alive() and not worker.failed
        accelerators_ok = all(rt.accelerators.values())
        healthy = database_error is None and staging_ok and alive and accelerators_ok
        body = {
            'healthy': healthy,
            'database': {'ok': database_error is None, 'error': database_error},
            'staging': {
                'ok': staging_ok, 'marker_present': None if check is None else check.marker_present,
                'checked_seconds_ago': None if check is None else round(now - check.checked_at, 3),
                'paused': check is not None and not check.marker_present, 'stale': stale,
            },
            'worker': {
                'alive': alive, 'activity': activity.name, 'job_id': activity.job_id,
                'touches_share': activity.touches_share,
                'activity_seconds': round(now - activity.started_at, 3),
                'progress_seconds_ago': round(now - activity.progress_at, 3),
                'resident_profile': worker.resident_profile,
            },
            'platform': sys.platform,
            'profiles': list(rt.settings.profiles.profiles),
            'default_profile': rt.settings.profiles.default,
            'engines': [
                {
                    'name': engine,
                    'version': rt.engine_versions[engine],
                    'accelerator_available': available,
                }
                for engine, available in rt.accelerators.items()
            ],
        }
        return JSONResponse(body, status_code=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE)

    return app
