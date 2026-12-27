"""Decode a media file's audio into the waveform that the engines transcribe (DESIGN 5.5 step 4).

ffmpeg runs as a child process and writes signed 16-bit PCM to a pipe, as `youtube-whisperer`'s
`waveform_loader.py` did at the source revision. The decoder reads the pipe in chunks so that the
worker can check the staging marker between them (DESIGN 5.11, M18).
"""

import os
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import IO

import numpy as np

from media_transcriber.engine import Waveform

__all__ = [
    'SAMPLE_RATE', 'DecoderGroup', 'DecodingError', 'DecodingStoppedError', 'EmptyAudioError', 'decode_waveform',
]

SAMPLE_RATE = 16_000
"""Samples per second of every decoded waveform: Whisper's input rate."""

CHUNK_BYTES = 1 << 20
"""How many bytes of PCM to read between two calls of the checkpoint."""

STDERR_TAIL_BYTES = 8 << 10
"""How much of ffmpeg's standard error to keep for the error message."""


class DecodingStoppedError(RuntimeError):
    """The decoder group is closed for shutdown, so no new decoder may start (DESIGN 5.9, M29)."""


class DecoderGroup:
    """Owns the running ffmpeg decoder children of one service runtime (DESIGN 5.9, M29).

    Starting ffmpeg and registering it happen under the same lock as `kill`, so a worker resumed
    after `kill` cannot start a decoder that outlives shutdown. Separate runtimes and standalone
    `decode_waveform` calls each own their own group and never share a global latch.
    """

    def __init__(self) -> None:
        """Start accepting decoders with no running children."""
        self._lock = threading.Lock()
        self._running: set[subprocess.Popen[bytes]] = set()
        self._accepting = True

    def start(self, path: Path) -> subprocess.Popen[bytes]:
        """Start and register an ffmpeg child for `path`, or raise if `kill` has already run."""
        with self._lock:
            if not self._accepting:
                raise DecodingStoppedError(f'The decoder group is closed; not decoding {path}')
            process = subprocess.Popen(
                _ffmpeg_command(path), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=_ffmpeg_environment(),
            )
            self._running.add(process)
        return process

    def discard(self, process: subprocess.Popen[bytes]) -> None:
        """Forget a reaped ffmpeg child."""
        with self._lock:
            self._running.discard(process)

    def kill(self) -> int:
        """Close acceptance and kill every running ffmpeg child in this group (DESIGN 5.9).

        The call that owns each killed child still reaps it and closes its pipes when it resumes.
        Safe to call from any thread.

        Returns:
            How many children were killed.
        """
        with self._lock:
            self._accepting = False
            processes = list(self._running)
        for process in processes:
            process.kill()
        return len(processes)


class DecodingError(RuntimeError):
    """ffmpeg could not decode the media file.

    Attributes:
        returncode: ffmpeg's exit status.
        stderr: The end of ffmpeg's standard error, decoded leniently.
    """

    def __init__(self, path: Path, returncode: int, stderr: str) -> None:
        """Record the exit status and the diagnostics of a failed decode."""
        super().__init__(f'ffmpeg exited with status {returncode} while decoding {path}: {stderr.strip()}')
        self.returncode = returncode
        self.stderr = stderr


class EmptyAudioError(ValueError):
    """Decoding succeeded but produced no samples, so no model work may start (DESIGN 5.5 step 4)."""


def _no_checkpoint() -> None:
    """Accept every chunk; the default when the caller needs no checks between chunks."""


def _ffmpeg_command(path: Path) -> list[str]:
    """Build the ffmpeg arguments that decode `path` to mono 16 kHz signed 16-bit PCM on stdout.

    The `file:` prefix keeps ffmpeg from reading a file name such as `concat:x.mp4` as a protocol.
    `-nostdin` stops ffmpeg from reading the service's terminal, and `-loglevel error` keeps
    standard error short, so that its tail names the cause of a failure.
    """
    return [
        'ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-threads', '0',
        '-i', f'file:{path.absolute()}',
        '-vn', '-f', 's16le', '-acodec', 'pcm_s16le', '-ac', '1', '-ar', str(SAMPLE_RATE), 'pipe:1',
    ]


def _ffmpeg_environment() -> dict[str, str]:
    """Return this process's environment without the service's own settings, because they can hold the Azure key."""
    return {name: value for name, value in os.environ.items() if not name.startswith('TRANSCRIBER_')}


def _drain(stream: IO[bytes], tail: bytearray) -> None:
    """Read `stream` to its end, keeping its last `STDERR_TAIL_BYTES` bytes in `tail`.

    Draining stops ffmpeg from blocking on a full standard-error pipe while the decoder reads
    standard output.
    """
    for chunk in iter(lambda: stream.read(STDERR_TAIL_BYTES), b''):
        tail.extend(chunk)
        del tail[:-STDERR_TAIL_BYTES]


def decode_waveform(
    path: Path, checkpoint: Callable[[], None] = _no_checkpoint, decoders: DecoderGroup | None = None,
) -> Waveform:
    """Decode the audio of a media file into a mono 16 kHz float32 waveform.

    The child process is owned by this call: whether decoding succeeds, fails or is interrupted,
    ffmpeg has exited and been reaped, and its pipes are closed, before the call returns or raises.

    Args:
        path: The media file. ffmpeg decodes its first audio stream.
        checkpoint: Called after each chunk of decoded PCM. An exception that it raises stops
            ffmpeg and propagates unchanged.
        decoders: Tracks the running child for a service runtime. When omitted, a fresh group owns
            this call alone.

    Returns:
        The samples, scaled from 16-bit integers to the range [-1, 1).

    Raises:
        DecodingError: If ffmpeg exits with a non-zero status, for example for a file without an
            audio stream.
        EmptyAudioError: If ffmpeg succeeds but produces no samples.
        OSError: If ffmpeg cannot be started.
        DecodingStoppedError: If `decoders.kill()` has already run.
    """
    group = decoders if decoders is not None else DecoderGroup()
    pcm = bytearray()
    stderr_tail = bytearray()
    process = group.start(path)
    stdout, stderr = process.stdout, process.stderr
    assert stdout is not None and stderr is not None  # both are pipes, as requested above
    drainer = threading.Thread(target=_drain, args=(stderr, stderr_tail), name='ffmpeg-stderr')
    try:
        drainer.start()
        for chunk in iter(lambda: stdout.read(CHUNK_BYTES), b''):
            pcm.extend(chunk)
            checkpoint()
        returncode = process.wait()
    except BaseException:
        process.kill()
        process.wait()
        raise
    finally:
        # The child has exited on every path here, which closes its end of standard error, so a
        # started drainer reaches the end of the stream and the join is bounded. A drainer that
        # failed to start has nothing to join. Closing our ends releases the descriptors.
        if drainer.ident is not None:
            drainer.join()
        stdout.close()
        stderr.close()
        group.discard(process)
    if returncode != 0:
        raise DecodingError(path, returncode, stderr_tail.decode(errors='replace'))
    # A whole number of 16-bit samples is expected; a stray odd byte cannot form a sample.
    samples = np.frombuffer(pcm, dtype=np.int16, count=len(pcm) // 2)
    if samples.size == 0:
        raise EmptyAudioError(f'No audio samples were decoded from {path}')
    waveform = samples.astype(np.float32)
    waveform /= np.float32(32768)
    return waveform
