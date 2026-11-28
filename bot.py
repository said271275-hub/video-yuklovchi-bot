"""Telegram bot: havola yuborilsa, video va uning ovozini qaytaradi."""

import asyncio
import logging
import os
import sys
import tempfile
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import CommandStart
from aiogram.types import FSInputFile, Message
from aiogram.utils.chat_action import ChatActionSender
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

import cache
from downloader import MAX_FILE_SIZE, DownloadError, download, extract_audio, find_url

log = logging.getLogger("video_bot")
router = Router()

# Bir vaqtda eng ko'pi bilan 3 ta yuklash (server qotib qolmasligi uchun)
limit = asyncio.Semaphore(3)
busy_users: set[int] = set()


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

    busy_users.add(user_id)
    key = f"{bot.id}:{cache.make_key(url)}"
    try:
        # Avval yuklangan video bo'lsa, darhol yuboramiz
        if await send_cached(message, key):
            return

        status = await message.reply("⏳ Yuklanyapti...")
        async with limit:
            async with ChatActionSender.upload_video(chat_id=message.chat.id, bot=bot):
                await send_media(message, url, key)
        await status.delete()
    except DownloadError as e:
        await status.edit_text(f"❌ {e}")
    except TelegramAPIError:
        log.exception("Telegramga yuborishda xato: %s", url)
        await message.reply("❌ Faylni Telegramga yuborib bo'lmadi.")
    except Exception:
        log.exception("Kutilmagan xato: %s", url)
        await message.reply("❌ Kutilmagan xato yuz berdi.")
    finally:
        busy_users.discard(user_id)


async def send_cached(message: Message, key: str) -> bool:
    """Keshdagi fayllarni yuboradi. Keshda bo'lmasa False qaytaradi."""
    items = cache.get(key)
    if not items:
        return False
    try:
        for item in items:
            if item["kind"] == "audio":
                await message.reply_audio(item["file_id"])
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
    # Vaqtinchalik papka ish tugagach o'zi o'chadi
    with tempfile.TemporaryDirectory() as tmp:
        videos = await asyncio.to_thread(download, url, Path(tmp))
        items: list[dict | None] = []

        for number, video in enumerate(videos, start=1):
            # Video yuborilayotgan paytda ovoz parallel ajratiladi
            audio_task = asyncio.create_task(asyncio.to_thread(extract_audio, video.path))
            try:
                if video.too_big:
                    await message.reply("⚠️ Video 50 MB dan katta, faqat ovozini yuboraman.")
                else:
                    sent = await message.reply_video(
                        FSInputFile(video.path, filename=f"video_{number}.mp4"),
                        caption=video.title,
                        parse_mode=None,
                        duration=video.duration,
                        width=video.width,
                        height=video.height,
                        supports_streaming=True,
                    )
                    items.append(remember(sent, video.title))
            finally:
                # Papka o'chishidan oldin ffmpeg ishini tugatishi kerak
                await asyncio.wait([audio_task])

            audio = audio_task.result()
            if audio is None:
                await message.reply("🔇 Bu videoda ovoz yo'q.")
            elif audio.stat().st_size > MAX_FILE_SIZE:
                await message.reply("⚠️ Ovoz fayli ham 50 MB dan katta.")
            else:
                sent = await message.reply_audio(
                    FSInputFile(audio, filename=f"audio_{number}{audio.suffix}"),
                    title=video.title[:64],
                    performer=video.author or None,
                    duration=video.duration,
                )
                items.append(remember(sent, video.title))

        # Faqat to'liq yuborilgan natija keshlanadi
        if items and all(items) and not any(v.too_big for v in videos):
            cache.save(key, items)


async def main() -> None:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        sys.exit("BOT_TOKEN topilmadi. .env faylini yarating (README.md ga qarang).")

    # Katta fayllar yuklanishi uchun kutish vaqti 5 daqiqa
    bot = Bot(token, session=AiohttpSession(timeout=300))
    dp = Dispatcher()
    dp.include_router(router)

    log.info("Bot ishga tushdi")
    await dp.start_polling(bot)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(main())
