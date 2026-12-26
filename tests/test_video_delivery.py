"""Offline transport tests; no network and no copyrighted media."""
import asyncio
import importlib.util
import sys
from types import ModuleType
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
from telegram import Bot
from telegram.error import BadRequest, NetworkError, TimedOut
from telegram.request import HTTPXRequest

from utils.video_delivery import send_local_video


class VideoDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "local-test.mp4"
        self.path.write_bytes(b"synthetic local payload" * 10000)

    async def asyncTearDown(self):
        self.directory.cleanup()

    async def test_streams_from_open_file(self):
        async def send(**kwargs):
            data = kwargs["video"].input_file_content
            self.assertFalse(data.closed)
            self.assertEqual(data.read(23), b"synthetic local payload")
            return object()
        message = Mock(edit_text=AsyncMock(), reply_video=AsyncMock(side_effect=send))
        self.assertEqual(await send_local_video(message, self.path, notice="WARNING"), "confirmed")
        message.reply_video.assert_awaited_once()
        self.assertIn("WARNING", message.reply_video.await_args.kwargs["caption"])
        self.assertIn("Видео отправлено", message.edit_text.await_args.args[0])
        self.assertIn("Номер задания", message.edit_text.await_args.args[0])
        self.assertTrue(message.reply_video.await_args.kwargs["video"].input_file_content.closed)

    async def test_actual_ptb_multipart_without_network(self):
        # Route PTB's actual HTTPX requests entirely to an in-process fake server.
        payload_size = 17_000_000
        block = b"OWN_LOCAL_TEST_BYTES"
        with self.path.open("wb") as f:
            for _ in range(payload_size // len(block)):
                f.write(block)
        expected_size = self.path.stat().st_size
        calls = []
        async def fake_server(request):
            calls.append(request.url.path.rsplit("/", 1)[-1])
            body = await request.aread()
            self.assertGreater(len(body), expected_size)
            self.assertIn(block * 2, body)
            self.assertIn(b'filename="local-test.mp4"', body)
            return httpx.Response(200, json={"ok": True, "result": {
                "message_id": 10, "date": 1, "chat": {"id": 123, "type": "private"},
                "video": {"file_id": "test", "file_unique_id": "test", "width": 10,
                          "height": 10, "duration": 1},
            }})
        request = HTTPXRequest(httpx_kwargs={"transport": httpx.MockTransport(fake_server), "trust_env": False})
        updates_request = HTTPXRequest(httpx_kwargs={"transport": httpx.MockTransport(fake_server), "trust_env": False})
        bot = Bot("123456:LOCAL_TEST_ONLY", request=request, get_updates_request=updates_request)
        async def reply(**kwargs):
            return await bot.send_video(chat_id=123, **kwargs)
        try:
            msg = Mock(edit_text=AsyncMock(), reply_video=AsyncMock(side_effect=reply))
            self.assertEqual(await send_local_video(msg, self.path), "confirmed")
            self.assertEqual(calls, ["sendVideo"])
        finally:
            await request.shutdown()
            await updates_request.shutdown()

    async def test_unknown_no_retry(self):
        for error in (TimedOut(), NetworkError("test"), asyncio.TimeoutError()):
            with self.subTest(error=type(error).__name__):
                message = Mock(edit_text=AsyncMock(), reply_video=AsyncMock(side_effect=error))
                self.assertEqual(await send_local_video(message, self.path), "unknown")
                message.reply_video.assert_awaited_once()
                self.assertIn("не подтвердил", message.edit_text.await_args.args[0])
                self.assertNotIn("✅", message.edit_text.await_args.args[0])

    async def test_rejection_no_retry(self):
        message = Mock(edit_text=AsyncMock(), reply_video=AsyncMock(side_effect=BadRequest("test")))
        self.assertEqual(await send_local_video(message, self.path), "rejected")
        message.reply_video.assert_awaited_once()
        self.assertIn("отклонил", message.edit_text.await_args.args[0])

    async def test_expired_callback_does_not_start_another_task(self):
        dependencies = {
            "handlers.media": ["send_media_albums", "send_mp3"],
            "handlers.video": ["process_video_download"],
            "services.downloader": ["download_audio_as_mp3", "download_photos"],
            "services.github_diagnostics": ["publish_diagnostic_snapshot"],
            "utils.activity": ["ActivityIndicator"],
            "utils.retry": ["run_with_retry"],
        }
        modules = {}
        for name, attrs in dependencies.items():
            module = ModuleType(name)
            for attr in attrs:
                setattr(module, attr, AsyncMock())
            modules[name] = module
        spec = importlib.util.spec_from_file_location("test_callbacks", Path(__file__).resolve().parents[1] / "handlers/callbacks.py")
        callbacks = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(callbacks)
            query = Mock(message=Mock(chat_id=1, message_id=2), answer=AsyncMock(
                side_effect=BadRequest("Query is too old and response timeout expired or query id is invalid")))
            ctx = Mock(bot_data={}, user_data={"url_2": "local test"})
            await callbacks.handle_download_choice(Mock(callback_query=query), ctx)
            self.assertEqual(ctx.bot_data["active_tasks"], set())
            modules["handlers.video"].process_video_download.assert_not_awaited()

    async def test_status_edit_failure_does_not_hide_confirmed_delivery(self):
        message = Mock(edit_text=AsyncMock(side_effect=TimedOut()), reply_video=AsyncMock(return_value=object()))
        self.assertEqual(await send_local_video(message, self.path), "confirmed")
        message.reply_video.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
