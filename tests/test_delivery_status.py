"""Network-free regression tests for outgoing delivery status, using mock replies."""
import asyncio
import importlib
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch


def stub(name, **attributes):
    module = types.ModuleType(name)
    module.__dict__.update(attributes)
    return module


# Test only the local confirmation logic, never connect to Telegram or fetch media.
# When the Telegram dependency is unavailable, model its relevant exception hierarchy.
try:
    from telegram.error import NetworkError, TelegramError, TimedOut
except ModuleNotFoundError:
    class TelegramError(Exception):
        pass

    class NetworkError(TelegramError):
        pass

    class TimedOut(NetworkError):
        pass

    class InputMedia:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    sys.modules["telegram"] = stub(
        "telegram", Message=object, InputMediaPhoto=InputMedia, InputMediaVideo=InputMedia
    )
    sys.modules["telegram.error"] = stub(
        "telegram.error", NetworkError=NetworkError, TelegramError=TelegramError, TimedOut=TimedOut
    )

from utils.delivery_status import DeliveryReport


class ReportTests(unittest.IsolatedAsyncioTestCase):
    async def test_confirmed(self):
        operation = AsyncMock(return_value=object())
        report = DeliveryReport()
        await report.attempt(operation, count=1, label="video")
        self.assertEqual(report.confirmed, 1)
        self.assertIn("✅", report.text())
        self.assertIn(report.job_id, report.text())
        operation.assert_awaited_once()

    async def test_timeout_does_not_retry_or_claim_success(self):
        for error in (TimedOut(), NetworkError("test"), asyncio.TimeoutError()):
            with self.subTest(error=type(error).__name__):
                report = DeliveryReport()
                operation = AsyncMock(side_effect=error)
                await report.attempt(operation, count=1, label="test")
                self.assertEqual(report.unconfirmed, 1)
                self.assertEqual(report.confirmed, 0)
                self.assertIn("не подтверждена", report.text())
                self.assertNotIn("✅", report.text())
                operation.assert_awaited_once()

    async def test_explicit_rejection(self):
        report = DeliveryReport()
        await report.attempt(AsyncMock(side_effect=TelegramError("test")), count=2, label="album")
        self.assertEqual(report.rejected, 2)
        self.assertIn("Не удалось отправить", report.text())

    async def test_partial_reply_and_skipped(self):
        report = DeliveryReport(skipped=1)
        await report.attempt(AsyncMock(return_value=[object(), None]), count=2, label="album")
        self.assertEqual((report.confirmed, report.unconfirmed, report.skipped), (1, 1, 1))
        self.assertIn("Подтверждено: 1", report.text())
        self.assertIn("Пропущено: 1", report.text())

    async def test_status_edit_error_does_not_reverse_confirmed_delivery(self):
        report = DeliveryReport(confirmed=1)
        message = Mock(edit_text=AsyncMock(side_effect=TimedOut()))
        await report.show(message)
        self.assertEqual(report.confirmed, 1)
        message.edit_text.assert_awaited_once()


class HandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_photo_batch_partial_delivery(self):
        with patch.dict(sys.modules, {"services.downloader": stub("services.downloader", AudioMetadata=object)}):
            media = importlib.import_module("handlers.media")
            with tempfile.TemporaryDirectory() as folder:
                paths = [Path(folder) / f"own-{n}.png" for n in range(11)]
                for path in paths:
                    path.write_bytes(b"test fixture, never transmitted")
                message = Mock(
                    reply_media_group=AsyncMock(return_value=[object()] * 10),
                    reply_photo=AsyncMock(side_effect=TimedOut()),
                )
                report = await media.send_media_albums(message, paths)
                self.assertEqual((report.confirmed, report.unconfirmed), (10, 1))
                message.reply_media_group.assert_awaited_once()
                message.reply_photo.assert_awaited_once()
                self.assertNotIn("✅", report.text())

    async def test_invalid_file_not_claimed_success(self):
        with patch.dict(sys.modules, {"services.downloader": stub("services.downloader", AudioMetadata=object)}):
            media = importlib.import_module("handlers.media")
            report = await media.send_media_albums(Mock(), [Path("missing-test-fixture.png")])
            self.assertEqual(report.skipped, 1)
            self.assertNotIn("✅", report.text())

    async def test_video_entrypoint_reports_transport_timeout_without_resending(self):
        progress = Mock(start=AsyncMock(), stop=AsyncMock(), hook=Mock())
        retry = AsyncMock()
        modules = {
            "services.tiktok_api_fallback": stub("services.tiktok_api_fallback", download_tiktok_via_tikwm=Mock()),
            "services.video_progress": stub("services.video_progress", download_video_with_progress=Mock()),
            "utils.progress": stub("utils.progress", DownloadProgress=Mock(return_value=progress)),
            "utils.retry": stub("utils.retry", run_with_retry=retry),
        }
        if importlib.util.find_spec("imageio_ffmpeg") is None:
            modules["imageio_ffmpeg"] = stub("imageio_ffmpeg", get_ffmpeg_exe=Mock())
        with patch.dict(sys.modules, modules):
            video = importlib.import_module("handlers.video")
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "owned-fixture.mp4"
                path.write_bytes(b"test fixture, never transmitted")
                retry.return_value = path
                message = Mock(edit_text=AsyncMock(), reply_video=AsyncMock(side_effect=TimedOut()))
                with patch.object(video, "_probe_video_dimensions", return_value=(640, 480)):
                    await video.process_video_download(message, "https://example.invalid/owned-fixture", folder)
                message.reply_video.assert_awaited_once()
                final_text = message.edit_text.await_args.args[0]
                self.assertIn("не подтверждена", final_text)
                self.assertIn("Номер задания:", final_text)
                self.assertNotIn("✅", final_text)


if __name__ == "__main__":
    unittest.main()
