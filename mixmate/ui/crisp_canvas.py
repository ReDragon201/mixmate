"""A matplotlib canvas for Tk whose text stays sharp on Retina (HiDPI) Macs.

On macOS, Tk 8.6 shows images at one image pixel per screen point, so matplotlib's
chart bitmap is drawn at half the resolution of a Retina screen and every label
looks soft next to the app's own (sharp) Tk text. Matplotlib can't fix this on
macOS (it only adjusts for HiDPI on Windows and Linux).

CrispTextCanvas lets matplotlib lay out and draw the figure as usual, but catches
each line of text at the moment it would be painted into the bitmap, and draws it
with Tk instead, at the same place, size, font, colour and angle. Tk renders text
at full screen resolution, so titles, axis labels, tick numbers and tooltips are
sharp. Bars, dots and lines stay in the bitmap (solid shapes look fine).

A text can also get a Tk box behind it (used for the hover tooltip), so that box
covers the labels underneath it.
"""
from __future__ import annotations

import math
import sys
import tkinter.font as tkfont
from typing import Optional

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.colors import to_hex, to_rgb
from matplotlib.text import Text

TEXT_TAG = "crisp-text"
BOX_PAD = 7          # pixels of space between a boxed text and its box

# Only macOS needs this; Windows and Linux already render charts at full resolution.
CRISP_TEXT = sys.platform == "darwin"


class CrispTextCanvas(FigureCanvasTkAgg):
    """FigureCanvasTkAgg that draws the figure's text with Tk (see the module docstring)."""

    def __init__(self, figure, master=None, crisp: bool = CRISP_TEXT):
        super().__init__(figure, master=master)
        self.crisp = crisp
        self.background = "#000000"                 # what half-transparent text is blended onto
        self.boxed: dict[int, tuple[str, str]] = {}  # id(Text) -> (fill, outline) of a box drawn behind it
        self._fonts: dict[tuple, tkfont.Font] = {}

    def draw(self):
        if not self.crisp:
            super().draw()
            return
        lines: list[tuple] = []
        drawing: list[Text] = []
        renderer = self.get_renderer()     # the same renderer the draw below will use

        def capture(gc, x, y, s, prop, angle, ismath=False, mtext=None):
            """Record a line of text instead of painting it into the bitmap."""
            if not s:
                return
            artist = drawing[-1] if drawing else None
            width = renderer.get_text_width_height_descent(s, prop, ismath)[0]
            lines.append((x, y, s, prop.copy(), angle, gc.get_rgb(), gc.get_alpha(), width, artist))

        original_text_draw = Text.draw

        def text_draw(text, text_renderer):
            """Note which Text is drawing (for its alignment and box) while it draws."""
            drawing.append(text)
            try:
                return original_text_draw(text, text_renderer)
            finally:
                drawing.pop()

        renderer.draw_text = capture
        Text.draw = text_draw
        try:
            super().draw()
        finally:
            Text.draw = original_text_draw
            del renderer.draw_text
        self._paint_text(lines)

    # ----- Painting the text with Tk ------------------------------------------------

    def _font(self, prop) -> tkfont.Font:
        """A Tk font matching a matplotlib FontProperties (cached)."""
        pixels = max(1, int(round(prop.get_size_in_points() * self.figure.dpi / 72)))
        weight = prop.get_weight()
        bold = weight in ("bold", "heavy", "black", "extra bold", "demibold", "semibold") or (
            isinstance(weight, (int, float)) and weight >= 600)
        key = (prop.get_name(), pixels, bold)
        font = self._fonts.get(key)
        if font is None:
            font = tkfont.Font(family=key[0], size=-pixels, weight="bold" if bold else "normal")
            self._fonts[key] = font
        return font

    def _color(self, rgb, alpha) -> str:
        """The text colour as #rrggbb, with any transparency blended onto the background."""
        r, g, b, a = rgb if len(rgb) == 4 else (*rgb, 1.0)
        a = a if alpha is None else alpha
        if a >= 0.999:
            return to_hex((r, g, b))
        br, bg, bb = to_rgb(self.background)
        return to_hex((r * a + br * (1 - a), g * a + bg * (1 - a), b * a + bb * (1 - a)))

    def _paint_text(self, lines) -> None:
        canvas = self.get_tk_widget()
        canvas.delete(TEXT_TAG)
        height = self.figure.bbox.height
        boxes: dict[int, list[int]] = {}
        for x, y, text, prop, angle, rgb, alpha, mpl_width, artist in lines:
            font = self._font(prop)
            theta = math.radians(angle)
            along = (math.cos(theta), -math.sin(theta))        # text direction on the Tk canvas (y down)
            down = (math.sin(theta), math.cos(theta))          # from the baseline towards the descenders
            # Matplotlib positioned the line using its own width; keep the same alignment
            # point (left, centre or right of the line) so small width differences don't shift it.
            align = "left"
            if artist is not None:
                align = getattr(artist, "_get_multialignment", artist.get_horizontalalignment)()
            offset = {"left": 0.0, "center": mpl_width / 2, "right": mpl_width}.get(align, 0.0)
            descent = font.metrics("descent")
            px = x + along[0] * offset + down[0] * descent
            # Text.draw has already flipped y to count down from the top (the renderer's flipy()).
            top_y = y if self.get_renderer().flipy() else height - y
            py = top_y + along[1] * offset + down[1] * descent
            anchor = {"left": "sw", "center": "s", "right": "se"}.get(align, "sw")
            item = canvas.create_text(px, py, text=text, font=font, fill=self._color(rgb, alpha),
                                      anchor=anchor, angle=angle, tags=(TEXT_TAG,))
            if artist is not None and id(artist) in self.boxed:
                boxes.setdefault(id(artist), []).append(item)
        for key, items in boxes.items():
            fill, outline = self.boxed[key]
            left, top, right, bottom = canvas.bbox(*items)
            box = _rounded_rectangle(canvas, left - BOX_PAD, top - BOX_PAD + 2, right + BOX_PAD, bottom + BOX_PAD - 2,
                                     radius=6, fill=fill, outline=outline, tags=(TEXT_TAG,))
            canvas.tag_raise(box)
            for item in items:
                canvas.tag_raise(item)


def _rounded_rectangle(canvas, x1, y1, x2, y2, radius: float, **options) -> int:
    """A rectangle with rounded corners on a Tk canvas (a smoothed polygon)."""
    r = min(radius, (x2 - x1) / 2, (y2 - y1) / 2)
    points = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
              x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(points, smooth=True, **options)


def tooltip_box(canvas: Optional[FigureCanvasTkAgg]) -> bool:
    """True if ``canvas`` draws boxes for texts itself (so matplotlib should not)."""
    return isinstance(canvas, CrispTextCanvas) and canvas.crisp
