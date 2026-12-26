"""Report delivery confirmation separately from media preparation.

Only an actual Telegram response counts as confirmed; ambiguous transport
failures must never lead to automatic duplicate submissions.
"""
import asyncio
from dataclasses import dataclass, field
from typing import Awaitable, Callable
from uuid import uuid4

from telegram.error import NetworkError, TelegramError


@dataclass
class DeliveryReport:
    job_id: str = field(default_factory=lambda: uuid4().hex[:8].upper())
    confirmed: int = 0
    unconfirmed: int = 0
    rejected: int = 0
    skipped: int = 0

    async def attempt(
        self,
        operation: Callable[[], Awaitable[object]],
        *,
        count: int,
        label: str,
    ) -> None:
        if count < 1:
            raise ValueError("delivery batch must not be empty")
        print(f"IRISSAVE DELIVERY {self.job_id}: start {label} count={count}", flush=True)
        try:
            response = await operation()
        except (asyncio.TimeoutError, NetworkError) as error:
            # A lost or delayed response is not proof of failed delivery.
            self.unconfirmed += count
            status = f"unconfirmed {type(error).__name__}"
        except TelegramError as error:
            # Telegram explicitly rejected the call.
            self.rejected += count
            status = f"rejected {type(error).__name__}"
        else:
            if response is None:
                self.unconfirmed += count
                status = "unconfirmed no_response"
            elif isinstance(response, (tuple, list)):
                actual = min(count, sum(item is not None for item in response))
                self.confirmed += actual
                self.unconfirmed += count - actual
                status = f"confirmed={actual} unconfirmed={count - actual}"
            elif count == 1:
                self.confirmed += 1
                status = "confirmed=1"
            else:
                self.unconfirmed += count
                status = "unconfirmed unexpected_response"
        print(f"IRISSAVE DELIVERY {self.job_id}: {label} {status}", flush=True)

    def text(self) -> str:
        lines = ["⬇️ IriSSave", ""]
        if self.unconfirmed:
            lines += [
                "⚠️ Отправка не подтверждена.",
                "Проверь, появились ли файлы в чате. Автоматически повторять отправку не буду.",
            ]
        elif self.rejected or self.skipped:
            lines.append(
                "⚠️ Отправлено не всё." if self.confirmed else "❌ Не удалось отправить файлы."
            )
        elif self.confirmed:
            lines.append("✅ Отправка подтверждена.")
        else:
            lines.append("⚠️ Нет файлов для отправки.")
        lines.append(f"Подтверждено: {self.confirmed}")
        if self.unconfirmed:
            lines.append(f"Без подтверждения: {self.unconfirmed}")
        if self.rejected:
            lines.append(f"Не отправлено: {self.rejected}")
        if self.skipped:
            lines.append(f"Пропущено: {self.skipped}")
        lines += ["", f"Номер задания: {self.job_id}"]
        return "\n".join(lines)

    async def show(self, message) -> None:
        # Failure to update the UI must not turn an already sent file into
        # a false preparation/download failure. Log only the error class.
        try:
            await message.edit_text(self.text())
        except (TelegramError, asyncio.TimeoutError) as error:
            print(
                f"IRISSAVE DELIVERY {self.job_id}: status_edit_failed {type(error).__name__}",
                flush=True,
            )
