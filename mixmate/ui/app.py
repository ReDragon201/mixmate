"""The MixMate user interface: the main window and every page except the dashboard and explanation window.

Built with CustomTkinter (modern-looking Tk widgets) plus plain Tk canvases
for the custom drawings (energy chart, Camelot wheel, structure timeline).
"""
from __future__ import annotations

import os
import sys
import threading
import time
import queue
from dataclasses import dataclass, field
from datetime import datetime
from math import cos, pi, sin
from pathlib import Path
from tkinter import Canvas, Frame, PhotoImage, filedialog, messagebox, PanedWindow
from typing import Optional

import customtkinter as ctk

try:
    import pygame
except Exception:
    pygame = None

try:
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.figure import Figure
except Exception:
    Figure = None

from mixmate.analysis.audio import ANALYSIS_VERSION, AnalysisResult, AudioAnalyzer
from mixmate.analysis.metadata import extract_metadata
from mixmate.analysis.structure import StructureAnalysis, analyze_file
from mixmate.algorithms.transitions import TransitionPlan, fmt_time, plan_transition
from mixmate.algorithms.harmony import camelot_code, compatibility_score, key_relationship
from mixmate.algorithms.narrative import (
    CUSTOM, CUSTOM_HANDLE_POSITIONS, MAX_ENERGY, MIN_ENERGY, NARRATIVE_DESCRIPTIONS,
    NARRATIVE_NAMES, NARRATIVES, clamp_energy, custom_curve, sample_curve, score_set,
    set_progress,
)
from mixmate.algorithms.explain import (
    SetEvaluation, evaluate_set, limit_to_duration, replace_track, what_if,
)
from mixmate.algorithms.setlist import SetlistGenerator
from mixmate.models.track import Track
from mixmate.library_files import find_missing, match_moved_files
from mixmate.samples import is_sample, moved_sample_paths, sample_paths
from mixmate.search import matches_search, normalize_search_text
from mixmate.storage.database import Database, DatabaseClosed
from mixmate import __version__
from mixmate.system import UI_FONT
from mixmate.ui.scaling import logical_px
from mixmate.ui.dashboard import DashboardPage
from mixmate.ui.explain_window import ExplainWindow
from mixmate.ui.library_table import LibraryTable
from mixmate.ui.song_picker import SongPicker


AUDIO_EXTENSIONS = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg"}

THEMES = {
    "Dark": {"bg":"#111315","sidebar":"#171a1d","header":"#15181a","panel":"#171a1d","panel_alt":"#1d2123","input":"#252b2e","text":"#dfe5e1","muted":"#738079","accent":"#20d69b","accent_hover":"#17b983","accent_text":"#09130f","row":"#1b1f21","row_alt":"#171a1c","selected":"#204a3b","border":"#30373a","danger":"#ffb2b5","danger_bg":"#3a2224"},
    "Midnight": {"bg":"#090a14","sidebar":"#101322","header":"#0d1020","panel":"#14182a","panel_alt":"#1a2037","input":"#202744","text":"#edf2ff","muted":"#858daf","accent":"#7aa2ff","accent_hover":"#5f82d8","accent_text":"#080d20","row":"#161b30","row_alt":"#111628","selected":"#263b70","border":"#303957","danger":"#ff9db3","danger_bg":"#3c1d31"},
    "Neon": {"bg":"#07070a","sidebar":"#11101a","header":"#0d0b12","panel":"#171421","panel_alt":"#211b2d","input":"#2a2338","text":"#f6efff","muted":"#9c90ac","accent":"#d84cff","accent_hover":"#b832db","accent_text":"#14001a","row":"#21182b","row_alt":"#191322","selected":"#4a2461","border":"#3a2d48","danger":"#ff6e91","danger_bg":"#401724"},
    "Sunset": {"bg":"#17100f","sidebar":"#241714","header":"#1d1312","panel":"#2b1b18","panel_alt":"#38231f","input":"#46302a","text":"#fff5ef","muted":"#ba9b91","accent":"#ff9f68","accent_hover":"#df7d49","accent_text":"#261008","row":"#33201d","row_alt":"#291918","selected":"#70402f","border":"#50352e","danger":"#ffb0a6","danger_bg":"#542927"},
    "Arctic": {"bg":"#eaf1f4","sidebar":"#dfe9ed","header":"#f5f8f9","panel":"#f8fafb","panel_alt":"#e1eaef","input":"#ffffff","text":"#17313d","muted":"#607984","accent":"#167d98","accent_hover":"#11677f","accent_text":"#ffffff","row":"#f2f6f7","row_alt":"#e6eff2","selected":"#b9dde7","border":"#b9ccd4","danger":"#a93f4d","danger_bg":"#f1d8dc"},
    "Forest": {"bg":"#0a120d","sidebar":"#101b13","header":"#0d1710","panel":"#152318","panel_alt":"#1b3020","input":"#263a29","text":"#edf8ef","muted":"#8da697","accent":"#79d89b","accent_hover":"#58b978","accent_text":"#092014","row":"#19281d","row_alt":"#142118","selected":"#31563a","border":"#314738","danger":"#e6a58b","danger_bg":"#452a22"},
    "Lavender": {"bg":"#15121e","sidebar":"#1d1828","header":"#181421","panel":"#252036","panel_alt":"#302940","input":"#3a3450","text":"#f7f2ff","muted":"#aaa1bd","accent":"#b79cff","accent_hover":"#9878df","accent_text":"#21143b","row":"#2b2540","row_alt":"#221d33","selected":"#51437a","border":"#493f61","danger":"#f2a7bd","danger_bg":"#513244"},
}

# Colours that were hard-coded with the Dark palette in mind, and the theme role each one plays.
EXTRA_COLOR_ROLES = {
    "#f4f7f5": "text", "#dce2df": "text", "#adb5b2": "muted", "#9da8a3": "muted", "#66706c": "muted",
    "#858daf": "muted", "#6bd9b0": "accent", "#dfffe9": "accent", "#151819": "bg", "#1f1f21": "row",
    "#242a2d": "border", "#30363a": "border", "#53282c": "danger_bg",
}
# When one theme uses the same hex for two roles, which role a colour most likely plays
# depends on the attribute it sits in (text vs. surface vs. hover).
TEXT_ROLE_ORDER = ["text", "muted", "accent", "accent_text", "danger", "accent_hover"]
SURFACE_ROLE_ORDER = ["bg", "panel", "header", "panel_alt", "input", "row", "row_alt", "selected", "border",
                      "danger_bg", "accent", "accent_hover", "sidebar", "muted", "text", "accent_text", "danger"]
HOVER_ROLE_ORDER = ["accent_hover", "border", "danger_bg", *SURFACE_ROLE_ORDER]
THEMED_ATTRIBUTES = {
    "fg_color": SURFACE_ROLE_ORDER, "bg_color": SURFACE_ROLE_ORDER, "border_color": SURFACE_ROLE_ORDER,
    "button_color": ["accent", *SURFACE_ROLE_ORDER], "progress_color": ["accent", *SURFACE_ROLE_ORDER],
    "selected_color": ["accent", *SURFACE_ROLE_ORDER], "unselected_color": SURFACE_ROLE_ORDER,
    "hover_color": HOVER_ROLE_ORDER, "button_hover_color": HOVER_ROLE_ORDER,
    "unselected_hover_color": HOVER_ROLE_ORDER, "text_color": TEXT_ROLE_ORDER,
}


def tkinter_frame_configure(widget, **options) -> None:
    """Configure the plain Tk frame underneath a CustomTkinter widget (bypassing CTk's configure)."""
    Frame.configure(widget, **options)


def theme_role(color, old_theme: str, order: list[str]) -> Optional[str]:
    """The role ``color`` plays in ``old_theme`` (or in the original hard-coded Dark colours)."""
    if not isinstance(color, str) or not color.startswith("#"):
        return None
    color = color.lower()
    for palette in (THEMES.get(old_theme, THEMES["Dark"]), THEMES["Dark"]):
        for role in order:
            if palette.get(role, "").lower() == color:
                return role
    return EXTRA_COLOR_ROLES.get(color)


# Music Library table. The numeric columns have fixed widths; Title and Artist share
# whatever width is left (60/40), down to these minimums, below which the table scrolls sideways.
LIBRARY_FIXED_COLUMNS = {"bpm": 60, "key": 85, "camelot": 66, "energy": 60, "duration": 66}
LIBRARY_TITLE_MIN, LIBRARY_ARTIST_MIN = 150, 100
LIBRARY_COLUMN_PAD = 6          # each cell's padx=3 on both sides
LIBRARY_ROW_MARGIN = 12         # row padx=4 on both sides, plus a little slack


def library_column_widths(available: float) -> tuple[int, int, int]:
    """(title width, artist width, whole table width) for a table area ``available`` units wide."""
    fixed = sum(LIBRARY_FIXED_COLUMNS.values()) + LIBRARY_COLUMN_PAD * (len(LIBRARY_FIXED_COLUMNS) + 2) + LIBRARY_ROW_MARGIN
    flexible = max(LIBRARY_TITLE_MIN + LIBRARY_ARTIST_MIN, int(available) - fixed)
    title = max(LIBRARY_TITLE_MIN, round(flexible * 0.6))
    artist = max(LIBRARY_ARTIST_MIN, flexible - title)
    return title, artist, fixed + title + artist


MISSING_HINT = "This song's file can't be found. Use Locate Folder… above the list to find it."

# Fixed widths of the Set Builder table columns (TRACK takes the remaining space).
SETLIST_COLUMNS = {"number": 34, "why": 54, "tempo": 80, "key": 48, "energy": 70, "match": 54}

CAMELOT_SECTION_COLORS = {
    1: "#ef4444",   2: "#f97316",   3: "#f59e0b",   4: "#eab308",
    5: "#84cc16",   6: "#22c55e",   7: "#10b981",   8: "#14b8a6",
    9: "#06b6d4",  10: "#3b82f6", 11: "#6366f1",  12: "#a855f7",
}


class Tooltip:
    """Small hover popup for a widget. Appears after a short delay, hides on leave."""

    DELAY_MS = 350

    def __init__(self, widget, app: "MixMateApp", text: str) -> None:
        """Attach a tooltip to ``widget``: show ``text`` when the mouse rests on it, hide it on leave or click."""
        self.widget = widget
        self.app = app
        self.text = text
        self._window = None
        self._job = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, event=None) -> None:
        """Mouse entered the widget: start the short delay before showing the tooltip."""
        self._cancel()
        self._job = self.widget.after(self.DELAY_MS, self._show)

    def _cancel(self) -> None:
        """Cancel a tooltip that was scheduled but hasn't appeared yet."""
        if self._job is not None:
            self.widget.after_cancel(self._job)
            self._job = None

    def _show(self) -> None:
        """Create the tooltip popup just below the widget.

        It is a borderless, always-on-top window (overrideredirect removes the
        title bar) coloured with the current theme.
        """
        self._job = None
        if self._window is not None or not self.widget.winfo_exists():
            return
        colors = THEMES.get(getattr(self.app, "current_theme", "Dark"), THEMES["Dark"])
        window = ctk.CTkToplevel(self.widget)
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        window.configure(fg_color=colors["border"])
        ctk.CTkLabel(window, text=self.text, justify="left", wraplength=280, fg_color=colors["panel_alt"],
                     text_color=colors["text"], font=(UI_FONT, 11), corner_radius=6
                     ).pack(padx=1, pady=1, ipadx=10, ipady=8)
        x = self.widget.winfo_rootx()
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        window.geometry(f"+{x}+{y}")
        self._window = window

    def _hide(self, event=None) -> None:
        """Remove the tooltip (and any pending one) when the mouse leaves or clicks."""
        self._cancel()
        if self._window is not None:
            self._window.destroy()
            self._window = None


@dataclass
class SetContext:
    """Everything needed to explain, compare and edit the generated set."""
    tracks: list[Track]
    pool: list[Track]
    algorithm: str
    length: int
    beam_width: int
    curve: list
    target_seconds: Optional[float]
    narrative_name: str
    evaluations: dict[str, SetEvaluation]
    history: list[list[Track]] = field(default_factory=list)
    _cache: dict = field(default_factory=dict)

    def current_eval(self) -> SetEvaluation:
        """Evaluation of the set as it is now (including manual edits), cached by the set's song ids.

        The explanation window asks for this many times while drawing, so caching
        avoids re-scoring the same set repeatedly.
        """
        key = tuple(track.id for track in self.tracks)
        if key not in self._cache:
            self._cache[key] = evaluate_set(self.tracks, narrative_curve=self.curve,
                                            target_duration_seconds=self.target_seconds)
        return self._cache[key]


class MixMateApp(ctk.CTk):
    """The main MixMate window: sidebar navigation plus five pages.

    Pages: Music Library (import, browse, analyse, play), Dashboard (library
    statistics), Set Builder (generate, explain and edit sets), Transition Analyzer
    (how to mix two songs) and Settings (theme, beam width, clear library).

    Threading model: slow work (importing, audio analysis, structure analysis,
    What-if) runs on background threads. Tk widgets may only be touched from the
    main thread, so workers put messages such as ("status", text) or ("refresh",
    None) on ``ui_queue``, and _poll_ui_queue applies them on the main thread
    every 100 ms.
    """
    def __init__(self) -> None:
        """Create the window, open the database, build every page and start background housekeeping.

        On launch the library is loaded from SQLite (empty on first launch or after
        Clear Library), the ui_queue poller starts, and songs analysed by an older
        analyzer version are re-analysed in the background half a second later.
        """
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("MixMate — DJ Set Planner")
        self._set_window_icon()
        self.geometry("1180x760")
        self.minsize(920, 620)

        self.database = Database()
        self.ui_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.analyzer = AudioAnalyzer()
        self.setlist_generator = SetlistGenerator()
        self.library: list[Track] = []
        self.generated_setlist: list[Track] = []
        self.beam_width = 20
        self.set_context: Optional[SetContext] = None
        self.explain_window: Optional[ExplainWindow] = None
        # Song-structure analysis runs on one background worker; results are cached in
        # memory and in the database so each song is analyzed once.
        self._structures: dict[str, StructureAnalysis] = {}
        self._structure_jobs: queue.Queue[tuple[str, int]] = queue.Queue()
        self._structure_pending: set[str] = set()
        self._structure_worker: Optional[threading.Thread] = None

        if pygame is not None:
            try:
                pygame.mixer.init()
            except Exception:
                pass

        self.current_theme = "Dark"
        self.active_page = "Music Library"

        self._build_layout()
        self._apply_appearance(self.current_theme)
        # Every import is saved to the database immediately and Clear Library
        # deletes it, so whatever is stored is exactly what to show.
        # The packaged app carries the samples inside itself: if it moved since the
        # samples were saved, point them at this copy's files before anything is shown.
        moved = moved_sample_paths([track.path for track in self.database.get_all_tracks()])
        if moved:
            self.database.relocate_tracks(moved)
        self.refresh_library()
        # A fresh install (or a launch after Clear Library) gets the bundled sample
        # songs so there is something to explore; importing real music removes them.
        if self.database.count_tracks() == 0 and sample_paths():
            self.process_paths(sample_paths(), samples=True)
        # Background imports/analysis report progress and request table
        # refreshes through ui_queue; without this poller the UI never updates.
        self._poll_ui_queue()
        # Tracks saved by an older analyzer (e.g. the old danceability formula) are
        # upgraded automatically in the background, so the user never sees stale scores.
        self.after(500, lambda: self.reanalyze_library(only_outdated=True))

        self._resize_job = None
        self.bind("<Configure>", self._on_app_resized, add="+")


    def _build_layout(self) -> None:
        """Build the window skeleton: the sidebar with navigation buttons, the page header and one frame per page.

        Each page's contents are built by its own _build_* method; show_page decides
        which page frame is visible.
        """
        self.configure(fg_color="#111315")
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        sidebar = ctk.CTkFrame(self, width=220, fg_color="#171a1d", corner_radius=0)
        self.sidebar = sidebar
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)
        sidebar.grid_rowconfigure(7, weight=1)

        brand = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=20, pady=(24, 30))
        ctk.CTkLabel(brand, text="MIXMATE", font=(UI_FONT, 20, "bold"), text_color="#dfffe9").pack(anchor="w")
        ctk.CTkLabel(brand, text="DJ WORKSPACE", font=(UI_FONT, 9, "bold"), text_color="#6bd9b0").pack(anchor="w", pady=(2, 0))

        nav_items = [
            ("Music Library", "♫"),
            ("Dashboard", "◔"),
            ("Set Builder", "▦"),
            ("Transition Analyzer", "⇄"),
            ("Settings", "⚙"),
        ]
        self.nav_buttons: dict[str, ctk.CTkButton] = {}
        for row, (name, icon) in enumerate(nav_items, start=1):
            button = ctk.CTkButton(
                sidebar,
                text=f"  {icon}   {name}",
                height=48,
                corner_radius=10,
                fg_color="transparent",
                hover_color="#242a2d",
                text_color="#adb5b2",
                anchor="w",
                font=(UI_FONT, 13, "bold"),
                command=lambda page=name: self.show_page(page),
            )
            button.grid(row=row, column=0, sticky="ew", padx=10, pady=3)
            self.nav_buttons[name] = button

        self.sidebar_footer = ctk.CTkLabel(sidebar, text=f"MIXMATE {__version__}", font=(UI_FONT, 9, "bold"),
                                           text_color="#66706c", justify="left", anchor="w")
        self.sidebar_footer.grid(row=8, column=0, sticky="sw", padx=20, pady=(0, 8))
        ctk.CTkFrame(sidebar, height=1, fg_color="#30363a").grid(row=9, column=0, sticky="ew", padx=20, pady=(0, 14))

        self.content = ctk.CTkFrame(self, fg_color="#111315", corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(1, weight=1)

        self.page_header = ctk.CTkFrame(self.content, height=82, fg_color="#15181a", corner_radius=0)
        self.page_header.grid(row=0, column=0, sticky="ew")
        self.page_header.grid_propagate(False)
        self.page_title = ctk.CTkLabel(self.page_header, text="Music Library", font=(UI_FONT, 24, "bold"), text_color="#f4f7f5")
        self.page_title.grid(row=0, column=0, sticky="w", padx=28, pady=(18, 0))
        self.library_status = ctk.CTkLabel(self.page_header, text="0 tracks", font=(UI_FONT, 12), text_color="#738079")
        self.library_status.grid(row=0, column=1, sticky="e", padx=28, pady=(18, 0))
        self.page_header.grid_columnconfigure(0, weight=1)

        self.pages: dict[str, ctk.CTkFrame] = {}
        self.pages["Music Library"] = ctk.CTkFrame(self.content, fg_color="#111315", corner_radius=0)
        self.pages["Dashboard"] = ctk.CTkFrame(self.content, fg_color="#111315", corner_radius=0)
        self.pages["Set Builder"] = ctk.CTkFrame(self.content, fg_color="#111315", corner_radius=0)
        self.pages["Transition Analyzer"] = ctk.CTkFrame(self.content, fg_color="#111315", corner_radius=0)
        self.pages["Settings"] = ctk.CTkFrame(self.content, fg_color="#111315", corner_radius=0)

        self._build_library_tab(self.pages["Music Library"])
        self.dashboard = DashboardPage(self, self.pages["Dashboard"])
        self._build_planner_tab(self.pages["Set Builder"])
        self._build_transition_tab(self.pages["Transition Analyzer"])
        self._build_settings_tab(self.pages["Settings"])

        self.show_page("Music Library")

    def show_page(self, page: str) -> None:
        """Show one page and hide the others, update the header title and highlight the active sidebar button."""
        self.active_page = page
        for name, frame in self.pages.items():
            if name == page:
                frame.grid(row=1, column=0, sticky="nsew", padx=18, pady=(14, 18))
            else:
                frame.grid_forget()

        self.page_title.configure(text="Music Intelligence Dashboard" if page == "Dashboard" else page)
        # The header status belongs to the page: the library count on Music Library, nothing
        # elsewhere. Progress from a running import or analysis stays visible on every page.
        if not self._job_running():
            self.library_status.configure(
                text=getattr(self, "_library_count_text", "") if page == "Music Library" else "")
        if page == "Dashboard" and hasattr(self, "dashboard"):
            self.dashboard.on_show()
        colors = self.theme_colors()
        for name, button in self.nav_buttons.items():
            if name == page:
                button.configure(fg_color=colors["accent"], text_color=colors["accent_text"])
            else:
                button.configure(fg_color="transparent", text_color=colors["text"])

    def _job_running(self) -> bool:
        """True while a background import or analysis is reporting progress."""
        progress = getattr(self, "analysis_progress", None)
        return progress is not None and 0 < progress.get() < 1

    def _set_window_icon(self) -> None:
        """Show the MixMate icon on the window, taskbar (Windows/Linux) and Dock (macOS) instead of Tk's."""
        assets = Path(__file__).resolve().parent.parent / "assets"
        try:
            # Kept on self: Tk shows nothing if the image is garbage-collected.
            self._icon_image = PhotoImage(file=str(assets / "icon_256.png"))
            self.iconphoto(True, self._icon_image)
            if sys.platform.startswith("win"):
                # The .ico has the simplified small sizes, so the title bar and taskbar stay crisp.
                # (Calling iconbitmap also stops CustomTkinter putting its own icon there.)
                self.iconbitmap(str(assets / "icon.ico"))
        except Exception:
            pass   # a missing icon must never stop the app from opening

    def _build_library_tab(self, tab) -> None:
        """Build the Music Library page.

        A toolbar (Import Files, Import Folder, Analyze, Play, Delete and a progress
        bar), a filter bar (search, BPM range, key), and a resizable split view: the
        song table on the left (sortable column headers, vertical and horizontal
        scrolling) and the selected song's details on the right.
        """
        tab.grid_columnconfigure(0, weight=3)
        tab.grid_columnconfigure(1, weight=1)
        tab.grid_rowconfigure(0, weight=0)
        tab.grid_rowconfigure(1, weight=0)
        tab.grid_rowconfigure(2, weight=0)     # missing-files banner (hidden when nothing is missing)
        tab.grid_rowconfigure(3, weight=1)

        toolbar = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        toolbar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))

        ctk.CTkButton(toolbar, text="＋ Import Files", command=self.import_files, width=150, height=38, corner_radius=8,
                      fg_color="#20d69b", hover_color="#17b983", text_color="#09130f", font=(UI_FONT, 12, "bold")).grid(row=0, column=0, padx=(10, 5), pady=10)
        ctk.CTkButton(toolbar, text="Import Folder", command=self.import_folder, width=140, height=38, corner_radius=8,
                      fg_color="#252b2e", hover_color="#30373a", text_color="#dce2df").grid(row=0, column=1, padx=5, pady=10)
        ctk.CTkButton(toolbar, text="Analyze", command=self.analyze_selected, width=110, height=38, corner_radius=8,
                      fg_color="#252b2e", hover_color="#30373a", text_color="#dce2df").grid(row=0, column=2, padx=5, pady=10)
        ctk.CTkButton(toolbar, text="▶  Play", command=self.toggle_playback, width=100, height=38, corner_radius=8,
                      fg_color="#252b2e", hover_color="#30373a", text_color="#dce2df").grid(row=0, column=3, padx=5, pady=10)
        ctk.CTkButton(toolbar, text="Delete", command=self.delete_selected, width=90, height=38, corner_radius=8,
                      fg_color="#3a2224", hover_color="#53282c", text_color="#ffb2b5").grid(row=0, column=4, padx=(5, 10), pady=10)

        # A thin bar across the bottom of the toolbar, so it is never squeezed out by the buttons.
        toolbar.grid_columnconfigure(5, weight=1)
        self.analysis_progress = ctk.CTkProgressBar(toolbar, height=4, progress_color="#20d69b")
        self.analysis_progress.set(0)
        self.analysis_progress.grid(row=1, column=0, columnspan=6, sticky="ew", padx=12, pady=(0, 8))

        filters = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=10)
        filters.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 8))

        ctk.CTkLabel(filters, text="SEARCH", font=(UI_FONT, 9, "bold"), text_color="#738079").grid(row=0, column=0, padx=(12, 5), pady=(7, 2), sticky="w")
        self.library_search = ctk.CTkEntry(filters, width=260, height=34, placeholder_text="Title, artist, album...", fg_color="#252b2e", border_width=0)
        self.library_search.grid(row=1, column=0, padx=(12, 5), pady=(0, 9), sticky="w")
        self.library_search.bind("<KeyRelease>", self._schedule_library_refresh)

        ctk.CTkLabel(filters, text="BPM", font=(UI_FONT, 9, "bold"), text_color="#738079").grid(row=0, column=1, padx=5, pady=(7, 2), sticky="w")
        self.bpm_filter = ctk.CTkOptionMenu(filters, values=["All BPM", "< 100", "100–120", "120–140", "140+"], width=110, command=lambda value: self.refresh_library())
        self.bpm_filter.grid(row=1, column=1, padx=5, pady=(0, 9))

        ctk.CTkLabel(filters, text="KEY", font=(UI_FONT, 9, "bold"), text_color="#738079").grid(row=0, column=2, padx=5, pady=(7, 2), sticky="w")
        self.key_filter = ctk.CTkOptionMenu(filters, values=["All Keys"], width=120, command=lambda value: self.refresh_library())
        self.key_filter.grid(row=1, column=2, padx=5, pady=(0, 9))

        ctk.CTkButton(filters, text="Clear", width=70, height=34, fg_color="#252b2e", hover_color="#30373a", command=self._clear_library_filters).grid(row=1, column=3, padx=(5, 12), pady=(0, 9), sticky="e")

        self.library_split = PanedWindow(
            tab, orient="horizontal", sashwidth=9, sashrelief="flat",
            bg="#111315", opaqueresize=True,   # panes follow the sash live while dragging
        )
        self._build_missing_banner(tab)
        self.library_split.grid(row=3, column=0, columnspan=2, sticky="nsew")

        library_pane = ctk.CTkFrame(self.library_split, fg_color="#111315", corner_radius=0)
        library_pane.grid_rowconfigure(1, weight=1)
        library_pane.grid_rowconfigure(2, weight=0)
        library_pane.grid_columnconfigure(0, weight=1)

        self._library_columns = library_column_widths(0)   # replaced once the table has a real width
        # Drawn on a canvas, only the rows on screen, so thousands of songs stay fast.
        self.library_table = LibraryTable(library_pane, self, on_select=self._on_library_selection,
                                          on_sort=self._sort_library, camelot_colors=CAMELOT_SECTION_COLORS,
                                          on_delete=self.delete_selected)
        self.library_table.frame.grid(row=0, column=0, rowspan=3, sticky="nsew")

        detail_pane = ctk.CTkFrame(self.library_split, fg_color="#171a1d", corner_radius=12)
        detail_pane.grid_columnconfigure(0, weight=1)
        detail_pane.grid_rowconfigure(5, weight=1)

        ctk.CTkLabel(detail_pane, text="TRACK DETAILS", font=(UI_FONT, 10, "bold"), text_color="#738079").pack(anchor="w", padx=16, pady=(16, 8))
        self.detail_title = ctk.CTkLabel(detail_pane, text="No track selected", font=(UI_FONT, 17, "bold"), text_color="#dfe5e1", wraplength=220,
                                         justify="left", anchor="w")
        self.detail_title.pack(anchor="w", padx=16, pady=(8, 2))
        self.detail_artist = ctk.CTkLabel(detail_pane, text="Select a song from the library", text_color="#738079", wraplength=220,
                                          justify="left", anchor="w")
        self.detail_artist.pack(anchor="w", padx=16, pady=(0, 14))
        self.detail_info = ctk.CTkLabel(detail_pane, text="", justify="left", text_color="#adb5b2", wraplength=220)
        self.detail_info.pack(anchor="nw", padx=16, pady=4)

        # Re-wrap the details text to the pane's width as it changes (including while the sash is dragged).
        self.detail_card = detail_pane
        detail_pane.bind("<Configure>", self._wrap_detail_text, add="+")

        # The table scrolls sideways, so the list pane can shrink enough for the minimum window size.
        self.library_split.add(library_pane, stretch="always", minsize=420)
        self.library_split.add(detail_pane, stretch="never", minsize=220)
        self.after_idle(lambda: self.library_split.sash_place(0, 820, 0))
        # Re-fit the table's columns when the divider is let go (live dragging only moves the panes).
        self.library_split.bind("<ButtonRelease-1>", lambda event: self.after_idle(self._fit_library_columns), add="+")
        self.after(300, self._fit_library_columns)

        self.library_sort_key = "artist"
        self.library_sort_reverse = False

    def _build_planner_tab(self, tab) -> None:
        """Build the Set Builder page.

        1. Controls: start track, set size (songs or minutes), algorithm, narrative,
           Generate and Export M3U.
        2. The energy-narrative card: a chart of the target curve vs. the set's
           energies (draggable points for a Custom curve) and the progression score.
        3. A summary bar: set quality, edit status, Undo, Explain set, Greedy vs Beam
           and Hide/Show chart.
        4. The set table header (with a tooltip on ENERGY / TARGET) and the scrolling list of songs.
        """
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(4, weight=1)

        # Two compact rows so every control (including Generate/Export) stays inside the
        # window at the minimum width.
        controls = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        controls.grid(row=0, column=0, sticky="ew", pady=(0, 10))

        ctk.CTkLabel(controls, text="START TRACK", font=(UI_FONT, 10, "bold"), text_color="#738079").grid(row=0, column=0, padx=(12, 8), pady=(8, 2), sticky="w")
        self.start_track = SongPicker(controls, self.theme_colors, title="Start track", values=["Auto select"], width=200, height=32, fg_color="#252b2e", button_color="#20d69b", button_hover_color="#17b983")
        self.start_track.grid(row=1, column=0, padx=(12, 8), pady=(0, 6), sticky="w")

        ctk.CTkLabel(controls, text="SET SIZE", font=(UI_FONT, 10, "bold"), text_color="#738079").grid(row=0, column=1, padx=8, pady=(8, 2), sticky="w")
        self.set_size_mode = ctk.CTkSegmentedButton(
            controls, values=["Songs", "Minutes"], command=self._change_set_size_mode,
            width=150, height=32, selected_color="#20d69b", unselected_color="#252b2e",
            unselected_hover_color="#30373a",
        )
        self.set_size_mode.set("Songs")
        self.set_size_mode.grid(row=1, column=1, padx=8, pady=(0, 6), sticky="w")

        size_inputs = ctk.CTkFrame(controls, fg_color="transparent")
        size_inputs.grid(row=1, column=2, columnspan=2, padx=8, pady=(0, 6), sticky="w")
        self.set_length = ctk.CTkEntry(size_inputs, width=56, height=32, fg_color="#252b2e", border_width=0,
                                       placeholder_text="songs")
        self.set_length.insert(0, "10")
        self.set_length.pack(side="left")
        ctk.CTkLabel(size_inputs, text="songs", text_color="#738079").pack(side="left", padx=(4, 10))
        self.target_minutes = ctk.CTkEntry(size_inputs, width=52, height=32, fg_color="#252b2e", border_width=0)
        self.target_minutes.insert(0, "60")
        self.target_minutes.configure(state="disabled")
        self.target_minutes.pack(side="left")
        ctk.CTkLabel(size_inputs, text="min", text_color="#738079").pack(side="left", padx=(4, 0))

        ctk.CTkLabel(controls, text="ALGORITHM", font=(UI_FONT, 10, "bold"), text_color="#738079").grid(row=2, column=0, padx=(12, 8), pady=(2, 2), sticky="w")
        self.set_algorithm = ctk.CTkOptionMenu(controls, values=["Greedy Search", "Beam Search"], width=200, height=32,
                                               fg_color="#252b2e", button_color="#20d69b", button_hover_color="#17b983")
        self.set_algorithm.set("Beam Search")
        self.set_algorithm.grid(row=3, column=0, padx=(12, 8), pady=(0, 10), sticky="w")

        ctk.CTkLabel(controls, text="SET NARRATIVE", font=(UI_FONT, 10, "bold"), text_color="#738079").grid(row=2, column=1, padx=8, pady=(2, 2), sticky="w")
        self.narrative_menu = ctk.CTkOptionMenu(controls, values=NARRATIVE_NAMES, width=150, height=32,
                                                command=self._on_narrative_changed,
                                                fg_color="#252b2e", button_color="#20d69b", button_hover_color="#17b983")
        self.narrative_menu.set("Peak-Time")
        self.narrative_menu.grid(row=3, column=1, padx=8, pady=(0, 10), sticky="w")
        self._last_narrative = "Peak-Time"
        self.custom_curve_energies = sample_curve(NARRATIVES["Peak-Time"], CUSTOM_HANDLE_POSITIONS)

        actions = ctk.CTkFrame(controls, fg_color="transparent")
        actions.grid(row=3, column=2, columnspan=2, padx=8, pady=(0, 10), sticky="w")
        self.generate_button = ctk.CTkButton(
            actions, text="◆ Generate Set", command=self.generate_setlist, width=134, height=32, corner_radius=8,
            fg_color="#20d69b", hover_color="#17b983", text_color="#09130f", font=(UI_FONT, 12, "bold"))
        self.generate_button.pack(side="left", padx=(0, 8))
        ctk.CTkButton(actions, text="Export M3U", command=self.export_m3u, width=100, height=32, corner_radius=8,
                      fg_color="#252b2e", hover_color="#30373a", text_color="#dce2df").pack(side="left")

        # Energy narrative chart: target curve vs. the generated set, plus its score.
        narrative_card = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        narrative_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.narrative_card = narrative_card
        self._chart_user_choice: Optional[bool] = None   # None = automatic (by window height)
        narrative_card.grid_columnconfigure(0, weight=1)
        self.energy_chart = Canvas(narrative_card, height=130, highlightthickness=0, bd=0, bg="#171a1d")
        self.energy_chart.grid(row=0, column=0, sticky="ew", padx=(12, 6), pady=10)
        self.energy_chart.bind("<Configure>", lambda event: self.draw_energy_chart())
        self.energy_chart.bind("<Button-1>", self._on_energy_chart_press)
        self.energy_chart.bind("<B1-Motion>", self._on_energy_chart_drag)
        self.energy_chart.bind("<ButtonRelease-1>", self._on_energy_chart_release)
        self._dragging_handle: Optional[int] = None

        score_panel = ctk.CTkFrame(narrative_card, fg_color="transparent", width=210)
        score_panel.grid(row=0, column=1, sticky="ns", padx=(6, 14), pady=10)
        ctk.CTkLabel(score_panel, text="ENERGY PROGRESSION", font=(UI_FONT, 10, "bold"),
                     text_color="#738079").pack(anchor="w")
        self.progression_score_label = ctk.CTkLabel(score_panel, text="—", font=(UI_FONT, 28, "bold"),
                                                    text_color="#20d69b")
        self.progression_score_label.pack(anchor="w")
        self.progression_detail_label = ctk.CTkLabel(score_panel, text="Generate a set to score it", wraplength=200,
                                                     justify="left", text_color="#738079", font=(UI_FONT, 11))
        self.progression_detail_label.pack(anchor="w", pady=(0, 6))
        self.narrative_description = ctk.CTkLabel(score_panel, text=NARRATIVE_DESCRIPTIONS["Peak-Time"], wraplength=200,
                                                  justify="left", text_color="#dfe5e1", font=(UI_FONT, 11))
        self.narrative_description.pack(anchor="w")

        # Set summary bar: quality, explanation buttons, and manual-edit status.
        summary_bar = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=10)
        summary_bar.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        summary_bar.grid_columnconfigure(1, weight=1)
        self.set_quality_label = ctk.CTkLabel(summary_bar, text="", anchor="w",
                                              text_color="#dfe5e1", font=(UI_FONT, 12, "bold"))
        self.set_quality_label.grid(row=0, column=0, padx=(14, 10), pady=8, sticky="w")
        self.edit_banner = ctk.CTkLabel(summary_bar, text="", anchor="w", font=(UI_FONT, 11, "bold"))
        self.edit_banner.grid(row=0, column=1, padx=4, pady=8, sticky="w")
        self.undo_edit_button = ctk.CTkButton(summary_bar, text="Undo edit", width=86, height=28,
                                              fg_color="#252b2e", hover_color="#30373a", command=self.undo_set_edit)
        self.undo_edit_button.grid(row=0, column=2, padx=4, pady=8)
        self.undo_edit_button.grid_remove()
        self.explain_set_button = ctk.CTkButton(summary_bar, text="Explain set", width=96, height=28,
                                                command=lambda: self.open_set_explanation("Whole set"),
                                                fg_color="#252b2e", hover_color="#30373a", state="disabled")
        self.explain_set_button.grid(row=0, column=3, padx=4, pady=8)
        ctk.CTkButton(summary_bar, text="Greedy vs Beam", width=120, height=28, fg_color="#252b2e",
                      hover_color="#30373a",
                      command=lambda: self.open_set_explanation("Greedy vs Beam")).grid(row=0, column=4, padx=4, pady=8)
        self.chart_toggle = ctk.CTkButton(summary_bar, text="Hide chart", width=90, height=28, fg_color="#252b2e",
                                          hover_color="#30373a", command=self._toggle_chart)
        self.chart_toggle.grid(row=0, column=5, padx=(4, 12), pady=8)

        header = ctk.CTkFrame(tab, fg_color="#1d2123", corner_radius=8, height=38)
        header.grid(row=3, column=0, sticky="ew", pady=(0, 4))
        header.grid_propagate(False)
        self.setlist_header_labels = {}
        for text, index, width in [("#", 0, SETLIST_COLUMNS["number"]), ("", 1, SETLIST_COLUMNS["why"]),
                                   ("TRACK", 2, 300), ("TEMPO", 3, SETLIST_COLUMNS["tempo"]),
                                   ("KEY", 4, SETLIST_COLUMNS["key"]), ("ENERGY /\nTARGET ⓘ", 5, SETLIST_COLUMNS["energy"]),
                                   ("MATCH", 6, SETLIST_COLUMNS["match"])]:
            label = ctk.CTkLabel(header, text=text, width=width, anchor="w" if index == 2 else "center",
                                 font=(UI_FONT, 10, "bold"), text_color="#738079")
            label.grid(row=0, column=index, padx=4, pady=2)
            self.setlist_header_labels[index] = label
            if index == 5:
                Tooltip(label, self, (
                    "Energy / Target\n"
                    "Left: the song's energy, 1–10 (55% loudness, 30% rhythmic "
                    "activity, 15% brightness).\n"
                    "Right: the energy your set narrative wants at this point in the set.\n"
                    "The closer the two numbers, the better the song fits the curve."
                ))

        self.setlist_frame = ctk.CTkScrollableFrame(tab, fg_color="#151819", corner_radius=10)
        self.setlist_frame.grid(row=4, column=0, sticky="nsew")
        self._setlist_target_duration: Optional[float] = None

    def _build_transition_tab(self, outer) -> None:
        """Build the Transition Analyzer page (scrollable).

        Outgoing/incoming song pickers, a details card for each song, a
        danceability help tooltip, the compatibility panel (score, key/tempo/energy
        lines and the Camelot wheel), the predicted-structure timeline and the
        transition plan.
        """
        # The analyzer has grown past one screen, so its content scrolls.
        outer.grid_columnconfigure(0, weight=1)
        outer.grid_rowconfigure(0, weight=1)
        tab = ctk.CTkScrollableFrame(outer, fg_color="transparent", corner_radius=0)
        tab.grid(row=0, column=0, sticky="nsew")
        self.transition_scroll = tab
        tab.grid_columnconfigure((0, 1), weight=1)

        selectors = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        selectors.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        # Equal side columns, filled by the two song boxes, keep the arrow exactly between them.
        selectors.grid_columnconfigure((0, 2), weight=1, uniform="track")

        ctk.CTkLabel(selectors, text="TRANSITION ANALYZER", font=(UI_FONT, 11, "bold"), text_color="#738079").grid(row=0, column=0, columnspan=3, padx=16, pady=(12, 8), sticky="w")

        names = [track.display_name for track in self.library]
        menu_values = names or ["Import tracks first"]

        ctk.CTkLabel(selectors, text="OUTGOING TRACK", font=(UI_FONT, 9, "bold"), text_color="#738079").grid(row=1, column=0, padx=(16, 8), sticky="w")
        self.outgoing_menu = SongPicker(selectors, self.theme_colors, title="Outgoing track", values=menu_values, width=260, height=40, fg_color="#252b2e",
                                               button_color="#20d69b", button_hover_color="#17b983",
                                               command=self._select_outgoing_track)
        self.outgoing_menu.grid(row=2, column=0, padx=(16, 8), pady=(4, 14), sticky="ew")

        ctk.CTkLabel(selectors, text="TRANSITION", font=(UI_FONT, 9, "bold"), text_color="#738079").grid(row=1, column=1, padx=8)
        ctk.CTkLabel(selectors, text="→", font=(UI_FONT, 26, "bold"), text_color="#20d69b").grid(row=2, column=1, padx=8, pady=(4, 14))

        ctk.CTkLabel(selectors, text="INCOMING TRACK", font=(UI_FONT, 9, "bold"), text_color="#738079").grid(row=1, column=2, padx=(8, 16), sticky="w")
        self.incoming_menu = SongPicker(selectors, self.theme_colors, title="Incoming track", values=menu_values, width=260, height=40, fg_color="#252b2e",
                                               button_color="#20d69b", button_hover_color="#17b983",
                                               command=self._select_incoming_track)
        self.incoming_menu.grid(row=2, column=2, padx=(8, 16), pady=(4, 14), sticky="ew")

        self.outgoing_card = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        self.outgoing_card.grid(row=1, column=0, sticky="nsew", padx=(0, 5), pady=(0, 8))
        ctk.CTkLabel(self.outgoing_card, text="OUTGOING", font=(UI_FONT, 10, "bold"), text_color="#738079").pack(anchor="w", padx=18, pady=(14, 8))
        self.outgoing_title = ctk.CTkLabel(self.outgoing_card, text="—", font=(UI_FONT, 18, "bold"), text_color="#dfe5e1", wraplength=300,
                                           justify="left", anchor="w")   # long names wrap left-aligned
        self.outgoing_title.pack(anchor="w", padx=18, pady=(4, 8))
        self.outgoing_details = ctk.CTkLabel(self.outgoing_card, text="Select a track", justify="left", anchor="nw", font=(UI_FONT, 11), text_color="#adb5b2", wraplength=300)
        self.outgoing_details.pack(anchor="w", padx=18, pady=(2, 14), fill="x")
        self.outgoing_card.bind("<Configure>", lambda event: self._fit_transition_card_text(self.outgoing_card,
                                                                                         self.outgoing_title,
                                                                                         self.outgoing_details))

        self.incoming_card = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        self.incoming_card.grid(row=1, column=1, sticky="nsew", padx=(5, 0), pady=(0, 8))
        ctk.CTkLabel(self.incoming_card, text="INCOMING", font=(UI_FONT, 10, "bold"), text_color="#738079").pack(anchor="w", padx=18, pady=(14, 8))
        self.incoming_title = ctk.CTkLabel(self.incoming_card, text="—", font=(UI_FONT, 18, "bold"), text_color="#dfe5e1", wraplength=300,
                                           justify="left", anchor="w")   # long names wrap left-aligned
        self.incoming_title.pack(anchor="w", padx=18, pady=(4, 8))
        self.incoming_details = ctk.CTkLabel(self.incoming_card, text="Select a track", justify="left", anchor="nw", font=(UI_FONT, 11), text_color="#adb5b2", wraplength=300)
        self.incoming_details.pack(anchor="w", padx=18, pady=(2, 14), fill="x")
        self.incoming_card.bind("<Configure>", lambda event: self._fit_transition_card_text(self.incoming_card,
                                                                                         self.incoming_title,
                                                                                         self.incoming_details))

        self.danceability_help = ctk.CTkLabel(tab, text="What is danceability? ⓘ", font=(UI_FONT, 11, "underline"),
                                              text_color="#738079", cursor="question_arrow")
        self.danceability_help.grid(row=2, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 6))
        Tooltip(self.danceability_help, self, (
            "Danceability (0–100%)\n"
            "An estimate of how easy a song is to dance to.\n"
            "• 50% groove: how strongly the drums repeat the same pattern every beat.\n"
            "• 30% bass: how much of the sound is kick drum and bass (below 150 Hz).\n"
            "• 20% tempo: full marks from 95–135 BPM, less for much slower or faster songs."
        ))

        self.transition_summary = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        self.transition_summary.grid(row=3, column=0, columnspan=2, sticky="nsew")

        # Layout: text on the left (score, three match lines, recommendation underneath),
        # Camelot wheel on the right spanning the full panel height so it can stay round
        # and large instead of being squeezed into a short strip.
        ctk.CTkLabel(self.transition_summary, text="COMPATIBILITY", font=(UI_FONT, 10, "bold"), text_color="#738079").grid(row=0, column=0, columnspan=2, padx=18, pady=(14, 4), sticky="w")
        self.transition_score = ctk.CTkLabel(self.transition_summary, text="—", font=(UI_FONT, 40, "bold"), text_color="#20d69b", width=110, anchor="w")
        self.transition_score.grid(row=1, column=0, rowspan=3, padx=(18, 12), pady=(0, 8), sticky="nw")

        self.key_match_label = ctk.CTkLabel(self.transition_summary, text="Key match: —", font=(UI_FONT, 13, "bold"), text_color="#dfe5e1", justify="left", anchor="w", wraplength=260)
        self.key_match_label.grid(row=1, column=1, padx=(0, 12), pady=(6, 3), sticky="w")
        self.bpm_match_label = ctk.CTkLabel(self.transition_summary, text="Tempo match: —", font=(UI_FONT, 13, "bold"), text_color="#dfe5e1", justify="left", anchor="w", wraplength=260)
        self.bpm_match_label.grid(row=2, column=1, padx=(0, 12), pady=3, sticky="w")
        self.energy_match_label = ctk.CTkLabel(self.transition_summary, text="Energy flow: —", font=(UI_FONT, 13, "bold"), text_color="#dfe5e1", justify="left", anchor="w", wraplength=260)
        self.energy_match_label.grid(row=3, column=1, padx=(0, 12), pady=(3, 8), sticky="w")

        self.transition_recommendation = ctk.CTkLabel(self.transition_summary, text="Select two tracks to calculate a transition estimate.", justify="left", anchor="nw", wraplength=360, font=(UI_FONT, 12), text_color="#adb5b2")
        self.transition_recommendation.grid(row=4, column=0, columnspan=2, padx=18, pady=(6, 10), sticky="new")

        # At a glance: the two songs side by side, filling the space beside the Camelot wheel.
        glance = ctk.CTkFrame(self.transition_summary, fg_color="#1d2123", corner_radius=10)
        glance.grid(row=5, column=0, columnspan=2, padx=18, pady=(0, 16), sticky="new")
        glance.grid_columnconfigure((1, 2, 3), weight=1)
        for column, heading in enumerate(("", "OUTGOING", "INCOMING", "CHANGE")):
            ctk.CTkLabel(glance, text=heading, font=(UI_FONT, 9, "bold"), text_color="#738079",
                         anchor="w").grid(row=0, column=column, padx=(14 if column == 0 else 6, 6), pady=(10, 2), sticky="w")
        self.glance_cells: dict[str, tuple] = {}
        for row, name in enumerate(("Tempo", "Key", "Energy", "Length"), start=1):
            ctk.CTkLabel(glance, text=name, font=(UI_FONT, 11, "bold"), text_color="#adb5b2",
                         anchor="w").grid(row=row, column=0, padx=(14, 6), pady=(2, 10 if row == 4 else 2), sticky="w")
            cells = []
            for column in (1, 2, 3):
                cell = ctk.CTkLabel(glance, text="—", font=(UI_FONT, 11), text_color="#dfe5e1", anchor="w")
                cell.grid(row=row, column=column, padx=6, pady=(2, 10 if row == 4 else 2), sticky="w")
                cells.append(cell)
            self.glance_cells[name] = tuple(cells)
        self.transition_summary.bind("<Configure>", lambda event: self.after_idle(self._fit_transition_summary_text), add="+")
        self.transition_summary.grid_columnconfigure(1, weight=3)
        self.transition_summary.grid_columnconfigure(2, weight=2, minsize=240)
        self.transition_summary.grid_rowconfigure(4, weight=1)
        self.camelot_wheel = Canvas(self.transition_summary, width=260, height=260,
                                    bg="#171a1d", highlightthickness=0)
        self.camelot_wheel.grid(row=0, column=2, rowspan=6, sticky="nsew", padx=(6, 14), pady=12)
        self.camelot_wheel.bind("<Configure>", lambda event: self.after_idle(self.draw_camelot_wheel), add="+")
        self.after_idle(self.draw_camelot_wheel)

        self._build_structure_card(tab, row=4)
        self._build_plan_card(tab, row=5)

    # ----- Song structure & transition plan (UI) -----------------------------

    def _build_structure_card(self, tab, row: int) -> None:
        """Build the "Predicted structure" card: a view switch (aligned at mix point / full length) and the timeline canvas.
        """
        card = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        card.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(card, text="PREDICTED STRUCTURE", font=(UI_FONT, 10, "bold"),
                     text_color="#738079").grid(row=0, column=0, padx=18, pady=(14, 0), sticky="w")
        ctk.CTkLabel(card, text="Sections are estimated from the audio (loudness, bass, brightness, rhythm, harmony). "
                                "They are predictions, not ground-truth labels.",
                     font=(UI_FONT, 11), text_color="#738079", justify="left", wraplength=640
                     ).grid(row=1, column=0, padx=18, pady=(0, 6), sticky="w")
        self.structure_view = ctk.CTkSegmentedButton(card, values=["Aligned at mix point", "Full length"],
                                                     command=lambda value: self.draw_structure_timeline(),
                                                     selected_color="#20d69b", unselected_color="#252b2e",
                                                     unselected_hover_color="#30373a")
        self.structure_view.set("Aligned at mix point")
        self.structure_view.grid(row=0, column=1, rowspan=2, padx=18, pady=(14, 6), sticky="e")
        self.structure_canvas = Canvas(card, height=300, bg="#171a1d", highlightthickness=0)
        self.structure_canvas.grid(row=2, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 14))
        self.structure_canvas.bind("<Configure>", lambda event: self.after_idle(self.draw_structure_timeline), add="+")

    def _build_plan_card(self, tab, row: int) -> None:
        """Build the "Transition plan" card: best technique, its instruction, the reasons and warnings, and a bar chart of all seven techniques.
        """
        card = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        card.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        card.grid_columnconfigure(0, weight=3)
        card.grid_columnconfigure(1, weight=2)
        self.plan_card = card
        ctk.CTkLabel(card, text="TRANSITION PLAN", font=(UI_FONT, 10, "bold"),
                     text_color="#738079").grid(row=0, column=0, padx=18, pady=(14, 2), sticky="w")
        self.plan_status = ctk.CTkLabel(card, text="", font=(UI_FONT, 11), text_color="#738079")
        self.plan_status.grid(row=0, column=1, padx=18, pady=(14, 2), sticky="e")
        self.plan_title = ctk.CTkLabel(card, text="Select two tracks", font=(UI_FONT, 24, "bold"),
                                       text_color="#20d69b", anchor="w", justify="left")
        self.plan_title.grid(row=1, column=0, padx=18, sticky="w")
        self.plan_description = ctk.CTkLabel(card, text="", font=(UI_FONT, 12), text_color="#738079",
                                             anchor="w", justify="left", wraplength=560)
        self.plan_description.grid(row=2, column=0, padx=18, pady=(0, 6), sticky="w")
        self.plan_instruction = ctk.CTkLabel(card, text="", font=(UI_FONT, 13, "bold"), text_color="#dfe5e1",
                                             anchor="w", justify="left", wraplength=560)
        self.plan_instruction.grid(row=3, column=0, padx=18, pady=(2, 8), sticky="w")
        ctk.CTkLabel(card, text="WHY", font=(UI_FONT, 10, "bold"),
                     text_color="#738079").grid(row=4, column=0, padx=18, pady=(4, 2), sticky="w")
        self.plan_reasons = ctk.CTkLabel(card, text="", font=(UI_FONT, 12), text_color="#dfe5e1",
                                         anchor="w", justify="left", wraplength=560)
        self.plan_reasons.grid(row=5, column=0, padx=18, pady=(0, 8), sticky="w")
        self.plan_warnings = ctk.CTkLabel(card, text="", font=(UI_FONT, 11), text_color="#ffb2b5",
                                          anchor="w", justify="left", wraplength=560)
        self.plan_warnings.grid(row=6, column=0, padx=18, pady=(0, 14), sticky="w")

        ctk.CTkLabel(card, text="ALL TECHNIQUES (SUITABILITY)", font=(UI_FONT, 10, "bold"),
                     text_color="#738079").grid(row=1, column=1, padx=18, pady=(6, 2), sticky="nw")
        self.technique_canvas = Canvas(card, height=230, width=320, bg="#171a1d", highlightthickness=0)
        self.technique_canvas.grid(row=2, column=1, rowspan=5, padx=18, pady=(0, 14), sticky="new")
        self.technique_canvas.bind("<Configure>", lambda event: self.after_idle(self.draw_technique_scores), add="+")
        self.transition_plan: Optional[TransitionPlan] = None

    def _build_settings_tab(self, tab) -> None:
        """Build the Settings page: theme picker, beam width slider, Clear Library and Re-analyze Library, and the database location.
        """
        tab.grid_columnconfigure(0, weight=1)

        card = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        card.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ctk.CTkLabel(card, text="Appearance", font=(UI_FONT, 16, "bold"), text_color="#f4f7f5").grid(row=0, column=0, padx=18, pady=(16, 8), sticky="w")
        ctk.CTkLabel(card, text="Interface theme", text_color="#adb5b2").grid(row=1, column=0, padx=18, pady=(4, 16), sticky="w")
        theme_names = ["Dark", "Midnight", "Neon", "Sunset", "Arctic", "Forest", "Lavender"]
        self.appearance_segment = ctk.CTkSegmentedButton(
            card, values=theme_names, command=self._apply_appearance,
            selected_color="#20d69b", unselected_color="#252b2e",
            unselected_hover_color="#30373a",
        )
        self.appearance_segment.set("Dark")
        self.appearance_segment.grid(row=1, column=1, padx=18, pady=(4, 16), sticky="e")
        card.grid_columnconfigure(0, weight=1)

        beam_card = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        beam_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        ctk.CTkLabel(beam_card, text="Set Generation", font=(UI_FONT, 16, "bold"), text_color="#f4f7f5").grid(row=0, column=0, padx=18, pady=(16, 8), sticky="w")
        ctk.CTkLabel(beam_card, text="Beam width", text_color="#adb5b2").grid(row=1, column=0, padx=18, pady=(4, 16), sticky="w")
        self.beam_slider = ctk.CTkSlider(beam_card, from_=5, to=50, number_of_steps=45, width=260,
                                         progress_color="#20d69b", button_color="#20d69b", button_hover_color="#17b983",
                                         command=self._set_beam_width)
        self.beam_slider.set(getattr(self, "beam_width", 20))
        self.beam_slider.grid(row=1, column=1, padx=18, pady=(4, 16), sticky="e")
        self.beam_width_label = ctk.CTkLabel(beam_card, text=f"{getattr(self, 'beam_width', 20)} candidates", text_color="#738079")
        self.beam_width_label.grid(row=1, column=2, padx=(8, 18), pady=(4, 16), sticky="e")

        ctk.CTkLabel(
            beam_card,
            text="Higher beam widths explore more partial setlists and may improve results, but use more processing time.",
            text_color="#738079",
            wraplength=520,
            justify="left",
        ).grid(row=2, column=0, columnspan=3, padx=18, pady=(0, 14), sticky="w")
        beam_card.grid_columnconfigure(1, weight=1)

        paths = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        paths.grid(row=3, column=0, sticky="ew")
        ctk.CTkLabel(paths, text="Library", font=(UI_FONT, 16, "bold"), text_color="#f4f7f5").grid(row=0, column=0, padx=18, pady=(16, 8), sticky="w")
        ctk.CTkLabel(paths, text=f"Database: {self.database.db_path}", text_color="#738079").grid(row=1, column=0, padx=18, pady=(4, 16), sticky="w")

        library_card = ctk.CTkFrame(tab, fg_color="#171a1d", corner_radius=12)
        library_card.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        ctk.CTkLabel(library_card, text="Library Management", font=(UI_FONT, 16, "bold"), text_color="#f4f7f5").grid(row=0, column=0, padx=18, pady=(16, 8), sticky="w")
        ctk.CTkLabel(library_card, text="Remove every saved song and its analysis from MixMate.", text_color="#738079", wraplength=520, justify="left").grid(row=1, column=0, padx=18, pady=(4, 16), sticky="w")
        ctk.CTkButton(library_card, text="Clear Library", command=self._confirm_clear_library,
                      width=150, height=38, corner_radius=8, fg_color="#8a3038", hover_color="#b33d48",
                      text_color="#fff2f3", font=(UI_FONT, 12, "bold")).grid(row=1, column=1, padx=18, pady=(4, 16), sticky="e")
        self.reanalyze_hint = ctk.CTkLabel(library_card, text="", text_color="#738079", wraplength=520, justify="left")
        self.reanalyze_hint.grid(row=2, column=0, padx=18, pady=(0, 16), sticky="w")
        self.reanalyze_button = ctk.CTkButton(library_card, text="Re-analyze Library", command=self.reanalyze_library,
                                              width=150, height=38, corner_radius=8, fg_color="#252b2e",
                                              hover_color="#30373a", text_color="#dce2df", font=(UI_FONT, 12, "bold"))
        self.reanalyze_button.grid(row=2, column=1, padx=18, pady=(0, 16), sticky="e")
        library_card.grid_columnconfigure(0, weight=1)
        self._update_reanalyze_hint()

    def _apply_appearance(self, theme: str) -> None:
        """Switch the whole app to another colour theme.

        First every existing widget is re-coloured by role (_restyle_widget_tree),
        then the parts with special rules (sidebar, active nav button, header) are set
        directly, and finally everything drawn on canvases (library rows, charts,
        Camelot wheel, structure timeline, dashboard) is redrawn with the new colours.
        """
        colors = THEMES.get(theme, THEMES["Dark"])
        previous = getattr(self, "current_theme", "Dark")
        self.current_theme = theme
        ctk.set_appearance_mode("light" if theme == "Arctic" else "dark")
        # Re-colour every widget by the role its colour plays in the theme it is showing now.
        # This runs before the explicit settings below, which use the new theme directly.
        self._restyle_widget_tree(self, previous, colors)

        self.configure(fg_color=colors["bg"])
        if hasattr(self, "sidebar"):
            self.sidebar.configure(fg_color=colors["sidebar"])
        if hasattr(self, "content"):
            self.content.configure(fg_color=colors["bg"])
        if hasattr(self, "page_header"):
            self.page_header.configure(fg_color=colors["header"])

        for frame in getattr(self, "pages", {}).values():
            frame.configure(fg_color=colors["bg"])

        for name, button in getattr(self, "nav_buttons", {}).items():
            active = getattr(self, "active_page", "Music Library") == name
            button.configure(
                fg_color=colors["accent"] if active else "transparent",
                hover_color=colors["border"],
                text_color=colors["accent_text"] if active else colors["text"],
            )

        if hasattr(self, "appearance_segment"):
            self.appearance_segment.configure(
                selected_color=colors["accent"],
                unselected_color=colors["input"],
                unselected_hover_color=colors["border"],
            )
            self.appearance_segment.set(theme)


        if hasattr(self, "library_split"):
            try:
                self.library_split.configure(bg=colors["bg"])
            except Exception:
                pass

        if hasattr(self, "library_table"):
            self.library_table.redraw()

        if hasattr(self, "camelot_wheel") and self.camelot_wheel.winfo_exists():
            self.draw_camelot_wheel()

        if hasattr(self, "energy_chart"):
            self._update_progression_score()
            self.draw_energy_chart()

        if hasattr(self, "transition_scroll"):
            self.transition_scroll.configure(fg_color=colors["bg"])
            self.plan_title.configure(text_color=colors["accent"])
            self.plan_warnings.configure(text_color=colors["danger"])
            self.draw_structure_timeline()
            self.draw_technique_scores()

        if hasattr(self, "dashboard"):
            self.dashboard.apply_theme()

    def _restyle_widget_tree(self, root, previous: str, colors: dict[str, str]) -> None:
        """Re-colour every widget from the ``previous`` theme to the new ``colors``.

        For each colour attribute (background, text, hover, border...), theme_role
        works out what that colour is for in the theme on screen now (text, muted
        text, accent, input...), and the widget gets the new theme's colour for that
        role. Because the lookup uses the theme currently showing, switching themes
        any number of times keeps every role correct. Widgets left on
        CustomTkinter's default colours (entries, menus) are themed explicitly, and
        plain Tk canvases get their background updated. Nav buttons are skipped
        because _apply_appearance sets them itself.
        """
        skip = set(getattr(self, "nav_buttons", {}).values())
        stack = list(root.winfo_children())
        while stack:
            widget = stack.pop()
            try:
                stack.extend(widget.winfo_children())
            except Exception:
                pass
            if widget in skip:
                continue
            if isinstance(widget, ctk.CTkBaseClass) or isinstance(widget, ctk.CTk):
                updates = {}
                for attribute, order in THEMED_ATTRIBUTES.items():
                    try:
                        current = widget.cget(attribute)
                    except Exception:
                        continue
                    role = theme_role(current, previous, order)
                    if role is not None and colors[role].lower() != str(current).lower():
                        updates[attribute] = colors[role]
                # Widgets left on CustomTkinter's default (non-hex) colours still get themed.
                class_name = widget.__class__.__name__
                if class_name == "CTkEntry":
                    updates.update(fg_color=colors["input"], text_color=colors["text"], border_color=colors["border"])
                elif isinstance(widget, ctk.CTkOptionMenu):      # includes the SongPickers
                    updates.update(fg_color=colors["input"], button_color=colors["accent"],
                                   button_hover_color=colors["accent_hover"], text_color=colors["text"])
                elif class_name == "CTkSegmentedButton":
                    updates.update(selected_color=colors["accent"], unselected_color=colors["input"],
                                   unselected_hover_color=colors["border"], text_color=colors["text"])
                elif class_name == "CTkButton" and not isinstance(widget.cget("text_color"), str):
                    # CustomTkinter's default button text is near-white in every mode, which
                    # disappears on the light Arctic buttons; use the theme's text colour.
                    updates["text_color"] = colors["text"]
                for attribute, value in updates.items():
                    try:
                        widget.configure(**{attribute: value})
                    except Exception:
                        pass
            elif widget.__class__.__name__ in ("Canvas", "PanedWindow"):
                try:
                    role = theme_role(widget.cget("bg"), previous, SURFACE_ROLE_ORDER)
                    if role is not None:
                        widget.configure(bg=colors[role])
                except Exception:
                    pass
        # A scrollable frame's own Tk background shows in the gaps between its rows, and
        # CustomTkinter leaves it one theme behind (dark lines in Arctic, light lines after).
        # Match it to its canvas, which is already re-coloured above.
        stack = [root]
        while stack:
            widget = stack.pop()
            try:
                stack.extend(widget.winfo_children())
            except Exception:
                continue
            if isinstance(widget, ctk.CTkScrollableFrame):
                try:
                    tkinter_frame_configure(widget, bg=widget._parent_canvas.cget("bg"))
                except Exception:
                    pass

    def _poll_ui_queue(self) -> None:
        """Apply messages from background threads to the interface; runs every 100 ms on the main thread.

        Messages: "status" (header text), "progress" (progress bar), "refresh"
        (reload the library), "what_if" (a finished What-if result),
        "structure_ready" (a finished structure analysis) and "reanalyze_done".
        """
        try:
            while True:
                action, value = self.ui_queue.get_nowait()
                if action == "status":
                    self.library_status.configure(text=str(value))
                    if str(value).startswith(("Imported", "Loaded", "Analysis updated", "Selected file")):
                        self.after(800, lambda: self.analysis_progress.set(1))
                        self.after(1600, lambda: self.analysis_progress.set(0))
                elif action == "progress":
                    self.analysis_progress.set(float(value))
                elif action == "refresh":
                    self.refresh_library()
                    self._update_reanalyze_hint()
                elif action == "samples_removed":
                    self._forget_samples()
                elif action == "missing_files":
                    self._on_missing_files(value)
                elif action == "relocated":
                    self._on_relocated(value)
                elif action == "set_ready":
                    self._on_set_ready(value)
                elif action == "what_if":
                    self._on_what_if(value)
                elif action == "structure_ready":
                    self._on_structure_ready(value)
                elif action == "reanalyze_done":
                    self._reanalyzing = False
                    self.reanalyze_button.configure(state="normal", text="Re-analyze Library")
                    self._update_reanalyze_hint()
        except queue.Empty:
            pass
        self.after(100, self._poll_ui_queue)

    def refresh_library(self) -> None:
        """Reload the songs from the database and redraw the library table.

        Applies the search box (title/artist/album), BPM and key filters, then the
        chosen sort column. Also refreshes everything that lists songs: the Set
        Builder's start-track menu, the Transition Analyzer's song menus, the header
        count, and tells the dashboard the library may have changed.
        """
        if not hasattr(self, "library_search"):
            return

        all_tracks = self.database.get_all_tracks()
        search_query = normalize_search_text(self.library_search.get())
        bpm_filter = self.bpm_filter.get()
        key_filter = self.key_filter.get()

        self._all_tracks = all_tracks
        key_values = ["All Keys", *sorted({track.key for track in all_tracks if track.key and track.key != "Unknown"})]
        self._set_menu_values(self.key_filter, key_values)

        filtered: list[Track] = []
        for track in all_tracks:
            if not matches_search(search_query, track.title, track.artist, track.album):
                continue
            if bpm_filter == "< 100" and track.bpm >= 100:
                continue
            if bpm_filter == "100–120" and not (100 <= track.bpm < 120):
                continue
            if bpm_filter == "120–140" and not (120 <= track.bpm < 140):
                continue
            if bpm_filter == "140+" and track.bpm < 140:
                continue
            if key_filter != "All Keys" and track.key != key_filter:
                continue
            filtered.append(track)

        reverse = getattr(self, "library_sort_reverse", False)
        sort_key = getattr(self, "library_sort_key", "artist")

        def sort_value(track: Track):
            """Sort key for the chosen column (text compared case-insensitively, missing numbers as 0)."""
            value = getattr(track, sort_key, "")
            return value.lower() if isinstance(value, str) else (value if value is not None else 0)

        filtered.sort(key=sort_value, reverse=reverse)
        self.library = filtered

        if all_tracks:
            empty_message = "" if filtered else "No songs match the current search or filters."
        else:
            empty_message = "Your library is empty. Import files or a folder to begin."
        title_width, artist_width, table_width = self._library_columns
        widths = {"title": title_width, "artist": artist_width, **LIBRARY_FIXED_COLUMNS}
        self.library_table.set_tracks(filtered, widths, table_width, empty_message, sort_key, reverse)

        # The song menus elsewhere list the whole library. Rebuilding a menu of
        # thousands of entries is slow, so only do it when the songs changed, and keep
        # the user's current choices when those songs are still there.
        # Sets are built from the songs shown (search and filters apply), so the start menu lists those.
        shown_names = [track.display_name for track in filtered]
        if self._set_menu_values(self.start_track, ["Auto select", *shown_names]) and self.start_track.get() not in shown_names:
            self.start_track.set("Auto select")
        names = sorted((track.display_name for track in all_tracks), key=str.lower)
        if all_tracks:
            self._library_count_text = f"{len(filtered)} of {len(all_tracks)} tracks  •  Local library"
        else:
            self._library_count_text = "Library is empty  •  Import files or a folder to begin"
        if getattr(self, "active_page", "Music Library") == "Music Library" and not self._job_running():
            self.library_status.configure(text=self._library_count_text)
        song_word = "song" if len(all_tracks) == 1 else "songs"
        self.sidebar_footer.configure(text=f"{len(all_tracks)} {song_word} in library\nMixMate {__version__}")

        if hasattr(self, "outgoing_menu") and hasattr(self, "incoming_menu"):
            transition_names = names or ["Import tracks first"]
            changed = self._set_menu_values(self.outgoing_menu, transition_names)
            changed = self._set_menu_values(self.incoming_menu, transition_names) or changed
            if changed and all_tracks:
                outgoing_name = self.outgoing_menu.get()
                if outgoing_name not in names:
                    outgoing_name = names[0]
                incoming_name = self.incoming_menu.get()
                if incoming_name not in names:
                    incoming_name = next((name for name in names if name != outgoing_name), outgoing_name)
                self.outgoing_menu.set(outgoing_name)
                self.incoming_menu.set(incoming_name)
                self._select_outgoing_track(outgoing_name)
                self._select_incoming_track(incoming_name)

        self._check_missing_files()
        # Imports, deletes, clears and re-analysis all end here, so the dashboard
        # reloads from the database whenever the library may have changed.
        if hasattr(self, "dashboard"):
            self.dashboard.mark_dirty()

    @staticmethod
    def _set_menu_values(menu, values: list[str]) -> bool:
        """Give an option menu these choices, only if they differ (rebuilding a long menu is slow).

        Returns True if the choices changed.
        """
        if list(menu.cget("values") or []) == values:
            return False
        menu.configure(values=values)
        return True

    def _schedule_library_refresh(self, event=None) -> None:
        """Search typed: refresh the table once typing pauses, not on every keystroke."""
        if getattr(self, "_search_job", None) is not None:
            self.after_cancel(self._search_job)
        self._search_job = self.after(150, self._run_library_search)

    def _run_library_search(self) -> None:
        self._search_job = None
        self.refresh_library()
        self.library_table.body.yview_moveto(0)     # new results start at the top

    def _on_library_selection(self, focus: Optional[Track], selected: list[Track]) -> None:
        """The library selection changed: show the song's details, or a summary of several songs."""
        if not selected:
            self._clear_track_details()
        elif len(selected) == 1:
            self._on_library_select(selected[0])
        else:
            self.selected_track = focus or selected[-1]       # Play and Analyze use the last clicked song
            self._show_selection_summary(selected)

    def _refresh_selection_details(self) -> None:
        """Redraw the details pane for the current selection (e.g. after the missing-files check)."""
        selected = self.library_table.selected_tracks()
        if len(selected) > 1:
            self._show_selection_summary(selected)
        elif hasattr(self, "selected_track"):
            self._on_library_select(self.selected_track)

    def _show_selection_summary(self, tracks: list[Track]) -> None:
        bpms = [track.bpm for track in tracks if track.bpm > 0]
        missing = sum(track.path in self._missing_paths for track in tracks)
        lines = [f"Total length: {self.format_duration(sum(track.duration for track in tracks))}"]
        if bpms:
            lines.append(f"BPM: {min(bpms):.0f}–{max(bpms):.0f}" if len(set(round(b) for b in bpms)) > 1
                         else f"BPM: {bpms[0]:.0f}")
        lines.append(f"Artists: {len({track.artist for track in tracks})}")
        if missing:
            lines.append(f"⚠ {missing} with missing file{'s' * (missing != 1)}")
        self.detail_title.configure(text=f"{len(tracks)} songs selected")
        self.detail_artist.configure(text="Delete removes them all from the library")
        self.detail_info.configure(text="\n".join(lines))

    def _clear_track_details(self) -> None:
        if hasattr(self, "selected_track"):
            delattr(self, "selected_track")
        self.detail_title.configure(text="No track selected")
        self.detail_artist.configure(text="Select a song from the library")
        self.detail_info.configure(text="")

    def _on_library_select(self, track: Track) -> None:
        """A song was clicked in the library table: show its details."""
        self.selected_track = track
        self.detail_title.configure(text=track.title or "Unknown Title")
        self.detail_artist.configure(text=track.artist or "Unknown Artist")
        self.detail_info.configure(text=(
            f"Album: {track.album or 'Unknown Album'}\n"
            f"BPM: {track.bpm:.1f}  |  Key: {track.key}\n"
            f"Camelot: {track.camelot}\n"
            f"Energy: {track.energy:.2f}\n"
            f"Duration: {self.format_duration(track.duration)}\n"
            f"Path: {track.path}"
            + ("\n\n⚠ File not found: it was moved, renamed or deleted." if track.path in self._missing_paths else "")
        ))

    # ----- Songs whose files are missing ----------------------------------------

    def _build_missing_banner(self, tab) -> None:
        """The bar shown above the song list when some songs' files can't be found."""
        self._missing_paths: set[str] = set()
        self._missing_checked: Optional[tuple] = None
        self._missing_check_running = False
        self._missing_last_check = 0.0
        banner = ctk.CTkFrame(tab, fg_color="#3a2224", corner_radius=10)
        banner.grid_columnconfigure(0, weight=1)
        self.missing_label = ctk.CTkLabel(banner, text="", text_color="#ffb2b5", anchor="w", justify="left",
                                          font=(UI_FONT, 12, "bold"))
        self.missing_label.grid(row=0, column=0, sticky="ew", padx=(14, 8), pady=8)
        ctk.CTkButton(banner, text="Locate Folder…", width=120, height=30, corner_radius=8, fg_color="#252b2e",
                      hover_color="#30373a", text_color="#dce2df", command=self.locate_missing_files).grid(
            row=0, column=1, padx=4, pady=8)
        ctk.CTkButton(banner, text="Remove Missing", width=120, height=30, corner_radius=8, fg_color="#252b2e",
                      hover_color="#30373a", text_color="#dce2df", command=self.remove_missing_files).grid(
            row=0, column=2, padx=(4, 10), pady=8)
        self.missing_banner = banner
        # Coming back to the app re-checks (e.g. after plugging a drive back in), at most every 10 s.
        self.bind("<FocusIn>", lambda event: self._check_missing_files(force=True, min_interval=10.0), add="+")

    def _check_missing_files(self, force: bool = False, min_interval: float = 0.0) -> None:
        """Look for every song's file on a background thread (only if the songs changed, or ``force``)."""
        tracks = getattr(self, "_all_tracks", None)
        if tracks is None or self._missing_check_running or getattr(self, "_closing", False):
            return
        paths = tuple(track.path for track in tracks)
        if not force and paths == self._missing_checked:
            return
        if force and time.monotonic() - self._missing_last_check < min_interval:
            return
        self._missing_check_running = True
        self._missing_last_check = time.monotonic()

        def worker() -> None:
            try:
                self.ui_queue.put(("missing_files", (paths, find_missing(paths))))
            finally:
                self._missing_check_running = False

        self._run_in_background(worker)

    def _on_missing_files(self, value) -> None:
        """A file check finished: grey out the missing songs and show (or hide) the banner."""
        paths, missing = value
        self._missing_checked = paths
        current = {track.path for track in getattr(self, "_all_tracks", [])}
        missing = set(missing) & current               # ignore songs removed while it ran
        changed = missing != self._missing_paths
        self._missing_paths = missing
        if missing:
            count = len(missing)
            self.missing_label.configure(text=(
                f"⚠  {count} song{'s' * (count != 1)} can't be found: "
                f"{'their files were' if count != 1 else 'its file was'} moved, renamed or deleted."))
            self.missing_banner.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        else:
            self.missing_banner.grid_remove()
        if changed:
            self.library_table.missing = missing
            self.library_table.redraw()
            self._refresh_selection_details()                  # update the details note

    def locate_missing_files(self) -> None:
        """Ask for a folder and look in it (and its subfolders) for the missing songs' files."""
        if not self._missing_paths:
            return
        folder = filedialog.askdirectory(title="Choose the folder your missing songs were moved to")
        if not folder:
            return
        missing = set(self._missing_paths)
        self.library_status.configure(text=f"Looking for {len(missing)} missing songs in {Path(folder).name}…")

        def worker() -> None:
            moves = match_moved_files(missing, folder)
            moved = self.database.relocate_tracks(moves) if moves else 0
            self.ui_queue.put(("relocated", (moved, len(missing))))

        self._run_in_background(worker)

    def _on_relocated(self, value) -> None:
        moved, total = value
        if moved:
            self.library_status.configure(text=f"Found {moved} of {total} missing songs")
        else:
            self.library_status.configure(text="None of the missing songs are in that folder")
        self.refresh_library()
        self._check_missing_files(force=True)

    def remove_missing_files(self) -> None:
        """Remove every song whose file can't be found (after asking)."""
        missing = sorted(self._missing_paths)
        if not missing:
            return
        count = len(missing)
        if not messagebox.askyesno(
                "Remove missing songs",
                f"Remove {count} song{'s' * (count != 1)} whose file{'s' * (count != 1)} can't be found?\n\n"
                "This only removes them from MixMate's library; no files are deleted."):
            return
        removed = self.database.delete_tracks_by_path(missing)
        if hasattr(self, "selected_track") and self.selected_track.path in self._missing_paths:
            delattr(self, "selected_track")
            self.detail_title.configure(text="No track selected")
            self.detail_artist.configure(text="Select a song from the library")
            self.detail_info.configure(text="")
        self.refresh_library()
        self.library_status.configure(text=f"Removed {removed} missing song{'s' * (removed != 1)}")

    def import_files(self) -> None:
        """Let the user pick audio files and import them."""
        paths = filedialog.askopenfilenames(
            title="Choose audio files",
            filetypes=[("Audio", "*.mp3 *.wav *.flac *.m4a *.aac *.ogg")],
        )
        if paths:
            self.process_paths([str(path) for path in paths])

    def import_folder(self) -> None:
        """Let the user pick a folder and import every audio file inside it, including subfolders."""
        folder = filedialog.askdirectory(title="Choose music folder")
        if folder:
            paths = [
                str(path) for path in Path(folder).rglob("*")
                if path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS
            ]
            self.process_paths(paths)

    def process_paths(self, paths: list[str], samples: bool = False) -> None:
        """Import a list of audio files on a background thread.

        For each file: skip it if already in the library, read its tags, analyse the
        audio (BPM, key, energy, danceability) and save it to the database straight
        away, reporting progress through ui_queue. A file that can't be analysed is
        still imported with its tags. If the library is cleared during the import,
        the remaining files are abandoned (the generation check). Ends with a
        summary such as "Imported 12 tracks, skipped 2 already in library".

        ``samples=True`` loads the bundled sample songs; that import stops quietly if
        the user's own music arrives meanwhile. A normal import removes the sample
        songs as soon as its first song is saved, so they don't linger through a
        long import.
        """
        if not paths:
            self.library_status.configure(text="No audio files selected")
            return

        generation = self.database.generation

        def worker() -> None:
            """The import loop that runs on the background thread (see process_paths)."""
            imported = 0
            duplicates = 0
            unreadable = 0
            unanalyzed = 0
            removed_samples = 0

            for index, path in enumerate(paths, start=1):
                if samples and any(not is_sample(t.path) for t in self.database.get_all_tracks()):
                    return  # the user's own songs arrived first; samples aren't needed
                if self.database.generation != generation:
                    # Library was cleared mid-import; abandon the rest.
                    self.ui_queue.put(("status", "Import cancelled  •  Library cleared"))
                    self.ui_queue.put(("progress", 0))
                    return
                label = "Loading sample songs" if samples else "Analyzing"
                self.ui_queue.put(("status", f"{label} {index}/{len(paths)}"))
                self.ui_queue.put(("progress", index / len(paths)))
                existing = self.database.get_track_by_path(path)
                if existing is not None:
                    duplicates += 1
                    continue

                metadata = extract_metadata(path)
                file_path = Path(path)
                if not file_path.exists() or not file_path.is_file():
                    unreadable += 1
                    continue

                try:
                    result = self.analyzer.analyze(path)
                except Exception:
                    # Still imported (with metadata only), just not analyzed.
                    unanalyzed += 1
                    result = AnalysisResult(
                        bpm=0.0, key="Unknown", mode="Unknown", camelot="--",
                        duration=0.0, energy=0.0, energy_10=1,
                        danceability=0.0, available=False,
                    )

                track = Track(
                    id=None,
                    path=str(Path(path).expanduser().resolve(strict=False)),
                    title=str(metadata["title"]),
                    artist=str(metadata["artist"]),
                    album=str(metadata["album"]),
                    bpm=float(result.bpm),
                    key=result.key,
                    camelot=camelot_code(result.key),
                    duration=float(metadata["duration"] or result.duration),
                    energy=float(result.energy),
                    date_added=datetime.now().isoformat(timespec="seconds"),
                    mode=result.mode,
                    energy_10=result.energy_10,
                    danceability=result.danceability,
                    analysis_version=ANALYSIS_VERSION,
                    analyzed=result.available,
                )
                if samples and any(not is_sample(t.path) for t in self.database.get_all_tracks()):
                    return  # the user's music arrived while this sample was being analysed
                if not self.database.add_track(track, generation=generation):
                    continue  # cleared while analyzing; loop exits next pass
                imported += 1
                if not samples and imported == 1:
                    # The user's first real song is in: the sample songs make way right away.
                    removed_samples = self.database.delete_tracks_by_path(sample_paths())
                    if removed_samples:
                        self.ui_queue.put(("samples_removed", None))
                        self.ui_queue.put(("refresh", None))

            if not samples and imported:
                # Catch a sample that a still-running sample load saved after the first removal.
                late = self.database.delete_tracks_by_path(sample_paths())
                if late:
                    removed_samples += late
                    self.ui_queue.put(("samples_removed", None))
            if samples:
                self.ui_queue.put(("refresh", None))
                self.ui_queue.put(("status", f"Loaded {imported} sample songs  •  Import your own music to replace them"))
                return
            summary = f"Imported {imported} track{'s' if imported != 1 else ''}"
            if removed_samples:
                summary += ", removed the sample songs"
            if unanalyzed:
                summary += f" ({unanalyzed} couldn't be analyzed)"
            if duplicates:
                summary += f", skipped {duplicates} already in library"
            if unreadable:
                summary += f", skipped {unreadable} unreadable"
            summary += f"  •  {self.database.count_tracks()} total"
            # Refresh first so the table updates, then show the summary;
            # the other order lets the refresh overwrite the summary instantly.
            self.ui_queue.put(("refresh", None))
            self.ui_queue.put(("status", summary))

        self._run_in_background(worker)

    def _run_in_background(self, worker) -> threading.Thread:
        """Run ``worker`` on a daemon thread that stops quietly if the app closes under it.

        Closing the window closes the database while an import or analysis may
        still be running; the worker's next database call then raises
        DatabaseClosed. That (or any error after closing began) just ends the
        thread instead of printing a traceback. Errors while the app is open
        still surface, so real bugs aren't hidden.
        """
        def run() -> None:
            try:
                worker()
            except DatabaseClosed:
                return
            except Exception:
                if getattr(self, "_closing", False):
                    return
                raise

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def _forget_samples(self) -> None:
        """Drop every on-screen reference to the sample songs after they were removed.

        Runs on the main thread. Deselects a selected sample and discards a set
        that used samples (with its explanation), so nothing points at songs that
        are no longer in the library. The table itself is redrawn by the "refresh"
        message that follows.
        """
        if hasattr(self, "selected_track") and is_sample(self.selected_track.path):
            delattr(self, "selected_track")
            self.detail_title.configure(text="No track selected")
            self.detail_artist.configure(text="Select a song from the library")
            self.detail_info.configure(text="")
        self._cancel_set_generation()      # a set being built may use the samples
        for path in [path for path in self._structures if is_sample(path)]:
            del self._structures[path]
        if any(is_sample(track.path) for track in self.generated_setlist):
            self.generated_setlist = []
            self.set_context = None
            if hasattr(self, "setlist_frame"):
                for widget in self.setlist_frame.winfo_children():
                    try:
                        widget.destroy()
                    except Exception:
                        pass
            if hasattr(self, "generate_button"):
                self.generate_button.configure(text="◆ Generate Set")
            self._update_progression_score()
            self.draw_energy_chart()
            self._update_set_summary()
            if self.explain_window is not None and self.explain_window.winfo_exists():
                self.explain_window.refresh()

    def analyze_selected(self) -> None:
        """Re-analyse the selected song in the background and save the new values."""
        if not hasattr(self, "selected_track"):
            self.library_status.configure(text="Select a track first")
            return

        selected = self.selected_track
        if selected.path in self._missing_paths:
            self.library_status.configure(text=MISSING_HINT)
            return
        generation = self.database.generation

        def worker() -> None:
            """Background part of analyze_selected: analyse, save (unless the library was cleared) and refresh."""
            updated = self._reanalyzed_track(selected)
            if updated is None:
                self.ui_queue.put(("status", "Selected file is missing or unreadable"))
                return
            if not self.database.add_track(updated, generation=generation):
                return  # library was cleared while analyzing
            self.ui_queue.put(("status", "Analysis updated"))
            self.ui_queue.put(("refresh", None))

        self._run_in_background(worker)

    def _reanalyzed_track(self, track: Track) -> Optional[Track]:
        """Fresh analysis of an existing track (keeps its id and date added). None if unreadable."""
        metadata = extract_metadata(track.path)
        if not bool(metadata["readable"]):
            return None
        result = self.analyzer.analyze(track.path)
        return Track(
            id=track.id,
            path=track.path,
            title=str(metadata["title"]),
            artist=str(metadata["artist"]),
            album=str(metadata["album"]),
            bpm=result.bpm,
            key=result.key,
            camelot=camelot_code(result.key),
            duration=float(metadata["duration"] or result.duration),
            energy=result.energy,
            date_added=track.date_added,
            mode=result.mode,
            energy_10=result.energy_10,
            danceability=result.danceability,
            analysis_version=ANALYSIS_VERSION,
            analyzed=result.available,
        )

    def reanalyze_library(self, only_outdated: bool = False) -> None:
        """Re-run audio analysis on saved tracks (all of them, or only stale ones)."""
        if getattr(self, "_reanalyzing", False):
            return
        tracks = self.database.get_all_tracks()
        if only_outdated:
            tracks = [track for track in tracks if track.analysis_version < ANALYSIS_VERSION]
        if not tracks:
            if not only_outdated:
                self.library_status.configure(text="Import tracks first")
            return
        self._reanalyzing = True
        self.reanalyze_button.configure(state="disabled", text="Re-analyzing…")
        generation = self.database.generation

        def worker() -> None:
            """Background loop: re-analyse each song, save it, and refresh the table every 10 songs so progress is visible.
            """
            updated = missing = 0
            try:
                for index, track in enumerate(tracks, start=1):
                    if self.database.generation != generation:
                        self.ui_queue.put(("status", "Re-analysis cancelled  •  Library cleared"))
                        return
                    self.ui_queue.put(("status", f"Updating analysis {index}/{len(tracks)}"))
                    self.ui_queue.put(("progress", index / len(tracks)))
                    fresh = self._reanalyzed_track(track)
                    if fresh is None:
                        missing += 1
                        continue
                    if self.database.add_track(fresh, generation=generation):
                        updated += 1
                    if index % 10 == 0:
                        self.ui_queue.put(("refresh", None))  # show new values as they arrive
                summary = f"Analysis updated for {updated} track{'s' if updated != 1 else ''}"
                if missing:
                    summary += f", {missing} file{'s' if missing != 1 else ''} missing"
                self.ui_queue.put(("refresh", None))
                self.ui_queue.put(("status", summary))
            finally:
                self.ui_queue.put(("reanalyze_done", None))

        self._run_in_background(worker)

    def _update_reanalyze_hint(self) -> None:
        """Update the Settings hint: how many songs were analysed by an older version and need re-analysis."""
        if not hasattr(self, "reanalyze_hint"):
            return
        tracks = self.database.get_all_tracks()
        outdated = sum(1 for track in tracks if track.analysis_version < ANALYSIS_VERSION)
        if outdated:
            text = (f"{outdated} of {len(tracks)} tracks were analyzed with an older version of MixMate. "
                    "Re-analyze to update their danceability and other measurements.")
        else:
            text = "Run the audio analysis again on every song in your library."
        self.reanalyze_hint.configure(text=text)

    def delete_selected(self) -> None:
        """Remove the selected song(s) from the library after asking (the audio files are kept)."""
        tracks = [track for track in self.library_table.selected_tracks() if track.id]
        if not tracks:
            self.library_status.configure(text="Select a track first")
            return
        if len(tracks) == 1:
            question = f"Remove “{tracks[0].display_name}” from your library?"
        else:
            question = f"Remove {len(tracks)} songs from your library?"
        if not messagebox.askyesno("Remove from library", question + "\n\n"
                                   "Their analysis is removed too. The audio files themselves are not deleted.",
                                   icon="warning", default="no"):
            return
        removed = self.database.delete_tracks([track.id for track in tracks])
        for track in tracks:
            self._structures.pop(track.path, None)
        self._clear_track_details()
        self.refresh_library()
        self.library_status.configure(text=f"Removed {removed} song{'s' * (removed != 1)} from the library")

    def toggle_playback(self) -> None:
        """Play the selected song with pygame, or stop it if something is already playing."""
        if pygame is None:
            self.library_status.configure(text="pygame unavailable")
            return
        if not hasattr(self, "selected_track"):
            self.library_status.configure(text="Select a track first")
            return
        if self.selected_track.path in self._missing_paths and not pygame.mixer.music.get_busy():
            self.library_status.configure(text=MISSING_HINT)
            return
        try:
            if pygame.mixer.music.get_busy():
                pygame.mixer.music.stop()
            else:
                pygame.mixer.music.load(self.selected_track.path)
                pygame.mixer.music.play()
        except Exception as error:
            self.library_status.configure(text=f"Playback error: {error}")

    def generate_setlist(self) -> None:
        """Generate a set from the current Set Builder settings.

        Reads the start track, size (a number of songs, or minutes: then the
        algorithms may use the whole library and the result is cut at the target
        length), narrative curve and beam width. Both Greedy Search and Beam Search
        run with identical inputs, so the Greedy vs Beam tab can compare them; the
        selected algorithm's set is shown. Everything needed to explain and edit the
        set is stored in a SetContext.
        """
        if not self.library:
            self.library_status.configure(text="Import tracks first")
            return
        start = next((track for track in self.library if track.display_name == self.start_track.get()), None)
        size_mode = self.set_size_mode.get() if hasattr(self, "set_size_mode") else "Songs"
        target_duration_seconds = None

        if size_mode == "Songs":
            try:
                length = int(self.set_length.get())
            except (ValueError, AttributeError):
                length = 10
            length = max(1, min(length, len(self.library)))
        else:
            try:
                target_minutes = max(1.0, float(self.target_minutes.get()))
            except (ValueError, AttributeError):
                target_minutes = 60.0
            target_duration_seconds = target_minutes * 60.0
            length = len(self.library)

        narrative_curve = self.current_narrative_curve()
        algorithm = self.set_algorithm.get() if hasattr(self, "set_algorithm") else "Greedy Search"
        beam_width = getattr(self, "beam_width", 20)
        narrative_name = self.narrative_menu.get()
        pool = list(self.library)
        # A newer request, Clear Library or removing the samples bumps this, so a stale result is dropped.
        self._set_request = getattr(self, "_set_request", 0) + 1
        request = self._set_request
        generator = self.setlist_generator

        def worker() -> None:
            """Background part: run both algorithms (slow on big libraries) and send the result back."""
            # Run both algorithms with identical settings so they can be compared.
            results = {
                "Greedy Search": generator.generate(
                    pool, start, length, narrative_curve=narrative_curve,
                    target_duration_seconds=target_duration_seconds),
                "Beam Search": generator.generate_beam_search(
                    pool, start_track=start, length=length, beam_width=beam_width,
                    narrative_curve=narrative_curve, target_duration_seconds=target_duration_seconds),
            }
            sets = {name: limit_to_duration([entry.track for entry in result], target_duration_seconds)
                    for name, result in results.items()}
            evaluations = {name: evaluate_set(tracks, narrative_curve=narrative_curve,
                                              target_duration_seconds=target_duration_seconds)
                           for name, tracks in sets.items()}
            context = SetContext(
                tracks=sets[algorithm], pool=pool, algorithm=algorithm, length=length, beam_width=beam_width,
                curve=list(narrative_curve), target_seconds=target_duration_seconds,
                narrative_name=narrative_name, evaluations=evaluations,
            )
            self.ui_queue.put(("set_ready", (request, context)))

        self.generate_button.configure(state="disabled", text="Generating…")
        self.library_status.configure(text=f"Building your set from {len(pool)} songs…")
        self._run_in_background(worker)

    def _on_set_ready(self, value) -> None:
        """A generated set arrived from the background worker: show it (unless it is out of date)."""
        request, context = value
        if request != getattr(self, "_set_request", 0):
            return
        self._set_generating_done()
        self.set_context = context
        self._setlist_target_duration = context.target_seconds
        self._setlist_narrative = context.narrative_name
        self._setlist_curve = list(context.curve)
        self._render_setlist()
        self.library_status.configure(text=f"Set ready  •  {len(context.tracks)} songs")
        if getattr(self, "explain_window", None) is not None and self.explain_window.winfo_exists():
            self.explain_window.whatif_results.clear()
            self.explain_window.last_impact = None
            self.explain_window.refresh()

    def _cancel_set_generation(self) -> None:
        """Forget a set still being generated (its songs may no longer be in the library)."""
        if hasattr(self, "_set_request"):
            self._set_request += 1
        self._set_generating_done()

    def _set_generating_done(self) -> None:
        if hasattr(self, "generate_button"):
            has_set = bool(getattr(self, "generated_setlist", []))
            self.generate_button.configure(state="normal", text="↻ Regenerate Set" if has_set else "◆ Generate Set")

    def _render_setlist(self) -> None:
        """Draw the current set in the Set Builder table.

        One row per song: position, Why? button, name, BPM, Camelot key (coloured
        like the wheel), energy vs. the narrative's target at that point, and match %
        with the previous song. Then updates the quality summary, progression score
        and energy chart.
        """
        context = self.set_context
        tracks = context.tracks if context else []
        self.generated_setlist = list(tracks)
        target_duration_seconds = context.target_seconds if context else None
        curve = context.curve if context else self.current_narrative_curve()
        targets = sample_curve(curve, set_progress(tracks, target_duration_seconds)) if tracks else []
        colors = self.theme_colors()
        track_width = self._setlist_track_width()
        self._rendered_track_width = track_width
        if 2 in getattr(self, "setlist_header_labels", {}):
            self.setlist_header_labels[2].configure(width=track_width)

        for widget in self.setlist_frame.winfo_children():
            widget.destroy()

        for index, (track, target) in enumerate(zip(tracks, targets)):
            match = 100.0 if index == 0 else compatibility_score(tracks[index - 1], track)
            # No fixed height: the row grows to fit a title that wraps onto several lines.
            row = ctk.CTkFrame(self.setlist_frame, fg_color=colors["row"], corner_radius=6)
            row.pack(fill="x", padx=4, pady=2)
            ctk.CTkLabel(row, text=f"{index + 1:02d}", width=SETLIST_COLUMNS["number"], text_color=colors["accent"], font=(UI_FONT, 12, "bold")).grid(row=0, column=0, padx=4, pady=10)
            # Right after the number so it can never be pushed off-screen in a narrow window.
            ctk.CTkButton(row, text="Why?", width=SETLIST_COLUMNS["why"], height=26, corner_radius=6, fg_color=colors["input"],
                          hover_color=colors["border"], text_color=colors["text"], font=(UI_FONT, 11, "bold"),
                          command=lambda position=index: self.open_explanation(position)
                          ).grid(row=0, column=1, padx=4, pady=10)
            ctk.CTkLabel(row, text=track.display_name, width=track_width, anchor="w", justify="left",
                         wraplength=track_width - 10, text_color=colors["text"]).grid(row=0, column=2, padx=4, pady=10)
            ctk.CTkLabel(row, text=f"{track.bpm:.1f} BPM", width=SETLIST_COLUMNS["tempo"], text_color=colors["muted"]).grid(row=0, column=3, padx=4, pady=10)
            try:
                setlist_key_color = CAMELOT_SECTION_COLORS[int(track.camelot[:-1])]
            except (TypeError, ValueError, AttributeError, KeyError):
                setlist_key_color = colors["muted"]
            ctk.CTkLabel(row, text=track.camelot, width=SETLIST_COLUMNS["key"], text_color=setlist_key_color, font=(UI_FONT, 12, "bold")).grid(row=0, column=4, padx=4, pady=10)
            ctk.CTkLabel(row, text=f"{track.energy_10} / {target:.0f}", width=SETLIST_COLUMNS["energy"], text_color=colors["muted"]).grid(row=0, column=5, padx=4, pady=10)
            ctk.CTkLabel(row, text=f"{match:.0f}%", width=SETLIST_COLUMNS["match"], text_color=colors["text"]).grid(row=0, column=6, padx=4, pady=10)

        if tracks:
            self.generate_button.configure(text="↻ Regenerate Set")
        self._update_set_summary()
        self._update_progression_score()
        self.draw_energy_chart()
        self._refresh_scroll_region(self.setlist_frame)

    def _set_chart_visible(self, visible: bool) -> None:
        """Show or hide the energy-narrative card and update the Hide/Show chart button."""
        if not hasattr(self, "narrative_card"):
            return
        if visible and not self.narrative_card.winfo_ismapped():
            self.narrative_card.grid()
            self.after_idle(self.draw_energy_chart)
        elif not visible and self.narrative_card.winfo_ismapped():
            self.narrative_card.grid_remove()
        self.chart_toggle.configure(text="Hide chart" if visible else "Show chart")

    def _toggle_chart(self) -> None:
        """Hide/Show chart button: flip the chart and remember the user's choice (overrides auto-hiding)."""
        self._chart_user_choice = not self.narrative_card.winfo_ismapped()
        self._set_chart_visible(self._chart_user_choice)

    def _auto_chart_visibility(self) -> None:
        """Short windows hide the chart so the set list keeps room for several rows,
        unless the user chose otherwise with the Hide/Show chart button."""
        if getattr(self, "_chart_user_choice", None) is not None or not hasattr(self, "pages"):
            return
        self._set_chart_visible(logical_px(self, self.winfo_height()) >= 720)

    def _setlist_track_width(self) -> int:
        """Give the TRACK column whatever width is left so no column runs off-screen."""
        available = self.setlist_frame.winfo_width() if hasattr(self, "setlist_frame") else 0
        if available <= 1:
            available = max(0, self.pages["Set Builder"].winfo_width()) if hasattr(self, "pages") else 0
        if available > 1:
            available = logical_px(self, available)
        fixed = sum(SETLIST_COLUMNS.values()) + 8 * len(SETLIST_COLUMNS) + 8 + 40   # padding + row/scrollbar margins
        return int(max(150, min(420, available - fixed))) if available > 1 else 300

    # ----- Explainable recommendations ----------------------------------------

    def theme_colors(self) -> dict[str, str]:
        """The active theme's colour palette (dictionary of role → hex colour)."""
        return THEMES.get(getattr(self, "current_theme", "Dark"), THEMES["Dark"])

    def _update_set_summary(self) -> None:
        """Update the summary bar: set quality, Greedy vs Beam quality, and the edit status with Undo.

        After a manual edit the banner shows how the quality changed since the
        generated set (green if better, red if worse).
        """
        if not hasattr(self, "set_quality_label"):
            return
        context = self.set_context
        if context is None or not context.tracks:
            self.set_quality_label.configure(text="")
            self.edit_banner.configure(text="")
            self.undo_edit_button.grid_remove()
            self.explain_set_button.configure(state="disabled")
            return
        current = context.current_eval()
        greedy, beam = context.evaluations["Greedy Search"], context.evaluations["Beam Search"]
        self.set_quality_label.configure(
            text=f"Set quality {current.overall:.1f}  ·  Greedy {greedy.overall:.1f} vs Beam {beam.overall:.1f}")
        self.explain_set_button.configure(state="normal")
        if context.history:
            original = context.evaluations[context.algorithm]
            change = current.overall - original.overall
            self.edit_banner.configure(
                text=f"Edited: quality {original.overall:.1f} → {current.overall:.1f} ({change:+.1f})",
                text_color=self.theme_colors()["accent"] if change >= 0 else self.theme_colors()["danger"])
            self.undo_edit_button.grid()
        else:
            self.edit_banner.configure(text="")
            self.undo_edit_button.grid_remove()

    def _ensure_explain_window(self) -> ExplainWindow:
        """Return the explanation window, creating it the first time (or if it was destroyed)."""
        window = getattr(self, "explain_window", None)
        if window is None or not window.winfo_exists():
            window = ExplainWindow(self)
            self.explain_window = window
        return window

    def open_explanation(self, position: int) -> None:
        """Why? button: open the explanation window on the song at ``position``."""
        if self.set_context is None:
            return
        self._ensure_explain_window().show_song(position)

    def open_set_explanation(self, tab: str = "Whole set") -> None:
        """Open the explanation window on a whole-set tab ("Whole set" or "Greedy vs Beam")."""
        if self.set_context is None:
            return
        self._ensure_explain_window().show_tab(tab)

    def replace_set_track(self, position: int, track: Track) -> None:
        """Put ``track`` into the set at ``position``, saving the previous set so the edit can be undone."""
        context = self.set_context
        context.history.append(list(context.tracks))
        context.tracks = replace_track(context.tracks, position, track)
        self._render_setlist()

    def undo_set_edit(self) -> None:
        """Restore the set as it was before the last manual replacement."""
        context = self.set_context
        if context is None or not context.history:
            return
        context.tracks = context.history.pop()
        self._render_setlist()
        window = getattr(self, "explain_window", None)
        if window is not None and window.winfo_exists():
            window.last_impact = None
            window.refresh()

    def request_what_if(self, position: int, track: Track) -> None:
        """Re-run the set's algorithm with ``track`` forced at ``position`` (background thread)."""
        context = self.set_context
        if context is None:
            return
        tracks = list(context.tracks)

        def worker() -> None:
            """Background part: re-run the algorithm with the forced song and send the evaluation back via ui_queue.
            """
            evaluation = what_if(self.setlist_generator, context.algorithm, context.pool, tracks, position, track,
                                 length=context.length, beam_width=context.beam_width,
                                 narrative_curve=context.curve, target_duration_seconds=context.target_seconds)
            self.ui_queue.put(("what_if", (context, position, track.id, evaluation)))

        self.library_status.configure(text=f"Exploring the best set with {track.display_name} at slot {position + 1}…")
        self._run_in_background(worker)

    def _on_what_if(self, value) -> None:
        """A What-if result arrived: pass it to the explanation window.

        Ignored if a new set was generated while it was being computed, because
        it would describe a set that no longer exists.
        """
        context, position, track_id, evaluation = value
        if context is not self.set_context:
            return   # a new set was generated meanwhile
        self.library_status.configure(text="What-if analysis ready")
        window = getattr(self, "explain_window", None)
        if window is not None and window.winfo_exists():
            window.show_what_if(position, track_id, evaluation)

    # ----- Energy narrative -------------------------------------------------

    def current_narrative_curve(self) -> list[tuple[float, float]]:
        """The energy curve selected in the Set Builder (the user's five points when Custom is chosen)."""
        name = self.narrative_menu.get() if hasattr(self, "narrative_menu") else "Peak-Time"
        if name == CUSTOM:
            return custom_curve(self.custom_curve_energies)
        return list(NARRATIVES.get(name, NARRATIVES["Peak-Time"]))

    def _on_narrative_changed(self, name: str) -> None:
        """The user picked another narrative: update the description, score and chart.

        Switching to Custom starts from the shape of the narrative that was
        selected before, so the user edits an existing curve instead of a flat line.
        """
        if name == CUSTOM and self._last_narrative != CUSTOM:
            # Start the custom curve from the narrative the user was looking at.
            previous = NARRATIVES.get(self._last_narrative, NARRATIVES["Peak-Time"])
            self.custom_curve_energies = [round(value, 1) for value in sample_curve(previous, CUSTOM_HANDLE_POSITIONS)]
        self._last_narrative = name
        self.narrative_description.configure(text=NARRATIVE_DESCRIPTIONS.get(name, ""))
        self._update_progression_score()
        self.draw_energy_chart()

    def _update_progression_score(self) -> None:
        """Show how well the current set follows the selected energy curve (0–100).

        The set is scored against the curve selected now, so the user can compare
        narratives without regenerating. Green ≥ 80, yellow ≥ 60, red below. The note
        says when the set was built for a different curve, or when the library
        doesn't have songs at the energies the curve asks for.
        """
        if not hasattr(self, "progression_score_label"):
            return
        colors = THEMES.get(getattr(self, "current_theme", "Dark"), THEMES["Dark"])
        tracks = getattr(self, "generated_setlist", [])
        if not tracks:
            self.progression_score_label.configure(text="—", text_color=colors["muted"])
            self.progression_detail_label.configure(text="Generate a set to score it")
            return

        # Score the current set against whatever curve is selected *now*, so the user can
        # compare narratives before regenerating.
        curve = self.current_narrative_curve()
        score = score_set(tracks, curve, self._setlist_target_duration)
        if score >= 80:
            color, verdict = colors["accent"], "Follows the narrative closely"
        elif score >= 60:
            color, verdict = "#eab308", "Roughly follows the narrative"
        else:
            color, verdict = colors["danger"], "Drifts from the narrative"
        self.progression_score_label.configure(text=f"{score:.0f}", text_color=color)

        detail = f"{verdict} · {len(tracks)} songs"
        if self.narrative_menu.get() != getattr(self, "_setlist_narrative", None) or (
                self.narrative_menu.get() == CUSTOM and curve != getattr(self, "_setlist_curve", None)):
            detail += "\nSet was built for a different curve. Regenerate to refit."
        else:
            # Point at what usually limits the score: the library's energy range.
            energies = [track.energy_10 for track in tracks]
            low, high = min(point[1] for point in curve), max(point[1] for point in curve)
            if score < 80 and (max(energies) < high - 1.5 or min(energies) > low + 1.5):
                detail += "\nYour library may not cover this energy range."
        self.progression_detail_label.configure(text=detail)

    def _energy_chart_geometry(self) -> tuple[float, float, float, float]:
        """Plot area (left, top, right, bottom) inside the chart canvas."""
        canvas = self.energy_chart
        width = max(canvas.winfo_width(), 300)
        height = max(canvas.winfo_height(), 120)
        return 38.0, 26.0, width - 16.0, height - 26.0

    def _chart_xy(self, progress: float, energy: float) -> tuple[float, float]:
        """Convert (progress 0–1, energy 1–10) to pixel coordinates on the energy chart."""
        left, top, right, bottom = self._energy_chart_geometry()
        x = left + progress * (right - left)
        y = bottom - (energy - MIN_ENERGY) / (MAX_ENERGY - MIN_ENERGY) * (bottom - top)
        return x, y

    def _chart_energy_at(self, y: float) -> float:
        """Convert a y pixel on the energy chart back to an energy value (used while dragging a point)."""
        _, top, _, bottom = self._energy_chart_geometry()
        fraction = (bottom - y) / max(1.0, bottom - top)
        return clamp_energy(MIN_ENERGY + fraction * (MAX_ENERGY - MIN_ENERGY))

    def draw_energy_chart(self) -> None:
        """Draw the energy-narrative chart on its Tk canvas.

        Grid lines and labels, the target curve as a dashed line, the generated set's
        energies as a solid line with dots, the five draggable points when the
        narrative is Custom, and a small legend.
        """
        canvas = getattr(self, "energy_chart", None)
        if canvas is None or not canvas.winfo_exists():
            return
        colors = THEMES.get(getattr(self, "current_theme", "Dark"), THEMES["Dark"])
        canvas.delete("all")
        canvas.configure(bg=colors["panel"])
        left, top, right, bottom = self._energy_chart_geometry()

        for energy in (1, 4, 7, 10):
            _, y = self._chart_xy(0, energy)
            canvas.create_line(left, y, right, y, fill=colors["border"])
            canvas.create_text(left - 8, y, text=str(energy), anchor="e", fill=colors["muted"], font=(UI_FONT, 9))
        for progress, label, anchor in ((0.0, "Start", "w"), (0.5, "Middle", "center"), (1.0, "End", "e")):
            x, _ = self._chart_xy(progress, MIN_ENERGY)
            canvas.create_text(x, bottom + 13, text=label, anchor=anchor, fill=colors["muted"], font=(UI_FONT, 9))
        canvas.create_text(left - 30, 9, text="Energy", anchor="w", fill=colors["muted"], font=(UI_FONT, 9))

        # Target curve (dashed).
        curve = self.current_narrative_curve()
        steps = 60
        target_points: list[float] = []
        for step, energy in enumerate(sample_curve(curve, [i / steps for i in range(steps + 1)])):
            target_points.extend(self._chart_xy(step / steps, energy))
        canvas.create_line(*target_points, fill=colors["muted"], width=2, dash=(6, 4), smooth=False)

        # Actual energies of the generated set (solid line + dots).
        tracks = getattr(self, "generated_setlist", [])
        if tracks:
            positions = set_progress(tracks, getattr(self, "_setlist_target_duration", None))
            actual_points = [self._chart_xy(p, float(t.energy_10 or 1)) for p, t in zip(positions, tracks)]
            if len(actual_points) > 1:
                canvas.create_line(*[c for point in actual_points for c in point], fill=colors["accent"], width=2)
            for x, y in actual_points:
                canvas.create_oval(x - 3.5, y - 3.5, x + 3.5, y + 3.5, fill=colors["accent"], outline=colors["panel"])

        # Custom curve handles.
        if self.narrative_menu.get() == CUSTOM:
            for index, (progress, energy) in enumerate(custom_curve(self.custom_curve_energies)):
                x, y = self._chart_xy(progress, energy)
                active = index == getattr(self, "_dragging_handle", None)
                radius = 8 if active else 6.5
                canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                   fill=colors["text"], outline=colors["accent"], width=2)

        # Legend.
        legend_x = right - 4
        canvas.create_text(legend_x, 9, anchor="e", fill=colors["accent"], font=(UI_FONT, 9, "bold"),
                           text="● Your set" if tracks else "")
        canvas.create_text(legend_x - (70 if tracks else 0), 9, anchor="e", fill=colors["muted"],
                           font=(UI_FONT, 9, "bold"), text="- - Target")

    def _on_energy_chart_press(self, event) -> None:
        """Mouse pressed on the chart: with a Custom curve, grab the draggable point nearest the click horizontally.
        """
        if self.narrative_menu.get() != CUSTOM:
            return
        # Grab the handle closest horizontally to the click.
        distances = [abs(event.x - self._chart_xy(position, 0)[0]) for position in CUSTOM_HANDLE_POSITIONS]
        nearest = min(range(len(distances)), key=distances.__getitem__)
        left, _, right, _ = self._energy_chart_geometry()
        if distances[nearest] <= (right - left) / (2 * (len(CUSTOM_HANDLE_POSITIONS) - 1)):
            self._dragging_handle = nearest
            self._on_energy_chart_drag(event)

    def _on_energy_chart_drag(self, event) -> None:
        """Dragging: move the grabbed point to the mouse's energy level and redraw."""
        if self._dragging_handle is None:
            return
        self.custom_curve_energies[self._dragging_handle] = round(self._chart_energy_at(event.y), 1)
        self.draw_energy_chart()

    def _on_energy_chart_release(self, event=None) -> None:
        """Mouse released: let go of the point and re-score the set against the new curve."""
        if self._dragging_handle is None:
            return
        self._dragging_handle = None
        self._update_progression_score()
        self.draw_energy_chart()

    def export_m3u(self) -> None:
        """Save the current set as an .m3u playlist that DJ software and media players can open."""
        if not getattr(self, "generated_setlist", []):
            self.library_status.configure(text="Generate a setlist first")
            return
        path = filedialog.asksaveasfilename(defaultextension=".m3u", filetypes=[("M3U Playlist", "*.m3u")])
        if path:
            with open(path, "w", encoding="utf-8") as output:
                output.write("#EXTM3U\n")
                for track in self.generated_setlist:
                    output.write(f"#EXTINF:{int(track.duration)},{track.display_name}\n{track.path}\n")
            self.library_status.configure(text=f"Exported {len(self.generated_setlist)} tracks")

    def _find_track_by_name(self, name: str):
        """The library song whose "Artist - Title" matches ``name``, or None."""
        return next((track for track in getattr(self, "_all_tracks", self.library) if track.display_name == name), None)

    def _select_outgoing_track(self, name: str) -> None:
        """The outgoing song was chosen: show its details and recompute the transition."""
        track = self._find_track_by_name(name)
        if not track:
            return
        self.outgoing_track = track
        self.outgoing_title.configure(text=track.display_name)
        self.outgoing_details.configure(text=(
            f"BPM: {track.bpm:.1f}  |  Key: {track.key}  |  Camelot: {track.camelot}\n"
            f"Energy: {track.energy_10}/10  |  Danceability: {track.danceability:.0%}\n"
            f"Duration: {self.format_duration(track.duration)}\n"
            f"Analysis: {'estimated' if track.analyzed else 'not analyzed'}"
        ), font=(UI_FONT, 11), justify="left", anchor="nw")
        self._update_transition_summary()
        self.draw_camelot_wheel()

    def _select_incoming_track(self, name: str) -> None:
        """The incoming song was chosen: show its details and recompute the transition."""
        track = self._find_track_by_name(name)
        if not track:
            return
        self.incoming_track = track
        self.incoming_title.configure(text=track.display_name)
        self.incoming_details.configure(text=(
            f"BPM: {track.bpm:.1f}  |  Key: {track.key}  |  Camelot: {track.camelot}\n"
            f"Energy: {track.energy_10}/10  |  Danceability: {track.danceability:.0%}\n"
            f"Duration: {self.format_duration(track.duration)}\n"
            f"Analysis: {'estimated' if track.analyzed else 'not analyzed'}"
        ), font=(UI_FONT, 11), justify="left", anchor="nw")
        self._update_transition_summary()
        self.draw_camelot_wheel()

    def _update_transition_summary(self) -> None:
        """Fill the compatibility panel for the selected pair.

        Shows the overall compatibility score and plain-language verdicts for the key
        relationship (same key, relative key, same mode...), tempo (within 3 or 8
        BPM, or double time) and energy flow, a general recommendation, and then
        builds the structure-aware transition plan.
        """
        if not hasattr(self, "outgoing_track") or not hasattr(self, "incoming_track"):
            return

        outgoing = self.outgoing_track
        incoming = self.incoming_track
        score = compatibility_score(outgoing, incoming)

        key_match = key_relationship(outgoing.camelot, incoming.camelot)

        if outgoing.bpm > 0 and incoming.bpm > 0:
            bpm_difference = abs(outgoing.bpm - incoming.bpm)
            if bpm_difference <= 3:
                bpm_match = "Excellent — within 3 BPM"
            elif bpm_difference <= 8:
                bpm_match = "Good — within 8 BPM"
            elif outgoing.bpm * 2 >= incoming.bpm - 3 and outgoing.bpm * 2 <= incoming.bpm + 3:
                bpm_match = "Good — possible double time"
            else:
                bpm_match = f"Review — {bpm_difference:.1f} BPM apart"
        else:
            bpm_match = "Unknown — track needs analysis"

        energy_difference = abs(outgoing.energy_10 - incoming.energy_10)
        if energy_difference <= 1:
            energy_match = "Smooth — energy stays consistent"
        elif incoming.energy_10 > outgoing.energy_10:
            energy_match = "Build — incoming track gains energy"
        else:
            energy_match = "Lift-down — incoming track lowers energy"

        self.transition_score.configure(text=f"{score:.0f}%")
        self.key_match_label.configure(text=f"Key match: {key_match}")
        self.bpm_match_label.configure(text=f"Tempo match: {bpm_match}")
        self.energy_match_label.configure(text=f"Energy flow: {energy_match}")
        self._update_transition_glance(outgoing, incoming)

        if score >= 85:
            recommendation = "Excellent estimated compatibility. Use a short-to-medium blend and verify the timing by ear."
        elif score >= 65:
            recommendation = "Good candidate. Match phrasing and beats, then test a short blend before committing."
        else:
            recommendation = "Challenging transition. Consider a short cut, filter fade, or a different incoming track."
        self.transition_recommendation.configure(text=recommendation)
        self._refresh_transition_plan()

    def draw_camelot_wheel(self) -> None:
        """Draw the Camelot wheel with the outgoing (O) and incoming (I) songs marked on it.

        The wheel is 12 numbered positions like a clock, with major keys (B) on the
        outer ring and minor keys (A) on the inner ring. Neighbouring positions and
        the same number on the other ring mix well. Everything is sized from one
        radius based on the canvas's smaller side, so the wheel stays round and its
        text scales with it.
        """
        canvas = getattr(self, "camelot_wheel", None)
        if canvas is None:
            return
        canvas.delete("all")

        colors = THEMES.get(getattr(self, "current_theme", "Dark"), THEMES["Dark"])
        canvas.configure(bg=colors["panel"])
        width = max(canvas.winfo_width(), 200)
        height = max(canvas.winfo_height(), 200)

        # Everything is sized from one radius taken from the *smaller* canvas side, so
        # the wheel is always a true circle that fits (no clipping) and the text scales
        # with it. A strip at the bottom is reserved for the legend.
        legend_height = 22
        outer_r = max(50.0, min(width, height - legend_height) / 2 - 4)
        mid_r = outer_r * 0.67     # boundary between B (outer) and A (inner) rings
        hole_r = outer_r * 0.36    # empty centre
        cx = width / 2
        cy = (height - legend_height) / 2

        def blend(hex_color: str, other: str, amount: float) -> str:
            """Mix two hex colours (used for the softer inner-ring shades)."""
            a = [int(hex_color[i:i + 2], 16) for i in (1, 3, 5)]
            b = [int(other[i:i + 2], 16) for i in (1, 3, 5)]
            return "#" + "".join(f"{round(x + (y - x) * amount):02x}" for x, y in zip(a, b))

        def readable_on(fill: str) -> str:
            """Dark or white text, whichever is readable on the given background colour."""
            r, g, b = (int(fill[i:i + 2], 16) for i in (1, 3, 5))
            return "#111315" if 0.299 * r + 0.587 * g + 0.114 * b > 150 else "#ffffff"

        def clock_angle(number: int) -> float:
            """Clockwise degrees from 12 o'clock: 12 at the top, 1 at one o'clock, like a clock."""
            return (number % 12) * 30.0

        def point(radius: float, angle_degrees: float) -> tuple[float, float]:
            """Canvas coordinates of the point at ``radius`` and clock angle ``angle_degrees`` from the centre."""
            # Screen y grows downward, so clockwise-from-top is (sin, -cos).
            radians = angle_degrees * pi / 180
            return cx + radius * sin(radians), cy - radius * cos(radians)

        def ring_fill(number: int, letter: str) -> str:
            """Colour of one wheel segment: the key's colour, softened for the inner (minor) ring."""
            base = CAMELOT_SECTION_COLORS[number]
            # Inner (minor, A) ring is a softer shade of the same hue so the rings read apart.
            return base if letter == "B" else blend(base, colors["panel"], 0.35)

        # Tk arcs measure angles counter-clockwise from 3 o'clock, so convert from clock angles.
        for radius, letter in ((outer_r, "B"), (mid_r, "A")):
            for number in range(1, 13):
                tk_start = 90 - clock_angle(number) - 15
                canvas.create_arc(cx - radius, cy - radius, cx + radius, cy + radius,
                                  start=tk_start, extent=30, style="pieslice",
                                  fill=ring_fill(number, letter), outline=colors["panel"], width=2)
        canvas.create_oval(cx - hole_r, cy - hole_r, cx + hole_r, cy + hole_r,
                           fill=colors["panel"], outline=colors["panel"])

        label_size = max(8, min(15, round(outer_r / 10)))
        b_label_r = (outer_r + mid_r) / 2
        a_label_r = (mid_r + hole_r) / 2
        for number in range(1, 13):
            for radius, letter, size in ((b_label_r, "B", label_size), (a_label_r, "A", max(8, label_size - 1))):
                x, y = point(radius, clock_angle(number))
                canvas.create_text(x, y, text=f"{number}{letter}", fill=readable_on(ring_fill(number, letter)),
                                   font=(UI_FONT, size, "bold"))

        centre_size = max(8, min(12, round(outer_r / 13)))
        canvas.create_text(cx, cy - centre_size * 0.8, text="B = major", fill=colors["muted"],
                           font=(UI_FONT, centre_size, "bold"))
        canvas.create_text(cx, cy + centre_size * 0.8, text="A = minor", fill=colors["muted"],
                           font=(UI_FONT, centre_size, "bold"))

        outgoing_code = getattr(getattr(self, "outgoing_track", None), "camelot", "--")
        incoming_code = getattr(getattr(self, "incoming_track", None), "camelot", "--")
        incoming_color = "#ff5c93"
        marker_r = max(9.0, outer_r * 0.085)
        marker_font = max(8, round(marker_r * 0.95))

        def parse(code: str) -> Optional[tuple[int, str]]:
            """Split a Camelot code like "8A" into (8, "A"), or None if it isn't valid."""
            try:
                number, letter = int(str(code)[:-1]), str(code)[-1].upper()
            except (TypeError, ValueError):
                return None
            return (number, letter) if 1 <= number <= 12 and letter in {"A", "B"} else None

        def draw_marker(parsed: tuple[int, str], label: str, fill: str, nudge: float) -> None:
            """Draw a lettered circle on a song's key segment (shifted slightly when both songs share a key)."""
            number, letter = parsed
            radius = b_label_r if letter == "B" else a_label_r
            # Sit on the segment, nudged around the ring if both tracks share a key.
            x, y = point(radius, clock_angle(number) + nudge)
            canvas.create_oval(x - marker_r, y - marker_r, x + marker_r, y + marker_r,
                               fill=fill, outline=colors["text"], width=2)
            canvas.create_text(x, y, text=label, fill=readable_on(fill),
                               font=(UI_FONT, marker_font, "bold"))

        outgoing, incoming = parse(outgoing_code), parse(incoming_code)
        same_key = outgoing is not None and outgoing == incoming
        if outgoing:
            draw_marker(outgoing, "O", colors["accent"], -8 if same_key else 0)
        if incoming:
            draw_marker(incoming, "I", incoming_color, 8 if same_key else 0)

        # Legend, centred under the wheel.
        legend_y = height - legend_height / 2
        legend_font = (UI_FONT, 10)
        dot = 5
        left = cx - 78
        canvas.create_oval(left - dot, legend_y - dot, left + dot, legend_y + dot, fill=colors["accent"], outline="")
        canvas.create_text(left + dot + 5, legend_y, anchor="w", text="Outgoing", fill=colors["muted"], font=legend_font)
        right = cx + 18
        canvas.create_oval(right - dot, legend_y - dot, right + dot, legend_y + dot, fill=incoming_color, outline="")
        canvas.create_text(right + dot + 5, legend_y, anchor="w", text="Incoming", fill=colors["muted"], font=legend_font)

    # ----- Structure analysis (background) ----------------------------------

    def structure_for(self, track: Optional[Track]) -> Optional[StructureAnalysis]:
        """Structure for a track if known; otherwise queue it for background analysis."""
        if track is None:
            return None
        path = track.path
        if path in self._structures:
            return self._structures[path]
        cached = self.database.get_structure(path)
        if cached is not None:
            self._structures[path] = cached
            return cached
        if path not in self._structure_pending:
            self._structure_pending.add(path)
            self._structure_jobs.put((path, self.database.generation))
            self._ensure_structure_worker()
        return None

    def _ensure_structure_worker(self) -> None:
        """Start the single background thread that analyses song structure, if it isn't running.

        It takes songs from ``_structure_jobs`` one at a time, analyses them, caches
        the result in the database (except "file not found", in case the file comes
        back) and reports through ui_queue. Results for a library that was cleared in
        the meantime are thrown away.
        """
        if self._structure_worker is not None and self._structure_worker.is_alive():
            return

        def worker() -> None:
            """The structure-analysis loop that runs forever on the background thread."""
            while True:
                path, generation = self._structure_jobs.get()
                try:
                    analysis = analyze_file(path)
                except Exception as error:   # analyze_file shouldn't raise; stay alive regardless
                    analysis = StructureAnalysis(available=False, error=f"Unexpected error ({type(error).__name__})")
                if self.database.generation != generation:
                    continue   # library was cleared while analyzing
                # Missing files aren't cached (they may come back); everything else is.
                if analysis.available or "not found" not in analysis.error:
                    try:
                        self.database.save_structure(path, analysis, generation=generation)
                    except Exception:
                        pass
                self.ui_queue.put(("structure_ready", (path, analysis)))

        self._structure_worker = self._run_in_background(worker)

    def _on_structure_ready(self, value) -> None:
        """A structure analysis finished: store it and update the plan if it's for one of the selected songs."""
        path, analysis = value if isinstance(value, tuple) else (value, None)
        self._structure_pending.discard(path)
        if analysis is not None:
            self._structures[path] = analysis
        selected = {getattr(getattr(self, name, None), "path", None) for name in ("outgoing_track", "incoming_track")}
        if path in selected:
            self._refresh_transition_plan()

    # ----- Transition plan ------------------------------------------------------

    def _refresh_transition_plan(self) -> None:
        """Recompute and display the transition plan for the selected pair.

        Uses the songs' structure if it's known; otherwise the plan is made from
        tempo/key/energy alone while the structure is analysed in the background, and
        it updates automatically when the analysis arrives.
        """
        if not hasattr(self, "plan_title"):
            return
        outgoing = getattr(self, "outgoing_track", None)
        incoming = getattr(self, "incoming_track", None)
        if outgoing is None or incoming is None:
            self.transition_plan = None
            self.plan_title.configure(text="Select two tracks")
            for label in (self.plan_description, self.plan_instruction, self.plan_reasons, self.plan_warnings, self.plan_status):
                label.configure(text="")
            self.draw_structure_timeline()
            self.draw_technique_scores()
            return

        out_structure = self.structure_for(outgoing)
        in_structure = self.structure_for(incoming)
        pending = [name for name, track, structure in (("outgoing", outgoing, out_structure), ("incoming", incoming, in_structure))
                   if structure is None and track.path in self._structure_pending]
        plan = plan_transition(outgoing, incoming, out_structure, in_structure)
        self.transition_plan = plan

        best = plan.best
        self.plan_title.configure(text=f"{best.name}  ·  {best.score:.0f}")
        self.plan_description.configure(text=best.description)
        self.plan_instruction.configure(text=best.window.instruction)
        bullets = [*plan.factors, *best.reasons]
        self.plan_reasons.configure(text="\n".join(f"•  {line}" for line in bullets))
        warnings = [w for w in plan.warnings if not pending or "not analyzed yet" not in w]
        self.plan_warnings.configure(text="\n".join(f"⚠  {w}" for w in warnings))
        if pending:
            self.plan_status.configure(text=f"Analyzing {' and '.join(pending)} structure…")
        elif plan.structure_used:
            self.plan_status.configure(text="Based on predicted structure")
        else:
            self.plan_status.configure(text="Based on tempo, key and energy only")
        self.transition_recommendation.configure(
            text=f"Recommended: {best.name}. {best.window.instruction}")
        self.draw_structure_timeline()
        self.draw_technique_scores()

    def draw_technique_scores(self) -> None:
        """Draw the bar chart of all seven techniques' scores (best one highlighted).

        Hovering a row shows that technique's main reason in the status line.
        """
        canvas = getattr(self, "technique_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return
        colors = THEMES.get(getattr(self, "current_theme", "Dark"), THEMES["Dark"])
        canvas.delete("all")
        canvas.configure(bg=colors["panel"])
        plan = getattr(self, "transition_plan", None)
        if plan is None:
            return
        width = max(canvas.winfo_width(), 240)
        results = [plan.best, *plan.alternatives]
        row_h = 30
        canvas.configure(height=row_h * len(results) + 6)
        name_w = 150
        for index, result in enumerate(results):
            y = 6 + index * row_h
            is_best = index == 0
            tag = f"tech{index}"
            # A filled (panel-coloured) backdrop: Tk only detects the pointer over filled
            # canvas items, so an unfilled rectangle would never receive hover events.
            canvas.create_rectangle(0, y, width, y + row_h - 2, outline="", fill=colors["panel"], tags=(tag,))
            canvas.create_text(0, y + 10, anchor="w", text=result.name, fill=colors["text"] if is_best else colors["muted"],
                               font=(UI_FONT, 11, "bold" if is_best else "normal"), tags=(tag,))
            bar_x0, bar_x1 = name_w, width - 36
            canvas.create_rectangle(bar_x0, y + 4, bar_x1, y + 16, fill=colors["input"], outline="", tags=(tag,))
            fill_x = bar_x0 + (bar_x1 - bar_x0) * result.score / 100
            canvas.create_rectangle(bar_x0, y + 4, fill_x, y + 16, outline="", tags=(tag,),
                                    fill=colors["accent"] if is_best else colors["border"])
            canvas.create_text(width - 2, y + 10, anchor="e", text=f"{result.score:.0f}", tags=(tag,),
                               fill=colors["text"] if is_best else colors["muted"], font=(UI_FONT, 11, "bold"))
            canvas.tag_bind(tag, "<Enter>", lambda event, r=result: self.plan_status.configure(
                text=f"{r.name}: {r.reasons[0] if r.reasons else r.description}"[:110]))

    # ----- Structure timeline ------------------------------------------------

    SECTION_COLORS = {
        "Intro": "#3b82f6", "Groove": "#64748b", "Build-up": "#f59e0b", "Drop": "#ef4444",
        "High Energy": "#f97316", "Breakdown": "#8b5cf6", "Outro": "#14b8a6",
    }

    def draw_structure_timeline(self) -> None:
        """Draw both songs' predicted structure as two lanes.

        Each lane shows coloured sections, a loudness envelope like a waveform, tick
        marks at every 8-bar phrase, and the recommended mixing window. In "Aligned
        at mix point" view the incoming lane is shifted so the two mix points line up
        vertically, showing exactly what plays over what. Hovering a section shows its
        times, length, energy, bass and confidence.
        """
        canvas = getattr(self, "structure_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return
        colors = THEMES.get(getattr(self, "current_theme", "Dark"), THEMES["Dark"])
        canvas.delete("all")
        canvas.configure(bg=colors["panel"])
        width = max(canvas.winfo_width(), 400)
        height = max(canvas.winfo_height(), 300)
        left, right = 14, width - 14

        outgoing = getattr(self, "outgoing_track", None)
        incoming = getattr(self, "incoming_track", None)
        if outgoing is None or incoming is None:
            canvas.create_text(width / 2, height / 2, text="Select two tracks to compare their structure",
                               fill=colors["muted"], font=(UI_FONT, 12))
            return

        plan = getattr(self, "transition_plan", None)
        window = plan.best.window if plan else None
        lanes = [("OUTGOING", outgoing, self._structures.get(outgoing.path)),
                 ("INCOMING", incoming, self._structures.get(incoming.path))]
        durations = [max(1.0, (s.duration if s and s.available else 0) or float(t.duration or 0) or 240.0)
                     for _, t, s in lanes]

        aligned = self.structure_view.get().startswith("Aligned") and window is not None
        offsets = [0.0, (window.out_start - window.in_start) if aligned else 0.0]
        span_start = min(offsets[0], offsets[1])
        span_end = max(offsets[0] + durations[0], offsets[1] + durations[1])
        scale = (right - left) / max(1.0, span_end - span_start)

        def x_of(lane: int, seconds: float) -> float:
            """x pixel for ``seconds`` into the song shown in ``lane`` (accounts for the alignment shift)."""
            return left + (offsets[lane] + seconds - span_start) * scale

        lane_tops = [30, 148]
        label_h, env_h = 24, 56
        self._timeline_hover = canvas.create_text(right, 12, anchor="e", text="Hover a section for details",
                                                  fill=colors["muted"], font=(UI_FONT, 10))
        for lane, (title, track, structure) in enumerate(lanes):
            top = lane_tops[lane]
            canvas.create_text(left, top - 10, anchor="w", fill=colors["muted"], font=(UI_FONT, 10, "bold"),
                               text=f"{title}  ·  {track.display_name[:60]}  ·  {track.bpm:.0f} BPM  {track.camelot}")
            x0, x1 = x_of(lane, 0), x_of(lane, durations[lane])
            canvas.create_rectangle(x0, top, x1, top + label_h + env_h, fill=colors["input"], outline="")
            if structure is None or not structure.available:
                if track.path in self._structure_pending or structure is None:
                    message = "Analyzing structure…"
                else:
                    message = f"Structure unavailable — {structure.error}"
                canvas.create_text((x0 + x1) / 2, top + (label_h + env_h) / 2, text=message,
                                   fill=colors["muted"], font=(UI_FONT, 11))
                continue

            for section in structure.sections:
                sx0, sx1 = x_of(lane, section.start), x_of(lane, section.end)
                color = self.SECTION_COLORS.get(section.label, colors["border"])
                tag = f"sec{lane}_{section.start_bar}"
                canvas.create_rectangle(sx0, top, sx1, top + label_h, fill=color, outline=colors["panel"], tags=(tag,))
                if sx1 - sx0 > 46:
                    canvas.create_text((sx0 + sx1) / 2, top + label_h / 2, text=section.label, tags=(tag,),
                                       fill="#ffffff", font=(UI_FONT, 9, "bold"))
                detail = (f"{title.title()} · {section.label} (predicted) · {fmt_time(section.start)}–"
                          f"{fmt_time(section.end)} · {section.bars} bars · energy {section.energy:.0%} · "
                          f"bass {section.bass:.0%} · confidence {section.confidence:.0%}")
                canvas.tag_bind(tag, "<Enter>", lambda event, d=detail: canvas.itemconfigure(self._timeline_hover, text=d))
                canvas.tag_bind(tag, "<Leave>", lambda event: canvas.itemconfigure(
                    self._timeline_hover, text="Hover a section for details"))

            # Loudness envelope, mirrored around a centre line like a waveform overview.
            env = structure.envelope
            if env:
                mid = top + label_h + env_h / 2
                points_top, points_bottom = [], []
                for i, value in enumerate(env):
                    t = structure.duration * i / max(1, len(env) - 1)
                    x = x_of(lane, t)
                    half = max(0.5, value * (env_h / 2 - 3))
                    points_top.append((x, mid - half))
                    points_bottom.append((x, mid + half))
                polygon = [c for point in points_top + points_bottom[::-1] for c in point]
                canvas.create_polygon(*polygon, fill=colors["muted"], outline="")
            for phrase in structure.phrase_times:
                px = x_of(lane, phrase)
                canvas.create_line(px, top + label_h, px, top + label_h + 5, fill=colors["text"])
            canvas.create_text(x0, top + label_h + env_h + 10, anchor="w", text="0:00", fill=colors["muted"],
                               font=(UI_FONT, 9))
            canvas.create_text(x1, top + label_h + env_h + 10, anchor="e", text=fmt_time(durations[lane]),
                               fill=colors["muted"], font=(UI_FONT, 9))

        # Mixing window highlight on both lanes.
        if window is not None:
            accent = colors["accent"]
            spans = [(0, window.out_start, window.out_end), (1, window.in_start, window.in_end)]
            for lane, start, end in spans:
                top = lane_tops[lane]
                if end - start > 0.5:
                    canvas.create_rectangle(x_of(lane, start), top - 2, x_of(lane, end), top + label_h + env_h + 2,
                                            outline=accent, width=2, dash=(5, 3))
                else:
                    canvas.create_line(x_of(lane, start), top - 4, x_of(lane, start), top + label_h + env_h + 4,
                                       fill=accent, width=3)
            if aligned:
                mix_x = x_of(0, window.out_start)
                canvas.create_line(mix_x, lane_tops[0] + label_h + env_h + 2, mix_x, lane_tops[1] - 2,
                                   fill=accent, width=2, dash=(2, 2))
                canvas.create_text(mix_x + 6, (lane_tops[0] + label_h + env_h + lane_tops[1]) / 2 + 6, anchor="w",
                                   fill=accent, font=(UI_FONT, 10, "bold"),
                                   text=f"Mix point: outgoing {fmt_time(window.out_start)} → incoming "
                                        f"{fmt_time(window.in_start)}  ({plan.best.name})")
            if window.swap_time is not None:
                sx = x_of(0, window.swap_time)
                sy = lane_tops[0] + label_h + env_h + 2
                canvas.create_polygon(sx, sy - 6, sx + 6, sy, sx, sy + 6, sx - 6, sy, fill=accent, outline="")
                canvas.create_text(sx + 9, sy + 10, anchor="w", text="bass swap", fill=accent,
                                   font=(UI_FONT, 9, "bold"))

        # Legend.
        lx, ly = left, height - 14
        for label, color in self.SECTION_COLORS.items():
            canvas.create_rectangle(lx, ly - 5, lx + 10, ly + 5, fill=color, outline="")
            canvas.create_text(lx + 14, ly, anchor="w", text=label, fill=colors["muted"], font=(UI_FONT, 9))
            lx += 14 + len(label) * 6.5 + 14
        canvas.create_text(right, ly, anchor="e", text="▭ mixing window", fill=colors["accent"],
                           font=(UI_FONT, 9, "bold"))

    def _refresh_scroll_region(self, frame) -> None:
        """Recalculate a scrollable frame's scroll area after its rows changed (once, at the next idle moment)."""
        canvas = frame._parent_canvas
        job_name = "_scroll_refresh_job"
        existing = getattr(canvas, job_name, None)
        if existing is not None:
            try:
                canvas.after_cancel(existing)
            except Exception:
                pass
        job = canvas.after_idle(lambda: canvas.configure(scrollregion=canvas.bbox("all")))
        setattr(canvas, job_name, job)

    @staticmethod
    def format_duration(seconds: float) -> str:
        """Format seconds as m:ss for the library table."""
        minutes, remainder = divmod(max(0, int(seconds)), 60)
        return f"{minutes}:{remainder:02d}"

    def _reset_transition_summary(self) -> None:
        """Blank the compatibility panel (score, verdicts, recommendation, at-a-glance table)."""
        self.transition_score.configure(text="—")
        self.key_match_label.configure(text="Key match: —")
        self.bpm_match_label.configure(text="Tempo match: —")
        self.energy_match_label.configure(text="Energy flow: —")
        self.transition_recommendation.configure(text="Select two tracks to calculate a transition estimate.")
        for cells in getattr(self, "glance_cells", {}).values():
            for cell in cells:
                cell.configure(text="—")

    def _update_transition_glance(self, outgoing: Track, incoming: Track) -> None:
        """Fill the "at a glance" table: each song's tempo, key, energy and length, and what changes.

        The tempo row says how far the incoming song's pitch/tempo fader must move to
        match the outgoing song, which is the number a DJ actually sets.
        """
        if not hasattr(self, "glance_cells"):
            return

        def fill(name: str, out_text: str, in_text: str, change: str) -> None:
            for cell, text in zip(self.glance_cells[name], (out_text, in_text, change)):
                cell.configure(text=text)

        if outgoing.bpm > 0 and incoming.bpm > 0:
            pitch = (outgoing.bpm / incoming.bpm - 1) * 100
            change = "Same tempo" if abs(pitch) < 0.05 else f"Incoming {pitch:+.1f}% to match"
            fill("Tempo", f"{outgoing.bpm:.1f} BPM", f"{incoming.bpm:.1f} BPM", change)
        else:
            fill("Tempo", f"{outgoing.bpm:.1f} BPM" if outgoing.bpm > 0 else "—",
                 f"{incoming.bpm:.1f} BPM" if incoming.bpm > 0 else "—", "Needs analysis")
        same_key = outgoing.camelot == incoming.camelot
        fill("Key", f"{outgoing.camelot}  {outgoing.key}", f"{incoming.camelot}  {incoming.key}",
             "No change" if same_key else f"{outgoing.camelot} → {incoming.camelot}")
        energy_change = incoming.energy_10 - outgoing.energy_10
        fill("Energy", f"{outgoing.energy_10}/10", f"{incoming.energy_10}/10",
             "No change" if energy_change == 0 else f"{energy_change:+d}")
        length_change = incoming.duration - outgoing.duration
        fill("Length", self.format_duration(outgoing.duration), self.format_duration(incoming.duration),
             ("+" if length_change >= 0 else "−") + self.format_duration(abs(length_change)))

    def _fit_library_columns(self) -> None:
        """Size the Title and Artist columns to the table's current width, redrawing only if they changed.

        Runs after the window settles from a resize and when the library divider is
        let go, so a big library isn't redrawn on every pixel of a drag.
        """
        if not hasattr(self, "library_table") or not self.library_table.body.winfo_exists():
            return
        canvas_width = self.library_table.body_width()
        if canvas_width <= 1:
            return
        columns = library_column_widths(logical_px(self, canvas_width))
        if columns == self._library_columns:
            return
        self._library_columns = columns
        self.refresh_library()

    def _sort_library(self, key: str) -> None:
        """Column header clicked: sort by that column, or reverse the order if it is already the sort column."""
        if getattr(self, "library_sort_key", "artist") == key:
            self.library_sort_reverse = not getattr(self, "library_sort_reverse", False)
        else:
            self.library_sort_key = key
            self.library_sort_reverse = False
        self.refresh_library()

    def show_in_library(self, track: Track) -> None:
        """Jump from the dashboard to a song in the Music Library."""
        self.bpm_filter.set("All BPM")
        self.key_filter.set("All Keys")
        self.library_search.delete(0, "end")
        self.library_search.insert(0, track.title or "")
        self.refresh_library()
        self.show_page("Music Library")
        shown = self.library_table.select(track.id, scroll_into_view=True)
        if shown is not None:
            self._on_library_select(shown)

    def _clear_library_filters(self) -> None:
        """Clear the search box and the BPM/key filters, showing the whole library again."""
        self.library_search.delete(0, "end")
        self.bpm_filter.set("All BPM")
        self.key_filter.set("All Keys")
        self.refresh_library()

    def _on_app_resized(self, event=None) -> None:
        """The window changed size: wait until resizing pauses (120 ms) before re-laying out, so dragging stays smooth.
        """
        if event is not None and event.widget is not self:
            return
        if getattr(self, "_resize_job", None) is not None:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(120, self._finish_resize)

    def _finish_resize(self) -> None:
        """Adapt the layout to the new window size.

        Re-wraps long text in the cards to their new width, redraws the Camelot
        wheel, hides the energy chart in short windows (unless the user chose), and
        re-renders the set list if the TRACK column's width changed.
        """
        self._resize_job = None
        try:
            self._wrap_detail_text()
            self._fit_library_columns()

            if hasattr(self, "outgoing_card") and self.outgoing_card.winfo_exists():
                card_width = max(220, int(logical_px(self, self.outgoing_card.winfo_width())) - 36)
                self.outgoing_title.configure(wraplength=card_width)
                self.outgoing_details.configure(wraplength=card_width)

            if hasattr(self, "incoming_card") and self.incoming_card.winfo_exists():
                card_width = max(220, int(logical_px(self, self.incoming_card.winfo_width())) - 36)
                self.incoming_title.configure(wraplength=card_width)
                self.incoming_details.configure(wraplength=card_width)

            self._fit_transition_summary_text()

            if hasattr(self, "camelot_wheel") and self.camelot_wheel.winfo_exists():
                self.draw_camelot_wheel()

            self._auto_chart_visibility()

            if getattr(self, "set_context", None) is not None and hasattr(self, "setlist_frame"):
                width = self._setlist_track_width()
                if width != getattr(self, "_rendered_track_width", None):
                    self._rendered_track_width = width
                    self._render_setlist()

            if hasattr(self, "plan_card") and self.plan_card.winfo_exists():
                text_width = max(320, int(logical_px(self, self.plan_card.winfo_width()) * 0.6) - 36)
                for label in (self.plan_description, self.plan_instruction, self.plan_reasons, self.plan_warnings):
                    label.configure(wraplength=text_width)
        except Exception:
            pass

    def _wrap_detail_text(self, event=None) -> None:
        """Wrap the Track Details text to the details pane's current width.

        Runs on every size change of the pane, so the text reflows live while the
        divider is dragged. Skips the work when the width hasn't actually changed.
        """
        if not hasattr(self, "detail_card") or not self.detail_card.winfo_exists():
            return
        width = max(180, int(logical_px(self, self.detail_card.winfo_width())) - 32)
        if width == getattr(self, "_detail_wrap_width", None):
            return
        self._detail_wrap_width = width
        for label in (self.detail_title, self.detail_artist, self.detail_info):
            label.configure(wraplength=width)

    def _fit_transition_summary_text(self, event=None) -> None:
        """Wrap the compatibility text so it always fits beside the Camelot wheel.

        The widths come only from the panel's width, never from where the columns
        currently sit: those move whenever the text re-wraps, which would make the
        layout chase itself. The wheel gets 40% of the space right of the score (at
        least its minimum), the match lines the rest; their wrap width keeps the
        columns' combined requested width within the panel, so nothing is cut off.
        """
        summary = getattr(self, "transition_summary", None)
        if summary is None or not summary.winfo_exists() or summary.winfo_width() <= 1:
            return
        panel = logical_px(self, summary.winfo_width())
        score_column = 140                                   # score label 110 + its padding
        wheel_minimum = logical_px(self, self.camelot_wheel.winfo_reqwidth()) + 20
        wheel_column = max(wheel_minimum, (panel - score_column) * 0.4)
        match_width = int(max(140, panel - score_column - wheel_column - 16))
        recommendation_width = int(max(200, panel - wheel_column - 40))
        widths = (match_width, recommendation_width)
        if widths == getattr(self, "_summary_wrap_widths", None):
            return
        self._summary_wrap_widths = widths
        for label in (self.key_match_label, self.bpm_match_label, self.energy_match_label):
            label.configure(wraplength=match_width)
        self.transition_recommendation.configure(wraplength=recommendation_width)

    def _fit_transition_card_text(self, card, title_label, details_label) -> None:
        """Wrap a song card's title and details to the card's current width."""
        if not card.winfo_exists():
            return
        available = max(180, int(logical_px(self, card.winfo_width())) - 36)
        title_label.configure(wraplength=available)
        details_label.configure(wraplength=available)

    def _set_beam_width(self, value: float) -> None:
        """Beam width slider moved: store the new width (5–50) and update its label."""
        self.beam_width = max(5, min(50, int(round(value))))
        if hasattr(self, "beam_width_label"):
            self.beam_width_label.configure(text=f"{self.beam_width} candidates")

    def _change_set_size_mode(self, mode: str) -> None:
        """Songs/Minutes switch: enable the matching size box and disable the other."""
        if mode == "Minutes":
            self.set_length.configure(state="disabled")
            self.target_minutes.configure(state="normal")
        else:
            self.set_length.configure(state="normal")
            self.target_minutes.configure(state="disabled")

    def _confirm_clear_library(self) -> None:
        """Ask for confirmation, then permanently delete every song and reset every page.

        Clears the database (which also bumps the generation so running background
        jobs stop), the library table, the set, the explanation window, the
        Transition Analyzer and the cached structures, so nothing is left from the
        old library. The bundled sample songs are then loaded again, so the app is
        back to its first-launch state.
        """
        confirmed = messagebox.askyesno(
            "Clear MixMate Library",
            "Remove all saved songs and analysis data from MixMate?\n\n"
            "The sample songs will be added back. This cannot be undone.",
            icon="warning",
        )
        if not confirmed:
            return

        self._cancel_set_generation()
        self.database.clear_library()
        self.library = []
        self.generated_setlist = []

        for name in ("selected_track", "outgoing_track", "incoming_track"):
            if hasattr(self, name):
                delattr(self, name)

        self.detail_title.configure(text="No track selected")
        self.detail_artist.configure(text="Select a song from the library")
        self.detail_info.configure(text="")

        self._clear_library_rows()
        if hasattr(self, "setlist_frame"):
            for widget in self.setlist_frame.winfo_children():
                try:
                    widget.destroy()
                except Exception:
                    pass

        empty_names = ["Import tracks first"]
        if hasattr(self, "outgoing_menu"):
            self.outgoing_menu.configure(values=empty_names)
            self.outgoing_menu.set(empty_names[0])
        if hasattr(self, "incoming_menu"):
            self.incoming_menu.configure(values=empty_names)
            self.incoming_menu.set(empty_names[0])

        self.library_status.configure(text="0 tracks  •  Library cleared")
        if hasattr(self, "generate_button"):
            self.generate_button.configure(text="◆ Generate Set")
        self._update_progression_score()
        self.draw_energy_chart()
        self._update_reanalyze_hint()
        self._structures.clear()
        self._structure_pending.clear()
        self.set_context = None
        self._update_set_summary()
        if self.explain_window is not None and self.explain_window.winfo_exists():
            self.explain_window.refresh()
        self._reset_transition_summary()
        self._refresh_transition_plan()
        self.start_track.configure(values=["Auto select"])
        self.start_track.set("Auto select")
        self.refresh_library()
        # Back to the first-launch state: reload the bundled sample songs.
        self.process_paths(sample_paths(), samples=True)

    def _clear_library_rows(self) -> None:
        """Empty the library table (until the next refresh redraws it)."""
        if hasattr(self, "library_table"):
            self.library_table.set_tracks([], self.library_table.widths, self.library_table.table_width)
