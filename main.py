import multiprocessing
import os
import sys

# Hide pygame's "Hello from the pygame community" console banner.
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

if getattr(sys, "frozen", False):
    # Packaged app (PyInstaller): librosa's numba functions cache compiled code next to
    # their source files, which a packaged app doesn't have; without a cache folder of
    # its own, importing librosa fails. Using the data folder also speeds up later launches.
    from mixmate.system import data_dir
    os.environ.setdefault("NUMBA_CACHE_DIR", str(data_dir() / "numba-cache"))
    if sys.platform == "darwin":
        # Apps opened from Finder don't get the terminal's PATH, so FFmpeg installed with
        # Homebrew (needed for M4A/AAC files) wouldn't be found without these folders.
        extra = [folder for folder in ("/opt/homebrew/bin", "/usr/local/bin") if os.path.isdir(folder)]
        os.environ["PATH"] = os.pathsep.join([os.environ.get("PATH", ""), *extra])

from mixmate.ui.app import MixMateApp

'''
MixMate is a desktop app for DJs, written in Python. It imports your music, 
analyses each song's tempo, key and energy, builds DJ sets with two search 
algorithms, explains why it chose each song, and plans the transition between 
any two songs.

**Libraries it uses:**
- CustomTkinter: the window and widgets.
- librosa and numpy: audio analysis.
- mutagen: reading song tags.
- SQLite: saving the library.
- matplotlib: the dashboard charts.
- pygame: playing songs.


**How the folders are organised:**
- models: the data (what a song is).
- storage: saving and loading the library.
- analysis: measuring the audio.
- algorithms: all the decision-making. None of it depends on the interface, so it 
can be tested on its own.
- ui: everything you see and click.
'''


def self_test(report_path: str | None = None) -> int:
    """Check that the audio analysis works (used on packaged builds), without opening a window.

    Analyses a bundled sample song with the same code the app uses, and loads the
    icon. Returns 0 on success; writes a short report to ``report_path`` if given
    (a packaged Windows app has no console to print to).
    """
    lines = []
    try:
        from mixmate.analysis.audio import AudioAnalyzer
        from mixmate.analysis.structure import analyze_file
        from mixmate.samples import sample_paths
        samples = sample_paths()
        assert samples, "sample songs are missing from the package"
        result = AudioAnalyzer().analyze(samples[0])
        assert result.available and result.bpm > 0, "analysis failed"
        lines.append(f"analysis: {result.bpm:.1f} BPM, {result.camelot}")
        structure = analyze_file(samples[0])
        assert structure.available, f"structure analysis failed: {structure.error}"
        lines.append(f"structure: {len(structure.sections)} sections")
        import customtkinter, matplotlib.backends.backend_tkagg, pygame  # noqa: F401  (bundled?)
        from pathlib import Path
        import mixmate
        assert (Path(mixmate.__file__).parent / "assets" / "icon_256.png").is_file(), "icon is missing"
        lines.append("MixMate self-test OK")
        code = 0
    except Exception as error:  # report every failure, then exit non-zero
        import traceback
        lines.append("MixMate self-test FAILED")
        lines.append(traceback.format_exc())
        code = 1
    report = "\n".join(lines)
    print(report)
    if report_path:
        with open(report_path, "w", encoding="utf-8") as output:
            output.write(report + "\n")
    return code


def main() -> None:
    """Create the MixMate window and start Tk's event loop.

    The window's close button is routed to close_app so the database and audio
    player shut down cleanly instead of being killed mid-write.
    ``--self-test [report-file]`` checks the analysis instead and exits (see self_test).
    """
    if "--self-test" in sys.argv:
        index = sys.argv.index("--self-test")
        sys.exit(self_test(sys.argv[index + 1] if len(sys.argv) > index + 1 else None))
    if sys.platform == "win32":
        # Group MixMate's windows under their own taskbar entry instead of "python".
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MixMate.DJSetPlanner")
        except Exception:
            pass
    app = MixMateApp()
    app.protocol("WM_DELETE_WINDOW", lambda: close_app(app))
    app.mainloop()


def close_app(app: MixMateApp) -> None:
    """Shut MixMate down cleanly when the window is closed.

    Marks the app as closing (so background imports/analysis stop quietly instead
    of printing errors), cancels a pending resize callback (so it can't fire on a destroyed window),
    closes the SQLite connection (every import is already saved, so nothing is
    lost), stops pygame's audio mixer if it was used, and finally destroys the window.
    """
    # Tells background jobs that errors from here on are just the app shutting down.
    app._closing = True
    if getattr(app, "_resize_job", None) is not None:
        app.after_cancel(app._resize_job)
        app._resize_job = None
    app.database.close()
    try:
        import pygame
        pygame.mixer.quit()
    except Exception:
        pass
    app.destroy()


if __name__ == "__main__":
    multiprocessing.freeze_support()   # required in packaged Windows apps if a library starts worker processes
    main()