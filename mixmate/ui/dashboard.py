"""Music Intelligence Dashboard: statistics, charts and insights for the whole library.

The numbers come from mixmate.algorithms.library_stats; this module only draws them.
Charts are one matplotlib figure embedded with FigureCanvasTkAgg and restyled with the
active MixMate theme. Every chart has a hover read-out, and clicking a BPM bar, an
energy bar or a key cell filters the whole dashboard to it.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Optional

import customtkinter as ctk

from mixmate.algorithms.library_stats import (
    CAMELOT_CODES, ENERGY_BANDS, LibraryFilter, LibraryStats, apply_filter, camelot_of, compute_stats,
    format_hours, has_bpm, has_energy, insights,
)
from mixmate.models.track import Track
from mixmate.system import UI_FONT
from mixmate.ui.scaling import logical_px

try:
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    from matplotlib.colors import LinearSegmentedColormap, to_rgb
    from matplotlib.figure import Figure
    from matplotlib.patches import Rectangle
    from mixmate.ui.crisp_canvas import CrispTextCanvas, tooltip_box
except Exception:          # matplotlib missing: the dashboard still shows numbers and insights
    FigureCanvasTkAgg = None

if TYPE_CHECKING:
    from mixmate.ui.app import MixMateApp

FONT = UI_FONT
CHART_HEIGHT = 600
ALL_ENERGY = "All energy"
ALL_KEYS = "All keys"
KEY_NAMES = {
    "1A": "Ab minor", "2A": "Eb minor", "3A": "Bb minor", "4A": "F minor", "5A": "C minor", "6A": "G minor",
    "7A": "D minor", "8A": "A minor", "9A": "E minor", "10A": "B minor", "11A": "F# minor", "12A": "Db minor",
    "1B": "B major", "2B": "F# major", "3B": "Db major", "4B": "Ab major", "5B": "Eb major", "6B": "Bb major",
    "7B": "F major", "8B": "C major", "9B": "G major", "10B": "D major", "11B": "A major", "12B": "E major",
}


def _mix(a: str, b: str, amount: float) -> tuple[float, float, float]:
    """Blend two colours: ``amount`` 0 gives ``a``, 1 gives ``b``. Used to make lighter/darker shades of the theme accent.
    """
    ra, rb = to_rgb(a), to_rgb(b)
    return tuple(x + (y - x) * amount for x, y in zip(ra, rb))


def _luminance(rgb) -> float:
    """Relative luminance (0 = black, 1 = white) from the WCAG formula.

    Used to choose dark or light text on a coloured heatmap cell so the count stays readable.
    """
    def channel(c):
        """Convert one sRGB channel to linear light, as the WCAG formula requires."""
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


class DashboardPage:
    """Builds and maintains the dashboard inside ``parent`` (the page frame)."""

    def __init__(self, app: "MixMateApp", parent) -> None:
        """Remember the app and the page frame, set up empty state, and build the widgets.

        ``_hit_areas`` and ``_click_areas`` hold one handler per chart; the mouse
        handlers ask the chart under the pointer what is there.
        """
        self.app = app
        self.parent = parent
        self.filter = LibraryFilter()
        self.all_tracks: list[Track] = []
        self.stats: Optional[LibraryStats] = None
        self._signature = None
        self._dirty = True
        self._refresh_job = None
        self._hover_key = None
        self._hit_areas: list[tuple[object, Callable]] = []   # (axes, handler(event) -> (text, xy) | None)
        self._click_areas: list[tuple[object, Callable]] = []
        self._tiles: dict[str, tuple] = {}
        self._build()

    # ----- Construction ----------------------------------------------------------

    def _build(self) -> None:
        """Create every widget once.

        Layout: a filter bar (BPM range boxes, energy and key menus, Reset, and a
        "Showing X of Y" label) on top, then a scrollable area with six stat tiles, the
        chart card (one matplotlib figure embedded with FigureCanvasTkAgg, plus an
        empty-library message used instead of the charts), and the Insights and
        Unusual Songs cards. Mouse events on the figure are connected to the hover
        and click handlers.
        """
        parent = self.parent
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(parent, fg_color="#171a1d", corner_radius=12)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.filter_bar = bar
        for column, text in enumerate(("BPM RANGE", "ENERGY", "KEY")):
            ctk.CTkLabel(bar, text=text, font=(FONT, 9, "bold"), text_color="#738079").grid(
                row=0, column=column, padx=(12 if column == 0 else 5, 5), pady=(7, 2), sticky="w")
        range_frame = ctk.CTkFrame(bar, fg_color="transparent")
        range_frame.grid(row=1, column=0, padx=(12, 5), pady=(0, 9), sticky="w")
        self.bpm_min = ctk.CTkEntry(range_frame, width=58, height=30, placeholder_text="min", fg_color="#252b2e", border_width=0)
        self.bpm_min.grid(row=0, column=0)
        ctk.CTkLabel(range_frame, text="to", text_color="#738079").grid(row=0, column=1, padx=6)
        self.bpm_max = ctk.CTkEntry(range_frame, width=58, height=30, placeholder_text="max", fg_color="#252b2e", border_width=0)
        self.bpm_max.grid(row=0, column=2)
        for entry in (self.bpm_min, self.bpm_max):
            entry.bind("<Return>", lambda event: self._on_range_typed())
            entry.bind("<FocusOut>", lambda event: self._on_range_typed())
        self.energy_menu = ctk.CTkOptionMenu(bar, values=[ALL_ENERGY, *ENERGY_BANDS], width=118,
                                             command=lambda value: self._set_filter(energy_band=None if value == ALL_ENERGY else value))
        self.energy_menu.grid(row=1, column=1, padx=5, pady=(0, 9))
        self.key_menu = ctk.CTkOptionMenu(bar, values=[ALL_KEYS, *CAMELOT_CODES], width=96, dynamic_resizing=False,
                                          command=lambda value: self._set_filter(camelot=None if value == ALL_KEYS else value))
        self.key_menu.grid(row=1, column=2, padx=5, pady=(0, 9))
        self.reset_button = ctk.CTkButton(bar, text="Reset", width=64, height=30, fg_color="#252b2e",
                                          hover_color="#30373a", command=self.reset_filters)
        self.reset_button.grid(row=1, column=3, padx=5, pady=(0, 9))
        self.showing_label = ctk.CTkLabel(bar, text="", text_color="#738079", font=(FONT, 11), anchor="e")
        self.showing_label.grid(row=0, column=3, columnspan=2, padx=(5, 14), pady=(7, 2), sticky="e")
        bar.grid_columnconfigure(4, weight=1)

        scroll = ctk.CTkScrollableFrame(parent, fg_color="transparent", corner_radius=0)
        scroll.grid(row=1, column=0, sticky="nsew")
        scroll.grid_columnconfigure(0, weight=1)
        self.scroll = scroll

        tiles = ctk.CTkFrame(scroll, fg_color="transparent")
        tiles.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.tile_frame = tiles
        specs = [("songs", "SONGS"), ("duration", "TOTAL LENGTH"), ("bpm", "AVERAGE BPM"),
                 ("energy", "AVERAGE ENERGY"), ("keys", "KEYS COVERED"), ("analyzed", "ANALYSED")]
        for column, (key, title) in enumerate(specs):
            tile = ctk.CTkFrame(tiles, fg_color="#171a1d", corner_radius=12)
            tile.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 4, 0 if column == len(specs) - 1 else 4))
            tiles.grid_columnconfigure(column, weight=1, uniform="tile")
            name = ctk.CTkLabel(tile, text=title, font=(FONT, 9, "bold"), text_color="#738079", anchor="w")
            name.grid(row=0, column=0, sticky="w", padx=12, pady=(10, 0))
            value = ctk.CTkLabel(tile, text="—", font=(FONT, 22, "bold"), text_color="#f4f7f5", anchor="w")
            value.grid(row=1, column=0, sticky="w", padx=12)
            note = ctk.CTkLabel(tile, text="", font=(FONT, 10), text_color="#738079", anchor="w")
            note.grid(row=2, column=0, sticky="w", padx=12, pady=(0, 10))
            self._tiles[key] = (tile, name, value, note)

        self.chart_card = ctk.CTkFrame(scroll, fg_color="#171a1d", corner_radius=12)
        self.chart_card.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.chart_card.grid_columnconfigure(0, weight=1)
        self.figure = None
        self.canvas = None
        if FigureCanvasTkAgg is not None:
            self.figure = Figure(figsize=(8, CHART_HEIGHT / 100), dpi=100)
            # Draws the chart text with Tk so it stays sharp on Retina Macs (see crisp_canvas).
            self.canvas = CrispTextCanvas(self.figure, master=self.chart_card)
            widget = self.canvas.get_tk_widget()
            widget.configure(height=CHART_HEIGHT, highlightthickness=0, borderwidth=0)
            widget.grid(row=0, column=0, sticky="ew", padx=10, pady=10)
            self.canvas.mpl_connect("motion_notify_event", self._on_motion)
            self.canvas.mpl_connect("button_press_event", self._on_click)
            self.canvas.mpl_connect("figure_leave_event", lambda event: self._clear_hover())
            self.canvas.mpl_connect("resize_event", lambda event: self._layout_figure())
            # Tk also sends <Configure> when the page merely scrolls (same size). Matplotlib
            # redraws the whole figure on every one, which flickers, so only pass on real resizes.
            self._canvas_size = None
            widget.bind("<Configure>", self._on_canvas_configure)     # replaces matplotlib's own binding
        self.empty_frame = ctk.CTkFrame(self.chart_card, fg_color="transparent")
        self.empty_title = ctk.CTkLabel(self.empty_frame, text="", font=(FONT, 18, "bold"), text_color="#f4f7f5")
        self.empty_title.pack(pady=(60, 6))
        self.empty_text = ctk.CTkLabel(self.empty_frame, text="", text_color="#738079", wraplength=420, justify="center")
        self.empty_text.pack()
        self.empty_button = ctk.CTkButton(self.empty_frame, text="＋ Import Files", width=150, height=38, corner_radius=8,
                                          fg_color="#20d69b", hover_color="#17b983", text_color="#09130f",
                                          font=(FONT, 12, "bold"), command=self.app.import_files)
        self.empty_button.pack(pady=(16, 60))
        self.chart_hint = ctk.CTkLabel(self.chart_card, text="Hover any chart for details. Click a BPM bar, energy bar "
                                       "or key cell to filter the whole dashboard to it.",
                                       font=(FONT, 10), text_color="#738079", anchor="w")
        self.chart_hint.grid(row=1, column=0, sticky="w", padx=16, pady=(0, 10))

        lower = ctk.CTkFrame(scroll, fg_color="transparent")
        self.lower_frame = lower
        lower.grid(row=2, column=0, sticky="ew")
        lower.grid_columnconfigure(0, weight=3, uniform="lower")
        lower.grid_columnconfigure(1, weight=2, uniform="lower")
        self.insight_card = ctk.CTkFrame(lower, fg_color="#171a1d", corner_radius=12)
        self.insight_card.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.insight_card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(self.insight_card, text="INSIGHTS", font=(FONT, 11, "bold"), text_color="#738079").grid(
            row=0, column=0, sticky="w", padx=16, pady=(12, 4))
        self.insight_body = ctk.CTkFrame(self.insight_card, fg_color="transparent")
        self.insight_body.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 12))
        self.insight_body.grid_columnconfigure(0, weight=1)
        self._insight_wrap = None
        self.insight_body.bind("<Configure>", self._rewrap_insights, add="+")

        self.outlier_card = ctk.CTkFrame(lower, fg_color="#171a1d", corner_radius=12)
        self.outlier_card.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self.outlier_card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(self.outlier_card, text="UNUSUAL SONGS", font=(FONT, 11, "bold"), text_color="#738079").grid(
            row=0, column=0, sticky="w", padx=16, pady=(12, 4))
        self.outlier_body = ctk.CTkFrame(self.outlier_card, fg_color="transparent")
        self.outlier_body.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.outlier_body.grid_columnconfigure(0, weight=1)

    # ----- Filters ----------------------------------------------------------------

    @staticmethod
    def _number(entry) -> Optional[float]:
        """The positive number typed in an entry box, or None if it is empty or not a number."""
        text = entry.get().strip()
        try:
            value = float(text)
        except ValueError:
            return None
        return value if value > 0 else None

    def _on_range_typed(self) -> None:
        """Apply the BPM range typed in the min/max boxes (on Enter or when a box loses focus).

        Swaps the values if min > max, and does nothing if the range didn't change,
        so leaving a box without editing doesn't trigger a redraw.
        """
        low, high = self._number(self.bpm_min), self._number(self.bpm_max)
        if low is not None and high is not None and low > high:
            low, high = high, low
        if (low, high) == (self.filter.bpm_min, self.filter.bpm_max):
            return
        self._set_filter(bpm_min=low, bpm_max=high)

    def _set_filter(self, **changes) -> None:
        """Change one or more filter values, update the filter widgets to match, and redraw."""
        values = dict(bpm_min=self.filter.bpm_min, bpm_max=self.filter.bpm_max,
                      energy_band=self.filter.energy_band, camelot=self.filter.camelot)
        values.update(changes)
        self.filter = LibraryFilter(**values)
        self._sync_filter_widgets()
        self.render()

    def _sync_filter_widgets(self) -> None:
        """Make the menus and BPM boxes show the current filter (e.g. after clicking a chart bar)."""
        f = self.filter
        self.energy_menu.set(f.energy_band or ALL_ENERGY)
        self.key_menu.set(f.camelot or ALL_KEYS)
        for entry, value in ((self.bpm_min, f.bpm_min), (self.bpm_max, f.bpm_max)):
            current = self._number(entry)
            if current != value:
                entry.delete(0, "end")
                if value is not None:
                    entry.insert(0, f"{value:g}")

    def reset_filters(self) -> None:
        """Turn every filter off and redraw the whole library."""
        self.filter = LibraryFilter()
        self._sync_filter_widgets()
        self.render()

    # ----- Updating ---------------------------------------------------------------

    def mark_dirty(self) -> None:
        """Called whenever the library may have changed (import, delete, clear, re-analysis)."""
        self._dirty = True
        if self.app.active_page == "Dashboard":
            self._schedule_refresh()

    def on_show(self) -> None:
        """Called when the user opens the dashboard: refresh if the library changed while it was hidden."""
        if self._dirty:
            self._schedule_refresh(delay=10)

    def _schedule_refresh(self, delay: int = 250) -> None:
        """Refresh after ``delay`` ms, cancelling any refresh already waiting.

        An import calls mark_dirty many times in quick succession; this debounce
        means the dashboard redraws once at the end instead of after every song.
        """
        if self._refresh_job is not None:
            try:
                self.app.after_cancel(self._refresh_job)
            except Exception:
                pass
        self._refresh_job = self.app.after(delay, self.refresh)

    def refresh(self) -> None:
        """Reload songs from SQLite and redraw if anything relevant changed."""
        self._refresh_job = None
        self._dirty = False
        tracks = self.app.database.get_all_tracks()
        signature = tuple((t.id, t.bpm, t.energy_10, t.camelot, t.duration, t.analyzed, t.title, t.artist)
                          for t in tracks)
        if signature == self._signature and self.stats is not None:
            return
        self._signature = signature
        self.all_tracks = tracks
        self.render()

    def apply_theme(self) -> None:
        """Redraw with the new theme's colours (called by the app after a theme change)."""
        self.render()

    # ----- Rendering --------------------------------------------------------------

    def render(self) -> None:
        """Recompute the statistics for the filtered songs and redraw every part of the page."""
        colors = self.app.theme_colors()
        tracks = apply_filter(self.all_tracks, self.filter)
        self.stats = compute_stats(tracks)
        total = len(self.all_tracks)
        if self.filter.active:
            self.showing_label.configure(text=f"Showing {len(tracks)} of {total} songs · {self.filter.describe()}")
        else:
            self.showing_label.configure(text=f"All {total} songs" if total != 1 else "1 song")
        self._style_static(colors)
        if total == 0:
            # The page gets much shorter; without this the view can stay scrolled past it.
            self.scroll._parent_canvas.yview_moveto(0.0)
        self._render_tiles(self.stats, colors)
        self._render_charts(self.stats, colors, library_empty=total == 0)
        self._render_insights(self.stats, colors, library_empty=total == 0)
        self._render_outliers(self.stats, colors)

    def _style_static(self, colors) -> None:
        """Apply the theme's colours to the widgets that are not redrawn (frames, tiles, inputs, buttons)."""
        self.parent.configure(fg_color=colors["bg"])
        self.scroll.configure(fg_color=colors["bg"])
        self.tile_frame.configure(fg_color=colors["bg"])
        for frame in (self.filter_bar, self.chart_card, self.insight_card, self.outlier_card):
            frame.configure(fg_color=colors["panel"])
        self.lower_frame.configure(fg_color=colors["bg"])
        for frame in (self.insight_body, self.outlier_body, self.empty_frame):
            frame.configure(fg_color=colors["panel"])
        for tile, name, value, note in self._tiles.values():
            tile.configure(fg_color=colors["panel"])
            name.configure(text_color=colors["muted"])
            value.configure(text_color=colors["text"])
            note.configure(text_color=colors["muted"])
        for entry in (self.bpm_min, self.bpm_max):
            entry.configure(fg_color=colors["input"], text_color=colors["text"])
        self.reset_button.configure(fg_color=colors["input"], hover_color=colors["border"], text_color=colors["text"])
        self.empty_button.configure(fg_color=colors["accent"], hover_color=colors["accent_hover"],
                                    text_color=colors["accent_text"])
        if self.canvas is not None:
            self.canvas.get_tk_widget().configure(bg=colors["panel"])

    def _render_tiles(self, stats: LibraryStats, colors) -> None:
        """Fill the six stat tiles: songs, total length, average BPM, average energy, keys covered, analysed share.
        """
        def put(key, value, note=""):
            """Set one tile's big value and the small note under it."""
            self._tiles[key][2].configure(text=value)
            self._tiles[key][3].configure(text=note)
        put("songs", str(stats.total_songs), "matching filters" if self.filter.active else "in library")
        put("duration", format_hours(stats.total_duration) if stats.total_songs else "—",
            f"avg {stats.total_duration / stats.total_songs / 60:.1f} min / song" if stats.total_songs else "")
        put("bpm", f"{stats.average_bpm:.1f}" if stats.average_bpm else "—",
            f"median {stats.median_bpm:.0f}" if stats.median_bpm else "no BPM data")
        put("energy", f"{stats.average_energy:.1f}/10" if stats.average_energy else "—",
            f"from {len(stats.energy_values)} analysed" if stats.energy_values else "no energy data")
        covered = sum(1 for c in stats.camelot_counts.values() if c)
        put("keys", f"{covered}/24" if stats.total_songs else "—", "Camelot keys used")
        put("analyzed", f"{round(100 * stats.analyzed_songs / stats.total_songs)}%" if stats.total_songs else "—",
            f"{stats.total_songs - stats.analyzed_songs} waiting" if stats.total_songs - stats.analyzed_songs else "all analysed")

    # ----- Charts -----------------------------------------------------------------

    def _render_charts(self, stats: LibraryStats, colors, library_empty: bool) -> None:
        """Draw the four charts, or the empty-library message when there are no songs.

        The figure is cleared and rebuilt as a 2×2 grid (BPM histogram, energy
        distribution, Camelot heatmap, BPM-vs-energy scatter). Each chart registers
        its own hover/click handler, and one shared tooltip text box is created on
        top of the figure.
        """
        if library_empty or self.figure is None:
            if self.canvas is not None:
                self.canvas.get_tk_widget().grid_remove()
            self.chart_hint.grid_remove()
            self.empty_frame.grid(row=0, column=0, sticky="nsew")
            if self.figure is None:
                self.empty_title.configure(text="Charts unavailable", text_color=colors["text"])
                self.empty_text.configure(text="Install matplotlib to see the dashboard charts. "
                                               "The statistics and insights below still work.", text_color=colors["muted"])
                self.empty_button.pack_forget()
            else:
                self.empty_title.configure(text="Your library is empty", text_color=colors["text"])
                self.empty_text.configure(text="Import songs and MixMate will chart their tempo, energy and keys here, "
                                               "updating automatically as your library changes.", text_color=colors["muted"])
                self.empty_button.pack(pady=(16, 60))
            return
        self.empty_frame.grid_remove()
        self.canvas.get_tk_widget().grid()
        self.chart_hint.configure(text_color=colors["muted"])
        self.chart_hint.grid()

        fig = self.figure
        fig.clear()
        fig.set_facecolor(colors["panel"])
        self.canvas.background = colors["panel"]
        self._hit_areas, self._click_areas = [], []
        self._hover_key = None
        grid = fig.add_gridspec(2, 2, hspace=0.62, wspace=0.22)
        self.ax_bpm = fig.add_subplot(grid[0, 0])
        self.ax_energy = fig.add_subplot(grid[0, 1])
        self.ax_keys = fig.add_subplot(grid[1, 0])
        self.ax_scatter = fig.add_subplot(grid[1, 1])
        for ax in (self.ax_bpm, self.ax_energy, self.ax_keys, self.ax_scatter):
            self._style_axes(ax, colors)
        self._draw_bpm(stats, colors)
        self._draw_energy(stats, colors)
        self._draw_keys(stats, colors)
        self._draw_scatter(stats, colors)
        # With crisp text the box is drawn by the canvas in Tk, so it covers the (Tk) labels under it.
        box = None if tooltip_box(self.canvas) else dict(boxstyle="round,pad=0.45", fc=colors["panel_alt"],
                                                         ec=colors["border"], lw=0.8)
        self.tooltip = fig.text(0, 0, "", fontsize=9, family=FONT, color=colors["text"], zorder=10, visible=False,
                                va="bottom", ha="left", bbox=box)
        self.canvas.boxed = {id(self.tooltip): (colors["panel_alt"], colors["border"])}
        self._layout_figure()

    def _layout_figure(self) -> None:
        """Set the figure margins (a fixed pixel margin on the left so the y labels fit at any width) and redraw.
        """
        if self.figure is None:
            return
        width = max(1, self.figure.get_figwidth() * self.figure.dpi)
        left = min(0.12, 56 / width)
        self.figure.subplots_adjust(left=left, right=0.985, top=0.9, bottom=0.09)
        self.canvas.draw_idle()

    @staticmethod
    def _style_axes(ax, colors) -> None:
        """Theme one chart: background, quiet grey axes, light horizontal grid lines, no top/right border."""
        ax.set_facecolor(colors["panel"])
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(colors["border"])
        ax.tick_params(colors=colors["muted"], labelsize=8, length=3)
        ax.grid(axis="y", color=colors["border"], linewidth=0.6, alpha=0.6)
        ax.set_axisbelow(True)

    def _title(self, ax, title: str, subtitle: str, colors) -> None:
        """Write a chart's bold title and, above the plot, a small grey subtitle."""
        ax.set_title(title, loc="left", fontsize=11, fontweight="bold", family=FONT, color=colors["text"], pad=18)
        ax.text(0, 1.02, subtitle, transform=ax.transAxes, fontsize=8, family=FONT, color=colors["muted"], va="bottom")

    def _no_data(self, ax, message: str, colors) -> None:
        """Show a centred message instead of a chart when there is nothing to plot."""
        ax.set_xticks([])
        ax.set_yticks([])
        ax.text(0.5, 0.5, message, transform=ax.transAxes, ha="center", va="center", fontsize=9,
                family=FONT, color=colors["muted"], wrap=True)

    @staticmethod
    def _missing(count: int, what: str) -> str:
        """Subtitle suffix such as " · 3 missing BPM", or "" when no songs are missing that value."""
        return f" · {count} missing {what}" if count else ""

    def _draw_bpm(self, stats: LibraryStats, colors) -> None:
        """BPM histogram: songs per 5-BPM band, with the busiest 10-BPM window shaded.

        Hovering a bar shows its range and count; clicking it filters the dashboard to that range.
        """
        ax = self.ax_bpm
        self._title(ax, "BPM distribution", f"songs per 5-BPM band{self._missing(stats.missing_bpm, 'BPM')}", colors)
        if not stats.bpm_bins:
            self._no_data(ax, "No BPM data for these songs", colors)
            return
        lows = [b[0] for b in stats.bpm_bins]
        counts = [b[2] for b in stats.bpm_bins]
        dominant = stats.dominant_bpm
        if dominant:
            ax.axvspan(dominant[0], dominant[1], color=colors["accent"], alpha=0.12, lw=0, zorder=0)
            ax.text(dominant[0], 1.0, f" busiest 10 BPM: {dominant[0]:.0f}–{dominant[1]:.0f}",
                    transform=ax.get_xaxis_transform(), fontsize=7.5, color=colors["muted"], va="top", family=FONT)
        bars = ax.bar(lows, counts, width=4.6, align="edge", color=colors["accent"], edgecolor=colors["panel"],
                      linewidth=0, zorder=2)
        ax.set_xlabel("BPM", fontsize=8, color=colors["muted"], family=FONT)
        ax.yaxis.get_major_locator().set_params(integer=True)
        ax.set_ylim(0, max(counts) * 1.25 + 0.5)

        def hover(event):
            """Tooltip text and position for the bar under the mouse, or None."""
            for bar, (low, high, count) in zip(bars, stats.bpm_bins):
                if bar.contains(event)[0] or (low <= (event.xdata or -1) < high and count == 0):
                    return (f"{low:.0f}–{high:.0f} BPM\n{count} song{'s' * (count != 1)} · click to filter",
                            (low + 2.3, count), ("bpm", low))
            return None

        def click(event):
            """Filter the dashboard to the BPM band that was clicked."""
            hit = hover(event)
            if hit:
                low = hit[2][1]
                self._set_filter(bpm_min=low, bpm_max=low + 5)
        self._hit_areas.append((ax, hover))
        self._click_areas.append((ax, click))

    def _draw_energy(self, stats: LibraryStats, colors) -> None:
        """Energy distribution: songs at each energy level 1–10, with a dashed line at the average.

        Bars are shades of the accent colour, darker for calm songs and full colour
        for high energy. Clicking a bar filters to that energy band (low, mid or high).
        """
        ax = self.ax_energy
        self._title(ax, "Energy distribution", f"songs per energy level{self._missing(stats.missing_energy, 'energy')}", colors)
        if not stats.energy_values:
            self._no_data(ax, "No energy data — analyse these songs first", colors)
            return
        levels = list(range(1, 11))
        counts = [stats.energy_counts[level] for level in levels]
        # One hue, lighter for calm songs and full strength for high energy (sequential).
        shades = [_mix(colors["panel"], colors["accent"], 0.35 + 0.65 * (level - 1) / 9) for level in levels]
        ax.bar(levels, counts, width=0.78, color=shades, zorder=2)
        ax.set_xticks(levels)
        ax.set_xlim(0.4, 10.6)
        ax.set_xlabel("Energy (1 calm – 10 peak)", fontsize=8, color=colors["muted"], family=FONT)
        ax.yaxis.get_major_locator().set_params(integer=True)
        ax.set_ylim(0, max(counts) * 1.25 + 0.5)
        if stats.average_energy:
            ax.axvline(stats.average_energy, color=colors["text"], lw=1, ls=(0, (3, 3)), alpha=0.7, zorder=3)
            ax.text(stats.average_energy, 1.0, f" avg {stats.average_energy:.1f}", transform=ax.get_xaxis_transform(),
                    fontsize=7.5, color=colors["muted"], va="top", family=FONT)

        def band_of(level):
            """The energy band (Low/Mid/High) that contains ``level``."""
            return next(name for name, (lo, hi) in ENERGY_BANDS.items() if lo <= level <= hi)

        def hover(event):
            """Tooltip for the energy level under the mouse: count and share of the library."""
            if event.xdata is None:
                return None
            level = int(round(event.xdata))
            if 1 <= level <= 10 and abs(event.xdata - level) <= 0.45:
                count = counts[level - 1]
                share = f"{round(100 * count / len(stats.energy_values))}%"
                return (f"Energy {level}: {count} song{'s' * (count != 1)} ({share})\nclick to filter {band_of(level).split()[0].lower()} energy",
                        (level, count), ("energy", level))
            return None

        def click(event):
            """Filter the dashboard to the clicked level's energy band."""
            hit = hover(event)
            if hit:
                self._set_filter(energy_band=band_of(hit[2][1]))
        self._hit_areas.append((ax, hover))
        self._click_areas.append((ax, click))

    def _draw_keys(self, stats: LibraryStats, colors) -> None:
        """Camelot key heatmap: 12 columns (wheel numbers) × 2 rows (A = minor, B = major).

        Each cell's colour strength shows how many songs are in that key, with the
        count written on it. The cell of the active key filter gets an outline.
        Clicking a cell filters to that key; clicking it again clears the filter.
        """
        ax = self.ax_keys
        self._title(ax, "Key distribution (Camelot)", f"stronger colour = more songs{self._missing(stats.missing_key, 'key')}", colors)
        counts = stats.camelot_counts
        peak = max(counts.values()) if counts else 0
        ax.grid(False)
        ax.set_xlim(0.5, 12.5)
        ax.set_ylim(-0.5, 1.5)
        ax.set_xticks(range(1, 13))
        ax.set_yticks([0, 1], ["B major", "A minor"])
        ax.tick_params(axis="y", labelsize=8, length=0)
        ax.tick_params(axis="x", length=0)
        for side in ("left", "bottom"):
            ax.spines[side].set_visible(False)
        cmap = LinearSegmentedColormap.from_list("keys", [_mix(colors["panel"], colors["text"], 0.07), colors["accent"]])
        selected = self.filter.camelot
        for code in CAMELOT_CODES:
            number, letter = int(code[:-1]), code[-1]
            row = 1 if letter == "A" else 0
            count = counts.get(code, 0)
            face = cmap(count / peak) if peak and count else _mix(colors["panel"], colors["text"], 0.05)
            ax.add_patch(Rectangle((number - 0.46, row - 0.44), 0.92, 0.88, facecolor=face,
                                   edgecolor=colors["text"] if code == selected else colors["panel"],
                                   linewidth=1.6 if code == selected else 0, zorder=2))
            if count:
                ink = "#0b0d0c" if _luminance(face) > 0.35 else "#f4f7f5"
                ax.text(number, row, str(count), ha="center", va="center", fontsize=8.5, color=ink,
                        fontweight="bold", family=FONT, zorder=3)
        if not peak:
            ax.text(6.5, 0.5, "No key data for these songs", ha="center", va="center", fontsize=9,
                    color=colors["muted"], family=FONT, zorder=4)

        def cell(event):
            """Which key cell (code, number, row) is under the mouse, or None between cells."""
            if event.xdata is None or event.ydata is None:
                return None
            number, row = int(round(event.xdata)), int(round(event.ydata))
            if 1 <= number <= 12 and row in (0, 1) and abs(event.xdata - number) <= 0.46 and abs(event.ydata - row) <= 0.44:
                return f"{number}{'A' if row == 1 else 'B'}", number, row
            return None

        def hover(event):
            """Tooltip for the key cell under the mouse: Camelot code, key name and count."""
            hit = cell(event)
            if not hit:
                return None
            code, number, row = hit
            count = counts.get(code, 0)
            action = "click to clear" if code == selected else "click to filter"
            return (f"{code} · {KEY_NAMES[code]}\n{count} song{'s' * (count != 1)} · {action}", (number, row), ("key", code))

        def click(event):
            """Filter to the clicked key, or clear the key filter if it was already selected."""
            hit = cell(event)
            if hit:
                self._set_filter(camelot=None if hit[0] == selected else hit[0])
        self._hit_areas.append((ax, hover))
        self._click_areas.append((ax, click))

    def _draw_scatter(self, stats: LibraryStats, colors) -> None:
        """BPM vs energy scatter: one dot per song, with unusual songs circled.

        Energy is a whole number, so many songs share a value; each dot gets a small
        fixed vertical offset based on the song id so stacked songs stay visible
        (the same song always lands in the same place).
        """
        ax = self.ax_scatter
        points = [t for t in stats.tracks if has_bpm(t) and has_energy(t)]
        skipped = stats.total_songs - len(points)
        self._title(ax, "BPM vs energy", f"ringed = unusual{self._missing(skipped, 'data')}", colors)
        if not points:
            self._no_data(ax, "Needs songs with both BPM and energy", colors)
            return
        # Energy is a whole number, so songs stack; a small fixed offset per song separates them.
        jitter = [((t.id or i) * 0.618 % 1 - 0.5) * 0.36 for i, t in enumerate(points)]
        xs = [t.bpm for t in points]
        ys = [t.energy_10 + j for t, j in zip(points, jitter)]
        outlier_ids = {id(o.track) for o in stats.outliers}
        collection = ax.scatter(xs, ys, s=46, color=colors["accent"], alpha=0.85,
                                edgecolors=colors["panel"], linewidths=1.2, zorder=3)
        rings = [(x, y) for t, x, y in zip(points, xs, ys) if id(t) in outlier_ids]
        if rings:
            ax.scatter(*zip(*rings), s=150, facecolors="none", edgecolors=colors["text"], linewidths=1.2, zorder=4)
        ax.set_ylim(0.3, 10.7)
        ax.set_yticks([1, 4, 7, 10])
        pad = max(3.0, (max(xs) - min(xs)) * 0.08)
        ax.set_xlim(min(xs) - pad, max(xs) + pad)
        ax.grid(axis="x", color=colors["border"], linewidth=0.6, alpha=0.6)
        ax.set_xlabel("BPM", fontsize=8, color=colors["muted"], family=FONT)
        ax.set_ylabel("Energy", fontsize=8, color=colors["muted"], family=FONT)

        def hover(event):
            """Tooltip for the song under the mouse (and how many others overlap it)."""
            hit, info = collection.contains(event)
            if not hit or not len(info["ind"]):
                return None
            index = int(info["ind"][0])
            track = points[index]
            extra = len(info["ind"]) - 1
            key = camelot_of(track) or "key ?"
            text = f"{track.display_name}\n{track.bpm:.0f} BPM · energy {track.energy_10}/10 · {key}"
            if extra:
                text += f"\n+{extra} more song{'s' * (extra != 1)} here"
            return text, (xs[index], ys[index]), ("song", index)
        self._hit_areas.append((ax, hover))

    # ----- Hover and click ---------------------------------------------------------

    def _on_motion(self, event) -> None:
        """Mouse moved over the figure: show the tooltip for whatever chart element is under it.

        Also switches the cursor to a hand over clickable elements (bars and cells).
        """
        hit = None
        for ax, handler in self._hit_areas:
            if event.inaxes is ax:
                try:
                    hit = handler(event)
                except Exception:
                    hit = None
                if hit:
                    self._show_tooltip(ax, *hit)
                break
        if not hit:
            self._clear_hover()
        self._set_cursor("hand2" if hit and hit[2][0] != "song" else "")

    def _set_cursor(self, cursor: str) -> None:
        """Change the mouse cursor shown over the chart area."""
        try:
            self.canvas.get_tk_widget().configure(cursor=cursor)
        except Exception:
            pass

    def _show_tooltip(self, ax, text: str, xy, key) -> None:
        """Show the tooltip next to the hovered element.

        The box opens toward the middle of the figure (left or right, up or down)
        so it never runs off the edge. Nothing is redrawn if the same element is
        still hovered, which keeps hovering smooth.
        """
        if key == self._hover_key:
            return
        self._hover_key = key
        fig = self.figure
        x_px, y_px = ax.transData.transform(xy)
        width, height = fig.get_figwidth() * fig.dpi, fig.get_figheight() * fig.dpi
        self.tooltip.set_text(text)
        # Open towards the middle of the figure so the read-out never leaves the canvas.
        right = x_px > width * 0.6
        self.tooltip.set_ha("right" if right else "left")
        x_px += -12 if right else 12
        self.tooltip.set_va("top" if y_px > height * 0.75 else "bottom")
        y_px += -10 if y_px > height * 0.75 else 10
        self.tooltip.set_position((x_px / width, y_px / height))
        self.tooltip.set_visible(True)
        self.canvas.draw_idle()

    def _clear_hover(self) -> None:
        """Hide the tooltip when the mouse is not over anything."""
        if self._hover_key is not None and getattr(self, "tooltip", None) is not None:
            self._hover_key = None
            self.tooltip.set_visible(False)
            self.canvas.draw_idle()

    def _on_click(self, event) -> None:
        """Left click on the figure: pass it to the click handler of the chart under the mouse."""
        if event.button != 1:
            return
        for ax, handler in self._click_areas:
            if event.inaxes is ax:
                handler(event)
                return

    # ----- Insights and unusual songs ------------------------------------------------

    def _render_insights(self, stats: LibraryStats, colors, library_empty: bool) -> None:
        """Rebuild the Insights card from library_stats.insights(): a heading and a sentence per finding."""
        for widget in self.insight_body.winfo_children():
            widget.destroy()
        items = insights(stats)
        if not library_empty and stats.empty:
            items = [("No matches", "No songs match these filters. Widen the BPM range or press Reset.")]
        card_width = self.insight_card.winfo_width()
        width = max(260, int(logical_px(self, card_width)) - 40) if card_width > 1 else 420
        for row, (heading, text) in enumerate(items):
            ctk.CTkLabel(self.insight_body, text=heading.upper(), font=(FONT, 9, "bold"), text_color=colors["accent"],
                         anchor="w").grid(row=row * 2, column=0, sticky="w", pady=(6 if row else 0, 0))
            label = ctk.CTkLabel(self.insight_body, text=text, font=(FONT, 12), text_color=colors["text"],
                                 anchor="w", justify="left", wraplength=width)
            label.grid(row=row * 2 + 1, column=0, sticky="ew")
        self._insight_wrap = width

    def _on_canvas_configure(self, event) -> None:
        """Resize the charts only when the chart area's size really changed (not on scrolling)."""
        size = (event.width, event.height)
        if size == self._canvas_size:
            return
        self._canvas_size = size
        self.canvas.resize(event)

    def _rewrap_insights(self, event=None) -> None:
        """Re-wrap the insight sentences to the card's current width (runs whenever the card is resized)."""
        width = max(220, int(logical_px(self, self.insight_body.winfo_width())) - 4)
        if width == self._insight_wrap:
            return                      # unchanged (e.g. the page only scrolled)
        self._insight_wrap = width
        for widget in self.insight_body.winfo_children():
            if int(widget.grid_info().get("row", 0)) % 2 == 1:
                widget.configure(wraplength=width)

    def _render_outliers(self, stats: LibraryStats, colors) -> None:
        """Rebuild the Unusual Songs card: up to 8 outliers, each with its reason and a Find button.

        Find jumps to the song in the Music Library and selects it.
        """
        for widget in self.outlier_body.winfo_children():
            widget.destroy()
        if not stats.outliers:
            message = ("Outliers appear once at least 6 analysed songs are shown." if len(stats.bpm_values) < 6
                       else "None — every song's BPM and energy are close to the rest of the library.")
            ctk.CTkLabel(self.outlier_body, text=message, text_color=colors["muted"], anchor="w", justify="left",
                         wraplength=260).grid(row=0, column=0, sticky="w", padx=4)
            return
        for row, outlier in enumerate(stats.outliers[:8]):
            item = ctk.CTkFrame(self.outlier_body, fg_color=colors["panel_alt"], corner_radius=8)
            item.grid(row=row, column=0, sticky="ew", pady=3)
            item.grid_columnconfigure(0, weight=1)
            arrow = "▲" if outlier.direction == "high" else "▼"
            ctk.CTkLabel(item, text=outlier.track.display_name, font=(FONT, 12, "bold"), text_color=colors["text"],
                         anchor="w").grid(row=0, column=0, sticky="ew", padx=10, pady=(6, 0))
            ctk.CTkLabel(item, text=f"{arrow} {outlier.reason}", font=(FONT, 10), text_color=colors["muted"],
                         anchor="w", justify="left", wraplength=230).grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))
            ctk.CTkButton(item, text="Find", width=50, height=26, corner_radius=6, fg_color=colors["input"],
                          hover_color=colors["border"], text_color=colors["text"],
                          command=lambda t=outlier.track: self.app.show_in_library(t)).grid(
                row=0, column=1, rowspan=2, padx=(4, 8))
        if len(stats.outliers) > 8:
            ctk.CTkLabel(self.outlier_body, text=f"+{len(stats.outliers) - 8} more", text_color=colors["muted"]).grid(
                row=9, column=0, sticky="w", padx=4)
