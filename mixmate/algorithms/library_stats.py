"""Whole-library statistics and plain-language insights for the Music Intelligence Dashboard.

Everything here is pure computation over ``Track`` objects (the rows stored in SQLite),
so it can be tested without a window. Songs that have not been analysed yet (BPM 0,
unknown key) are counted in the totals but left out of the averages and charts that
need the missing value, and the dashboard says how many were left out.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from math import ceil, floor
from statistics import mean, median
from typing import Optional

from mixmate.models.track import Track

CAMELOT_PATTERN = re.compile(r"^(1[0-2]|[1-9])([AB])$")
CAMELOT_CODES = [f"{number}{letter}" for letter in "AB" for number in range(1, 13)]
BPM_BIN_WIDTH = 5
DOMINANT_WINDOW = 10           # width of the "dominant BPM range" window
ENERGY_BANDS = {"Low (1–3)": (1, 3), "Mid (4–6)": (4, 6), "High (7–10)": (7, 10)}
OUTLIER_IQR = 1.5              # Tukey fences
MIN_SONGS_FOR_OUTLIERS = 6


# ----- Validity of each value -------------------------------------------------

def has_bpm(track: Track) -> bool:
    """True when the song has a usable BPM (unanalysed songs are stored with BPM 0)."""
    return (track.bpm or 0) > 0


def has_energy(track: Track) -> bool:
    """True when the song has been analysed and has an energy level between 1 and 10."""
    return bool(track.analyzed) and 1 <= int(track.energy_10 or 0) <= 10


def camelot_of(track: Track) -> Optional[str]:
    """The song's Camelot code (e.g. "8A") in canonical form, or None if it is missing or malformed."""
    code = str(track.camelot or "").strip().upper()
    return code if CAMELOT_PATTERN.match(code) else None


# ----- Filtering ----------------------------------------------------------------

@dataclass(frozen=True)
class LibraryFilter:
    """The dashboard's filters. Each field is None when that filter is off.

    The BPM range is half-open (min ≤ BPM < max) so neighbouring ranges such as
    120–125 and 125–130 never count the same song twice. Frozen, so a filter can
    be compared and replaced safely.
    """
    bpm_min: Optional[float] = None
    bpm_max: Optional[float] = None
    energy_band: Optional[str] = None      # a key of ENERGY_BANDS
    camelot: Optional[str] = None

    @property
    def active(self) -> bool:
        """True if at least one filter is set."""
        return any(v is not None for v in (self.bpm_min, self.bpm_max, self.energy_band, self.camelot))

    def matches(self, track: Track) -> bool:
        """Does this song pass every active filter?

        A song without the measured value (e.g. no BPM yet) never matches a filter on
        that value, since we can't tell whether it belongs in the range.
        """
        if self.bpm_min is not None or self.bpm_max is not None:
            if not has_bpm(track):
                return False
            if self.bpm_min is not None and track.bpm < self.bpm_min:
                return False
            if self.bpm_max is not None and track.bpm >= self.bpm_max:   # half-open: 120–130 excludes 130
                return False
        if self.energy_band is not None:
            low, high = ENERGY_BANDS[self.energy_band]
            if not has_energy(track) or not low <= track.energy_10 <= high:
                return False
        if self.camelot is not None and camelot_of(track) != self.camelot:
            return False
        return True

    def describe(self) -> str:
        """Short human-readable text for the active filters, e.g. "120–130 BPM, key 8A"."""
        parts = []
        if self.bpm_min is not None and self.bpm_max is not None:
            parts.append(f"{self.bpm_min:g}–{self.bpm_max:g} BPM")
        elif self.bpm_min is not None:
            parts.append(f"≥ {self.bpm_min:g} BPM")
        elif self.bpm_max is not None:
            parts.append(f"< {self.bpm_max:g} BPM")
        if self.energy_band:
            parts.append(f"{self.energy_band.split()[0].lower()} energy")
        if self.camelot:
            parts.append(f"key {self.camelot}")
        return ", ".join(parts) or "whole library"


def apply_filter(tracks: list[Track], library_filter: Optional[LibraryFilter]) -> list[Track]:
    """The songs that pass ``library_filter`` (all songs when no filter is active)."""
    if library_filter is None or not library_filter.active:
        return list(tracks)
    return [t for t in tracks if library_filter.matches(t)]


# ----- Statistics ---------------------------------------------------------------

@dataclass(frozen=True)
class Outlier:
    """A song whose BPM or energy is far from the rest of the library, and why it was flagged."""
    track: Track
    measure: str          # "BPM" or "Energy"
    direction: str        # "high" or "low"
    value: float
    reason: str


@dataclass
class LibraryStats:
    """Every number the dashboard shows for a set of songs, computed once by compute_stats.

    bpm_values and energy_values only contain songs that have that value; the
    ``missing_*`` properties report how many songs were left out of each.
    """
    tracks: list[Track]
    total_songs: int = 0
    total_duration: float = 0.0
    analyzed_songs: int = 0
    bpm_values: list[float] = field(default_factory=list)
    energy_values: list[int] = field(default_factory=list)
    average_bpm: Optional[float] = None
    median_bpm: Optional[float] = None
    average_energy: Optional[float] = None
    bpm_bins: list[tuple[float, float, int]] = field(default_factory=list)   # (low, high, count)
    energy_counts: dict[int, int] = field(default_factory=dict)              # 1..10 -> count
    camelot_counts: dict[str, int] = field(default_factory=dict)             # all 24 codes
    dominant_bpm: Optional[tuple[float, float, int]] = None                 # (low, high, count)
    outliers: list[Outlier] = field(default_factory=list)

    @property
    def missing_bpm(self) -> int:
        """How many songs have no BPM yet."""
        return self.total_songs - len(self.bpm_values)

    @property
    def missing_energy(self) -> int:
        """How many songs have no energy level yet."""
        return self.total_songs - len(self.energy_values)

    @property
    def missing_key(self) -> int:
        """How many songs have no recognisable Camelot key."""
        return self.total_songs - sum(self.camelot_counts.values())

    @property
    def empty(self) -> bool:
        """True when there are no songs at all."""
        return self.total_songs == 0


def bpm_histogram(values: list[float], width: int = BPM_BIN_WIDTH) -> list[tuple[float, float, int]]:
    """Group BPM values into fixed-width bins for the histogram: a list of (low, high, count).

    Bins start at a multiple of ``width`` (e.g. 120, 125, 130 for width 5), and a
    value exactly on a boundary goes in the higher bin, so every song is counted once.
    """
    if not values:
        return []
    start = floor(min(values) / width) * width
    stop = max(start + width, ceil((max(values) + 1e-9) / width) * width)
    bins = []
    low = start
    while low < stop:
        high = low + width
        # The last bin is closed so the maximum value is always counted.
        count = sum(1 for v in values if low <= v < high or (high >= stop and v == high))
        bins.append((float(low), float(high), count))
        low = high
    return bins


def dominant_range(values: list[float], width: float = DOMINANT_WINDOW) -> Optional[tuple[float, float, int]]:
    """The ``width``-BPM window that holds the most songs. Windows start at a song's
    (whole) BPM, so the range shown always begins where real songs are."""
    if not values:
        return None
    best = None
    for start in sorted({int(floor(v)) for v in values}):
        count = sum(1 for v in values if start <= v < start + width)
        if best is None or count > best[2]:
            best = (float(start), float(start + width), count)
    return best


def _quartiles(values: list[float]) -> tuple[float, float]:
    """First and third quartiles (Q1, Q3) using the median-of-halves method.

    The middle value is left out of both halves when the count is odd.
    """
    ordered = sorted(values)
    half = len(ordered) // 2
    lower, upper = ordered[:half], ordered[half + (len(ordered) % 2):]
    return median(lower), median(upper)


def find_outliers(tracks: list[Track]) -> list[Outlier]:
    """Songs outside the Tukey fences (1.5 × IQR beyond the quartiles) for BPM or energy."""
    found: list[Outlier] = []
    measures = (
        ("BPM", [t for t in tracks if has_bpm(t)], lambda t: float(t.bpm), "BPM"),
        ("Energy", [t for t in tracks if has_energy(t)], lambda t: float(t.energy_10), "/10"),
    )
    for name, valid, value_of, unit in measures:
        if len(valid) < MIN_SONGS_FOR_OUTLIERS:
            continue
        q1, q3 = _quartiles([value_of(t) for t in valid])
        spread = max(q3 - q1, 1.0)          # a tight library still needs a sensible fence
        low_fence, high_fence = q1 - OUTLIER_IQR * spread, q3 + OUTLIER_IQR * spread
        typical = f"{q1:g}–{q3:g}{' ' if unit == 'BPM' else ''}{unit}"
        for track in valid:
            value = value_of(track)
            if value > high_fence or value < low_fence:
                direction = "high" if value > high_fence else "low"
                shown = f"{value:.0f} BPM" if name == "BPM" else f"energy {value:.0f}/10"
                found.append(Outlier(track, name, direction, value,
                                     f"{shown} — most of the library is {typical}"))
    found.sort(key=lambda o: (o.measure, -abs(o.value)))
    return found


def compute_stats(tracks: list[Track]) -> LibraryStats:
    """Compute all dashboard statistics for a list of songs in one pass over the data.

    Totals count every song; averages, histograms and outliers only use the songs
    that actually have each value, so unanalysed songs don't drag averages to 0.
    """
    stats = LibraryStats(tracks=list(tracks))
    stats.total_songs = len(tracks)
    stats.total_duration = sum(max(0.0, float(t.duration or 0)) for t in tracks)
    stats.analyzed_songs = sum(1 for t in tracks if t.analyzed)
    stats.bpm_values = [float(t.bpm) for t in tracks if has_bpm(t)]
    stats.energy_values = [int(t.energy_10) for t in tracks if has_energy(t)]
    if stats.bpm_values:
        stats.average_bpm = mean(stats.bpm_values)
        stats.median_bpm = median(stats.bpm_values)
    if stats.energy_values:
        stats.average_energy = mean(stats.energy_values)
    stats.bpm_bins = bpm_histogram(stats.bpm_values)
    stats.energy_counts = {level: 0 for level in range(1, 11)}
    for value in stats.energy_values:
        stats.energy_counts[value] += 1
    stats.camelot_counts = {code: 0 for code in CAMELOT_CODES}
    for track in tracks:
        code = camelot_of(track)
        if code:
            stats.camelot_counts[code] += 1
    stats.dominant_bpm = dominant_range(stats.bpm_values)
    stats.outliers = find_outliers(tracks)
    return stats


# ----- Insights -----------------------------------------------------------------

def neighbours(code: str) -> set[str]:
    """Camelot codes that mix harmonically with ``code`` (same, ±1, relative major/minor)."""
    match = CAMELOT_PATTERN.match(code)
    if not match:
        return set()
    number, letter = int(match.group(1)), match.group(2)
    other = "B" if letter == "A" else "A"
    return {code, f"{number % 12 + 1}{letter}", f"{(number - 2) % 12 + 1}{letter}", f"{number}{other}"}


def _pct(part: int, whole: int) -> str:
    """``part`` as a whole-number percentage of ``whole`` (safe when whole is 0)."""
    return f"{round(100 * part / whole)}%" if whole else "0%"


def _songs(n: int) -> str:
    """Return "1 song" or "N songs", with the plural handled."""
    return f"{n} song" if n == 1 else f"{n} songs"


def format_hours(seconds: float) -> str:
    """Format seconds as "2 h 05 min", or just "45 min" when under an hour."""
    minutes = int(round(seconds / 60))
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


def insights(stats: LibraryStats) -> list[tuple[str, str]]:
    """Readable findings, each (heading, sentence), computed from the actual numbers."""
    if stats.empty:
        return [("No songs yet", "Import music in the Music Library and the dashboard will describe your collection.")]
    found: list[tuple[str, str]] = []
    n = stats.total_songs

    # Tempo
    if stats.bpm_values:
        low, high, count = stats.dominant_bpm
        spread = max(stats.bpm_values) - min(stats.bpm_values)
        text = (f"{_pct(count, len(stats.bpm_values))} of your analysed songs ({_songs(count)}) sit between "
                f"{low:.0f} and {high:.0f} BPM. The median is {stats.median_bpm:.0f} BPM")
        if spread <= 12:
            text += f", and the whole library spans only {spread:.0f} BPM, so almost any two songs can be beatmatched."
        elif count / len(stats.bpm_values) >= 0.6:
            text += ", so most blends need little pitch adjustment."
        else:
            text += (f"; the library spans {min(stats.bpm_values):.0f}–{max(stats.bpm_values):.0f} BPM, "
                     "so plan tempo changes between clusters.")
        found.append(("Dominant tempo", text))

    # Keys
    keyed = sum(stats.camelot_counts.values())
    if keyed:
        ranked = sorted(((c, k) for k, c in stats.camelot_counts.items() if c), key=lambda x: (-x[0], CAMELOT_CODES.index(x[1])))
        top = ", ".join(f"{k} ({c})" for c, k in ranked[:3])
        top_key = ranked[0][1]
        compatible = sum(stats.camelot_counts[k] for k in neighbours(top_key))
        minor = sum(c for k, c in stats.camelot_counts.items() if k.endswith("A"))
        found.append(("Most common keys",
                      f"{top}. {_pct(compatible, keyed)} of keyed songs mix harmonically with {top_key} "
                      f"(same key, ±1 on the wheel, or its relative {'major' if top_key.endswith('A') else 'minor'}). "
                      f"{_pct(minor, keyed)} are minor keys."))
        empty = [k for k in CAMELOT_CODES if not stats.camelot_counts[k]]
        if empty and keyed >= 8:
            shown = ", ".join(empty[:8]) + ("…" if len(empty) > 8 else "")
            found.append(("Key gaps", f"No songs in {len(empty)} of the 24 Camelot keys ({shown}). "
                                      "Sets that wander into these keys will need energy or tempo changes instead."))

    # Energy
    if stats.energy_values:
        bands = {name: sum(1 for v in stats.energy_values if lo <= v <= hi) for name, (lo, hi) in ENERGY_BANDS.items()}
        total = len(stats.energy_values)
        biggest = max(bands, key=bands.get)
        text = (f"Average energy is {stats.average_energy:.1f}/10. Low {_pct(bands['Low (1–3)'], total)}, "
                f"mid {_pct(bands['Mid (4–6)'], total)}, high {_pct(bands['High (7–10)'], total)} — "
                f"the collection leans {biggest.split()[0].lower()}-energy.")
        found.append(("Energy profile", text))
        high = bands["High (7–10)"]
        low = bands["Low (1–3)"]
        if high < 5:
            found.append(("Set planning", f"Only {_songs(high)} at energy 7 or above, so Peak-Time and High-Energy "
                                          "narratives will struggle to hold their target. Warm-Up and Closing sets suit this library."))
        elif low < 3:
            found.append(("Set planning", f"Only {_songs(low)} at energy 3 or below, so Warm-Up sets will open "
                                          "hotter than their target. Peak-Time and High-Energy sets suit this library."))
        else:
            found.append(("Set planning", "You have songs across the whole energy range, so every set narrative "
                                          "(Warm-Up through Closing) has material to follow its curve."))

    # Outliers
    if stats.outliers:
        names = "; ".join(f"{o.track.display_name} ({o.reason.split(' — ')[0]})" for o in stats.outliers[:3])
        more = f" and {len(stats.outliers) - 3} more" if len(stats.outliers) > 3 else ""
        found.append(("Unusual songs", f"{names}{more} — far from the rest of the library, so they are hard to "
                                       "mix into the middle of a set."))

    # Data quality
    missing = max(stats.missing_bpm, stats.missing_energy, stats.missing_key)
    if missing:
        verbs = ("lacks", "is") if missing == 1 else ("lack", "are")
        found.append(("Incomplete analysis", f"{missing} of {n} songs {verbs[0]} BPM, key or energy data and {verbs[1]} "
                                             "left out of the matching charts. Run Analyze in the Music Library to include them."))
    return found
