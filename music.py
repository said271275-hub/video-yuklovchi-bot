"""Videoning ovozidan qo'shiqni aniqlash (Shazam bazasi orqali)."""

import asyncio
import tempfile
from pathlib import Path
from urllib.parse import quote, quote_plus

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiohttp_retry import ExponentialRetry
from shazamio import HTTPClient, Shazam

from downloader import FFMPEG

CALLBACK = "music"
CLIP_SECONDS = 12  # Shazam shuncha uzunlikdagi parchani qabul qiladi
TIMEOUT = 15  # bitta urinishga ajratilgan vaqt, soniya

FIND_BUTTON = InlineKeyboardMarkup(
    inline_keyboard=[[InlineKeyboardButton(text="🎵 Musiqani topish", callback_data=CALLBACK)]]
)


def clip_starts(duration: int | None) -> list[int]:
    """Qaysi soniyalardan parcha olinadi: birinchisida topilmasa, keyingisi sinaladi."""
    spare = (duration or 0) - CLIP_SECONDS
    if spare < CLIP_SECONDS:
        return [0]
    starts = [int(spare * part) for part in (0.4, 0.0, 0.8)]
    return list(dict.fromkeys(starts))


async def _cut(source: Path, start: int, target: Path) -> bool:
    process = await asyncio.create_subprocess_exec(
        FFMPEG, "-y", "-loglevel", "error", "-ss", str(start), "-t", str(CLIP_SECONDS),
        "-i", str(source), "-vn", "-ac", "1", "-ar", "16000", str(target),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        return await asyncio.wait_for(process.wait(), TIMEOUT) == 0
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def recognize(audio: Path, duration: int | None) -> dict | None:
    """Qo'shiqni qidiradi. Topilmasa None qaytaradi, xizmat ishlamasa xato beradi."""
    # Kutubxona odatda 20 martagacha qayta urinadi, bu foydalanuvchi uchun juda uzoq
    retry = ExponentialRetry(attempts=2, max_timeout=3, statuses={429, 500, 502, 503, 504})
    client = HTTPClient(retry_options=retry)
    try:
        shazam = Shazam(http_client=client)
        with tempfile.TemporaryDirectory() as tmp:
            for start in clip_starts(duration):
                clip = Path(tmp) / f"{start}.wav"
                if not await _cut(audio, start, clip):
                    continue
                answer = await asyncio.wait_for(shazam.recognize(str(clip)), TIMEOUT)
                track = answer.get("track")
                if track and track.get("title"):
                    return {
                        "title": track["title"],
                        "artist": track.get("subtitle") or "",
                        "url": track.get("url") or "",
                    }
        return None
    finally:
        await client.close()


def describe(song: dict) -> str:
    text = f"🎵 {song['title']}"
    if song["artist"]:
        text += f"\n👤 {song['artist']}"
    return text


def links(song: dict) -> InlineKeyboardMarkup:
    """Qo'shiqni tinglash va matnini o'qish uchun rasmiy sahifalarga havolalar."""
    query = f"{song['artist']} {song['title']}".strip()
    rows = [
        [
            InlineKeyboardButton(
                text="▶️ YouTube",
                url=f"https://www.youtube.com/results?search_query={quote_plus(query)}",
            ),
            InlineKeyboardButton(
                text="🟢 Spotify", url=f"https://open.spotify.com/search/{quote(query, safe='')}"
            ),
        ],
        [
            InlineKeyboardButton(
                text="📝 Matnini o'qish",
                url=f"https://genius.com/search?q={quote_plus(query)}",
            )
        ],
    ]
    if song["url"].startswith("https://"):
        rows.append([InlineKeyboardButton(text="🔵 Shazam", url=song["url"])])
    return InlineKeyboardMarkup(inline_keyboard=rows)
