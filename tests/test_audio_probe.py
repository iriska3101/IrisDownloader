"""Offline tests: original, synthetic non-musical video fixtures only."""
import asyncio
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock, Mock, patch

import imageio_ffmpeg

from utils.audio_probe import audio_notice, probe_audio


class AudioProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.tmp.name)
        cls.mute = cls.folder / "mute.mp4"
        cls.sound = cls.folder / "sound.mp4"
        cls.bad = cls.folder / "corrupt.mp4"
        cls.bad.write_bytes(b"not a media file")
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        for path, audio in ((cls.mute, False), (cls.sound, True)):
            command = [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=blue:s=160x120:r=10:d=1",
            ]
            if audio:
                command += [
                    "-f", "lavfi", "-i", "anoisesrc=d=1:c=white:a=0.03",
                    "-c:a", "aac", "-shortest",
                ]
            subprocess.run(command + ["-c:v", "libx264", str(path)], check=True, timeout=30)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_audio_stream_present(self):
        self.assertEqual(probe_audio(self.sound), "present")
        self.assertEqual(audio_notice("present"), "")

    def test_no_stream(self):
        self.assertEqual(probe_audio(self.mute), "absent")
        self.assertIn("нет аудиодорожки", audio_notice("absent"))

    def test_corrupt_and_missing_are_unknown(self):
        self.assertEqual(probe_audio(self.bad), "unknown")
        self.assertEqual(probe_audio(self.folder / "missing.mp4"), "unknown")
        self.assertIn("Не удалось проверить", audio_notice("unknown"))

    def test_timeout_is_unknown(self):
        with patch("utils.audio_probe.subprocess.run", side_effect=subprocess.TimeoutExpired("ffmpeg", 15)):
            self.assertEqual(probe_audio(self.mute), "unknown")

    def test_handler_sends_correct_caption_and_status(self):
        # Stub only external routing/download/delivery; use real local remux and probe.
        for path, expected in ((self.mute, "нет аудиодорожки"), (self.sound, "")):
            with self.subTest(path=path):
                modules = {}
                for name in ("telegram", "services.tiktok_api_fallback",
                             "services.video_progress", "utils.progress", "utils.retry"):
                    modules[name] = ModuleType(name)
                modules["telegram"].Message = object
                from telegram import InputFile
                modules["telegram"].InputFile = InputFile
                modules["services.tiktok_api_fallback"].download_tiktok_via_tikwm = Mock()
                modules["services.video_progress"].download_video_with_progress = Mock()
                progress = Mock(start=AsyncMock(), stop=AsyncMock(), hook=Mock())
                modules["utils.progress"].DownloadProgress = Mock(return_value=progress)
                modules["utils.retry"].run_with_retry = AsyncMock(return_value=path)
                spec = importlib.util.spec_from_file_location(
                    "test_video_handler", Path(__file__).resolve().parents[1] / "handlers/video.py")
                handler = importlib.util.module_from_spec(spec)
                with patch.dict(sys.modules, modules):
                    spec.loader.exec_module(handler)
                    msg = Mock(edit_text=AsyncMock(), reply_video=AsyncMock())
                    asyncio.run(handler.process_video_download(msg, "https://instagram.com/test", str(self.folder)))
                msg.reply_video.assert_awaited_once()
                caption = msg.reply_video.await_args.kwargs["caption"]
                final = msg.edit_text.await_args.args[0]
                if expected:
                    self.assertIn(expected, caption)
                    self.assertIn(expected, final)
                else:
                    self.assertNotIn("⚠️", caption)
                    self.assertNotIn("⚠️", final)


if __name__ == "__main__":
    unittest.main()
