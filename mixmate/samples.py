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


def moved_sample_paths(paths: list[str]) -> dict[str, str]:
    """Sample songs saved under an old copy of MixMate, mapped to this copy's sample files.

    The packaged app keeps the samples inside itself, so their saved paths change
    when the app moves, e.g. first opened from the downloaded disk image, then
    copied to Applications. Any saved song that is gone, sat in a folder named
    "samples", and has the name of one of our samples is re-pointed here (so it
    still counts as a sample and isn't reported as a missing file).
    """
    current = {Path(path).name: path for path in sample_paths()}
    moves = {}
    for path in paths:
        old = Path(path)
        if old.parent.name == "samples" and old.name in current and not is_sample(path) and not old.is_file():
            moves[path] = current[old.name]
    return moves
