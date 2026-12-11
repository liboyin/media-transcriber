"""Run the service: `python3 -m media_transcriber [serve]` (DESIGN 7.6, section 9, M32).

One uvicorn process serves the API and runs the worker thread. It must never run several server
processes, because the worker, its resident model and the values that `/health` reads live in
the process. Settings come from the environment (`config.Settings`). On SIGTERM uvicorn stops
serving, and the application's lifespan stops the worker, waiting up to the shutdown grace for it.
"""

import argparse
import logging
import os
import sys
from collections.abc import Mapping, Sequence

import uvicorn

from media_transcriber.api import create_app
from media_transcriber.config import Settings, SettingsError

__all__ = ['cli', 'main']

REQUEST_SHUTDOWN_SECONDS = 5
"""How long uvicorn lets open requests finish after SIGTERM before it starts the application's shutdown."""


def _parser() -> argparse.ArgumentParser:
    """Build the command-line parser for the entry point (DESIGN 7.6, M32)."""
    parser = argparse.ArgumentParser(
        prog='python3 -m media_transcriber',
        description='Run the media-transcriber HTTP service (default command: serve).',
    )
    subparsers = parser.add_subparsers(dest='command')
    subparsers.add_parser('serve', help='Run the HTTP transcription service (default).')
    return parser


def main(environ: Mapping[str, str] = os.environ, argv: Sequence[str] = ()) -> None:
    """Parse `argv`, read the settings, configure logging, and serve until stopped.

    Raises:
        config.SettingsError: If a setting or the profiles file is missing or invalid.
        SystemExit: If `argv` requests `--help` or is invalid.
    """
    _parser().parse_args(list(argv))
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    settings = Settings.from_environ(environ)
    uvicorn.run(
        # workers=1 overrides an inherited WEB_CONCURRENCY, which would make uvicorn refuse an app instance.
        create_app(settings), host=settings.host, port=settings.port, workers=1,
        timeout_graceful_shutdown=REQUEST_SHUTDOWN_SECONDS, log_config=None,
    )


def cli(argv: Sequence[str] | None = None, environ: Mapping[str, str] = os.environ) -> None:
    """Run the CLI entry point, exiting with status 2 and a clean message on `SettingsError` (M32)."""
    arguments = sys.argv[1:] if argv is None else argv
    try:
        main(environ, arguments)
    except SettingsError as error:
        print(f'media-transcriber: {error}', file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == '__main__':
    cli()
