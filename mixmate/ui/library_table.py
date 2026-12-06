"""The Music Library song table, drawn on one canvas so it stays fast with thousands of songs.

The old table made a CustomTkinter frame plus seven labels for every song: 2,000
songs meant 16,000 widgets, which took seconds to build on every refresh, search
keystroke and theme change. This table draws only the rows currently on screen
(about 20-30) onto a plain Tk canvas and redraws them as you scroll, so its cost
does not grow with the size of the library.

Rows have a fixed height; a title too long for its column is shortened with "…"
(the full title is in the Track Details pane). Songs whose files are missing are
greyed out with a ⚠ before the title.
"""
from __future__ import annotations

import sys
import tkinter.font as tkfont
from tkinter import Canvas
from typing import TYPE_CHECKING, Callable, Optional, Sequence

import customtkinter as ctk

from mixmate.models.track import Track
from mixmate.system import UI_FONT

if TYPE_CHECKING:
    from mixmate.ui.app import MixMateApp

ROW_HEIGHT = 40            # CustomTkinter units (scaled to screen pixels when drawn)
HEADER_HEIGHT = 34
CELL_PAD = 3               # space inside each cell, both sides
TABLE_INSET = 4            # space between the canvas edge and the rows



class LibraryTable:
    """A sortable, scrollable song table that only draws the rows on screen.

    Several songs can be selected, like in a file manager:
    - click: select one song
    - Cmd-click (Ctrl-click on Windows/Linux): add or remove one song
    - Shift-click: select the range from the last clicked song
    - ↑/↓ move, Shift-↑/↓ extend, Cmd-A / Ctrl-A select every song shown

    ``on_select(focus, selected)`` runs whenever the selection changes: ``focus`` is the
    song last clicked (or None), ``selected`` every selected song in table order.
    ``on_delete()`` runs when Delete or Backspace is pressed in the table.
    ``on_sort(column_key)`` runs when a column heading is clicked.
    """

    COLUMNS = ("title", "artist", "bpm", "key", "camelot", "energy", "duration")
    HEADINGS = {"title": "TITLE", "artist": "ARTIST", "bpm": "BPM", "key": "KEY",
                "camelot": "CAMELOT", "energy": "ENERGY", "duration": "DURATION"}

    def __init__(self, parent, app: "MixMateApp", on_select: Callable[[Optional[Track], list[Track]], None],
                 on_sort: Callable[[str], None], camelot_colors: dict[int, str],
                 on_delete: Optional[Callable[[], None]] = None) -> None:
        self.app = app
        self.camelot_colors = camelot_colors
        self.on_select = on_select
        self.on_sort = on_sort
        self.on_delete = on_delete
        self.tracks: list[Track] = []
        self.widths: dict[str, int] = {}
        self.table_width = 0
        self.selected_id: Optional[int] = None       # the focus song: last clicked, its details are shown
        self.selected_ids: set[int] = set()          # every selected song
        self.anchor_id: Optional[int] = None         # where a Shift-click range starts
        self.missing: set[str] = set()     # paths of songs whose files can't be found (drawn greyed out)
        self.empty_message = ""
        self.sort_key = "artist"
        self.sort_reverse = False
        self._redraw_job = None
        self._last_yview: tuple[float, float] = (0.0, 1.0)
        self._drawn_colors: Optional[dict[str, str]] = None
        self._fit_cache: dict[tuple[str, int, bool], str] = {}

        self.frame = ctk.CTkFrame(parent, fg_color="#151819", corner_radius=10)
        self.frame.grid_rowconfigure(1, weight=1)
        self.frame.grid_columnconfigure(0, weight=1)
        self.header = Canvas(self.frame, height=self._px(HEADER_HEIGHT), highlightthickness=0, bd=0, bg="#1d2123")
        self.header.grid(row=0, column=0, sticky="ew", padx=(6, 0), pady=(6, 2))
        self.body = Canvas(self.frame, highlightthickness=0, bd=0, bg="#151819", takefocus=1)
        self.body.grid(row=1, column=0, sticky="nsew", padx=(6, 0))
        self.vscroll = ctk.CTkScrollbar(self.frame, orientation="vertical", command=self.body.yview)
        self.vscroll.grid(row=1, column=1, sticky="ns", padx=(2, 4))
        self.hscroll = ctk.CTkScrollbar(self.frame, orientation="horizontal", command=self._xview)
        self.hscroll.grid(row=2, column=0, sticky="ew", padx=6, pady=(2, 6))

        self.body.configure(yscrollcommand=self._on_yscroll, xscrollcommand=self._on_xscroll,
                            yscrollincrement=max(1, self._px(ROW_HEIGHT) // 2), xscrollincrement=16)
        self.header.configure(xscrollincrement=16)
        self.body.bind("<Configure>", self._on_resize, add="+")
        # Cmd on macOS, Ctrl elsewhere (on macOS Ctrl-click means right-click).
        toggle = "Command" if sys.platform == "darwin" else "Control"
        self.body.bind("<Button-1>", lambda event: self._on_click(event, "select"))
        self.body.bind(f"<{toggle}-Button-1>", lambda event: self._on_click(event, "toggle"))
        self.body.bind("<Shift-Button-1>", lambda event: self._on_click(event, "range"))
        self.body.bind("<Up>", lambda event: self._move_selection(-1))
        self.body.bind("<Down>", lambda event: self._move_selection(1))
        self.body.bind("<Shift-Up>", lambda event: self._move_selection(-1, extend=True))
        self.body.bind("<Shift-Down>", lambda event: self._move_selection(1, extend=True))
        for key in ("a", "A"):
            self.body.bind(f"<{toggle}-{key}>", lambda event: self.select_all())
        for key in ("<Delete>", "<BackSpace>"):
            self.body.bind(key, lambda event: (self.on_delete() if self.on_delete else None, "break")[1])
        for widget in (self.body, self.header):
            widget.bind("<MouseWheel>", self._on_wheel)
            widget.bind("<Shift-MouseWheel>", self._on_shift_wheel)
            widget.bind("<Button-4>", lambda event: self._scroll_units(-3))   # Linux wheel up
            widget.bind("<Button-5>", lambda event: self._scroll_units(3))    # Linux wheel down
        self._fonts()

    # ----- Public API --------------------------------------------------------

    def set_tracks(self, tracks: Sequence[Track], widths: dict[str, int], table_width: int,
                   empty_message: str = "", sort_key: str = "artist", sort_reverse: bool = False) -> None:
        """Show ``tracks`` (already filtered and sorted) with these column widths."""
        self.tracks = list(tracks)
        if widths != self.widths:
            self._fit_cache.clear()
        self.widths = dict(widths)
        self.table_width = table_width
        self.empty_message = empty_message
        self.sort_key, self.sort_reverse = sort_key, sort_reverse
        shown = {track.id for track in self.tracks}
        self.selected_ids &= shown                  # songs filtered out or deleted are deselected
        if self.selected_id not in shown:
            self.selected_id = None
        if self.anchor_id not in shown:
            self.anchor_id = None
        self._update_scrollregion()
        self.redraw()

    def select(self, track_id: Optional[int], scroll_into_view: bool = False) -> Optional[Track]:
        """Select only the song with ``track_id`` (None clears the selection); returns that song."""
        index = self._index_of(track_id)
        self.selected_id = self.anchor_id = track_id if index is not None else None
        self.selected_ids = {track_id} if index is not None else set()
        if index is not None and scroll_into_view:
            self._scroll_to_row(index)
        self.redraw()
        return self.tracks[index] if index is not None else None

    def select_all(self) -> str:
        """Select every song currently shown."""
        if self.tracks:
            self.selected_ids = {track.id for track in self.tracks}
            if self.selected_id is None:
                self.selected_id = self.anchor_id = self.tracks[0].id
            self.redraw()
            self._notify()
        return "break"

    def selected_tracks(self) -> list[Track]:
        """Every selected song, in table order."""
        return [track for track in self.tracks if track.id in self.selected_ids]

    def focus_track(self) -> Optional[Track]:
        index = self._index_of(self.selected_id)
        return self.tracks[index] if index is not None else None

    def _index_of(self, track_id: Optional[int]) -> Optional[int]:
        if track_id is None:
            return None
        return next((i for i, track in enumerate(self.tracks) if track.id == track_id), None)

    def _notify(self) -> None:
        self.on_select(self.focus_track(), self.selected_tracks())

    def redraw(self) -> None:
        """Redraw the heading and the visible rows now (used after theme and data changes)."""
        self._redraw_job = None
        colors = self.app.theme_colors()
        if colors is not self._drawn_colors:          # theme changed (reconfiguring every time is slow)
            self._drawn_colors = colors
            self.frame.configure(fg_color=colors["bg"])
            self.body.configure(bg=colors["bg"])
            self.header.configure(bg=colors["panel_alt"])
        self._draw_header(colors)
        self._draw_rows(colors)

    def body_width(self) -> int:
        """Width of the visible table area in screen pixels."""
        return self.body.winfo_width()

    # ----- Geometry ------------------------------------------------------------

    def _scale(self) -> float:
        try:
            return ctk.ScalingTracker.get_widget_scaling(self.frame)
        except Exception:
            return 1.0

    def _px(self, units: float) -> int:
        """CustomTkinter units -> screen pixels (they differ under Windows display scaling)."""
        return int(round(units * self._scale()))

    def _fonts(self) -> None:
        """Fonts sized like CustomTkinter's (its sizes are pixels, multiplied by the display scaling)."""
        self.font = tkfont.Font(family=UI_FONT, size=-self._px(12))
        self.font_bold = tkfont.Font(family=UI_FONT, size=-self._px(12), weight="bold")
        self.header_font = tkfont.Font(family=UI_FONT, size=-self._px(9), weight="bold")
        self.empty_font = tkfont.Font(family=UI_FONT, size=-self._px(13))

    def _column_x(self) -> list[tuple[str, int, int]]:
        """(column key, left x, width) in screen pixels, for every column."""
        x = self._px(TABLE_INSET)
        positions = []
        for key in self.COLUMNS:
            width = self._px(self.widths.get(key, 60) + 2 * CELL_PAD)
            positions.append((key, x, width))
            x += width
        return positions

    def _update_scrollregion(self) -> None:
        height = max(1, len(self.tracks) * self._px(ROW_HEIGHT))
        self.body.configure(scrollregion=(0, 0, self._px(self.table_width), height))
        self.header.configure(scrollregion=(0, 0, self._px(self.table_width), self._px(HEADER_HEIGHT)))

    def _visible_rows(self) -> range:
        row = self._px(ROW_HEIGHT)
        top = self.body.canvasy(0)
        first = max(0, int(top // row))
        last = min(len(self.tracks), int((top + self.body.winfo_height()) // row) + 2)
        return range(first, last)

    # ----- Drawing -------------------------------------------------------------

    def _schedule_redraw(self) -> None:
        """Redraw at the next idle moment, at most once however many scroll events arrive."""
        if self._redraw_job is None:
            self._redraw_job = self.body.after_idle(self.redraw)

    def _fit(self, text: str, width: int, bold: bool = False) -> str:
        """``text`` shortened with "…" to fit ``width`` screen pixels (cached)."""
        key = (text, width, bold)
        cached = self._fit_cache.get(key)
        if cached is not None:
            return cached
        font = self.font_bold if bold else self.font
        fitted = text
        if font.measure(text) > width:
            low, high = 0, len(text)
            while low < high:                       # longest prefix that fits with the ellipsis
                middle = (low + high + 1) // 2
                if font.measure(text[:middle].rstrip() + "…") <= width:
                    low = middle
                else:
                    high = middle - 1
            fitted = text[:low].rstrip() + "…"
        if len(self._fit_cache) > 20000:
            self._fit_cache.clear()
        self._fit_cache[key] = fitted
        return fitted

    def _draw_header(self, colors: dict[str, str]) -> None:
        self.header.delete("all")
        middle = self._px(HEADER_HEIGHT) / 2
        for key, x, width in self._column_x():
            text = self.HEADINGS[key]
            if key == self.sort_key:
                text += " ▼" if self.sort_reverse else " ▲"
            left_aligned = key in ("title", "artist")
            tag = f"heading:{key}"
            self.header.create_rectangle(x, 2, x + width, self._px(HEADER_HEIGHT) - 2, outline="",
                                         fill=colors["panel_alt"], tags=(tag, "heading-bg"))
            self.header.create_text(x + self._px(CELL_PAD) if left_aligned else x + width / 2, middle,
                                    text=text, anchor="w" if left_aligned else "center",
                                    fill=colors["accent"] if key == self.sort_key else colors["muted"],
                                    font=self.header_font, tags=(tag,))
            self.header.tag_bind(tag, "<Button-1>", lambda event, column=key: self.on_sort(column))
            self.header.tag_bind(tag, "<Enter>", lambda event: self.header.configure(cursor="hand2"))
            self.header.tag_bind(tag, "<Leave>", lambda event: self.header.configure(cursor=""))

    def _cell_values(self, track: Track) -> dict[str, str]:
        return {
            "title": track.title or "Unknown Title",
            "artist": track.artist or "Unknown Artist",
            "bpm": f"{track.bpm:.1f}" if track.bpm > 0 else "—",
            "key": track.key or "—",
            "camelot": track.camelot or "—",
            "energy": f"{track.energy:.2f}" if track.energy > 0 else "—",
            "duration": self.app.format_duration(track.duration),
        }

    def _draw_rows(self, colors: dict[str, str]) -> None:
        self.body.delete("row")
        row_height = self._px(ROW_HEIGHT)
        columns = self._column_x()
        right = columns[-1][1] + columns[-1][2] if columns else self.body.winfo_width()
        if not self.tracks:
            if self.empty_message:
                self.body.create_text(max(right, self.body.winfo_width()) / 2, self._px(48),
                                      text=self.empty_message, fill=colors["muted"],
                                      font=self.empty_font, tags=("row",))
            return
        gap = max(1, self._px(2))
        for index in self._visible_rows():
            track = self.tracks[index]
            top = index * row_height
            if track.id is not None and track.id in self.selected_ids:
                fill = colors["selected"]
            else:
                fill = colors["row"] if index % 2 == 0 else colors["row_alt"]
            self.body.create_rectangle(self._px(TABLE_INSET), top + gap, right, top + row_height - gap,
                                       fill=fill, outline="", tags=("row",))
            middle = top + row_height / 2
            values = self._cell_values(track)
            missing = track.path in self.missing
            if missing:
                values["title"] = "⚠ " + values["title"]
            for key, x, width in columns:
                inner = width - 2 * self._px(CELL_PAD)
                bold = key == "camelot"
                text = self._fit(values[key], inner, bold)
                if key in ("title", "artist"):
                    color = colors["text"]
                elif key == "camelot":
                    try:
                        color = self.camelot_colors.get(int(str(track.camelot)[:-1]), colors["muted"])
                    except (TypeError, ValueError):
                        color = colors["muted"]
                else:
                    color = colors["muted"]
                if missing:
                    color = colors["muted"]          # the file is gone: grey out the whole row
                left_aligned = key in ("title", "artist")
                self.body.create_text(x + self._px(CELL_PAD) if left_aligned else x + width / 2, middle,
                                      text=text, anchor="w" if left_aligned else "center", fill=color,
                                      font=self.font_bold if bold else self.font, tags=("row",))

    # ----- Scrolling and input ---------------------------------------------------

    def _on_resize(self, event) -> None:
        size = (event.width, event.height)
        if size != getattr(self, "_last_size", None):
            self._last_size = size
            self._schedule_redraw()

    def _on_yscroll(self, first, last) -> None:
        self.vscroll.set(first, last)
        # Tk reports the position after every drawing change too; only a real move needs new rows.
        position = (float(first), float(last))
        if position != self._last_yview:
            self._last_yview = position
            self._schedule_redraw()

    def _on_xscroll(self, first, last) -> None:
        self.hscroll.set(first, last)
        self.header.xview_moveto(first)       # keep the headings above their columns

    def _xview(self, *args) -> None:
        self.body.xview(*args)
        self.header.xview(*args)

    def _scroll_units(self, units: int) -> str:
        if len(self.tracks) * self._px(ROW_HEIGHT) > self.body.winfo_height():
            self.body.yview_scroll(units, "units")
        return "break"

    def _on_wheel(self, event) -> str:
        """Mouse wheel / trackpad. macOS reports small deltas per step; Windows multiples of 120."""
        if sys.platform == "darwin":
            units = -int(event.delta)
        else:
            units = -int(event.delta / 120) * 3 or (-3 if event.delta > 0 else 3)
        return self._scroll_units(units)

    def _on_shift_wheel(self, event) -> str:
        units = -int(event.delta) if sys.platform == "darwin" else -int(event.delta / 120) * 3
        self._xview("scroll", units, "units")
        return "break"

    def _scroll_to_row(self, index: int) -> None:
        row = self._px(ROW_HEIGHT)
        total = max(1, len(self.tracks) * row)
        top = self.body.canvasy(0)
        height = self.body.winfo_height()
        if index * row < top or (index + 1) * row > top + height:
            self.body.yview_moveto(max(0.0, (index * row - height / 2 + row / 2) / total))

    def _on_click(self, event, mode: str) -> str:
        """A row was clicked: ``mode`` is "select" (only it), "toggle" (add/remove it) or "range"."""
        self.body.focus_set()
        index = int(self.body.canvasy(event.y) // self._px(ROW_HEIGHT))
        if not 0 <= index < len(self.tracks):
            return "break"
        track = self.tracks[index]
        if mode == "toggle":
            if track.id in self.selected_ids:
                self.selected_ids.discard(track.id)
                if self.selected_id == track.id:     # focus moves to another selected song, if any
                    remaining = self.selected_tracks()
                    self.selected_id = remaining[-1].id if remaining else None
            else:
                self.selected_ids.add(track.id)
                self.selected_id = track.id
            self.anchor_id = track.id
            self.redraw()
        elif mode == "range" and self._index_of(self.anchor_id) is not None:
            self._select_range(self._index_of(self.anchor_id), index)
        else:
            self.select(track.id)
        self._notify()
        return "break"

    def _select_range(self, start: int, end: int) -> None:
        """Select rows ``start``..``end`` (either order); the anchor stays, focus goes to ``end``."""
        low, high = sorted((start, end))
        self.selected_ids = {track.id for track in self.tracks[low:high + 1]}
        self.selected_id = self.tracks[end].id
        self.redraw()

    def _move_selection(self, step: int, extend: bool = False) -> str:
        if not self.tracks:
            return "break"
        index = self._index_of(self.selected_id)
        index = 0 if index is None else max(0, min(len(self.tracks) - 1, index + step))
        if extend and self._index_of(self.anchor_id) is not None:
            self._select_range(self._index_of(self.anchor_id), index)
            self._scroll_to_row(index)
        else:
            self.select(self.tracks[index].id, scroll_into_view=True)
        self._notify()
        return "break"
