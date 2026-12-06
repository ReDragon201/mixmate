"""SQLite storage for the music library and the cached song-structure analysis.

Everything the user imports is written to the database immediately, so the
library survives closing the app; Clear Library deletes it, after which the app
reloads only the bundled sample songs (see mixmate/samples.py). The database
lives in the per-user data folder for the OS (see mixmate/system.py).
"""
import sqlite3
import threading
from pathlib import Path
from typing import Optional

from mixmate.analysis.structure import STRUCTURE_VERSION, StructureAnalysis
from mixmate.models.track import Track
from mixmate.system import data_dir


class DatabaseClosed(Exception):
    """The database was used after the app closed it (a background job outlived the window)."""


class Database:
    """SQLite persistence for the music library.

    Two tables:
    - ``tracks``: one row per song (tags plus analysis results).
    - ``track_structure``: cached intro/drop/outro analysis per file, stored as JSON.

    The app imports and analyses songs on background threads, so every method
    takes a re-entrant lock (``_lock``) before touching the shared connection.
    A "generation" counter guards against a race: if the user clears the library
    while a background import is still running, that import's late writes are
    rejected instead of putting songs back.
    """

    def __init__(self, db_path: Optional[str | Path] = None) -> None:
        """Open (or create) the database file and make sure the tables exist.

        ``db_path`` lets tests use a temporary file; normally the database goes in
        the user's data folder (Application Support on macOS, AppData on Windows). ``check_same_thread=False`` allows the
        background threads to use the connection, which is safe because of the lock.
        """
        if db_path is None:
            base = data_dir()
            base.mkdir(parents=True, exist_ok=True)
            db_path = base / "mixmate.db"
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        # Bumped on every clear so background imports started earlier can't
        # write songs back into a library the user just emptied.
        self._generation = 0
        self._connection: Optional[sqlite3.Connection] = sqlite3.connect(self.db_path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._create_tables()

    def _create_tables(self) -> None:
        """Create the tables if needed and upgrade databases made by older versions.

        Older libraries are missing columns that were added later (mode, energy_10,
        danceability, analysis_version, analyzed); each missing one is added with a
        default value, so existing users keep their songs. The old genre column and
        the old app_state table are removed because the app no longer uses them.
        """
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tracks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                artist TEXT NOT NULL,
                album TEXT NOT NULL,
                bpm REAL NOT NULL,
                key TEXT NOT NULL,
                camelot TEXT NOT NULL,
                duration REAL NOT NULL,
                energy REAL NOT NULL,
                date_added TEXT NOT NULL
            )
            """
        )
        # Cached song-structure analysis, keyed by file path. size/mtime detect a changed
        # file; version detects an improved analyzer. Either makes the cache stale.
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS track_structure (
                path TEXT PRIMARY KEY,
                version INTEGER NOT NULL,
                file_size INTEGER NOT NULL,
                file_mtime REAL NOT NULL,
                data TEXT NOT NULL
            )
            """
        )
        # Leftover from an earlier "restore_library" flag approach; the tracks
        # table alone now decides what the library contains on startup.
        self.connection.execute("DROP TABLE IF EXISTS app_state")
        self.connection.commit()

        columns = {row[1] for row in self.connection.execute("PRAGMA table_info(tracks)").fetchall()}
        migrations = {
            "mode": "ALTER TABLE tracks ADD COLUMN mode TEXT NOT NULL DEFAULT 'Unknown'",
            "energy_10": "ALTER TABLE tracks ADD COLUMN energy_10 INTEGER NOT NULL DEFAULT 1",
            "danceability": "ALTER TABLE tracks ADD COLUMN danceability REAL NOT NULL DEFAULT 0.0",
            "analysis_version": "ALTER TABLE tracks ADD COLUMN analysis_version INTEGER NOT NULL DEFAULT 0",
            "analyzed": "ALTER TABLE tracks ADD COLUMN analyzed INTEGER NOT NULL DEFAULT 0",
        }
        for column, statement in migrations.items():
            if column not in columns:
                self.connection.execute(statement)
        # Genre is no longer tracked; remove the column from libraries created earlier.
        if "genre" in columns:
            self.connection.execute("ALTER TABLE tracks DROP COLUMN genre")
        self.connection.commit()

    @property
    def connection(self) -> sqlite3.Connection:
        """The open SQLite connection; raises DatabaseClosed once close() has run.

        Every method reads this while holding ``_lock``, and close() takes the same
        lock, so a write in progress always finishes before the connection closes.
        """
        if self._connection is None:
            raise DatabaseClosed("the MixMate database is closed")
        return self._connection

    def close(self) -> None:
        """Close the database connection (called when the app exits). Safe to call twice."""
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    @property
    def generation(self) -> int:
        """The current library generation; it increases by one every time the library is cleared.

        Background jobs read this when they start and pass it back when they write.
        """
        with self._lock:
            return self._generation

    def add_track(self, track: Track, generation: Optional[int] = None) -> int:
        """Insert or update a track. Returns its id, or 0 if skipped.

        When ``generation`` is given and the library has been cleared since it
        was read, the write is skipped so a stale background job can't
        repopulate a cleared library.
        """
        with self._lock:
            if generation is not None and generation != self._generation:
                return 0
            normalized_path = str(Path(track.path).expanduser().resolve(strict=False))
            existing = self.connection.execute("SELECT id FROM tracks WHERE path = ?", (normalized_path,)).fetchone()
            cursor = self.connection.execute(
                """
                INSERT INTO tracks
                (path, title, artist, album, bpm, key, camelot, duration, energy, date_added,
                 mode, energy_10, danceability, analysis_version, analyzed)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    title=excluded.title, artist=excluded.artist, album=excluded.album,
                    bpm=excluded.bpm, key=excluded.key, camelot=excluded.camelot,
                    duration=excluded.duration, energy=excluded.energy,
                    mode=excluded.mode, energy_10=excluded.energy_10,
                    danceability=excluded.danceability,
                    analysis_version=excluded.analysis_version, analyzed=excluded.analyzed
                """,
                (normalized_path, track.title, track.artist, track.album, track.bpm, track.key,
                 track.camelot, track.duration, track.energy, track.date_added,
                 track.mode, track.energy_10, track.danceability, track.analysis_version, track.analyzed),
            )
            self.connection.commit()
            if existing:
                return int(existing["id"])
            return cursor.lastrowid or 0

    def get_track_by_path(self, path: str) -> Optional[Track]:
        """Return the saved Track for a file path, or None if that file was never imported."""
        with self._lock:
            normalized_path = str(Path(path).expanduser().resolve(strict=False))
            row = self.connection.execute("SELECT * FROM tracks WHERE path = ?", (normalized_path,)).fetchone()
            return self._row_to_track(row) if row else None

    def count_tracks(self) -> int:
        """Number of songs saved in the library."""
        with self._lock:
            return int(self.connection.execute("SELECT COUNT(*) FROM tracks").fetchone()[0])

    def get_all_tracks(self) -> list[Track]:
        """Every saved song, sorted by artist then title."""
        with self._lock:
            rows = self.connection.execute("SELECT * FROM tracks ORDER BY artist, title").fetchall()
            return [self._row_to_track(row) for row in rows]

    def delete_track(self, track_id: int) -> None:
        """Delete one song and its cached structure analysis."""
        with self._lock:
            row = self.connection.execute("SELECT path FROM tracks WHERE id = ?", (track_id,)).fetchone()
            self.connection.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
            if row:
                self.connection.execute("DELETE FROM track_structure WHERE path = ?", (row["path"],))
            self.connection.commit()

    def delete_tracks(self, track_ids: list[int]) -> int:
        """Delete several songs (and their cached structures) at once. Returns how many were deleted."""
        with self._lock:
            deleted = 0
            for track_id in track_ids:
                row = self.connection.execute("SELECT path FROM tracks WHERE id = ?", (track_id,)).fetchone()
                deleted += self.connection.execute("DELETE FROM tracks WHERE id = ?", (track_id,)).rowcount
                if row:
                    self.connection.execute("DELETE FROM track_structure WHERE path = ?", (row["path"],))
            self.connection.commit()
            return deleted

    def delete_tracks_by_path(self, paths: list[str]) -> int:
        """Delete every saved song whose file is in ``paths`` (and its cached structure).

        Used to remove the bundled sample songs. Returns how many songs were deleted.
        """
        normalized = [str(Path(path).expanduser().resolve(strict=False)) for path in paths]
        with self._lock:
            deleted = 0
            for path in normalized:
                deleted += self.connection.execute("DELETE FROM tracks WHERE path = ?", (path,)).rowcount
                self.connection.execute("DELETE FROM track_structure WHERE path = ?", (path,))
            self.connection.commit()
            return deleted

    def relocate_tracks(self, moves: dict[str, str]) -> int:
        """Point songs at their files' new locations (``moves`` maps old path -> new path).

        Keeps each song's analysis and cached structure. A move is skipped if the new
        file is already a separate song in the library. Returns how many songs moved.
        """
        def normalize(path: str) -> str:
            return str(Path(path).expanduser().resolve(strict=False))

        with self._lock:
            moved = 0
            for old, new in moves.items():
                old, new = normalize(old), normalize(new)
                if self.connection.execute("SELECT 1 FROM tracks WHERE path = ?", (new,)).fetchone():
                    continue
                moved += self.connection.execute("UPDATE tracks SET path = ? WHERE path = ?", (new, old)).rowcount
                # Any cached structure already filed under the new path is stale; the moved song's replaces it.
                self.connection.execute("DELETE FROM track_structure WHERE path = ?", (new,))
                self.connection.execute("UPDATE track_structure SET path = ? WHERE path = ?", (new, old))
            self.connection.commit()
            return moved

    def clear_library(self) -> None:
        """Permanently remove every saved track (the app then reloads the sample songs)."""
        with self._lock:
            self.connection.execute("DELETE FROM tracks")
            self.connection.execute("DELETE FROM track_structure")
            self.connection.commit()
            self._generation += 1

    # ----- Structure analysis cache -------------------------------------

    @staticmethod
    def _file_signature(path: str) -> Optional[tuple[int, float]]:
        """(size, modification time) of a file, or None if it no longer exists.

        Stored next to cached analysis: if either value changes, the file was edited
        or replaced and the cached result can't be trusted any more.
        """
        try:
            stat = Path(path).stat()
        except OSError:
            return None
        return int(stat.st_size), float(stat.st_mtime)

    def get_structure(self, path: str) -> Optional[StructureAnalysis]:
        """Cached structure for ``path`` if still valid (same file, same analyzer version)."""
        normalized = str(Path(path).expanduser().resolve(strict=False))
        signature = self._file_signature(normalized)
        with self._lock:
            row = self.connection.execute(
                "SELECT version, file_size, file_mtime, data FROM track_structure WHERE path = ?",
                (normalized,)).fetchone()
        if row is None or signature is None:
            return None
        if row["version"] != STRUCTURE_VERSION or (row["file_size"], row["file_mtime"]) != signature:
            return None
        try:
            return StructureAnalysis.from_json(row["data"])
        except (ValueError, TypeError, KeyError):
            return None

    def save_structure(self, path: str, analysis: StructureAnalysis, generation: Optional[int] = None) -> bool:
        """Cache an analysis. Skipped if the file is gone or the library was cleared since."""
        normalized = str(Path(path).expanduser().resolve(strict=False))
        signature = self._file_signature(normalized)
        if signature is None:
            return False
        with self._lock:
            if generation is not None and generation != self._generation:
                return False
            self.connection.execute(
                "INSERT INTO track_structure (path, version, file_size, file_mtime, data) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(path) DO UPDATE SET version=excluded.version, file_size=excluded.file_size, "
                "file_mtime=excluded.file_mtime, data=excluded.data",
                (normalized, STRUCTURE_VERSION, signature[0], signature[1], analysis.to_json()))
            self.connection.commit()
        return True

    def _row_to_track(self, row: sqlite3.Row) -> Track:
        """Convert one database row into a Track object.

        The ``in row.keys()`` checks give defaults for columns an old database
        might not have yet.
        """
        return Track(
            id=row["id"],
            path=row["path"],
            title=row["title"],
            artist=row["artist"],
            album=row["album"],
            bpm=row["bpm"],
            key=row["key"],
            camelot=row["camelot"],
            duration=row["duration"],
            energy=row["energy"],
            date_added=row["date_added"],
            mode=row["mode"] if "mode" in row.keys() else "Unknown",
            energy_10=row["energy_10"] if "energy_10" in row.keys() else 1,
            danceability=row["danceability"] if "danceability" in row.keys() else 0.0,
            analysis_version=row["analysis_version"] if "analysis_version" in row.keys() else 0,
            analyzed=bool(row["analyzed"]) if "analyzed" in row.keys() else False,
        )
