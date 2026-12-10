"""Private voice uploads, local transcription and expiring voice-note playback."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
import wave
from functools import lru_cache

from aiohttp import web

from . import config, store

MAX_BYTES = 8 * 1024 * 1024
MAX_SECONDS = 60
UPLOAD_TIMEOUT = 25
RETENTION = 30 * 86400
SAMPLE_RATE = 16000
WAVEFORM_BARS = 32
NOTE_ID = re.compile(r"[0-9a-f]{32}")
FORMATS = {
    # Safari records AAC; Chromium's MP4 recorder records Opus.
    "audio/mp4": ("mov", {"aac", "opus"}),
    "audio/webm": ("matroska", {"opus"}),
    "audio/wav": ("wav", {"pcm_s16le"}),
}
_BUSY = threading.Lock()
_LOG = logging.getLogger(__name__)


class RecordingError(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def _read_audio(source, media_type: str):
    import av
    import numpy as np

    def deny_external(*_args, **_kwargs):
        raise OSError("External media is unavailable")

    demuxer, codecs = FORMATS[media_type]
    options = {"enable_drefs": "0", "use_absolute_path": "0"} if demuxer == "mov" else {}
    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    max_samples = MAX_SECONDS * SAMPLE_RATE
    parts = []
    count = 0

    def append(frames):
        nonlocal count
        for frame in frames:
            count += frame.samples
            if count > max_samples:
                raise RecordingError(f"Please keep recordings under {MAX_SECONDS} seconds.")
            parts.append(frame.to_ndarray().reshape(-1))

    try:
        with av.open(source, format=demuxer, container_options=options, io_open=deny_external) as container:
            streams = container.streams.audio
            if len(streams) != 1 or len(container.streams) != 1:
                raise RecordingError("Please send a recording with one audio track.")
            stream = streams[0]
            if stream.codec_context.name not in codecs:
                raise RecordingError("This recording format isn't supported.")
            stream.codec_context.thread_count = 1
            for frame in container.decode(stream):
                if not 1 <= len(frame.layout.channels) <= 2 or not 8000 <= frame.sample_rate <= 96000:
                    raise RecordingError("This recording format isn't supported.")
                append(resampler.resample(frame))
            append(resampler.resample(None))
    except (av.error.FFmpegError, OSError, ValueError) as exc:
        raise RecordingError("Couldn't read that recording. Please try again.") from exc

    if count < SAMPLE_RATE // 5:
        raise RecordingError("That recording was too short.")
    return np.concatenate(parts)


@lru_cache(maxsize=1)
def model():
    from faster_whisper import WhisperModel

    return WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=2,
                        download_root=str(config.DATA / "stt-model"))


def _transcribe(samples) -> str:
    audio = samples.astype("float32") / 32768
    if abs(audio).max() < 0.001:
        return ""
    segments, _ = model().transcribe(audio, language="en", beam_size=1, vad_filter=True,
                                      condition_on_previous_text=False)
    return " ".join(" ".join(segment.text.split()) for segment in segments).strip()


def _directory():
    directory = config.DATA / "voice"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink():
        raise OSError("Invalid voice-note directory")
    return directory


def note(note_id: str) -> dict | None:
    if not isinstance(note_id, str) or not NOTE_ID.fullmatch(note_id):
        return None
    return store.one("SELECT * FROM voice_notes WHERE id=? AND created_at>?",
                     (note_id, time.time() - RETENTION))


def public(row: dict) -> dict:
    return {"id": row["id"], "duration": row["duration"], "waveform": json.loads(row["waveform"])}


def _save(samples, transcript: str) -> dict:
    import numpy as np

    directory = _directory()
    note_id = secrets.token_hex(16)
    path = directory / f"{note_id}.wav"
    waveform = [round(float(np.abs(part.astype("float32")).max()) / 32768, 3)
                for part in np.array_split(samples, WAVEFORM_BARS)]
    row = {"id": note_id, "transcript": transcript, "duration": round(len(samples) / SAMPLE_RATE, 2),
           "waveform": json.dumps(waveform), "created_at": time.time()}
    # Open exclusively with mode 0600 and publish the database row only when the WAV is complete.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as target, wave.open(target, "wb") as output:
            output.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
            output.writeframes(samples.astype("<i2", copy=False).tobytes())
        store.run(
            "INSERT INTO voice_notes(id,transcript,duration,waveform,created_at) VALUES(?,?,?,?,?)",
            (row["id"], row["transcript"], row["duration"], row["waveform"], row["created_at"]),
        )
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return public(row)


def cleanup() -> None:
    """Remove expired WAVs, including possible orphans from interrupted writes."""
    cutoff = time.time() - RETENTION
    directory = config.DATA / "voice"
    if directory.is_dir() and not directory.is_symlink():
        for row in store.rows("SELECT id FROM voice_notes WHERE created_at<=?", (cutoff,)):
            if NOTE_ID.fullmatch(row["id"]):
                (directory / f"{row['id']}.wav").unlink(missing_ok=True)
        for path in directory.glob("*.wav"):
            if NOTE_ID.fullmatch(path.stem):
                try:
                    if path.lstat().st_mtime <= cutoff:
                        path.unlink(missing_ok=True)
                except FileNotFoundError:
                    continue
    store.run("DELETE FROM voice_notes WHERE created_at<=?", (cutoff,))


def _process(source, media_type: str, retain: bool) -> dict:
    try:
        with source:
            samples = _read_audio(source, media_type)
        transcript = _transcribe(samples)
        if not transcript:
            raise RecordingError("I couldn't hear any speech. Try moving closer to the microphone.")
        if len(transcript) > 4000:
            raise RecordingError("That recording has too much text. Try a shorter recording.")
        result = {"text": transcript}
        if retain:
            result["voice"] = _save(samples, transcript)
        return result
    finally:
        _BUSY.release()


def _error(message: str, status: int) -> web.Response:
    return web.json_response({"error": message}, status=status)


async def transcribe(request: web.Request) -> web.Response:
    media_type = request.content_type
    if media_type not in FORMATS or request.headers.get("Content-Encoding", "identity") != "identity":
        return _error("This recording format isn't supported.", 415)
    if (request.content_length or 0) > MAX_BYTES:
        return _error("That recording is too large. Try a shorter recording.", 413)
    if not _BUSY.acquire(blocking=False):
        return _error("Another recording is being prepared. Please try again in a moment.", 429)

    source = None
    handed_off = False
    try:
        source = tempfile.TemporaryFile(mode="w+b")
        size = 0
        async with asyncio.timeout(UPLOAD_TIMEOUT):
            async for chunk in request.content.iter_chunked(64 * 1024):
                size += len(chunk)
                if size > MAX_BYTES:
                    return _error("That recording is too large. Try a shorter recording.", 413)
                source.write(chunk)
        if size == 0:
            return _error("That recording was empty. Please try again.", 400)
        source.seek(0)
        job = asyncio.get_running_loop().run_in_executor(
            None, _process, source, media_type, request.query.get("note") == "1",
        )
        handed_off = True
        # The worker owns the file and lock even if the browser disconnects.
        return web.json_response(await asyncio.shield(job))
    except RecordingError as exc:
        return _error(str(exc), exc.status)
    except TimeoutError:
        return _error("That recording took too long to upload. Please try again.", 408)
    except (ConnectionError, asyncio.CancelledError):
        raise
    except Exception as exc:
        # The type only: no paths, audio or transcript in the log.
        _LOG.warning("Voice transcription unavailable (%s)", type(exc).__name__)
        return _error("Voice is unavailable right now. Please try again in a moment.", 503)
    finally:
        if not handed_off:
            try:
                if source is not None:
                    source.close()
            finally:
                _BUSY.release()


def _playback_path(note_id: str):
    if note(note_id) is None:
        return None
    path = _directory() / f"{note_id}.wav"
    return path if path.is_file() and not path.is_symlink() else None


async def playback(request: web.Request) -> web.StreamResponse:
    path = await asyncio.to_thread(_playback_path, request.match_info["id"])
    if path is None:
        return _error("This recording is no longer available.", 404)
    return web.FileResponse(path, headers={"Content-Type": "audio/wav",
                                          "Cache-Control": "private, no-store",
                                          "Cross-Origin-Resource-Policy": "same-origin",
                                          "X-Content-Type-Options": "nosniff"})


def routes() -> list:
    return [web.post("/api/stt", transcribe),
            web.get(r"/api/voice/{id:[0-9a-f]{32}}", playback)]
