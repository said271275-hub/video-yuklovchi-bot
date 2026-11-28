"""YouTube va Instagramdan video yuklash va ovozini ajratish."""

import copy
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import imageio_ffmpeg
import yt_dlp

log = logging.getLogger("video_bot")

# ffmpeg kutubxona bilan birga keladi, alohida o'rnatish shart emas
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

# Telegram bot 50 MB gacha fayl yubora oladi (biroz zaxira qoldirildi)
MAX_FILE_SIZE = 49 * 1024 * 1024
MAX_DURATION = 30 * 60  # soniya
DEFAULT_QUALITY = 480  # past sifat tezroq yuklanadi; VIDEO_QUALITY=720 bilan oshirish mumkin
# Server himoyasi
MAX_DOWNLOAD_SIZE = 200 * 1024 * 1024  # bundan katta fayl yuklashning o'zi to'xtatiladi
MAX_JOB_TIME = 5 * 60  # bitta havolani yuklashga ajratilgan vaqt, soniya
MIN_FREE_SPACE = 500 * 1024 * 1024  # diskda shuncha joy qolmasa yangi yuklash boshlanmaydi

ALLOWED_DOMAINS = ("youtube.com", "youtu.be", "instagram.com")
URL_RE = re.compile(r"https?://\S+")


class DownloadError(Exception):
    """Foydalanuvchiga ko'rsatiladigan xato."""


class TooLarge(DownloadError):
    """Yuklanayotgan fayl server chegarasidan oshib ketdi."""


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


def _is_youtube_list(url: str) -> bool:
    """Playlist yoki kanal havolasimi (bitta video emas)."""
    parts = urlparse(url)
    host = (parts.hostname or "").lower()
    if host != "youtube.com" and not host.endswith(".youtube.com"):
        return False
    return not re.match(r"/(watch|shorts/|live/|embed/|clip/)", parts.path)


def _guard(deadline: float):
    """Yuklash paytida hajm va vaqtni nazorat qiladi."""

    def hook(progress: dict) -> None:
        if (progress.get("downloaded_bytes") or 0) > MAX_DOWNLOAD_SIZE:
            raise TooLarge("Video juda katta, yuklab bo'lmaydi.")
        if time.monotonic() > deadline:
            raise DownloadError("Yuklash juda uzoq davom etdi. Keyinroq urinib ko'ring.")

    return hook


def _qualities() -> tuple[int, ...]:
    """Tanlangan sifat va u sig'masa sinab ko'riladigan pastroq sifatlar."""
    top = int(os.getenv("VIDEO_QUALITY") or DEFAULT_QUALITY)
    return (top, *(q for q in (480, 360) if q < top))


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


def _options(folder: Path, quality: int, deadline: float) -> dict:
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
        "progress_hooks": [_guard(deadline)],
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


def _remove(folder: Path, quality: int) -> None:
    for file in folder.glob(f"{quality}_*"):
        file.unlink(missing_ok=True)


def download(url: str, folder: Path) -> list[Video]:
    """Videoni 50 MB ga sig'adigan eng yaxshi sifatda yuklaydi."""
    if _is_youtube_list(url):
        raise DownloadError("Playlist yoki kanal emas, bitta video havolasini yuboring.")
    if shutil.disk_usage(folder).free < MIN_FREE_SPACE:
        raise DownloadError("Server hozir band. Birozdan keyin urinib ko'ring.")

    started = time.monotonic()
    deadline = started + MAX_JOB_TIME
    qualities = _qualities()
    videos: list[Video] = []
    # Sayt faqat bir marta so'raladi, sifat almashsa shu ma'lumot qayta ishlatiladi
    source: dict | None = None
    for quality in qualities:
        last = quality == qualities[-1]
        try:
            with yt_dlp.YoutubeDL(_options(folder, quality, deadline)) as ydl:
                if source is None:
                    info = ydl.extract_info(url, download=False)
                    source = _reusable(ydl.sanitize_info(info))
                    log.info("Vaqt: ma'lumot olish %.1f s", time.monotonic() - started)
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
                before = time.monotonic()
                result = ydl.process_ie_result(info, download=True)
                log.info("Vaqt: %sp yuklash %.1f s", quality, time.monotonic() - before)
        except TooLarge:
            if last:
                raise
            _remove(folder, quality)
            continue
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
        if not last:
            _remove(folder, quality)  # sig'magan fayllar diskni band qilmasin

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
