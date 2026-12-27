"""Local-only integration tests for the redacted timing diagnostic."""
import asyncio
import contextlib
import io
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from telegram import Bot, InputFile
from utils.bot_request import new_bot_request
from utils.upload_trace import trace_upload
from utils.video_delivery import send_local_video


class LocalBotAPI(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, body_delay=0, response_delay=0):
        super().__init__(("127.0.0.1", 0), Handler)
        self.body_delay = body_delay
        self.response_delay = response_delay
        self.calls = 0
        self.received = 0


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.server.calls += 1
        n = int(self.headers["Content-Length"])
        time.sleep(self.server.body_delay)
        try:
            while n:
                part = self.rfile.read(min(n, 64 * 1024))
                if not part:
                    break
                n -= len(part)
                self.server.received += len(part)
            if n:
                return
            time.sleep(self.server.response_delay)
            body = json.dumps({"ok": True, "result": {
                "message_id": 1, "date": 1, "chat": {"id": 1, "type": "private"},
            }}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
    def log_message(self, *args):
        pass


class Message:
    def __init__(self, bot):
        self.bot = bot
        self.edits = []
    async def edit_text(self, text):
        self.edits.append(text)
    async def reply_video(self, **kwargs):
        return await self.bot.send_video(chat_id=1, **kwargs)


def parse(log):
    events = {}
    for line in log.splitlines():
        if line.startswith("UPLOAD TRACE "):
            _, _, job_id, stage, elapsed = line.split()
            events[stage] = float(elapsed.split("=")[1][:-1])
    return events


class StageTests(unittest.IsolatedAsyncioTestCase):
    async def run_case(self, body_delay=0, response_delay=0, cancel_after=None):
        srv = LocalBotAPI(body_delay, response_delay)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        request = new_bot_request()
        try:
            bot = Bot("123456:synthetic-fake-only", base_url=f"http://127.0.0.1:{srv.server_port}/bot", request=request)
            message = Message(bot)
            stdout = io.StringIO()
            with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(stdout):
                path = Path(tmp) / "synthetic-local.mp4"
                with path.open("wb") as file:
                    file.truncate(17_786_865)
                if cancel_after is None:
                    result = await send_local_video(message, path)
                    self.assertEqual(result, "confirmed")
                else:
                    real_wait_for = asyncio.wait_for
                    async def bounded_wait_for(coro, timeout):
                        return await real_wait_for(coro, cancel_after)
                    with patch("utils.video_delivery.asyncio.wait_for", bounded_wait_for):
                        result = await send_local_video(message, path)
                    self.assertEqual(result, "unknown")
                    self.assertIn("не подтвердил", message.edits[-1])
            log = stdout.getvalue()
            self.assertNotIn("synthetic-fake-only", log)
            self.assertNotIn("127.0.0.1", log)
            self.assertNotIn("synthetic-local.mp4", log)
            self.assertEqual(srv.calls, 1)
            if cancel_after is None:
                self.assertGreater(srv.received, 17_786_865)
            return parse(log)
        finally:
            await request.shutdown()
            srv.shutdown()
            srv.server_close()
            thread.join()

    async def test_slow_body(self):
        stages = await self.run_case(body_delay=0.7)
        self.assertGreater(stages["body_complete"] - stages["body_start"], 0.45)
        self.assertLess(stages["response_headers"] - stages["response_start"], 0.4)

    async def test_slow_response(self):
        stages = await self.run_case(response_delay=0.7)
        self.assertLess(stages["body_complete"] - stages["body_start"], 0.45)
        self.assertGreater(stages["response_headers"] - stages["response_start"], 0.45)

    async def test_ambiguous_timeout_and_no_retry(self):
        stages = await self.run_case(response_delay=1.0, cancel_after=0.4)
        self.assertIn("body_complete", stages)
        self.assertIn("response_start", stages)
        self.assertNotIn("response_headers", stages)
        self.assertIn("upload_end", stages)


if __name__ == "__main__":
    unittest.main()
