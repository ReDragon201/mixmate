"""A song chooser that looks like a CustomTkinter option menu but opens a searchable list.

A normal option menu lists every song in one long menu, which is unusable once a
library has hundreds or thousands of songs (and slow to rebuild). SongPicker keeps
the option menu's look and its interface (``get``, ``set``, ``configure(values=...)``,
``cget("values")``, ``command``), but clicking it opens a panel inside the app window,
below the button, with a search box and a scrolling list:

- type to filter (title or artist, accents and case ignored)
- ↑/↓ to move, Enter or a click to choose
- Escape, a click anywhere else, or scrolling the page closes it
"""
from __future__ import annotations

import sys
import tkinter
import tkinter.font as tkfont
from typing import Callable, Optional

import customtkinter as ctk

from mixmate.search import matches_search, normalize_search_text
from mixmate.system import UI_FONT

POPUP_WIDTH, POPUP_HEIGHT = 420, 380      # CustomTkinter units


class SongPicker(ctk.CTkOptionMenu):
    """An option menu whose list opens as a searchable popup (see the module docstring).

    ``theme_colors`` returns the app's current palette, so the popup matches the theme.
    """

    def __init__(self, master, theme_colors: Callable[[], dict[str, str]], title: str = "Choose a song", **kwargs):
        self._theme_colors = theme_colors
        self._title = title
        self._popup: Optional[ctk.CTkFrame] = None
        values = kwargs.pop("values", None) or [""]
        # The real dropdown menu is never shown; give it one item so it costs nothing to build.
        super().__init__(master, values=values[:1], dynamic_resizing=False, **kwargs)
        self._values = list(values)
        self._current_value = self._values[0]
        self._text_label.configure(text=self._current_value)

    # ----- Option menu interface -----------------------------------------------

    def configure(self, require_redraw=False, **kwargs):
        if "values" in kwargs:
            self._values = list(kwargs.pop("values"))   # kept here, not in the hidden dropdown menu
            if self._popup is not None:
                self._close_popup()
        super().configure(require_redraw=require_redraw, **kwargs)

    def _clicked(self, event=0):
        if self._popup is not None:
            self._close_popup()
        elif self._state is not tkinter.DISABLED and self._values:
            self._open_popup()

    # ----- The popup -------------------------------------------------------------

    def _scale(self) -> float:
        return ctk.ScalingTracker.get_widget_scaling(self)

    def _open_popup(self) -> None:
        """Show the search panel inside the app window, just below (or above) the menu button."""
        colors = self._theme_colors()
        scale = self._scale()
        top = self.winfo_toplevel()
        top.update_idletasks()

        # Pixel position relative to the window, kept inside it.
        margin = int(8 * scale)
        width = int(min(max(POPUP_WIDTH * scale, self.winfo_width()), top.winfo_width() - 2 * margin))
        x = self.winfo_rootx() - top.winfo_rootx()
        x = max(margin, min(x, top.winfo_width() - width - margin))
        below = self.winfo_rooty() - top.winfo_rooty() + self.winfo_height() + int(4 * scale)
        above = self.winfo_rooty() - top.winfo_rooty() - int(4 * scale)
        room_below = top.winfo_height() - below - margin
        room_above = above - margin
        height = int(POPUP_HEIGHT * scale)
        if room_below >= min(height, room_above):
            height, y = min(height, room_below), below
        else:
            height = min(height, room_above)
            y = above - height

        width, height = max(width, int(200 * scale)), max(height, int(140 * scale))   # never collapse

        # CustomTkinter scales place() coordinates itself, so hand it unscaled values.
        panel = ctk.CTkFrame(top, fg_color=colors["panel"], border_width=1, border_color=colors["border"],
                             corner_radius=10, width=width / scale, height=height / scale)
        panel.grid_propagate(False)                  # keep this size whatever the list holds
        panel.place(x=x / scale, y=y / scale)
        panel.lift()
        self._popup = panel

        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(1, weight=1)
        self._search = ctk.CTkEntry(panel, placeholder_text="Search songs…", height=34, border_width=0,
                                    fg_color=colors["input"], text_color=colors["text"])
        self._search.grid(row=0, column=0, columnspan=2, sticky="ew", padx=10, pady=(10, 6))

        font = tkfont.Font(family=UI_FONT, size=-int(round(13 * scale)))
        self._list = tkinter.Listbox(
            panel, activestyle="none", exportselection=False, borderwidth=0, highlightthickness=0,
            font=font, bg=colors["panel"], fg=colors["text"],
            selectbackground=colors["selected"], selectforeground=colors["text"],
        )
        self._list.grid(row=1, column=0, sticky="nsew", padx=(10, 0))
        scrollbar = ctk.CTkScrollbar(panel, command=self._list.yview, fg_color=colors["panel"],
                                     button_color=colors["border"], button_hover_color=colors["accent"])
        scrollbar.grid(row=1, column=1, sticky="ns", padx=(2, 6), pady=(0, 2))
        self._list.configure(yscrollcommand=scrollbar.set)
        self._count = ctk.CTkLabel(panel, text="", text_color=colors["muted"], font=(UI_FONT, 11), anchor="w")
        self._count.grid(row=2, column=0, columnspan=2, sticky="ew", padx=12, pady=(4, 8))

        self._search.bind("<KeyRelease>", self._on_search_key)
        self._search.bind("<Return>", lambda event: self._choose_highlighted())
        self._search.bind("<Down>", lambda event: self._move(1))
        self._search.bind("<Up>", lambda event: self._move(-1))
        self._list.bind("<ButtonRelease-1>", lambda event: self._choose_highlighted())
        self._list.bind("<Return>", lambda event: self._choose_highlighted())
        if sys.platform.startswith("linux"):
            self._list.bind("<Button-4>", lambda event: self._list.yview_scroll(-3, "units"))
            self._list.bind("<Button-5>", lambda event: self._list.yview_scroll(3, "units"))
        for widget in (self._search, self._list):
            widget.bind("<Escape>", lambda event: self._close_popup())

        # Close when the user clicks anywhere else, or the window changes size.
        if not getattr(self, "_outside_click_bound", False):     # once per picker; idle while closed
            top.bind_all("<Button-1>", self._on_any_click, add="+")
            # Scrolling the page would move the button away from the panel, so that closes it too.
            for wheel in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                top.bind_all(wheel, self._on_any_click, add="+")
            self._outside_click_bound = True
        self._window_size = (top.winfo_width(), top.winfo_height())
        self._resize_watch = top.bind("<Configure>", self._on_window_configure, add="+")

        self._shown: list[str] = []
        self._filter("")
        # Start on the current choice, so the list opens where the user left it.
        if self._current_value in self._shown:
            self._highlight(self._shown.index(self._current_value))
        self._search.focus_set()

    def _inside(self, widget, container) -> bool:
        return str(widget).startswith(str(container))

    def _on_any_click(self, event) -> None:
        if self._popup is None or not self.winfo_exists():
            return
        # Clicks in the panel are its own; clicks on this menu button are handled by _clicked.
        if self._inside(event.widget, self._popup) or self._inside(event.widget, self):
            return
        self._close_popup()

    def _on_window_configure(self, event) -> None:
        top = self.winfo_toplevel()
        if event.widget is top and (top.winfo_width(), top.winfo_height()) != self._window_size:
            self._close_popup()

    def _close_popup(self) -> None:
        panel, self._popup = self._popup, None
        if panel is None:
            return
        top = self.winfo_toplevel()
        if panel.winfo_exists():
            panel.destroy()
        try:
            top.unbind("<Configure>", self._resize_watch)
        except (tkinter.TclError, AttributeError):
            pass

    def _on_search_key(self, event) -> None:
        if event.keysym in ("Up", "Down", "Return", "Escape"):
            return
        self._filter(self._search.get())

    def _filter(self, query: str) -> None:
        """Show the choices matching ``query`` (all of them when it is empty)."""
        normalized = normalize_search_text(query)
        self._shown = [value for value in self._values if matches_search(normalized, value)] if normalized else list(self._values)
        self._list.delete(0, "end")
        if self._shown:
            self._list.insert("end", *self._shown)
            self._highlight(0)
        total = len(self._values)
        song_word = "song" if total == 1 else "songs"
        self._count.configure(text=f"{len(self._shown)} of {total} {song_word}" if normalized
                              else f"{total} {song_word}  •  type to search")

    def _highlight(self, index: int) -> None:
        self._list.selection_clear(0, "end")
        self._list.selection_set(index)
        self._list.activate(index)
        self._list.see(index)

    def _move(self, step: int) -> str:
        if self._shown:
            selected = self._list.curselection()
            index = (selected[0] if selected else -1) + step
            self._highlight(max(0, min(len(self._shown) - 1, index)))
        return "break"

    def _choose_highlighted(self) -> None:
        selected = self._list.curselection()
        if not selected or not self._shown:
            return
        value = self._shown[selected[0]]
        self._close_popup()
        self._dropdown_callback(value)
