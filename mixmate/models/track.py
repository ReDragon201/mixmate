"""Data classes describing a song in the library and a song placed in a generated set."""
from dataclasses import dataclass
from typing import Optional


@dataclass(slots=True)
class Track:
    """One song in the library: its file, tags and the results of audio analysis.

    Fields come straight from the ``tracks`` table in SQLite:
    - id / path: database id (None before saving) and the absolute file path.
    - title, artist, album, duration: read from the file's tags by mutagen.
    - bpm, key, camelot, mode: tempo and musical key from librosa analysis;
      camelot is the key on the DJ "Camelot wheel" (e.g. "8A" = A minor).
    - energy (0–1) and energy_10 (1–10): how intense the song is.
    - danceability (0–1): groove regularity, bass weight and tempo suitability.
    - analysis_version / analyzed: which analyzer produced the numbers, so songs
      analysed by an older formula can be re-analysed automatically.
    ``slots=True`` makes each Track use less memory, which matters for big libraries.
    """
    id: Optional[int]
    path: str
    title: str
    artist: str
    album: str
    bpm: float
    key: str
    camelot: str
    duration: float
    energy: float
    date_added: str = ""
    mode: str = "Unknown"
    energy_10: int = 1
    danceability: float = 0.0
    analysis_version: int = 0
    analyzed: bool = False

    @property
    def display_name(self) -> str:
        """The "Artist - Title" label used for this song throughout the interface."""
        return f"{self.artist} - {self.title}" if self.artist else self.title


@dataclass(slots=True)
class SetlistTrack:
    """A song placed in a generated set: the track, its position in the set
    (0-based) and how compatible it is with the song before it (0–100).
    """
    track: Track
    position: int
    compatibility: float
