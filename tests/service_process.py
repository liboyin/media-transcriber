"""A real service process with a fake engine, which the lifecycle tests in `test_main.py` start and stop.

Run as `python3 service_process.py CONTROL_DIR` with the service's usual environment. It goes through the real
entry point, replacing only the engine adapter and the store's clock, so it loads no model. It installs the
network guard for its whole life and reports each refused attempt in its output. Files in the control directory
are how a test steers it from another process:

- While `hold-transcription` exists, a transcription waits (`transcription-entered` announces it).
- While `fail-store` exists, every store transaction on the worker thread fails, which ends the worker.
- While `hold-health` exists, `/health`'s database check waits (`health-entered` announces it).
- While `hold-api-read` exists, `GET /jobs` waits on the API database thread (`api-read-entered` announces it),
  and `api-db-queued` announces another operation queued behind it.

Each transcription appends a line to `transcriptions`. The fatal pause is shortened, so a failed worker ends the
process quickly.
"""

import asyncio
import dataclasses
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import network_guard
from fake_engine import FakeAdapter, FakeModel

import media_transcriber
import media_transcriber.__main__ as entrypoint
import media_transcriber.api as api_module
from media_transcriber import faster_whisper_adapter
from media_transcriber.api import Components
from media_transcriber.engine import Segment
from media_transcriber.store import Store

# Shortened so that a stalled request does not cost each test uvicorn's full 5 seconds.
REQUEST_SHUTDOWN_SECONDS = 0.2
FATAL_PAUSE_SECONDS = 0.2
DATABASE_CHECK_SECONDS = 0.2
POLL_SECONDS = 0.01
TEXT = 'hello'


def controlled_model(control: Path) -> FakeModel:
    """Return a model whose transcriptions are counted and can be held."""
    model = FakeModel([Segment(0.0, 0.1, TEXT)])

    def hold() -> None:
        with (control / 'transcriptions').open('a') as transcriptions:
            transcriptions.write('transcription\n')
        (control / 'transcription-entered').touch()
        while (control / 'hold-transcription').exists():
            time.sleep(POLL_SECONDS)

    model.on_transcribe.append(hold)
    return model


def controlled_clock(control: Path):
    """Return the store's clock, which fails on the worker thread while `fail-store` exists.

    Every store transaction reads this clock, so failing here fails a real transaction.
    """

    def clock() -> float:
        if threading.current_thread().name == 'transcriber-worker' and (control / 'fail-store').exists():
            raise sqlite3.OperationalError('injected failure: fail-store')
        return time.time()

    return clock


def main() -> None:
    """Guard the process, then run the real entry point with a fake engine, printing where the package came from."""
    network_guard.guard_process()
    control = Path(sys.argv[1])
    print(f'PACKAGE {media_transcriber.__file__}', flush=True)
    adapter = FakeAdapter(name=faster_whisper_adapter.ENGINE, model=controlled_model(control))
    components = Components(adapters={adapter.name: adapter}, clock=controlled_clock(control))
    real_check = Store.check
    real_list_jobs = Store.list_jobs

    def controlled_check(store: Store) -> None:
        if (control / 'hold-health').exists():
            (control / 'health-entered').touch()
            while (control / 'hold-health').exists():
                time.sleep(POLL_SECONDS)
        real_check(store)

    def controlled_list_jobs(store: Store) -> list[dict[str, object]]:
        if (control / 'hold-api-read').exists():
            (control / 'api-read-entered').touch()
            while (control / 'hold-api-read').exists():
                time.sleep(POLL_SECONDS)
        return real_list_jobs(store)

    real_submit = api_module._DatabaseThread.submit

    def observed_submit[T](
        db_thread: api_module._DatabaseThread, operation: Callable[[Store], T], loop: asyncio.AbstractEventLoop,
    ) -> asyncio.Future[T]:
        # Checked before queueing, so the held read's own submission never signals itself.
        queued_behind_read = (control / 'api-read-entered').exists() and (control / 'hold-api-read').exists()
        future = real_submit(db_thread, operation, loop)
        if queued_behind_read:
            (control / 'api-db-queued').touch()
        return future

    Store.check = controlled_check  # type: ignore[method-assign]
    Store.list_jobs = controlled_list_jobs  # type: ignore[method-assign]
    api_module._DatabaseThread.submit = observed_submit  # type: ignore[method-assign]
    api_module._DATABASE_CHECK_SECONDS = DATABASE_CHECK_SECONDS
    real_create_app = entrypoint.create_app
    entrypoint.create_app = lambda settings: real_create_app(
        dataclasses.replace(settings, fatal_pause=FATAL_PAUSE_SECONDS), lambda _settings: components,
    )
    entrypoint.REQUEST_SHUTDOWN_SECONDS = REQUEST_SHUTDOWN_SECONDS  # type: ignore[misc]
    entrypoint.main()


if __name__ == '__main__':
    main()
