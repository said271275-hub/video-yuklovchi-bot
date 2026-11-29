"""Telegram bot: havola yuborilsa, video va uning ovozini qaytaradi."""

import asyncio
import logging
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, FSInputFile, Message
from aiogram.utils.chat_action import ChatActionSender
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

import cache
import music
from downloader import MAX_FILE_SIZE, DownloadError, Video, download, extract_audio, find_url
from jobs import FloodRetry, JobQueue

log = logging.getLogger("video_bot")
router = Router()

# Bir vaqtda nechta video yuklanadi va navbatga eng ko'pi bilan nechta odam sig'adi
MAX_PARALLEL = max(1, int(os.getenv("MAX_PARALLEL") or 3))
MAX_QUEUE = max(1, int(os.getenv("MAX_QUEUE") or 1000))

queue = JobQueue(MAX_PARALLEL)
# Yuklash va ovoz ajratish uchun alohida oqimlar (tarmoq so'rovlari to'silib qolmasin)
pool = ThreadPoolExecutor(max_workers=MAX_PARALLEL * 2, thread_name_prefix="media")
busy_users: set[int] = set()
# Musiqa qidirish yuklash navbatidan alohida ishlaydi
music_limit = asyncio.Semaphore(5)
music_users: set[int] = set()
# Telegram botga 20 MB gacha faylni qayta yuklab olishga ruxsat beradi
MAX_MUSIC_FILE = 20 * 1024 * 1024
# Hozir yuklanayotgan havolalar: bir xil havola ikki marta yuklanmaydi
in_progress: dict[str, asyncio.Future[str | None]] = {}


async def run_in_pool(func, *args):
    return await asyncio.get_running_loop().run_in_executor(pool, func, *args)


@router.message(CommandStart())
async def start(message: Message) -> None:
    await message.answer(
        "Salom! 👋\n\n"
        "Menga YouTube yoki Instagram havolasini yuboring, "
        "men sizga videoni va uning ovozini tashlab beraman."
    )


@router.message(F.text)
async def handle_link(message: Message, bot: Bot) -> None:
    url = find_url(message.text)
    if not url:
        # Guruhlarda oddiy xabarlarga javob bermaymiz
        if message.chat.type == "private":
            await message.answer("YouTube yoki Instagram havolasini yuboring.")
        return

    user_id = message.from_user.id if message.from_user else message.chat.id
    if user_id in busy_users:
        await message.reply("Oldingi havolangiz yuklanyapti, biroz kuting ⏳")
        return

    if len(busy_users) >= MAX_QUEUE:
        await message.reply("😔 Hozir bot juda band. Bir necha daqiqadan keyin urinib ko'ring.")
        return

    busy_users.add(user_id)
    key = f"{bot.id}:{cache.make_key(url)}"
    status: Message | None = None
    try:
        # Avval yuklangan video bo'lsa, darhol yuboramiz
        if await send_cached(message, key):
            return

        # Shu havolani boshqa odam uchun yuklayotgan bo'lsak, o'sha tugashini kutamiz
        if other := in_progress.get(key):
            status = await message.reply("⏳ Yuklanyapti...")
            if error := await asyncio.shield(other):
                raise DownloadError(error)
            if await send_cached(message, key):
                await delete_quietly(status)
                return

        await process(message, bot, url, key, status)
    except DownloadError as e:
        await report(message, status, f"❌ {e}")
    except TelegramAPIError:
        log.exception("Telegramga yuborishda xato: %s", url)
        await report(message, status, "❌ Faylni Telegramga yuborib bo'lmadi.")
    except Exception:
        log.exception("Kutilmagan xato: %s", url)
        await report(message, status, "❌ Kutilmagan xato yuz berdi.")
    finally:
        busy_users.discard(user_id)


async def process(message: Message, bot: Bot, url: str, key: str, status: Message | None) -> None:
    """Navbat kutadi, videoni yuklaydi va yuboradi."""
    shared: asyncio.Future[str | None] | None = None
    if key not in in_progress:
        shared = in_progress[key] = asyncio.get_running_loop().create_future()
    error: str | None = None
    try:
        async with queue.ticket() as ticket:
            if ticket.ahead:
                minutes = max(1, round(ticket.wait_seconds / 60))
                text = (
                    f"🕐 Navbatdasiz: {ticket.ahead}-o'rin.\n"
                    f"Taxminiy kutish: {minutes} daqiqa."
                )
            else:
                text = "⏳ Yuklanyapti..."
            if status is None:
                status = await message.reply(text)
            try:
                await ticket.turn
                if ticket.ahead:
                    with suppress(TelegramAPIError):
                        await status.edit_text("⏳ Yuklanyapti...")
                async with ChatActionSender.upload_video(chat_id=message.chat.id, bot=bot):
                    await send_media(message, url, key)
            except DownloadError as e:
                error = str(e)
                await report(message, status, f"❌ {e}")
            except Exception:
                log.exception("Yuborishda xato: %s", url)
                await report(message, status, "❌ Yuborib bo'lmadi. Qayta urinib ko'ring.")
            else:
                await delete_quietly(status)
    finally:
        if shared:
            in_progress.pop(key, None)
            shared.set_result(error)


async def report(message: Message, status: Message | None, text: str) -> None:
    """Xatoni "Yuklanyapti" xabari o'rniga yozadi, u bo'lmasa yangi xabar yuboradi."""
    if status:
        with suppress(TelegramAPIError):
            await status.edit_text(text, parse_mode=None)
            return
    with suppress(TelegramAPIError):
        await message.reply(text, parse_mode=None)


async def delete_quietly(status: Message) -> None:
    with suppress(TelegramAPIError):
        await status.delete()


@router.callback_query(F.data == music.CALLBACK)
async def find_music(call: CallbackQuery, bot: Bot) -> None:
    """Ovoz ostidagi "Musiqani topish" tugmasi bosilganda ishlaydi."""
    message = call.message
    audio = message.audio if isinstance(message, Message) else None
    if not audio:
        await call.answer("Ovoz fayli topilmadi. Havolani qayta yuboring.", show_alert=True)
        return

    key = f"music:{audio.file_unique_id}"
    if found := cache.get(key):
        await call.answer()
        await message.reply(
            music.describe(found[0]), reply_markup=music.links(found[0]), parse_mode=None
        )
        return

    if (audio.file_size or 0) > MAX_MUSIC_FILE:
        await call.answer("Ovoz fayli 20 MB dan katta, qidirib bo'lmaydi.", show_alert=True)
        return

    user_id = call.from_user.id
    if user_id in music_users:
        await call.answer("Oldingi qidiruv tugashini kuting ⏳")
        return

    music_users.add(user_id)
    status: Message | None = None
    started = time.monotonic()
    try:
        await call.answer()
        status = await message.reply("🔎 Musiqa qidirilyapti...")
        async with music_limit:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "audio"
                await bot.download(audio.file_id, destination=path)
                song = await music.recognize(path, audio.duration)
        if song:
            cache.save(key, [song])
            await status.edit_text(
                music.describe(song), reply_markup=music.links(song), parse_mode=None
            )
        else:
            await status.edit_text("😕 Bu ovozdan musiqa topilmadi.")
        log.info("Vaqt: musiqa qidirish %.1f s", time.monotonic() - started)
    except Exception:
        log.exception("Musiqa qidirishda xato")
        await report(message, status, "❌ Hozir musiqani qidirib bo'lmadi. Keyinroq urinib ko'ring.")
    finally:
        music_users.discard(user_id)


async def send_cached(message: Message, key: str) -> bool:
    """Keshdagi fayllarni yuboradi. Keshda bo'lmasa False qaytaradi."""
    items = cache.get(key)
    if not items:
        return False
    try:
        for item in items:
            if item["kind"] == "audio":
                await message.reply_audio(item["file_id"], reply_markup=music.FIND_BUTTON)
            elif item["kind"] == "animation":
                await message.reply_animation(item["file_id"], caption=item["title"], parse_mode=None)
            elif item["kind"] == "document":
                await message.reply_document(item["file_id"], caption=item["title"], parse_mode=None)
            else:
                await message.reply_video(item["file_id"], caption=item["title"], parse_mode=None)
    except TelegramBadRequest:
        # file_id eskirgan bo'lsa, qaytadan yuklaymiz
        cache.delete(key)
        return False
    return True


def remember(sent: Message, title: str) -> dict | None:
    """Yuborilgan xabardan keshga saqlanadigan ma'lumotni oladi."""
    # Telegram ovozsiz videoni "animation" sifatida qabul qilishi mumkin
    for kind in ("video", "animation", "audio", "document"):
        media = getattr(sent, kind, None)
        if media:
            return {"kind": kind, "file_id": media.file_id, "title": title}
    return None


async def send_media(message: Message, url: str, key: str) -> None:
    started = time.monotonic()
    # Vaqtinchalik papka ish tugagach o'zi o'chadi
    with tempfile.TemporaryDirectory() as tmp:
        videos = await run_in_pool(download, url, Path(tmp))
        downloaded = time.monotonic()
        items: list[dict | None] = []

        for number, video in enumerate(videos, start=1):
            # Video va ovoz bir vaqtda yuboriladi.
            # Ikkalasi ham tugamaguncha kutamiz, keyin papkani o'chirish mumkin.
            results = await asyncio.gather(
                send_video(message, video, number),
                send_audio(message, video, number),
                return_exceptions=True,
            )
            for result in results:
                if isinstance(result, BaseException):
                    raise result
            items.extend(item for sent in results for item in sent)

        log.info(
            "Vaqt: yuklash %.1f s, yuborish %.1f s, jami %.1f s",
            downloaded - started,
            time.monotonic() - downloaded,
            time.monotonic() - started,
        )

        # Faqat to'liq yuborilgan natija keshlanadi
        if items and all(items) and not any(v.too_big for v in videos):
            cache.save(key, items)


async def send_video(message: Message, video: Video, number: int) -> list[dict | None]:
    """Videoni yuboradi va kesh uchun ma'lumot qaytaradi."""
    if video.too_big:
        await message.reply("⚠️ Video 50 MB dan katta, faqat ovozini yuboraman.")
        return []
    sent = await message.reply_video(
        FSInputFile(video.path, filename=f"video_{number}.mp4"),
        caption=video.title,
        parse_mode=None,
        duration=video.duration,
        width=video.width,
        height=video.height,
        supports_streaming=True,
    )
    return [remember(sent, video.title)]


async def send_audio(message: Message, video: Video, number: int) -> list[dict | None]:
    """Ovozni ajratib yuboradi va kesh uchun ma'lumot qaytaradi."""
    audio = await run_in_pool(extract_audio, video.path)
    if audio is None:
        await message.reply("🔇 Bu videoda ovoz yo'q.")
        return []
    if audio.stat().st_size > MAX_FILE_SIZE:
        await message.reply("⚠️ Ovoz fayli ham 50 MB dan katta.")
        return []
    sent = await message.reply_audio(
        FSInputFile(audio, filename=f"audio_{number}{audio.suffix}"),
        title=video.title[:64],
        performer=video.author or None,
        duration=video.duration,
        reply_markup=music.FIND_BUTTON,
    )
    return [remember(sent, video.title)]


async def main() -> None:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        sys.exit("BOT_TOKEN topilmadi. .env faylini yarating (README.md ga qarang).")

    # Katta fayllar yuklanishi uchun kutish vaqti 5 daqiqa
    bot = Bot(token, session=AiohttpSession(timeout=300))
    bot.session.middleware(FloodRetry())
    dp = Dispatcher()
    dp.include_router(router)

    log.info("Bot ishga tushdi (parallel: %s, navbat: %s)", MAX_PARALLEL, MAX_QUEUE)
    await dp.start_polling(bot)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stdout,  # hostingda oddiy yozuvlar "error" bo'lib ko'rinmasin
    )
    asyncio.run(main())
