"""YouTube va Instagramdan video yuklash va ovozini ajratish."""

import copy
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import imageio_ffmpeg
import yt_dlp

# ffmpeg kutubxona bilan birga keladi, alohida o'rnatish shart emas
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

# Telegram bot 50 MB gacha fayl yubora oladi (biroz zaxira qoldirildi)
MAX_FILE_SIZE = 49 * 1024 * 1024
MAX_DURATION = 30 * 60  # soniya
QUALITIES = (720, 480, 360)

ALLOWED_DOMAINS = ("youtube.com", "youtu.be", "instagram.com")
URL_RE = re.compile(r"https?://\S+")


class DownloadError(Exception):
    """Foydalanuvchiga ko'rsatiladigan xato."""


@dataclass
class Video:
    path: Path
    title: str
    author: str
    duration: int | None
    width: int | None
    height: int | None

    @property
    def too_big(self) -> bool:
        return self.path.stat().st_size > MAX_FILE_SIZE


def find_url(text: str) -> str | None:
    """Matndan birinchi YouTube yoki Instagram havolasini topadi."""
    for url in URL_RE.findall(text):
        try:
            host = (urlparse(url).hostname or "").lower()
        except ValueError:
            continue
        if any(host == d or host.endswith("." + d) for d in ALLOWED_DOMAINS):
            return url
    return None


def _entries(info: dict) -> list[dict]:
    """Oddiy post bitta element, Instagram "karusel" esa bir nechta."""
    if "entries" in info:
        return [e for e in info["entries"] if e]
    return [info]


def _estimated_size(entry: dict) -> int:
    formats = entry.get("requested_formats") or [entry]
    return sum(f.get("filesize") or f.get("filesize_approx") or 0 for f in formats)


def _reusable(info: dict) -> dict:
    """Oldingi sifat tanlovini olib tashlaydi, qolgan ma'lumot qayta ishlatiladi."""
    clean = {
        k: v for k, v in info.items()
        if not k.startswith("__") and k not in ("requested_formats", "requested_downloads")
    }
    if "entries" in clean:
        clean["entries"] = [_reusable(e) for e in clean["entries"] if e]
    return clean


def _options(folder: Path, quality: int) -> dict:
    options = {
        "format": "bv*+ba/b",
        # Tanlangan sifatdan oshmasin, Telegramda ochiladigan H.264/AAC afzal
        "format_sort": [f"res:{quality}", "vcodec:h264", "acodec:aac"],
        "merge_output_format": "mp4",
        "outtmpl": str(folder / f"{quality}_%(autonumber)s_%(id)s.%(ext)s"),
        "ffmpeg_location": FFMPEG,
        "noplaylist": True,
        "playlist_items": "1-10",
        "socket_timeout": 30,
        # Video bo'laklari birin-ketin emas, parallel yuklanadi
        "concurrent_fragment_downloads": 8,
        "retries": 3,
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
    }
    cookies = os.getenv("COOKIES_FILE")
    if cookies:
        if not Path(cookies).is_file():
            raise DownloadError("Bot sozlamasida xato: cookies fayli topilmadi.")
        # yt-dlp cookies faylini qayta yozadi, shuning uchun nusxasini beramiz
        copy = folder / "cookies.txt"
        copy.write_bytes(Path(cookies).read_bytes())
        options["cookiefile"] = str(copy)
    return options


def download(url: str, folder: Path) -> list[Video]:
    """Videoni 50 MB ga sig'adigan eng yaxshi sifatda yuklaydi."""
    videos: list[Video] = []
    # Sayt faqat bir marta so'raladi, sifat almashsa shu ma'lumot qayta ishlatiladi
    source: dict | None = None
    for quality in QUALITIES:
        last = quality == QUALITIES[-1]
        try:
            with yt_dlp.YoutubeDL(_options(folder, quality)) as ydl:
                if source is None:
                    info = ydl.extract_info(url, download=False)
                    source = _reusable(ydl.sanitize_info(info))
                else:
                    info = ydl.process_ie_result(copy.deepcopy(source), download=False)
                entries = _entries(info)
                if not entries:
                    raise DownloadError("Bu havolada video topilmadi.")
                if any(e.get("is_live") for e in entries):
                    raise DownloadError("Jonli efirni yuklab bo'lmaydi.")
                if any((e.get("duration") or 0) > MAX_DURATION for e in entries):
                    raise DownloadError(
                        f"Video juda uzun. Chegara: {MAX_DURATION // 60} daqiqa."
                    )
                # Hajmi katta ekani oldindan ma'lum bo'lsa, pastroq sifatga o'tamiz
                if not last and any(_estimated_size(e) > MAX_FILE_SIZE for e in entries):
                    continue
                result = ydl.process_ie_result(info, download=True)
        except yt_dlp.utils.DownloadError as e:
            raise DownloadError(_explain(str(e))) from e

        videos = []
        for entry in _entries(result):
            files = entry.get("requested_downloads") or []
            if not files:
                continue
            path = Path(files[0]["filepath"])
            if not path.is_file():
                continue
            duration = entry.get("duration")
            videos.append(
                Video(
                    path=path,
                    title=(entry.get("title") or "video")[:200],
                    author=(entry.get("uploader") or entry.get("channel") or "")[:100],
                    duration=int(duration) if duration else None,
                    width=entry.get("width"),
                    height=entry.get("height"),
                )
            )
        if videos and not any(v.too_big for v in videos):
            break

    if not videos:
        raise DownloadError("Bu havolada video topilmadi (rasm bo'lishi mumkin).")
    return videos


def extract_audio(video: Path) -> Path | None:
    """Videodan ovozni ajratadi. Videoda ovoz bo'lmasa None qaytaradi.

    Avval ovoz qayta kodlanmasdan M4A ga ko'chiriladi (juda tez, sifat saqlanadi).
    Format to'g'ri kelmasa, MP3 ga aylantiriladi.
    """
    attempts = (
        (".m4a", ["-c:a", "copy", "-movflags", "+faststart"]),
        (".mp3", ["-c:a", "libmp3lame", "-b:a", "128k"]),
    )
    for suffix, codec in attempts:
        audio = video.with_suffix(suffix)
        command = [
            FFMPEG, "-y", "-loglevel", "error", "-i", str(video),
            "-map", "0:a:0", "-vn", *codec, str(audio),
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=300)
        except subprocess.CalledProcessError:
            continue
        except subprocess.TimeoutExpired as e:
            raise DownloadError("Ovozni ajratish juda uzoq davom etdi.") from e
        return audio
    return None


def _explain(error: str) -> str:
    """yt-dlp xatosini tushunarli o'zbekcha matnga aylantiradi."""
    text = error.lower()
    if "private" in text:
        return "Bu video yopiq (private), yuklab bo'lmaydi."
    if any(w in text for w in ("login", "log in", "sign in", "cookies", "rate-limit", "empty media response")):
        return "Sayt kirishni (login) talab qilyapti. Birozdan keyin urinib ko'ring."
    if "no video" in text:
        return "Bu havolada video topilmadi (rasm bo'lishi mumkin)."
    if "unavailable" in text or "not available" in text:
        return "Video mavjud emas yoki o'chirilgan."
    return "Yuklab bo'lmadi. Havolani tekshirib, qayta urinib ko'ring."
