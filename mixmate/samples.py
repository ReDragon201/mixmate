"""The sample songs that ship with MixMate, so a fresh install has something to explore.

The five MP3s in the project's ``samples`` folder were synthesised by
samples/generate_samples.py (no third-party audio). The app loads them whenever
it starts with an empty library or the user clears the library, and removes them
as soon as the user imports a real song. A track counts as a sample simply because its file is in that folder,
so the database needs no extra column.
"""
from pathlib import Path

SAMPLES_DIR = (Path(__file__).resolve().parent.parent / "samples").resolve()


def sample_paths() -> list[str]:
    """Absolute paths of the bundled sample songs (empty if the folder is missing)."""
    if not SAMPLES_DIR.is_dir():
        return []
    return [str(path) for path in sorted(SAMPLES_DIR.glob("*.mp3"))]


def is_sample(path: str) -> bool:
    """True if ``path`` is one of the bundled sample songs."""
    return Path(path).expanduser().resolve(strict=False).parent == SAMPLES_DIR
