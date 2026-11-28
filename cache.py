"""Bir marta yuborilgan videolarni eslab qoladi.

Telegram har bir yuborilgan faylga file_id beradi. O'sha havola yana kelsa,
fayl qayta yuklanmaydi va bir zumda yuboriladi.
"""

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DB_PATH = Path(__file__).with_name("cache.db")


def make_key(url: str) -> str:
    """Bitta videoning turli havolalarini bitta kalitga keltiradi."""
    parts = urlparse(url)
    host = (parts.hostname or "").lower()
    path = parts.path

    if host == "youtu.be":
        match = re.match(r"/([\w-]{11})(?:/|$)", path)
    elif host == "youtube.com" or host.endswith(".youtube.com"):
        video_id = parse_qs(parts.query).get("v", [""])[0]
        if path == "/watch" and video_id:
            return f"yt:{video_id}"
        match = re.match(r"/(?:shorts|embed)/([\w-]{11})(?:/|$)", path)
    else:
        match = re.search(r"/(?:p|reel|reels|tv)/([\w-]+)", path)
        return f"ig:{match[1]}" if match else url
    return f"yt:{match[1]}" if match else url


def _connect() -> sqlite3.Connection:
    db = sqlite3.connect(DB_PATH)
    db.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, data TEXT)")
    return db


def get(key: str) -> list[dict] | None:
    with closing(_connect()) as db:
        row = db.execute("SELECT data FROM cache WHERE key = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def save(key: str, items: list[dict]) -> None:
    with closing(_connect()) as db, db:
        db.execute("REPLACE INTO cache VALUES (?, ?)", (key, json.dumps(items)))


def delete(key: str) -> None:
    with closing(_connect()) as db, db:
        db.execute("DELETE FROM cache WHERE key = ?", (key,))
