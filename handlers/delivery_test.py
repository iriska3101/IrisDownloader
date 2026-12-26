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
from utils.video_delivery import send_local_video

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
    medium = folder / 'diagnostic-medium.mp4'
    medium_size = 4_756_449
    with medium.open('wb') as f:
        f.write(data)
        f.write(struct.pack('>I4s', medium_size-len(data), b'free'))
        f.truncate(medium_size)
    return big, medium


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
    print("CONNECTION TEST: authorized start", flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix="irissave-test-") as tmp:
            big, medium = await asyncio.to_thread(make_fixtures, Path(tmp))
            for label, path in (("large", big), ("medium", medium)):
                m = await message.reply_text(f"🧪 Тестовый ролик: {path.stat().st_size:,} байт.")
                result = await send_local_video(m, path, width=160, height=160,
                    notice="Синтетический тестовый ролик без звука.")
                print(f"CONNECTION TEST: {label} result={result}", flush=True)
                if result != "confirmed":
                    await message.reply_text("Тест остановлен: Telegram не подтвердил доставку. Повтора не будет.")
                    return
            await message.reply_text("✅ Оба тестовых файла подтверждены Telegram.")
    except Exception as exc:
        print(f"CONNECTION TEST: error {type(exc).__name__}", flush=True)
        await message.reply_text("Диагностика прервана. Подробности в журнале.")
