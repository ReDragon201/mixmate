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


def test_set_generation_runs_in_the_background(tmp_path, monkeypatch):
    """Generating a set must not freeze the window, and Clear Library discards a set still being built."""
    import time
    tkinter = pytest.importorskip("tkinter")
    import main
    import mixmate.ui.app as app_module

    db = Database(tmp_path / "ui.db")
    for index in range(40):
        db.add_track(Track(id=None, path=str(tmp_path / f"song{index}.mp3"), title=f"Song {index}",
                           artist="A", album="", bpm=110.0 + index, key="A minor", camelot=f"{index % 12 + 1}A",
                           duration=200.0, energy=0.3 + index / 80, analysis_version=ANALYSIS_VERSION, analyzed=True))
    monkeypatch.setattr(app_module, "Database", lambda: db)
    try:
        app = app_module.MixMateApp()
    except tkinter.TclError as error:
        pytest.skip(f"no display: {error}")

    slow_generate = app.setlist_generator.generate

    def generate(*args, **kwargs):
        time.sleep(1.0)                       # stand in for a big library
        return slow_generate(*args, **kwargs)

    monkeypatch.setattr(app.setlist_generator, "generate", generate)
    try:
        app.update()
        started = time.perf_counter()
        app.generate_setlist()
        assert time.perf_counter() - started < 0.5             # returned at once; the work is on a thread
        assert app.generate_button.cget("state") == "disabled"
        _pump_until(app, lambda: app.set_context is not None, timeout=60)
        assert len(app.generated_setlist) == 10
        assert app.generate_button.cget("state") == "normal"

        app.set_context = None
        app.generate_setlist()
        app._cancel_set_generation()                          # e.g. the library was cleared
        time.sleep(1.5)
        _pump_until(app, lambda: app.ui_queue.empty(), timeout=60)
        app.update()
        assert app.set_context is None                        # the stale set was dropped
    finally:
        main.close_app(app)


def test_song_picker_searches_and_chooses():
    """The song menus open a searchable list instead of one huge menu."""
    tkinter = pytest.importorskip("tkinter")
    import customtkinter as ctk
    from mixmate.ui.app import THEMES
    from mixmate.ui.song_picker import SongPicker

    try:
        root = ctk.CTk()
    except tkinter.TclError as error:
        pytest.skip(f"no display: {error}")
    chosen = []
    names = [f"Artist {index} - Song {index}" for index in range(5000)] + ["Röyksopp - Éclipse"]
    try:
        root.geometry("800x600")
        picker = SongPicker(root, lambda: THEMES["Dark"], values=names, command=chosen.append)
        picker.pack(pady=20)
        root.update()
        assert picker.cget("values") == names and picker.get() == names[0]

        picker._clicked()                                   # open the list
        root.update()
        assert picker._popup.winfo_toplevel() is root       # a panel inside the window, not a new window
        assert picker._popup.winfo_ismapped()
        # Filter with the query directly: the test window takes keyboard focus, so stray
        # keystrokes typed elsewhere meanwhile could land in the real search box.
        picker._filter("song 4999")
        assert picker._shown == ["Artist 4999 - Song 4999"]
        picker._choose_highlighted()
        assert chosen == ["Artist 4999 - Song 4999"] and picker.get() == chosen[0]
        assert picker._popup is None                        # closed after choosing

        picker._clicked()
        picker._filter("royksopp eclipse")                 # accents and case ignored
        picker._move(1)
        picker._choose_highlighted()
        assert chosen[-1] == "Röyksopp - Éclipse"

        picker._clicked()
        root.update()
        root.event_generate("<Button-1>", x=700, y=550)     # a click elsewhere closes it
        picker._on_any_click(type("Click", (), {"widget": root})())
        assert picker._popup is None

        picker.configure(values=["Only one"])
        assert picker.cget("values") == ["Only one"]
    finally:
        root.destroy()


def test_chart_text_is_drawn_by_tk_where_matplotlib_puts_it():
    """Crisp chart text (for Retina Macs) lands where matplotlib would have drawn it."""
    tkinter = pytest.importorskip("tkinter")
    pytest.importorskip("matplotlib")
    from matplotlib.figure import Figure
    from mixmate.ui.crisp_canvas import TEXT_TAG, CrispTextCanvas

    try:
        root = tkinter.Tk()
    except tkinter.TclError as error:
        pytest.skip(f"no display: {error}")
    try:
        figure = Figure(figsize=(6, 4), dpi=100)
        ax = figure.add_subplot()
        labels = [ax.set_title("Left title", loc="left"),
                  ax.text(0.5, 0.5, "centred", transform=ax.transAxes, ha="center", va="center"),
                  ax.text(0.9, 0.2, "right", transform=ax.transAxes, ha="right"),
                  ax.set_ylabel("Rotated")]
        canvas = CrispTextCanvas(figure, master=root, crisp=True)
        widget = canvas.get_tk_widget()
        widget.pack()
        root.update()
        canvas.draw()
        root.update()
        items = widget.find_withtag(TEXT_TAG)
        assert {widget.itemcget(item, "text") for item in items} >= {"Left title", "centred", "right", "Rotated"}

        renderer = canvas.get_renderer()
        height = figure.bbox.height
        for label in labels:
            extent = label.get_window_extent(renderer)
            item = next(i for i in items if widget.itemcget(i, "text") == label.get_text())
            left, top, right, bottom = widget.bbox(item)
            # Anchored where matplotlib's own layout puts it, within a few pixels. Compare the edge the
            # text is aligned to, not its width: where the chart font isn't installed (Windows), Tk
            # draws a narrower stand-in font, so a left-aligned title ends earlier but starts in place.
            align = label.get_horizontalalignment() if label.get_rotation() == 0 else "center"
            tk_x = {"left": left, "right": right}.get(align, (left + right) / 2)
            mpl_x = {"left": extent.x0, "right": extent.x1}.get(align, (extent.x0 + extent.x1) / 2)
            assert abs(tk_x - mpl_x) < 6, label.get_text()
            assert abs((top + bottom) / 2 - (height - (extent.y0 + extent.y1) / 2)) < 6, label.get_text()
    finally:
        root.destroy()


def test_missing_files_are_found_and_matched(tmp_path):
    """Songs whose files moved are found in the folder the user picks; ambiguous ones are left alone."""
    from mixmate.library_files import find_missing, match_moved_files

    present = tmp_path / "here.mp3"
    present.write_bytes(b"x")
    old_root = tmp_path / "old"
    gone = [str(old_root / "House" / "a.mp3"), str(old_root / "Techno" / "b.mp3"),
            str(old_root / "x" / "dupe.mp3"), str(old_root / "nowhere.mp3")]
    assert find_missing([str(present), *gone]) == set(gone)

    new_root = tmp_path / "new"
    for relative in ("House/A.MP3", "Techno/b.mp3", "Other/b.mp3", "one/dupe.mp3", "two/dupe.mp3"):
        (new_root / relative).parent.mkdir(parents=True, exist_ok=True)
        (new_root / relative).write_bytes(b"x")
    matches = match_moved_files(gone, new_root)
    assert matches[gone[0]] == str(new_root / "House" / "A.MP3")          # case-insensitive name
    assert matches[gone[1]] == str(new_root / "Techno" / "b.mp3")         # same parent folder wins
    assert gone[2] not in matches                                         # two equal candidates: no guess
    assert gone[3] not in matches


def test_database_relocates_songs(tmp_path):
    db = Database(tmp_path / "library.db")
    old, new = str(tmp_path / "old.mp3"), str(tmp_path / "new.mp3")
    db.add_track(Track(id=None, path=old, title="T", artist="A", album="", bpm=120.0, key="A minor",
                       camelot="8A", duration=60.0, energy=0.5))
    assert db.relocate_tracks({old: new}) == 1
    assert db.get_track_by_path(new).title == "T" and db.get_track_by_path(old) is None
    db.close()


def test_missing_songs_banner_locate_and_remove(tmp_path, monkeypatch):
    """Deleting or moving a song's file shows the banner; Locate finds moved files; Remove drops the rest."""
    import shutil
    tkinter = pytest.importorskip("tkinter")
    import main
    import mixmate.ui.app as app_module

    music = tmp_path / "music"
    music.mkdir()
    paths = [str(shutil.copy(sample_paths()[0], music / f"song{index}.mp3")) for index in range(3)]
    db = Database(tmp_path / "ui.db")
    for index, path in enumerate(paths):
        db.add_track(Track(id=None, path=path, title=f"Song {index}", artist="A", album="", bpm=120.0,
                           key="A minor", camelot="8A", duration=60.0, energy=0.5,
                           analysis_version=ANALYSIS_VERSION, analyzed=True))
    monkeypatch.setattr(app_module, "Database", lambda: db)
    try:
        app = app_module.MixMateApp()
    except tkinter.TclError as error:
        pytest.skip(f"no display: {error}")
    try:
        _pump_until(app, lambda: app._missing_checked is not None)
        assert not app.missing_banner.winfo_ismapped() and app._missing_paths == set()
        # The Transition Analyzer starts analysing the first songs' structure, which keeps
        # their files open; Windows won't move or delete an open file, so let it finish.
        _pump_until(app, lambda: not app._structure_pending)

        moved_dir = tmp_path / "moved"
        moved_dir.mkdir()
        shutil.move(paths[0], moved_dir / "song0.mp3")       # moved
        Path(paths[1]).unlink()                               # deleted
        app._check_missing_files(force=True)
        _pump_until(app, lambda: len(app._missing_paths) == 2)
        app.update()
        assert app.missing_banner.winfo_ismapped()
        assert app.library_table.missing == app._missing_paths

        monkeypatch.setattr(app_module.filedialog, "askdirectory", lambda **kwargs: str(moved_dir))
        app.locate_missing_files()
        _pump_until(app, lambda: len(app._missing_paths) == 1)
        assert db.get_track_by_path(str(moved_dir / "song0.mp3")) is not None

        monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *args, **kwargs: True)
        app.remove_missing_files()
        _pump_until(app, lambda: not app._missing_paths)
        app.update()
        assert db.count_tracks() == 2 and not app.missing_banner.winfo_ismapped()
    finally:
        main.close_app(app)


def test_library_multiselect_and_confirmed_delete(tmp_path, monkeypatch):
    """Click / Cmd-click / Shift-click / select-all pick songs; Delete asks first and removes them all."""
    tkinter = pytest.importorskip("tkinter")
    import main
    import mixmate.ui.app as app_module

    db = Database(tmp_path / "ui.db")
    for index in range(8):
        db.add_track(Track(id=None, path=str(tmp_path / f"song{index}.mp3"), title=f"Song {index}",
                           artist=f"Artist {index}", album="", bpm=120.0 + index, key="A minor", camelot="8A",
                           duration=60.0, energy=0.5, analysis_version=ANALYSIS_VERSION, analyzed=True))
    monkeypatch.setattr(app_module, "Database", lambda: db)
    try:
        app = app_module.MixMateApp()
    except tkinter.TclError as error:
        pytest.skip(f"no display: {error}")
    try:
        app.update()
        table = app.library_table
        row = table._px(40)

        def click(index, mode="select"):
            table._on_click(type("Click", (), {"y": int((index + 0.5) * row)})(), mode)

        def titles():
            return [track.title for track in table.selected_tracks()]

        click(1)
        assert titles() == ["Song 1"] and app.selected_track.title == "Song 1"
        click(4, "range")                                   # Shift-click: rows 1..4
        assert titles() == ["Song 1", "Song 2", "Song 3", "Song 4"]
        assert app.detail_title.cget("text") == "4 songs selected"
        click(2, "toggle")                                  # Cmd/Ctrl-click removes one
        assert titles() == ["Song 1", "Song 3", "Song 4"]
        click(6, "toggle")                                  # ...and adds one
        assert titles() == ["Song 1", "Song 3", "Song 4", "Song 6"]

        answers = []
        monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *args, **kwargs: answers.append(args) or False)
        app.delete_selected()                               # "No": nothing is removed
        assert db.count_tracks() == 8 and "4 songs" in answers[0][1]

        monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *args, **kwargs: True)
        app.delete_selected()
        app.update()
        assert db.count_tracks() == 4
        assert [track.title for track in db.get_all_tracks()] == ["Song 0", "Song 2", "Song 5", "Song 7"]
        assert table.selected_tracks() == [] and app.detail_title.cget("text") == "No track selected"

        table.select_all()
        assert len(table.selected_tracks()) == 4
    finally:
        main.close_app(app)


def test_app_icon_files_exist_in_every_format():
    from PIL import Image
    assets = Path(__file__).resolve().parent.parent / "mixmate" / "assets"
    assert Image.open(assets / "icon.png").size == (1024, 1024)
    assert Image.open(assets / "icon_256.png").size == (256, 256)
    assert {(16, 16), (32, 32), (256, 256)} <= set(Image.open(assets / "icon.ico").info["sizes"])
    assert Image.open(assets / "icon.icns").size == (1024, 1024)


def test_samples_saved_by_a_moved_app_are_repointed(tmp_path):
    """Samples saved while the app ran from elsewhere (e.g. the disk image) point at this copy's files."""
    from mixmate.samples import moved_sample_paths
    name = Path(sample_paths()[0]).name
    old = str(tmp_path / "Volumes" / "MixMate" / "MixMate.app" / "samples" / name)
    user_song = str(tmp_path / "Music" / name)                   # same name, but not in a samples folder
    moves = moved_sample_paths([old, user_song, sample_paths()[1]])
    assert moves == {old: sample_paths()[0]}
    assert is_sample(moves[old])
