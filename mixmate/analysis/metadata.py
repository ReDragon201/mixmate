"""Reads song tags (title, artist, album, length) from audio files with mutagen."""
from pathlib import Path
from typing import Any
import os

from mutagen import File


def _first(value: Any, default: str = "") -> str:
    """Return a tag value as plain text.

    mutagen returns most tags as lists (a file can hold several artists), so this
    takes the first entry, and falls back to ``default`` when the tag is missing.
    """
    if value is None:
        return default
    if isinstance(value, (list, tuple)):
        return str(value[0]) if value else default
    return str(value)


def extract_metadata(path: str) -> dict[str, str | float | bool]:
    """Read title, artist, album and duration from an audio file without ever raising.

    Missing tags fall back to sensible defaults (the file name becomes the title).
    The returned dictionary always has the same keys; ``readable`` is False when
    the file is missing, unreadable or not an audio format mutagen understands,
    so the importer can skip it and count it as a failure.
    """
    file_path = Path(path)
    title = file_path.stem
    artist = "Unknown Artist"
    album = "Unknown Album"
    duration = 0.0

    if not file_path.exists() or not file_path.is_file() or not os.access(file_path, os.R_OK):
        return {"title": title, "artist": artist, "album": album,
                "duration": duration, "readable": False}

    try:
        audio = File(path, easy=True)
        if audio is None:
            return {"title": title, "artist": artist, "album": album,
                    "duration": duration, "readable": False}
        tags = getattr(audio, "tags", None) or {}
        title = _first(tags.get("title"), title)
        artist = _first(tags.get("artist"), artist)
        album = _first(tags.get("album"), album)
        duration = float(getattr(getattr(audio, "info", None), "length", 0.0) or 0.0)
        return {"title": title, "artist": artist, "album": album,
                "duration": duration, "readable": True}
    except Exception:
        return {"title": title, "artist": artist, "album": album,
                "duration": duration, "readable": False}
