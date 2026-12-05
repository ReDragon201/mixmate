"""Checks that MixMate works the same on macOS, Windows and Linux.

CI runs this file on all three (see .github/workflows/tests.yml).
"""
from pathlib import Path, PureWindowsPath

import pytest

from mixmate.analysis.audio import ANALYSIS_VERSION, AudioAnalyzer
from mixmate.models.track import Track
from mixmate.samples import is_sample, sample_paths
from mixmate.storage.database import Database, DatabaseClosed
from mixmate.system import data_dir, ui_font


def test_data_dir_per_platform():
    home = Path("/home/dj")
    assert data_dir("darwin", {}, home) == home / "Library" / "Application Support" / "MixMate"
    assert data_dir("linux", {}, home) == home / ".local" / "share" / "mixmate"
    assert data_dir("linux", {"XDG_DATA_HOME": "/data"}, home) == Path("/data") / "mixmate"
    win = data_dir("win32", {"APPDATA": r"C:\Users\dj\AppData\Roaming"}, home)
    assert PureWindowsPath(win) == PureWindowsPath(r"C:\Users\dj\AppData\Roaming\MixMate")
    assert data_dir("win32", {}, home) == home / "AppData" / "Roaming" / "MixMate"


def test_ui_font_is_preinstalled_family():
    assert ui_font("darwin") == "Avenir Next"
    assert ui_font("win32") == "Segoe UI"
    assert ui_font("linux") == "DejaVu Sans"


def test_samples_are_found_and_recognised():
    paths = sample_paths()
    assert len(paths) == 5
    assert all(is_sample(path) for path in paths)
    assert not is_sample(str(Path.home() / "Music" / "song.mp3"))


def test_database_round_trip(tmp_path):
    db = Database(tmp_path / "library.db")
    track = Track(id=None, path=sample_paths()[0], title="T", artist="A", album="B",
                  bpm=124.0, key="A minor", camelot="8A", duration=60.0, energy=0.5)
    db.add_track(track)
    assert db.count_tracks() == 1
    assert db.get_track_by_path(sample_paths()[0]).title == "T"
    assert db.delete_tracks_by_path(sample_paths()) == 1
    db.close()


def test_database_refuses_use_after_close(tmp_path):
    db = Database(tmp_path / "library.db")
    db.close()
    db.close()   # closing twice is harmless
    with pytest.raises(DatabaseClosed):
        db.count_tracks()


def test_sample_audio_decodes_and_analyses():
    result = AudioAnalyzer().analyze(sample_paths()[0])
    assert result.available
    assert 60 < result.bpm < 200
    assert result.camelot[-1] in "AB"


def test_app_window_opens(tmp_path, monkeypatch):
    """Build the real window (every page) against a throwaway database, then close it."""
    tkinter = pytest.importorskip("tkinter")
    import main
    import mixmate.ui.app as app_module

    monkeypatch.setattr(app_module, "Database", lambda: Database(tmp_path / "ui.db"))
    try:
        app = app_module.MixMateApp()
    except tkinter.TclError as error:   # no display available (e.g. a headless server)
        pytest.skip(f"no display: {error}")
    try:
        for page in list(app.pages):
            app.show_page(page)
            app.update()
    finally:
        main.close_app(app)


def _pump_until(app, condition, timeout=120.0):
    """Run the Tk event loop until ``condition()`` is true (or fail after ``timeout`` seconds)."""
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.update()
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError("timed out waiting for the app")


def test_samples_swap_out_on_import_and_back_on_clear(tmp_path, monkeypatch):
    """Importing real music removes the sample songs; Clear Library brings them back."""
    import shutil
    tkinter = pytest.importorskip("tkinter")
    import main
    import mixmate.ui.app as app_module

    db = Database(tmp_path / "ui.db")
    monkeypatch.setattr(app_module, "Database", lambda: db)
    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *args, **kwargs: True)
    try:
        app = app_module.MixMateApp()
    except tkinter.TclError as error:
        pytest.skip(f"no display: {error}")

    def library():
        return db.get_all_tracks()

    try:
        _pump_until(app, lambda: len(library()) == 5)                       # first launch: samples
        assert all(is_sample(track.path) for track in library())

        # "User" music: copies of the samples in another folder, so they are not samples.
        music = tmp_path / "music"
        music.mkdir()
        user_songs = [str(shutil.copy(path, music / f"user_{index}.mp3"))
                      for index, path in enumerate(sample_paths()[:3])]
        app.process_paths(user_songs)
        _pump_until(app, lambda: len(library()) == 3)
        assert not any(is_sample(track.path) for track in library())

        app._confirm_clear_library()
        _pump_until(app, lambda: len(library()) == 5)                       # samples are back
        assert all(is_sample(track.path) for track in library())
    finally:
        main.close_app(app)


def test_closing_mid_import_stops_quietly(tmp_path, monkeypatch):
    """Closing the window while songs are importing must not print a background traceback."""
    import shutil
    import threading
    import time
    tkinter = pytest.importorskip("tkinter")
    import main
    import mixmate.ui.app as app_module

    db = Database(tmp_path / "ui.db")
    monkeypatch.setattr(app_module, "Database", lambda: db)
    try:
        app = app_module.MixMateApp()
    except tkinter.TclError as error:
        pytest.skip(f"no display: {error}")
    errors = []
    monkeypatch.setattr(threading, "excepthook", lambda args: errors.append(args.exc_value))

    music = tmp_path / "music"
    music.mkdir()
    songs = [str(shutil.copy(path, music / f"user_{index}.mp3")) for index, path in enumerate(sample_paths())]
    app.process_paths(songs)
    _pump_until(app, lambda: any(not is_sample(t.path) for t in db.get_all_tracks()))
    main.close_app(app)            # import (and sample loading) still running
    time.sleep(3)                  # let the workers reach their next database call
    assert errors == []


def test_key_relationship_wording_matches_the_wheel():
    from mixmate.algorithms.harmony import key_relationship
    assert key_relationship("8A", "8A").startswith("Strong — same key")
    assert key_relationship("8A", "9A").startswith("Strong — neighbouring")
    assert key_relationship("12B", "1B").startswith("Strong — neighbouring")     # wraps around the wheel
    assert key_relationship("8A", "8B").startswith("Strong — relative")
    assert key_relationship("9B", "8A").startswith("Workable — diagonal")
    assert key_relationship("1A", "7A").startswith("Clash — 6 steps")           # same letter is not enough
    assert key_relationship("--", "8A").startswith("Unknown")


def test_library_columns_fill_the_width_but_keep_minimums():
    from mixmate.ui.app import LIBRARY_ARTIST_MIN, LIBRARY_TITLE_MIN, library_column_widths
    title, artist, table = library_column_widths(900)
    assert table == 900 and title > artist
    title, artist, table = library_column_widths(200)                           # too narrow: scroll instead
    assert (title, artist) == (LIBRARY_TITLE_MIN, LIBRARY_ARTIST_MIN) and table > 200


def test_big_library_stays_fast(tmp_path, monkeypatch):
    """The library table draws only the rows on screen, so thousands of songs stay quick."""
    import time
    tkinter = pytest.importorskip("tkinter")
    import main
    import mixmate.ui.app as app_module

    db = Database(tmp_path / "ui.db")
    for index in range(3000):
        db.add_track(Track(id=None, path=str(tmp_path / f"song{index}.mp3"), title=f"Song {index}",
                           artist=f"Artist {index % 50}", album="", bpm=120.0, key="A minor", camelot="8A",
                           duration=200.0, energy=0.5, analysis_version=ANALYSIS_VERSION, analyzed=True))
    monkeypatch.setattr(app_module, "Database", lambda: db)
    monkeypatch.setattr(app_module, "sample_paths", lambda: [])
    try:
        app = app_module.MixMateApp()
    except tkinter.TclError as error:
        pytest.skip(f"no display: {error}")
    try:
        app.update()
        table = app.library_table
        assert len(table.tracks) == 3000
        assert len(table.body.find_all()) < 400                 # a screenful of rows, not 3,000
        started = time.perf_counter()
        app.library_search.insert(0, "Song 12")
        app._run_library_search()
        app.update()
        assert time.perf_counter() - started < 2.0
        assert all("song 12" in track.title.lower() for track in table.tracks)

        table.body.event_generate("<Button-1>", x=40, y=10)   # click the first row
        app.update()
        assert app.selected_track.id == table.tracks[0].id
    finally:
        main.close_app(app)
