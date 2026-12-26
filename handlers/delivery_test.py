"""Temporary private diagnostic: synthetic local video, no external media."""
import asyncio
import hashlib
import hmac
import struct
import subprocess
import tempfile
import time
from pathlib import Path

import imageio_ffmpeg
from telegram.ext import ContextTypes

_TOKEN_HASH = "2e520d254ec24dc06badc02219f150700f7487a1b1da9264727b8464907772e4"
_EXPIRES = 1798326000
_LARGE_BYTES = 17_786_865
_used = False


def valid_request(chat_type, args, now=None):
    return (
        chat_type == "private"
        and len(args) == 1
        and (time.time() if now is None else now) < _EXPIRES
        and hmac.compare_digest(hashlib.sha256(args[0].encode()).hexdigest(), _TOKEN_HASH)
    )


def make_fixtures(folder: Path):
    """Create a valid silent one-second MP4 and a padded copy of exact size."""
    small = folder / "diagnostic-small.mp4"
    big = folder / "diagnostic-large.mp4"
    subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "color=c=blue:s=160x160:r=10:d=1",
         "-an", "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p",
         "-movflags", "+faststart", "-y", str(small)],
        check=True, timeout=30, capture_output=True,
    )
    data = small.read_bytes()
    pad = _LARGE_BYTES - len(data)
    if pad < 8:
        raise ValueError("fixture unexpectedly large")
    # A valid ISO BMFF free-space atom; it adds transfer bytes, not more decoding.
    with big.open("wb") as f:
        f.write(data)
        f.write(struct.pack(">I4s", pad, b"free"))
        f.truncate(_LARGE_BYTES)
    return small, big


def send_fresh_video(token, chat_id, path, connection_factory=None):
    """Test only: one direct TLS upload to the official API; never logs credentials."""
    import http.client
    import json
    import secrets
    import ssl
    prefix = secrets.token_hex(16)
    fields = {"chat_id": str(chat_id), "caption": "Диагностический ролик: независимое соединение",
              "supports_streaming": "true", "width": "160", "height": "160"}
    head = b"".join(
        (f"--{prefix}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n").encode()
        for name, value in fields.items()
    )
    head += (f"--{prefix}\r\nContent-Disposition: form-data; name=\"video\"; filename=\"diagnostic-large.mp4\"\r\nContent-Type: video/mp4\r\n\r\n").encode()
    tail = f"\r\n--{prefix}--\r\n".encode()
    length = path.stat().st_size
    conn = None
    sent = 0
    phase = "connect"
    until = time.monotonic() + 180

    def remaining():
        left = until - time.monotonic()
        if left <= 0:
            raise TimeoutError("deadline")
        return min(30, left)

    try:
        factory = connection_factory or http.client.HTTPSConnection
        conn = factory("api.telegram.org", timeout=remaining(), context=ssl.create_default_context())
        conn.connect()
        print("FRESH TEST: TLS connected", flush=True)
        phase = "headers"
        conn.putrequest("POST", f"/bot{token}/sendVideo")
        conn.putheader("Content-Type", f"multipart/form-data; boundary={prefix}")
        conn.putheader("Content-Length", str(len(head) + length + len(tail)))
        conn.putheader("Connection", "close")
        conn.endheaders()
        conn.send(head)
        phase = "body"
        with path.open("rb") as file:
            next_log = 1_048_576
            while True:
                data = file.read(65536)
                if not data:
                    break
                conn.sock.settimeout(remaining())
                conn.send(data)
                sent += len(data)
                if sent >= next_log:
                    print(f"FRESH TEST: socket_write bytes={sent}", flush=True)
                    next_log += 1_048_576
        conn.sock.settimeout(remaining())
        conn.send(tail)
        print(f"FRESH TEST: body_written bytes={sent}", flush=True)
        phase = "response"
        conn.sock.settimeout(remaining())
        response = conn.getresponse()
        body = response.read(65537)
        if len(body) > 65536:
            return "unknown"
        payload = json.loads(body)
        if response.status == 200 and payload.get("ok") and isinstance(payload.get("result"), dict):
            print("FRESH TEST: result=confirmed", flush=True)
            return "confirmed"
        if payload.get("ok") is False:
            print(f"FRESH TEST: result=rejected http_status={response.status}", flush=True)
            return "rejected"
        print(f"FRESH TEST: result=unknown http_status={response.status}", flush=True)
        return "unknown"
    except Exception as exc:
        print(f"FRESH TEST: result=unknown phase={phase} socket_write_bytes={sent} error={type(exc).__name__}", flush=True)
        return "unknown"
    finally:
        if conn is not None:
            conn.close()


async def delivery_test(update, context: ContextTypes.DEFAULT_TYPE):
    global _used
    chat = update.effective_chat
    message = update.effective_message
    if chat is None or message is None or not valid_request(chat.type, context.args or []):
        return
    if _used:
        await message.reply_text("Диагностический тест уже запущен или завершён.")
        return
    _used = True
    print("FRESH TEST: authorized start", flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix="irissave-test-") as tmp:
            _, big = await asyncio.to_thread(make_fixtures, Path(tmp))
            await message.reply_text("🧪 Проверяю 17,8 МБ через отдельное соединение с Telegram.")
            result = await asyncio.to_thread(send_fresh_video, context.bot.token, chat.id, big)
            report = {
                "confirmed": "✅ Telegram подтвердил отправку через отдельное соединение.",
                "rejected": "❌ Telegram отклонил диагностический файл.",
                "unknown": "⚠️ Telegram не подтвердил отправку. Повтор не выполняю.",
            }[result]
            await message.reply_text(report)
    except Exception as exc:
        print(f"FRESH TEST: error {type(exc).__name__}", flush=True)
        await message.reply_text("🧪 Диагностика прервана. Подробности в журнале.")
