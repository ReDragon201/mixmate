"""The single step-score used by both set-generation algorithms.

Every time Greedy Search or Beam Search considers adding a candidate song to a partial
set, it calls ``score_step``. The result keeps each component separately so the exact
numbers the algorithm used can be shown to the user (see mixmate.algorithms.explain).

    step total = transition points            (0–100: 50% key + 35% tempo + 15% energy step)
               + narrative points             (0.8 × energy-narrative alignment of the whole
                                               partial set after adding this song, 0–80)
               + artist points                (−35 if the artist is already in the set)
               + duration points              (0–20, minutes mode only: closeness to target length)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from mixmate.algorithms.harmony import (
    bpm_compatibility_score, energy_compatibility_score, key_compatibility_score,
)
from mixmate.algorithms.narrative import Alignment, Curve, song_progress, target_energy, time_progress
from mixmate.models.track import Track

HARMONIC_WEIGHT = 0.50
TEMPO_WEIGHT = 0.35
ENERGY_STEP_WEIGHT = 0.15
NARRATIVE_WEIGHT_PER_SONG = 0.8
ARTIST_REPEAT_PENALTY = 35.0
DURATION_MAX_POINTS = 20.0


def artist_key(track: Track) -> str:
    """Normalised artist name used to detect repeats (case and surrounding spaces ignored)."""
    artist = str(getattr(track, "artist", "") or "Unknown Artist").strip().casefold()
    return artist or "unknown artist"


def track_energy(track: Track) -> float:
    """A song's 1–10 energy as a float, treating missing energy as a neutral 5."""
    return float(getattr(track, "energy_10", 5) or 5)


def track_duration(track: Track) -> float:
    """A song's length in seconds, treating a missing duration as 0."""
    return float(getattr(track, "duration", 0.0) or 0.0)


def duration_points(total_seconds: float, target_seconds: Optional[float]) -> float:
    """Points (0–20) for how close a set's running time is to the target length.

    Only used when the set size is given in minutes. Exactly on target earns 20;
    the points fall linearly with the relative difference, reaching 0 when the
    set is off by the whole target length. Returns 0 when no target is set.
    """
    if not target_seconds or target_seconds <= 0:
        return 0.0
    difference = abs(total_seconds - target_seconds)
    return max(0.0, DURATION_MAX_POINTS - difference / max(target_seconds, 1.0) * DURATION_MAX_POINTS)


@dataclass(frozen=True, slots=True)
class StepScore:
    """How one candidate scored for one slot of the set."""
    candidate: Track
    previous: Optional[Track]
    position: int                    # 0-based slot in the set
    harmonic: Optional[float]        # 0–100, None for the opening song
    tempo: Optional[float]
    energy_step: Optional[float]
    transition_points: float         # 0–100 (0 for the opening song)
    target_energy: Optional[float]   # narrative target at this slot (None without a narrative)
    narrative_fit: Optional[float]   # alignment score of the partial set incl. this song, 0–100
    narrative_points: float
    artist_repeat: bool
    artist_points: float
    duration_points: float
    alignment: Alignment             # carried forward to the next slot

    @property
    def total(self) -> float:
        """The single number the algorithms rank candidates by: the sum of all four components."""
        return self.transition_points + self.narrative_points + self.artist_points + self.duration_points


def score_step(previous: Optional[Track], candidate: Track, *, position: int, length: int,
               elapsed_seconds: float, alignment: Alignment, artists: set[str],
               narrative_curve: Optional[Curve] = None,
               target_duration_seconds: Optional[float] = None) -> StepScore:
    """Score ``candidate`` placed at ``position`` after ``previous``.

    ``alignment`` and ``artists`` describe the partial set *before* this candidate;
    ``elapsed_seconds`` is the partial set's total duration so far.
    """
    if previous is not None:
        harmonic = key_compatibility_score(previous.camelot, candidate.camelot)
        tempo = bpm_compatibility_score(previous.bpm, candidate.bpm)
        energy_step = energy_compatibility_score(getattr(previous, "energy_10", 0), getattr(candidate, "energy_10", 0))
        transition = HARMONIC_WEIGHT * harmonic + TEMPO_WEIGHT * tempo + ENERGY_STEP_WEIGHT * energy_step
    else:
        harmonic = tempo = energy_step = None
        transition = 0.0

    target = fit = None
    narrative = 0.0
    new_alignment = alignment
    if narrative_curve:
        if target_duration_seconds:
            progress = time_progress(elapsed_seconds, track_duration(candidate), target_duration_seconds)
        else:
            progress = song_progress(position, length)
        target = target_energy(narrative_curve, progress)
        new_alignment = alignment.add(track_energy(candidate), target)
        fit = new_alignment.score
        narrative = NARRATIVE_WEIGHT_PER_SONG * fit

    repeat = artist_key(candidate) in artists
    return StepScore(
        candidate=candidate, previous=previous, position=position,
        harmonic=harmonic, tempo=tempo, energy_step=energy_step,
        transition_points=round(transition, 2),
        target_energy=target, narrative_fit=fit, narrative_points=round(narrative, 2),
        artist_repeat=repeat, artist_points=-ARTIST_REPEAT_PENALTY if repeat else 0.0,
        duration_points=round(duration_points(elapsed_seconds + track_duration(candidate), target_duration_seconds), 2),
        alignment=new_alignment,
    )


def walk(tracks: list[Track], *, length: Optional[int] = None, narrative_curve: Optional[Curve] = None,
         target_duration_seconds: Optional[float] = None) -> list[StepScore]:
    """Score every slot of an existing set in order, exactly as the generators would."""
    length = length or len(tracks)
    steps: list[StepScore] = []
    alignment = Alignment()
    artists: set[str] = set()
    elapsed = 0.0
    previous = None
    for position, track in enumerate(tracks):
        step = score_step(previous, track, position=position, length=length, elapsed_seconds=elapsed,
                          alignment=alignment, artists=artists, narrative_curve=narrative_curve,
                          target_duration_seconds=target_duration_seconds)
        steps.append(step)
        alignment = step.alignment
        artists = artists | {artist_key(track)}
        elapsed += track_duration(track)
        previous = track
    return steps
