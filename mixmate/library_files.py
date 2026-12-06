"""Finding library songs whose files are gone, and finding where they were moved to.

MixMate stores each song's file location, not a copy of the file. If the user later
moves, renames or deletes a file (or unplugs the drive it is on), the song stays in
the library but can't be played or analysed. These helpers have no UI, so they can
be tested on their own:

- ``find_missing(paths)``: which of the files no longer exist.
- ``match_moved_files(missing, folder)``: look through a folder the user picked
  (and its subfolders) for files with the same names, and work out the new location
  of each missing song.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable


def find_missing(paths: Iterable[str]) -> set[str]:
    """The paths in ``paths`` that are no longer files on disk."""
    return {path for path in paths if not os.path.isfile(path)}


def _shared_tail(old: str, new: str) -> int:
    """How many trailing folder names two paths share (after the file name).

    Used to choose between several files with the same name: a song that was in
    "House/Classics/track.mp3" most likely moved to ".../House/Classics/track.mp3".
    """
    old_parts = [part.lower() for part in Path(old).parent.parts]
    new_parts = [part.lower() for part in Path(new).parent.parts]
    shared = 0
    while shared < min(len(old_parts), len(new_parts)) and old_parts[-1 - shared] == new_parts[-1 - shared]:
        shared += 1
    return shared


def match_moved_files(missing: Iterable[str], folder: str | Path) -> dict[str, str]:
    """Map each missing song path to its file found under ``folder`` (only confident matches).

    Files are matched by file name (case ignored). When several files in the folder
    share the name, the one whose parent folders match the old location best wins;
    if that is still a tie the song is left alone rather than guessed. A file is
    never given to two songs.
    """
    by_name: dict[str, list[str]] = {}
    for root, _dirs, files in os.walk(folder):
        for name in files:
            by_name.setdefault(name.lower(), []).append(os.path.join(root, name))

    matches: dict[str, str] = {}
    taken: set[str] = set()
    for old in sorted(missing):
        candidates = [path for path in by_name.get(Path(old).name.lower(), []) if path not in taken]
        if not candidates:
            continue
        scored = sorted(((_shared_tail(old, path), path) for path in candidates), reverse=True)
        if len(scored) > 1 and scored[0][0] == scored[1][0]:
            continue                              # two equally likely files: don't guess
        matches[old] = scored[0][1]
        taken.add(scored[0][1])
    return matches
