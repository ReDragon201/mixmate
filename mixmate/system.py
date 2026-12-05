"""Operating-system specifics, kept in one place so the rest of MixMate stays cross-platform.

- ``data_dir()``: where the library database lives on macOS, Windows and Linux.
- ``UI_FONT``: a font that ships with the OS, so text looks as designed everywhere
  (Tk silently substitutes a font that's missing, and matplotlib warns about it).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "MixMate"


def data_dir(platform: str = sys.platform, env: dict[str, str] | None = None, home: Path | None = None) -> Path:
    """The folder MixMate keeps its database in (not created here).

    - macOS: ~/Library/Application Support/MixMate
    - Windows: %APPDATA%\\MixMate (usually C:\\Users\\<name>\\AppData\\Roaming\\MixMate)
    - Linux/other: $XDG_DATA_HOME/mixmate, defaulting to ~/.local/share/mixmate

    The arguments exist so tests can check every platform from any machine.
    """
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    if platform == "darwin":
        return home / "Library" / "Application Support" / APP_NAME
    if platform.startswith("win"):
        appdata = env.get("APPDATA")
        return (Path(appdata) if appdata else home / "AppData" / "Roaming") / APP_NAME
    xdg = env.get("XDG_DATA_HOME")
    return (Path(xdg) if xdg else home / ".local" / "share") / APP_NAME.lower()


def ui_font(platform: str = sys.platform) -> str:
    """The interface font family: one that is preinstalled on each OS."""
    if platform == "darwin":
        return "Avenir Next"
    if platform.startswith("win"):
        return "Segoe UI"
    return "DejaVu Sans"   # bundled with matplotlib and installed on most Linux desktops


UI_FONT = ui_font()
