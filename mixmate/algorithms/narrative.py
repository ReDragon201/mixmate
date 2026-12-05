"""Energy narratives: target energy curves for a DJ set, and scoring how well a set follows one.

A narrative is a list of control points ``(progress, energy)`` where ``progress`` runs from
0.0 (first song) to 1.0 (last song) and ``energy`` is on the same 1–10 scale as
``Track.energy_10``. The target energy anywhere in the set is found by linear interpolation
between the neighbouring control points.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

MIN_ENERGY = 1.0
MAX_ENERGY = 10.0

Curve = Sequence[tuple[float, float]]

NARRATIVES: dict[str, list[tuple[float, float]]] = {
    # Ease the room in: start low and climb gently, never reaching full intensity.
    "Warm-Up": [(0.0, 3.0), (0.5, 4.5), (1.0, 6.5)],
    # Build quickly toward a high peak, then hold it there.
    "Peak-Time": [(0.0, 6.0), (0.35, 9.0), (0.9, 9.5), (1.0, 9.0)],
    # One long, steady climb from low to high.
    "Progressive Build": [(0.0, 3.0), (1.0, 9.5)],
    # Start hot and stay hot.
    "High-Energy": [(0.0, 8.0), (0.5, 9.0), (1.0, 9.0)],
    # Peak early, then wind the room down.
    "Closing Set": [(0.0, 7.0), (0.25, 9.0), (1.0, 3.5)],
}

NARRATIVE_DESCRIPTIONS: dict[str, str] = {
    "Warm-Up": "Starts low and rises gently. Leaves room for the next DJ.",
    "Peak-Time": "Builds fast to a high peak and holds it.",
    "Progressive Build": "One steady climb from low to high energy.",
    "High-Energy": "Starts hot and stays hot the whole set.",
    "Closing Set": "Peaks early, then winds the room down.",
    "Custom": "Drag the five points on the chart to shape your own curve.",
}

CUSTOM = "Custom"
NARRATIVE_NAMES: list[str] = [*NARRATIVES, CUSTOM]

# Fixed x-positions of the draggable points in a custom curve.
CUSTOM_HANDLE_POSITIONS: tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0)

# Scoring constants. Each point of average energy error costs LEVEL_PENALTY_PER_POINT
# (so being off by 1 on average gives a level score of 80, off by 5 gives 0).
LEVEL_PENALTY_PER_POINT = 20.0
LEVEL_WEIGHT = 0.8
TREND_WEIGHT = 0.2
# Target steps smaller than this count as "hold steady".
FLAT_TARGET_STEP = 0.5
# When holding steady, the set may wobble by up to this much per song.
FLAT_ALLOWED_WOBBLE = 1.0


def clamp_energy(value: float) -> float:
    """Keep an energy value inside the 1–10 scale (used when the user drags a custom curve point)."""
    return max(MIN_ENERGY, min(MAX_ENERGY, float(value)))


def custom_curve(energies: Sequence[float]) -> list[tuple[float, float]]:
    """Build a curve from one energy per custom handle position."""
    if len(energies) != len(CUSTOM_HANDLE_POSITIONS):
        raise ValueError(f"Custom curve needs {len(CUSTOM_HANDLE_POSITIONS)} energies")
    return [(position, clamp_energy(energy))
            for position, energy in zip(CUSTOM_HANDLE_POSITIONS, energies)]


def target_energy(curve: Curve, progress: float) -> float:
    """Target energy at ``progress`` (0..1) by linear interpolation between control points."""
    if not curve:
        raise ValueError("Curve needs at least one control point")
    progress = max(0.0, min(1.0, progress))
    if progress <= curve[0][0]:
        return curve[0][1]
    for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
        if progress <= x1:
            if x1 == x0:
                return y1
            return y0 + (y1 - y0) * (progress - x0) / (x1 - x0)
    return curve[-1][1]


def sample_curve(curve: Curve, positions: Iterable[float]) -> list[float]:
    """Target energy at each of several progress positions (one per song in a set)."""
    return [target_energy(curve, position) for position in positions]


def song_progress(index: int, length: int) -> float:
    """Progress of the song at ``index`` when the set is measured in songs."""
    if length <= 1:
        return 0.0
    return min(1.0, index / (length - 1))


def time_progress(start_seconds: float, duration_seconds: float, total_seconds: float) -> float:
    """Progress at a song's midpoint when the set is measured in minutes."""
    if total_seconds <= 0:
        return 0.0
    midpoint = start_seconds + max(0.0, duration_seconds) / 2.0
    return max(0.0, min(1.0, midpoint / total_seconds))


def set_progress(tracks: Sequence, target_duration_seconds: Optional[float] = None) -> list[float]:
    """Progress (0..1) of every song in a finished set, matching how the generator measured it."""
    if target_duration_seconds:
        positions = []
        elapsed = 0.0
        for track in tracks:
            duration = float(getattr(track, "duration", 0.0) or 0.0)
            positions.append(time_progress(elapsed, duration, target_duration_seconds))
            elapsed += duration
        return positions
    return [song_progress(index, len(tracks)) for index in range(len(tracks))]


def _trend_matches(previous_actual: float, actual: float,
                   previous_target: float, target: float) -> bool:
    """Does the set move the same way the narrative does between two songs?"""
    target_step = target - previous_target
    actual_step = actual - previous_actual
    if abs(target_step) < FLAT_TARGET_STEP:
        return abs(actual_step) <= FLAT_ALLOWED_WOBBLE
    if target_step > 0:
        return actual_step >= 0   # rising narrative: don't drop
    return actual_step <= 0       # falling narrative: don't climb


@dataclass(frozen=True, slots=True)
class Alignment:
    """Running alignment between a (partial) set and a target curve.

    Immutable, so a Beam Search branch can extend its parent's alignment in O(1)
    without affecting sibling branches.
    """
    error_sum: float = 0.0
    count: int = 0
    trend_hits: int = 0
    last_actual: Optional[float] = None
    last_target: Optional[float] = None

    def add(self, actual: float, target: float) -> "Alignment":
        """Return a new Alignment that also includes one more song.

        ``actual`` is the song's energy and ``target`` the narrative's energy at that
        slot. The absolute difference is added to the running error, and, from the
        second song on, we record whether the set moved in the same direction as the
        narrative (a "trend hit"). A new object is returned rather than changing this
        one, so Beam Search branches that share a parent never interfere.
        """
        hit = 0
        if self.last_actual is not None and self.last_target is not None:
            hit = int(_trend_matches(self.last_actual, actual, self.last_target, target))
        return Alignment(
            error_sum=self.error_sum + abs(actual - target),
            count=self.count + 1,
            trend_hits=self.trend_hits + hit,
            last_actual=actual,
            last_target=target,
        )

    @property
    def mean_error(self) -> float:
        """Average distance (in energy points) between the songs and the target curve so far."""
        return self.error_sum / self.count if self.count else 0.0

    @property
    def score(self) -> float:
        """0–100: 100 means every song sits exactly on the target curve."""
        if self.count == 0:
            return 100.0
        level = max(0.0, 100.0 - LEVEL_PENALTY_PER_POINT * self.mean_error)
        if self.count < 2:
            return level
        trend = 100.0 * self.trend_hits / (self.count - 1)
        return LEVEL_WEIGHT * level + TREND_WEIGHT * trend


def energy_progression_score(actual_energies: Sequence[float], targets: Sequence[float]) -> float:
    """Score (0–100) of how closely a sequence of energies follows the target energies."""
    if len(actual_energies) != len(targets):
        raise ValueError("Need one target per song")
    alignment = Alignment()
    for actual, target in zip(actual_energies, targets):
        alignment = alignment.add(float(actual), float(target))
    return alignment.score


def score_set(tracks: Sequence, curve: Curve,
              target_duration_seconds: Optional[float] = None) -> float:
    """Energy progression score for a finished set of tracks."""
    positions = set_progress(tracks, target_duration_seconds)
    energies = [float(getattr(track, "energy_10", 5) or 5) for track in tracks]
    return energy_progression_score(energies, sample_curve(curve, positions))
