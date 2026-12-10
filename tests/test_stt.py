"""Voice route regression tests, with optional real English MP4 transcription."""
from __future__ import annotations

import asyncio
import io
import os
import stat
import struct
import sys
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

pytest.importorskip("av", reason="needs the voice extra")
pytest.importorskip("numpy", reason="needs the voice extra")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from companion_core import config, runner, store, stt, websession


def recording(samples=stt.SAMPLE_RATE, level=2500):
    target = io.BytesIO()
    with wave.open(target, "wb") as audio:
        audio.setparams((1, 2, stt.SAMPLE_RATE, 0, "NONE", "not compressed"))
        pulse = struct.pack("<hh", level, -level)
        audio.writeframes(pulse * (samples // 2))
    return target.getvalue()


class VoiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(config, DATA=folder / "data", PROFILE_ENV=folder / "profile.env",
                                         COMPANION_ENV_FILE=folder / "companion.env"))
        self.enterContext(patch.object(store, "_inited", False))
        self.enterContext(patch.dict(os.environ, COMPANION_ENV="dev"))
        self.speech = self.enterContext(patch.object(stt, "_transcribe", return_value="Call Mum."))

    async def asyncSetUp(self):
        self.client = await self.enterAsyncContext(TestClient(TestServer(runner.make_app())))
        self.origin = str(self.client.make_url("/")).rstrip("/")
        token = websession.create(websession.DEV)
        self.headers = {"Cookie": f"{websession.COOKIE}={token}", "Origin": self.origin, "Content-Type": "audio/wav"}

    async def upload(self, data, retain=False, headers=None):
        path = "/api/stt?note=1" if retain else "/api/stt"
        return await self.client.post(path, data=data, headers=self.headers if headers is None else headers)

    async def test_session_and_origin(self):
        source = recording()
        self.assertEqual((await self.upload(source, headers={"Origin": self.origin, "Content-Type": "audio/wav"})).status, 401)
        self.assertEqual((await self.upload(source, headers=self.headers | {"Origin": "https://example.test"})).status, 403)
        self.speech.assert_not_called()
        self.assertEqual((await self.client.get("/api/voice/" + "0" * 32)).status, 401)

    async def test_dictation_leaves_no_note_or_upload(self):
        find_upload = tempfile.TemporaryFile
        source = find_upload(mode="w+b")
        with patch.object(stt.tempfile, "TemporaryFile", return_value=source) as temp:
            response = await self.upload(recording())
            self.assertEqual(response.status, 200)
            self.assertEqual(await response.json(), {"text": "Call Mum."})
            self.assertEqual(temp.call_count, 1)
        self.assertTrue(source.closed)
        self.assertFalse((config.DATA / "voice").exists())
        self.assertEqual(store.rows("SELECT id FROM voice_notes"), [])

    async def test_note_wav_is_private_and_seekable(self):
        response = await self.upload(recording(), retain=True)
        self.assertEqual(response.status, 200)
        result = await response.json()
        voice = result["voice"]
        self.assertEqual(voice["duration"], 1)
        self.assertEqual(len(voice["waveform"]), stt.WAVEFORM_BARS)
        self.assertEqual(stt.note(voice["id"])["transcript"], result["text"])
        path = config.DATA / "voice" / (voice["id"] + ".wav")
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        with wave.open(str(path), "rb") as saved:
            self.assertEqual(saved.getframerate(), stt.SAMPLE_RATE)
            self.assertEqual(saved.getnframes(), stt.SAMPLE_RATE)

        url = "/api/voice/" + voice["id"]
        self.assertEqual((await self.client.get(url)).status, 401)
        playback = await self.client.get(url, headers=self.headers | {"Range": "bytes=0-11"})
        self.assertEqual(playback.status, 206)
        self.assertEqual(playback.content_type, "audio/wav")
        self.assertIn("no-store", playback.headers["Cache-Control"])
        self.assertRegex(await playback.read(), rb"^RIFF....WAVE$")
        self.assertEqual((await self.client.get("/app/voice/" + voice["id"] + ".wav", headers=self.headers)).status, 404)
        self.assertIsNone(stt.note("../companion.db"))

    async def test_unsupported_empty_invalid_and_silent_recordings(self):
        mp4_headers = self.headers | {"Content-Type": "audio/mp4"}
        self.assertEqual((await self.upload(recording(), headers=mp4_headers)).status, 422)
        self.assertEqual((await self.upload(recording(), headers=self.headers | {"Content-Type": "text/plain"})).status, 415)
        self.assertEqual((await self.upload(b"")).status, 400)
        self.assertEqual((await self.upload(recording(10))).status, 422)
        self.speech.return_value = ""
        self.assertEqual((await self.upload(recording(level=0), retain=True)).status, 422)
        self.assertEqual(store.rows("SELECT id FROM voice_notes"), [])

    async def test_size_limit_applies_to_declared_and_streamed_lengths(self):
        async def chunks():
            yield b"a" * 80
            yield b"b" * 80

        with patch.object(stt, "MAX_BYTES", 100):
            self.assertEqual((await self.upload(b"a" * 101)).status, 413)
            self.assertEqual((await self.upload(chunks())).status, 413)
        self.assertFalse(stt._BUSY.locked())
        self.speech.assert_not_called()

    async def test_duration_limit_uses_decoded_sample_count(self):
        with patch.object(stt, "MAX_SECONDS", 1):
            result = await self.upload(recording(stt.SAMPLE_RATE * 2))
        self.assertEqual(result.status, 422)
        self.assertIn("keep recordings under", (await result.json())["error"])
        self.speech.assert_not_called()

    async def test_fragmented_mp4_with_aac_is_accepted(self):
        import av

        source = io.BytesIO()
        with av.open(io.BytesIO(recording())) as wav:
            with av.open(source, mode="w", format="mp4",
                         options={"movflags": "frag_keyframe+empty_moov+default_base_moof"}) as mp4:
                stream = mp4.add_stream("aac", rate=stt.SAMPLE_RATE)
                stream.layout = "mono"
                for frame in wav.decode(audio=0):
                    for packet in stream.encode(frame):
                        mp4.mux(packet)
                for packet in stream.encode(None):
                    mp4.mux(packet)
        self.assertIn(b"moof", source.getvalue())
        response = await self.upload(source.getvalue(), retain=True,
                                     headers=self.headers | {"Content-Type": "audio/mp4; codecs=mp4a.40.2"})
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["text"], "Call Mum.")

    async def test_chromium_opus_in_mp4_and_webm_is_accepted(self):
        import av

        def opus(container, options=None):
            source = io.BytesIO()
            with av.open(io.BytesIO(recording())) as wav:
                with av.open(source, mode="w", format=container, options=options or {}) as out:
                    stream = out.add_stream("libopus", rate=48000)
                    stream.layout = "mono"
                    resampler = av.AudioResampler(format=stream.codec_context.format.name, layout="mono", rate=48000)
                    for frame in wav.decode(audio=0):
                        for part in resampler.resample(frame):
                            for packet in stream.encode(part):
                                out.mux(packet)
                    for packet in stream.encode(None):
                        out.mux(packet)
            return source.getvalue()

        cases = [(opus("mp4", {"movflags": "frag_keyframe+empty_moov+default_base_moof"}), "audio/mp4;codecs=opus"),
                 (opus("webm"), "audio/webm;codecs=opus")]
        for data, content_type in cases:
            response = await self.upload(data, headers=self.headers | {"Content-Type": content_type})
            self.assertEqual(response.status, 200, content_type)
            self.assertEqual((await response.json())["text"], "Call Mum.")

    async def test_one_transcription_at_a_time(self):
        started = threading.Event()
        finish = threading.Event()

        def transcribe(_samples):
            started.set()
            finish.wait(3)
            return "Call Mum."

        self.speech.side_effect = transcribe
        task = asyncio.create_task(self.upload(recording()))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 3))
            self.assertEqual((await self.upload(recording())).status, 429)
        finally:
            finish.set()
            self.assertEqual((await task).status, 200)
        self.assertFalse(stt._BUSY.locked())

    async def test_cleanup_removes_expired_notes_and_old_orphans(self):
        result = await (await self.upload(recording(), retain=True)).json()
        identifier = result["voice"]["id"]
        directory = config.DATA / "voice"
        orphan = directory / ("0" * 32 + ".wav")
        unrelated = directory / "unrelated.wav"
        for path in (orphan, unrelated):
            path.touch()
            ts = time.time() - stt.RETENTION - 10
            os.utime(path, (ts, ts))
        store.run("UPDATE voice_notes SET created_at=? WHERE id=?", (ts, identifier))
        self.assertEqual((await self.client.get("/api/voice/" + identifier, headers=self.headers)).status, 404)
        stt.cleanup()
        self.assertEqual(list(directory.iterdir()), [unrelated])
        self.assertEqual(store.rows("SELECT id FROM voice_notes"), [])

    async def test_voice_file_removed_if_database_insert_fails(self):
        with patch.object(store, "run", side_effect=OSError):
            self.assertEqual((await self.upload(recording(), retain=True)).status, 503)
        self.assertEqual(list((config.DATA / "voice").iterdir()), [])

    @unittest.skipUnless(os.environ.get("COMPANION_STT_SMOKE_MP4"), "provide a spoken AAC/MP4 fixture")
    async def test_real_mp4_transcription(self):
        self.speech.side_effect = REAL_TRANSCRIBE
        path = Path(os.environ["COMPANION_STT_SMOKE_MP4"])
        response = await self.upload(path.read_bytes(), headers=self.headers | {"Content-Type": "audio/mp4"})
        self.assertEqual(response.status, 200)
        self.assertIn("umbrella", (await response.json())["text"].lower())


REAL_TRANSCRIBE = stt._transcribe

if __name__ == "__main__":
    unittest.main()
