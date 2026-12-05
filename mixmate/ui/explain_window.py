"""Explanation window for the Set Builder: why each song was chosen, how alternatives
scored, the whole set's score breakdown, and Greedy vs Beam Search.

All numbers come from mixmate.algorithms.explain, which re-runs the exact step scoring
used by the generators.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Optional

import customtkinter as ctk

from mixmate.algorithms.explain import (
    Candidate, QUALITY_WEIGHTS, SetEvaluation, SlotExplanation, band, compare_sets, explain_slot, impact,
)
from mixmate.algorithms.scoring import ARTIST_REPEAT_PENALTY, NARRATIVE_WEIGHT_PER_SONG
from mixmate.algorithms.transitions import fmt_time
from mixmate.system import UI_FONT

if TYPE_CHECKING:
    from mixmate.ui.app import MixMateApp

FONT = UI_FONT


class ExplainWindow(ctk.CTkToplevel):
    """The "Why these songs?" window opened from the Set Builder.

    Three tabs:
    - This song: why the selected slot holds its song, its exact score breakdown
      and the top 5 alternatives, with "Use instead" and "What if?" buttons.
    - Whole set: every slot's step score, Beam Search's objective formula and the
      overall quality score.
    - Greedy vs Beam: both algorithms' sets side by side with their differences.
    The window is built once and re-rendered from app.set_context each time it is
    shown, so it always reflects the current set.
    """
    TABS = ("This song", "Whole set", "Greedy vs Beam")

    def __init__(self, app: "MixMateApp") -> None:
        """Create the window and one scrollable frame per tab.

        Closing the window only hides it (withdraw), so its tab and position are kept
        for the next time it is opened.
        """
        super().__init__(app)
        self.app = app
        self.title("MixMate — Why these songs?")
        self.geometry("980x760")
        self.minsize(760, 520)
        self.position = 0
        self.whatif_results: dict[tuple[int, int], SetEvaluation] = {}
        self.last_impact: Optional[tuple[str, list]] = None
        self.tabs = ctk.CTkTabview(self, command=self.refresh)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=12)
        self.frames: dict[str, ctk.CTkScrollableFrame] = {}
        for name in self.TABS:
            tab = self.tabs.add(name)
            frame = ctk.CTkScrollableFrame(tab, fg_color="transparent")
            frame.pack(fill="both", expand=True)
            frame.grid_columnconfigure(0, weight=1)
            self.frames[name] = frame
        self.protocol("WM_DELETE_WINDOW", self.withdraw)

    # ----- helpers ---------------------------------------------------------

    @property
    def colors(self) -> dict[str, str]:
        """The active theme's colours, so the window always matches the main app."""
        return self.app.theme_colors()

    def _clear(self, frame) -> None:
        """Destroy every widget in a frame before it is redrawn."""
        for widget in frame.winfo_children():
            widget.destroy()

    def _heading(self, parent, text: str, row: int, top: int = 14) -> None:
        """Add a small upper-case section heading at ``row``."""
        ctk.CTkLabel(parent, text=text.upper(), font=(FONT, 10, "bold"), text_color=self.colors["muted"],
                     anchor="w").grid(row=row, column=0, sticky="w", padx=6, pady=(top, 4))

    def _text(self, parent, text: str, row: int, *, size: int = 12, bold: bool = False, color: Optional[str] = None,
              wrap: int = 860, column: int = 0, padx=6, pady=2, sticky="w"):
        """Add a wrapped paragraph label at ``row`` and return it."""
        label = ctk.CTkLabel(parent, text=text, font=(FONT, size, "bold" if bold else "normal"), anchor="w",
                             justify="left", wraplength=wrap, text_color=color or self.colors["text"])
        label.grid(row=row, column=column, sticky=sticky, padx=padx, pady=pady)
        return label

    def _card(self, parent, row: int, highlight: bool = False) -> ctk.CTkFrame:
        """Add a rounded card for one candidate; ``highlight`` draws an accent border (the chosen song)."""
        card = ctk.CTkFrame(parent, corner_radius=10, fg_color=self.colors["panel_alt"],
                            border_width=2 if highlight else 0, border_color=self.colors["accent"])
        card.grid(row=row, column=0, sticky="ew", padx=4, pady=4)
        card.grid_columnconfigure(1, weight=1)
        return card

    def _table(self, parent, row: int, headers: list[str], rows: list[list[str]], *,
               widths: Optional[list[int]] = None, highlight_rows: set[int] = frozenset(),
               emphasis_last: bool = False, text_columns: frozenset = frozenset({0, 1})) -> ctk.CTkFrame:
        """Draw a simple table out of labels: a header row, then one row per entry in ``rows``.

        ``widths`` sets each column's width. Columns listed in ``text_columns`` are
        left-aligned and wrap; the others are numbers and are right-aligned.
        ``highlight_rows`` (0-based) and ``emphasis_last`` draw rows in bold accent colour.
        """
        table = ctk.CTkFrame(parent, fg_color=self.colors["panel_alt"], corner_radius=8)
        table.grid(row=row, column=0, sticky="ew", padx=4, pady=4)
        widths = widths or [120] * len(headers)
        for c, (header, width) in enumerate(zip(headers, widths)):
            ctk.CTkLabel(table, text=header, width=width, anchor="w" if c in text_columns else "e",
                         font=(FONT, 10, "bold"), text_color=self.colors["muted"]).grid(row=0, column=c, padx=6, pady=(6, 2))
        for r, values in enumerate(rows, start=1):
            strong = (r - 1) in highlight_rows or (emphasis_last and r == len(rows))
            for c, (value, width) in enumerate(zip(values, widths)):
                ctk.CTkLabel(table, text=value, width=width, anchor="w" if c in text_columns else "e",
                             wraplength=width if c in text_columns and c > 0 else 0,
                             font=(FONT, 11, "bold" if strong else "normal"),
                             text_color=self.colors["accent"] if strong else self.colors["text"]
                             ).grid(row=r, column=c, padx=6, pady=1, sticky="w" if c in text_columns else "e")
        return table

    # ----- entry points ------------------------------------------------------

    def show_song(self, position: int) -> None:
        """Open the "This song" tab for slot ``position`` and bring the window to the front."""
        self.position = position
        self.tabs.set("This song")
        self.refresh()
        self._raise()

    def show_tab(self, name: str) -> None:
        """Open the named tab and bring the window to the front."""
        self.tabs.set(name)
        self.refresh()
        self._raise()

    def _raise(self) -> None:
        """Bring the window in front of the main window and give it keyboard focus."""
        # On macOS lift() alone can leave this window behind the main window, so clicks
        # meant for it land on the main window. Briefly making it topmost reliably brings
        # it to the front; it is released right after so it doesn't stay pinned.
        self.deiconify()
        self.lift()
        self.attributes("-topmost", True)
        self.after(150, lambda: self.winfo_exists() and self.attributes("-topmost", False))
        self.focus_force()

    def refresh(self) -> None:
        """Redraw the visible tab from the current set (or a hint if no set has been generated)."""
        name = self.tabs.get()
        frame = self.frames[name]
        self._clear(frame)
        context = self.app.set_context
        if context is None or not context.tracks:
            self._text(frame, "Generate a set in the Set Builder to see explanations.", 0, color=self.colors["muted"])
            return
        {"This song": self._render_song, "Whole set": self._render_set, "Greedy vs Beam": self._render_compare}[name](frame)

    # ----- This song -----------------------------------------------------------

    def _render_song(self, frame) -> None:
        """Draw the "This song" tab for the current slot.

        explain_slot re-scores every eligible song for this slot with the same step
        score the generators used. The tab then shows: Previous/Next navigation, the
        effect of the last replacement (if any), the summary sentence, the factor
        table, the transitions in and out of the song with its narrative target, and
        the top candidate cards.
        """
        context = self.app.set_context
        tracks = context.tracks
        self.position = max(0, min(self.position, len(tracks) - 1))
        original = context.evaluations[context.algorithm].tracks
        edited = self.position >= len(original) or original[self.position].id != tracks[self.position].id
        slot = explain_slot(tracks, self.position, context.pool, length=context.length,
                            narrative_curve=context.curve, target_duration_seconds=context.target_seconds,
                            algorithm=context.algorithm, edited=edited)
        chosen = slot.chosen
        row = 0

        nav = ctk.CTkFrame(frame, fg_color="transparent")
        nav.grid(row=row, column=0, sticky="ew", padx=4)
        nav.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(nav, text="‹ Previous", width=90, state="normal" if self.position > 0 else "disabled",
                      command=lambda: self.show_song(self.position - 1)).grid(row=0, column=0)
        ctk.CTkLabel(nav, text=f"Slot {self.position + 1} of {len(tracks)}  ·  {chosen.track.display_name}",
                     font=(FONT, 16, "bold"), text_color=self.colors["text"]).grid(row=0, column=1, padx=10)
        ctk.CTkButton(nav, text="Next ›", width=90, state="normal" if self.position + 1 < len(tracks) else "disabled",
                      command=lambda: self.show_song(self.position + 1)).grid(row=0, column=2)
        row += 1

        if self.last_impact is not None:
            title, rows = self.last_impact
            self._heading(frame, title, row); row += 1
            self._table(frame, row, ["Measure", "", "Before", "After", "Change"],
                        [[label.strip(), "", f"{old:.1f}", f"{new:.1f}", f"{delta:+.1f}"] for label, old, new, delta in rows],
                        widths=[160, 10, 90, 90, 90]); row += 1
            buttons = ctk.CTkFrame(frame, fg_color="transparent")
            buttons.grid(row=row, column=0, sticky="w", padx=4, pady=(2, 4)); row += 1
            ctk.CTkButton(buttons, text="Undo replacement", width=150,
                          command=self._undo).grid(row=0, column=0, padx=(0, 8))
            ctk.CTkButton(buttons, text="Dismiss", width=90, fg_color=self.colors["input"],
                          command=self._dismiss_impact).grid(row=0, column=1)

        self._heading(frame, "Why this song is here", row); row += 1
        self._text(frame, slot.summary, row, size=13); row += 1

        self._heading(frame, "Score breakdown (exact values the algorithm used)", row); row += 1
        self._factor_table(frame, row, chosen); row += 1
        self._text(frame, f"Step total: {chosen.step.total:.1f} points", row, bold=True); row += 1

        self._heading(frame, "Connections and energy narrative", row); row += 1
        lines = []
        if self.position > 0:
            previous = tracks[self.position - 1]
            lines.append(f"From the previous song ({previous.display_name}): transition score "
                         f"{chosen.step.transition_points:.1f}/100 — {band(chosen.step.transition_points)}.")
        if slot.next_track is not None:
            lines.append(f"Into the next song ({slot.next_track.display_name}): transition score "
                         f"{slot.next_transition:.1f}/100 — {band(slot.next_transition)}.")
        step = chosen.step
        if step.target_energy is not None:
            narrative_line = (f"{context.narrative_name}: the curve asks for energy {step.target_energy:.1f} here; "
                              f"this song is {chosen.track.energy_10} "
                              f"({chosen.track.energy_10 - step.target_energy:+.1f}).")
            if slot.alignment_before is not None:
                narrative_line += (f" Set alignment with the narrative goes {slot.alignment_before:.0f} → "
                                   f"{step.narrative_fit:.0f} ({step.narrative_fit - slot.alignment_before:+.0f}).")
            lines.append(narrative_line)
        for line in lines:
            self._text(frame, "•  " + line, row); row += 1

        self._heading(frame, f"Top candidates for slot {self.position + 1} "
                             f"({slot.total_candidates} songs scored)", row); row += 1
        for candidate in slot.candidates:
            self._candidate_card(frame, row, candidate, slot); row += 1

    def _factor_table(self, frame, row: int, candidate: Candidate) -> None:
        """Table of every factor in a candidate's step score: what was measured, its 0–100 score and its points."""
        rows = []
        for factor in candidate.factors:
            maximum = f"{factor.max_points:.0f}" if factor.max_points else f"−{ARTIST_REPEAT_PENALTY:.0f}…0"
            rows.append([factor.label, factor.detail, f"{factor.score:.0f}/100", f"{factor.points:+.1f}", maximum])
        self._table(frame, row, ["Factor", "Measured", "Score", "Points", "Max"], rows,
                    widths=[160, 390, 70, 70, 60])

    def _candidate_card(self, frame, row: int, candidate: Candidate, slot: SlotExplanation) -> None:
        """Card for one candidate in the top-5 list.

        Shows its rank, total and the components of the total, strengths (+),
        weaknesses (−), why it lost or won against the chosen song, and the What-if
        result once it has been computed. Songs that aren't in the set get
        "Use instead" and "What if?" buttons.
        """
        card = self._card(frame, row, highlight=candidate.is_chosen)
        step = candidate.step
        tag = "  ✓ in the set" if candidate.is_chosen else ""
        ctk.CTkLabel(card, text=f"#{candidate.rank}", width=40, font=(FONT, 16, "bold"),
                     text_color=self.colors["accent"] if candidate.is_chosen else self.colors["muted"]
                     ).grid(row=0, column=0, rowspan=2, padx=(10, 4), pady=8, sticky="n")
        ctk.CTkLabel(card, text=f"{candidate.track.display_name}{tag}", font=(FONT, 13, "bold"), anchor="w",
                     text_color=self.colors["text"]).grid(row=0, column=1, sticky="w", pady=(8, 0))
        parts = [f"total {step.total:.1f}"]
        if step.previous is not None:
            parts.append(f"transition {step.transition_points:.1f} (key {step.harmonic:.0f}, BPM {step.tempo:.0f}, "
                         f"energy {step.energy_step:.0f})")
        if step.narrative_fit is not None:
            parts.append(f"narrative {step.narrative_points:.1f}")
        if step.artist_repeat:
            parts.append(f"artist {step.artist_points:.0f}")
        if step.duration_points:
            parts.append(f"duration {step.duration_points:.1f}")
        ctk.CTkLabel(card, text="  ·  ".join(parts), font=(FONT, 11), anchor="w", justify="left", wraplength=640,
                     text_color=self.colors["muted"]).grid(row=1, column=1, sticky="w")
        line = 2
        for text, color in ([(f"+  {s}", self.colors["accent"]) for s in candidate.strengths]
                            + [(f"−  {w}", self.colors["danger"]) for w in candidate.weaknesses]
                            + [(f"vs. chosen: {v}", self.colors["muted"]) for v in candidate.versus_chosen]):
            ctk.CTkLabel(card, text=text, font=(FONT, 11), anchor="w", justify="left", wraplength=640,
                         text_color=color).grid(row=line, column=1, sticky="w")
            line += 1
        key = (self.position, candidate.track.id)
        if key in self.whatif_results:
            context = self.app.set_context
            result = self.whatif_results[key]
            current = context.current_eval()
            ctk.CTkLabel(card, text=(f"What if: the best set {context.algorithm} can build with this song here scores "
                                     f"{result.overall:.1f} quality ({result.overall - current.overall:+.1f}) and "
                                     f"objective {result.objective:.0f} ({result.objective - current.objective:+.0f})."),
                         font=(FONT, 11, "bold"), anchor="w", justify="left", wraplength=640,
                         text_color=self.colors["text"]).grid(row=line, column=1, sticky="w")
            line += 1
        if not candidate.is_chosen:
            buttons = ctk.CTkFrame(card, fg_color="transparent")
            buttons.grid(row=0, column=2, rowspan=max(2, line), padx=10, pady=8, sticky="ne")
            ctk.CTkButton(buttons, text="Use instead", width=110,
                          command=lambda t=candidate.track: self._replace(t)).pack(pady=(0, 4))
            ctk.CTkButton(buttons, text="What if?", width=110, fg_color=self.colors["input"],
                          command=lambda t=candidate.track: self._what_if(t)).pack()
        ctk.CTkLabel(card, text="", height=4).grid(row=line, column=1)

    def _replace(self, track) -> None:
        """Put ``track`` into the current slot and record how every quality measure changed.

        The set is evaluated before and after, and the differences (impact) are
        shown in a table at the top of the tab, with an Undo button.
        """
        before = self.app.set_context.current_eval()
        self.app.replace_set_track(self.position, track)
        after = self.app.set_context.current_eval()
        self.last_impact = (f"Effect of replacing slot {self.position + 1} with {track.display_name}",
                            impact(before, after))
        self.refresh()

    def _undo(self) -> None:
        """Undo the last replacement and hide the impact table."""
        self.app.undo_set_edit()
        self.last_impact = None
        self.refresh()

    def _dismiss_impact(self) -> None:
        """Hide the impact table without undoing the replacement."""
        self.last_impact = None
        self.refresh()

    def _what_if(self, track) -> None:
        """Ask the app to re-run the algorithm with ``track`` forced into this slot (done in the background)."""
        self.app.request_what_if(self.position, track)

    def show_what_if(self, position: int, track_id: int, evaluation: SetEvaluation) -> None:
        """Store a finished What-if result and redraw if the user is still looking at that slot."""
        self.whatif_results[(position, track_id)] = evaluation
        if self.winfo_exists() and self.tabs.get() == "This song" and position == self.position:
            self.refresh()

    # ----- Whole set -------------------------------------------------------------

    def _render_set(self, frame) -> None:
        """Draw the "Whole set" tab.

        A per-song table of step scores (transition, narrative, artist, duration,
        total) with their sums, the Beam Search objective written out with the real
        numbers, and the overall quality score with its weights.
        """
        context = self.app.set_context
        evaluation = context.current_eval()
        row = 0
        edited = " (edited by you)" if context.history else ""
        self._text(frame, f"{context.algorithm} set{edited}  ·  {len(evaluation.tracks)} songs  ·  "
                          f"{fmt_time(evaluation.total_seconds)}  ·  narrative: {context.narrative_name}", row,
                   size=15, bold=True); row += 1

        self._heading(frame, "Per-song scores (each row is the step score the algorithm computed)", row); row += 1
        rows = []
        for index, step in enumerate(evaluation.steps):
            rows.append([f"{index + 1:02d}", step.candidate.display_name,
                         "—" if step.previous is None else f"{step.transition_points:.1f}",
                         "—" if step.narrative_fit is None else f"{step.narrative_points:.1f}",
                         f"{step.artist_points:.0f}", f"{step.duration_points:.1f}", f"{step.total:.1f}"])
        steps = evaluation.steps
        rows.append(["", "Sum", f"{sum(s.transition_points for s in steps):.1f}",
                     f"{sum(s.narrative_points for s in steps):.1f}", f"{sum(s.artist_points for s in steps):.0f}",
                     f"{sum(s.duration_points for s in steps):.1f}", f"{sum(s.total for s in steps):.1f}"])
        self._table(frame, row, ["#", "Song", "Transition", "Narrative", "Artist", "Duration", "Step total"], rows,
                    widths=[34, 330, 80, 80, 60, 70, 80], emphasis_last=True); row += 1

        self._heading(frame, "How Beam Search ranks a whole set", row); row += 1
        base = sum(s.transition_points + s.artist_points + s.duration_points for s in steps)
        if context.curve:
            final = steps[-1].alignment.score
            formula = (f"Objective = transitions + artist + duration ({base:.1f})  +  {NARRATIVE_WEIGHT_PER_SONG} × "
                       f"{len(steps)} songs × final narrative alignment {final:.1f}  =  {evaluation.objective:.1f}")
        else:
            formula = f"Objective = transitions + artist + duration = {evaluation.objective:.1f}"
        self._text(frame, formula, row); row += 1
        self._text(frame, "The narrative term uses the alignment of the whole set, so every song's energy counts, "
                          "not only the newest one. (The per-song narrative column shows the partial-set alignment "
                          "each step was ranked with.)", row, size=11, color=self.colors["muted"]); row += 1

        self._heading(frame, "Overall set quality (0–100)", row); row += 1
        weights = "  +  ".join(f"{int(w * 100)}% {name}" for name, w in QUALITY_WEIGHTS.items())
        self._text(frame, f"Quality = {weights} (parts that don't apply are left out and the rest re-weighted).",
                   row, size=11, color=self.colors["muted"]); row += 1
        self._table(frame, row, ["Measure", "", "Value"],
                    [[label.strip(), "", f"{value:.1f}"] for label, value in evaluation.components() if value is not None],
                    widths=[200, 10, 90], highlight_rows={0}); row += 1
        if evaluation.repeats:
            self._text(frame, f"{evaluation.repeats} repeated artist(s) cost {evaluation.repeats * ARTIST_REPEAT_PENALTY:.0f} "
                              "objective points.", row, color=self.colors["danger"]); row += 1

    # ----- Greedy vs Beam ----------------------------------------------------------

    def _render_compare(self, frame) -> None:
        """Draw the "Greedy vs Beam" tab.

        Both sets were generated from the same inputs. Shows a written summary of
        which set scores higher and on what, a table of every measure side by side
        (plus the user's edited set, if any), and a song-by-song table with the
        positions where the two algorithms chose differently highlighted.
        """
        context = self.app.set_context
        greedy, beam = context.evaluations.get("Greedy Search"), context.evaluations.get("Beam Search")
        row = 0
        if greedy is None or beam is None:
            self._text(frame, "Comparison unavailable.", row)
            return
        self._text(frame, "Both algorithms ran with the same library, start song, size, narrative and step scoring.",
                   row, size=11, color=self.colors["muted"]); row += 1
        self._heading(frame, "Summary", row); row += 1
        self._text(frame, compare_sets("Greedy Search", greedy, "Beam Search", beam), row, size=13); row += 1

        columns = ["Measure", "", "Greedy", "Beam"]
        sets = [greedy, beam]
        if context.history:
            columns.append("Your edit")
            sets.append(context.current_eval())
        rows = []
        for index, (label, _) in enumerate(greedy.components()):
            values = [s.components()[index][1] for s in sets]
            if all(v is None for v in values):
                continue
            rows.append([label.strip(), "", *("—" if v is None else f"{v:.1f}" for v in values)])
        rows.append(["Beam objective", "", *(f"{s.objective:.1f}" for s in sets)])
        rows.append(["Songs", "", *(str(len(s.tracks)) for s in sets)])
        rows.append(["Length", "", *(fmt_time(s.total_seconds) for s in sets)])
        self._heading(frame, "Score breakdown", row); row += 1
        self._table(frame, row, columns, rows, widths=[180, 10, 100, 100, 100][:len(columns)],
                    highlight_rows={0}); row += 1

        self._heading(frame, "Song by song (differences highlighted)", row); row += 1
        length = max(len(greedy.tracks), len(beam.tracks))
        song_rows, differ = [], set()
        for i in range(length):
            g = greedy.tracks[i] if i < len(greedy.tracks) else None
            b = beam.tracks[i] if i < len(beam.tracks) else None
            g_step = greedy.steps[i] if g else None
            b_step = beam.steps[i] if b else None
            if (g.id if g else None) != (b.id if b else None):
                differ.add(i)
            song_rows.append([f"{i + 1:02d}", f"{g.display_name if g else '—'}  ({g_step.total:.0f})" if g else "—",
                              f"{b.display_name if b else '—'}  ({b_step.total:.0f})" if b else "—"])
        table = self._table(frame, row, ["#", "Greedy Search (step total)", "Beam Search (step total)"], song_rows,
                            widths=[34, 400, 400], highlight_rows=differ,
                            text_columns=frozenset({0, 1, 2})); row += 1
        self._text(frame, "Greedy takes the best step score at every slot. Beam Search may accept a lower step score "
                          "early when it leads to a better complete set (highlighted rows).", row, size=11,
                   color=self.colors["muted"])
