"""Ko'p foydalanuvchi bir vaqtda yozganda ishlarni tartib bilan bajarish."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.exceptions import TelegramRetryAfter

log = logging.getLogger("video_bot")


@dataclass
class Ticket:
    ahead: int  # navbatda nechanchi (0 bo'lsa darhol boshlanadi)
    wait_seconds: int  # taxminiy kutish vaqti
    turn: asyncio.Task  # navbat kelganda tugaydi


class JobQueue:
    """Navbat: bir vaqtda faqat `workers` ta ish bajariladi, qolganlari tartib bilan kutadi."""

    def __init__(self, workers: int) -> None:
        self.workers = workers
        self.pending = 0  # bajarilayotgan va kutayotgan ishlar
        self._slots = asyncio.Semaphore(workers)
        self._average = 20.0  # bitta ishning o'rtacha vaqti, soniya

    @asynccontextmanager
    async def ticket(self) -> AsyncIterator[Ticket]:
        ahead = max(0, self.pending - self.workers + 1)
        wait = round(self._average * ahead / self.workers)
        self.pending += 1
        # Navbatdagi o'rin shu zahoti band qilinadi
        turn = asyncio.create_task(self._acquire())
        try:
            yield Ticket(ahead, wait, turn)
        finally:
            if turn.done() and not turn.cancelled():
                self._slots.release()
                spent = time.monotonic() - turn.result()
                self._average = 0.8 * self._average + 0.2 * spent
            else:
                turn.cancel()
            self.pending -= 1

    async def _acquire(self) -> float:
        await self._slots.acquire()
        return time.monotonic()


class FloodRetry(BaseRequestMiddleware):
    """Telegram "juda tez yuboryapsiz" desa, aytilgan vaqtcha kutib qayta yuboradi."""

    async def __call__(self, make_request, bot, method):
        for _ in range(3):
            try:
                return await make_request(bot, method)
            except TelegramRetryAfter as e:
                if e.retry_after > 60:
                    raise
                log.warning("Telegram cheklovi, %s soniya kutiladi", e.retry_after)
                await asyncio.sleep(e.retry_after + 1)
        return await make_request(bot, method)
