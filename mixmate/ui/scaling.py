"""Display-scaling helper shared by the main window and the dashboard."""
import customtkinter as ctk


def logical_px(widget, pixels: float) -> float:
    """Convert real screen pixels (from ``winfo_width`` etc.) into CustomTkinter units.

    CustomTkinter multiplies every ``width``/``wraplength`` it is given by the display
    scaling (1.0 on macOS, often 1.25 or 1.5 on Windows laptops). Sizes measured
    from Tk are already in screen pixels, so they must be divided by that factor
    before being handed back to a CustomTkinter widget, or text overflows its card.
    """
    try:
        return pixels / ctk.ScalingTracker.get_widget_scaling(widget)
    except Exception:
        return pixels
