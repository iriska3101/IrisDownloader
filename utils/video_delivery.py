"""Send an existing local video once, with bounded memory and truthful status."""
import asyncio
from pathlib import Path
from uuid import uuid4
from time import monotonic
from utils.upload_trace import mark, trace_upload

from telegram import InputFile
from telegram.error import BadRequest, NetworkError, TelegramError


async def _edit_status(message, text: str, job_id: str) -> None:
    try:
        await message.edit_text(text)
    except (TelegramError, asyncio.TimeoutError) as exc:
        print(f"VIDEO DELIVERY {job_id}: status_edit_failed {type(exc).__name__}", flush=True)


async def send_local_video(message, path: Path, width=None, height=None, notice="") -> str:
    job_id = uuid4().hex[:8].upper()
    caption = "⬇️ Скачано через IriSSave" + (f"\n\n{notice}" if notice else "")
    prefix = "⬇️ IriSSave\n\n"
    suffix = f"\n\nНомер задания: {job_id}"
    print(f"VIDEO DELIVERY {job_id}: start bytes={path.stat().st_size}", flush=True)
    status_started = monotonic()
    mark(job_id, status_started, "status_edit_start")
    await _edit_status(message, prefix + "📤 Отправляю видео…" + suffix, job_id)
    mark(job_id, status_started, "status_edit_end")
    try:
        with trace_upload(job_id), path.open("rb") as file:
            # Documented PTB streaming API: keep the handle alive until the
            # request completes. HTTPX reads bounded chunks instead of one buffer.
            response = await asyncio.wait_for(
                message.reply_video(
                    video=InputFile(file, filename=path.name, read_file_handle=False),
                    caption=caption,
                    supports_streaming=True,
                    width=width,
                    height=height,
                    write_timeout=300,
                    read_timeout=300,
                    connect_timeout=60,
                    pool_timeout=60,
                ),
                timeout=360,
            )
        status = "confirmed" if response is not None else "unknown"
    except BadRequest as exc:
        print(f"VIDEO DELIVERY {job_id}: rejected {type(exc).__name__}", flush=True)
        status = "rejected"
    except (NetworkError, asyncio.TimeoutError) as exc:
        # A timeout can occur after partial or full submission. Never resend.
        print(f"VIDEO DELIVERY {job_id}: unknown {type(exc).__name__}", flush=True)
        status = "unknown"
    except TelegramError as exc:
        print(f"VIDEO DELIVERY {job_id}: rejected {type(exc).__name__}", flush=True)
        status = "rejected"

    summary = {
        "confirmed": "✅ Видео отправлено.",
        "unknown": "⚠️ Видео подготовлено, но Telegram не подтвердил отправку. Проверь чат. Автоматического повтора не будет.",
        "rejected": "❌ Видео подготовлено, но Telegram отклонил отправку.",
    }[status]
    print(f"VIDEO DELIVERY {job_id}: result={status}", flush=True)
    await _edit_status(message, prefix + summary + (f"\n\n{notice}" if notice else "") + suffix, job_id)
    return status
