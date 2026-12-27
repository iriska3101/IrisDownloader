"""Offline guard for Telegram cold-start queue and greeting handling."""
import ast
import contextlib
import io
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock


ROOT = Path(__file__).resolve().parents[1]


class WakeupTests(unittest.IsolatedAsyncioTestCase):
    def test_webhook_preserves_pending_updates(self):
        tree = ast.parse((ROOT / "bot.py").read_text(encoding="utf-8"))
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute)
                 and node.func.attr == "run_webhook"]
        self.assertEqual(len(calls), 1)
        value = next(kw.value for kw in calls[0].keywords
                     if kw.arg == "drop_pending_updates")
        self.assertIs(ast.literal_eval(value), False)

    async def test_start_replies_once_and_logs_ack(self):
        tree = ast.parse((ROOT / "handlers" / "messages.py").read_text(encoding="utf-8"))
        # Exercise the actual handler function, without Telegram network calls.
        func = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
                    and n.name == "start")
        for arg in func.args.args:
            arg.annotation = None
        namespace = {}
        module = ast.Module(body=[func], type_ignores=[])
        exec(compile(module, "<start-handler>", "exec"), namespace)
        message = SimpleNamespace(reply_text=AsyncMock())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            await namespace["start"](SimpleNamespace(message=message), None)
        message.reply_text.assert_awaited_once()
        self.assertIn("WAKE START: received", out.getvalue())
        self.assertIn("WAKE START: greeting_confirmed", out.getvalue())

    async def test_unconfirmed_greeting_not_logged_as_success(self):
        tree = ast.parse((ROOT / "handlers" / "messages.py").read_text(encoding="utf-8"))
        func = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "start")
        for arg in func.args.args:
            arg.annotation = None
        namespace = {}
        exec(compile(ast.Module(body=[func], type_ignores=[]), "<start-handler>", "exec"), namespace)
        message = SimpleNamespace(reply_text=AsyncMock(side_effect=TimeoutError()))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(TimeoutError):
                await namespace["start"](SimpleNamespace(message=message), None)
        self.assertIn("WAKE START: received", out.getvalue())
        self.assertNotIn("WAKE START: greeting_confirmed", out.getvalue())
