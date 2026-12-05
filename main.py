import os
import sys

# Hide pygame's "Hello from the pygame community" console banner.
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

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


def main() -> None:
    """Create the MixMate window and start Tk's event loop.

    The window's close button is routed to close_app so the database and audio
    player shut down cleanly instead of being killed mid-write.
    """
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
    main()