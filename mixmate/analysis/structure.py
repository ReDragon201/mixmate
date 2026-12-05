"""Predicted song structure: intros, outros, breakdowns, build-ups, drops, high-energy parts.

Everything here is an *estimate* made from the audio signal, not ground truth. The
approach, in three steps:

1. Beat grid. librosa's beat tracker gives beat times; bars are assumed to be four
   beats (4/4), and the bar phase (which beat is "1") is chosen as the one where the
   bass hits hardest. Phrases are 8 bars (32 beats), the standard unit DJs mix on.

2. Boundaries. For every bar we measure loudness (RMS), bass level, brightness
   (spectral centroid), rhythmic activity (onset strength) and harmony (chroma).
   A boundary is likely where the bars before a point sound different from the bars
   after it. That is measured two ways and combined into a "novelty" curve:
   a checkerboard kernel over the bar-to-bar similarity matrix (Foote's method,
   catches changes in timbre/harmony) and a jump in loudness/bass (catches drops and
   breakdowns). Peaks of the curve become section boundaries, snapped to 4-bar lines.

3. Labels. Each section is labelled by simple, explainable rules on its loudness and
   bass *relative to the rest of the same song*, its energy trend, and its position.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Optional

import numpy as np

# Bump when the algorithm or the stored format changes; cached results with an older
# version are re-analyzed automatically.
STRUCTURE_VERSION = 3   # 3: kick-aligned bar grid, per-run bar phase, outro/drop/build-up rule fixes

BEATS_PER_BAR = 4
BEATLESS_LEVEL = 0.25      # beats with less than this share of the song's typical bass hit count as beatless
BEAT_GAP_TOLERANCE = 0.2   # a beat gap this far from the typical one means the tracker slipped
OFFBEAT_RATIO = 1.5     # half-beat points need this much more bass than the beats to be the real beats
BARS_PER_PHRASE = 8
MIN_SECTION_BARS = 4
ENVELOPE_POINTS = 400

SECTION_LABELS = ("Intro", "Groove", "Build-up", "Drop", "High Energy", "Breakdown", "Outro")


@dataclass(slots=True)
class Section:
    """One predicted part of a song (e.g. a 16-bar Drop), with its time span and measurements.

    ``energy`` and ``bass`` are relative to the rest of the same song (0 = its
    quietest parts, 1 = its loudest), so a quiet ambient track and a loud club
    track can both have a "High Energy" section. ``confidence`` says how clearly
    the rules and boundary strength supported the label.
    """
    start: float          # seconds
    end: float            # seconds
    label: str            # one of SECTION_LABELS (predicted)
    energy: float         # 0..1, loudness relative to the rest of this song
    bass: float           # 0..1, bass level relative to the rest of this song
    confidence: float     # 0..1, how clearly the rules and boundaries support the label
    start_bar: int = 0
    bars: int = 0

    @property
    def duration(self) -> float:
        """Length of the section in seconds."""
        return self.end - self.start


@dataclass(slots=True)
class StructureAnalysis:
    """The full structure prediction for one song, as cached in the database.

    Holds the beat, bar and 8-bar phrase grid, a downsampled loudness envelope for
    drawing, and the labelled sections. When ``available`` is False, ``error``
    explains why (missing file, silence, too short...) and the other fields are empty.
    """
    available: bool
    duration: float = 0.0
    bpm: float = 0.0
    beat_times: list[float] = field(default_factory=list)
    bar_times: list[float] = field(default_factory=list)       # downbeat of every bar
    phrase_times: list[float] = field(default_factory=list)    # downbeat of every 8-bar phrase
    envelope: list[float] = field(default_factory=list)        # loudness 0..1, ENVELOPE_POINTS long
    sections: list[Section] = field(default_factory=list)
    error: str = ""
    version: int = STRUCTURE_VERSION

    # ----- Convenience queries used by the transition planner and the UI -----

    def bar_duration(self) -> float:
        """Typical length of one bar in seconds (median gap between bar starts, or computed from the BPM)."""
        if len(self.bar_times) >= 2:
            return float(np.median(np.diff(self.bar_times)))
        return BEATS_PER_BAR * 60.0 / self.bpm if self.bpm > 0 else 2.0

    def first(self, label: str, after: float = 0.0) -> Optional[Section]:
        """The first section with ``label`` that starts at or after ``after`` seconds, or None."""
        return next((s for s in self.sections if s.label == label and s.start >= after), None)

    def last(self, label: str, after: float = 0.0) -> Optional[Section]:
        """The last section with ``label`` that starts at or after ``after`` seconds, or None."""
        matches = [s for s in self.sections if s.label == label and s.start >= after]
        return matches[-1] if matches else None

    def nearest_phrase(self, time: float, *, not_after: Optional[float] = None) -> float:
        """The phrase start (8-bar line) closest to ``time``.

        ``not_after`` restricts the answer to phrase starts at or before that time,
        used so a mix never starts later than the section it is meant to use.
        Falls back to ``time`` itself when there is no phrase grid.
        """
        candidates = [t for t in self.phrase_times if not_after is None or t <= not_after]
        if not candidates:
            return max(0.0, min(time, not_after if not_after is not None else time))
        return min(candidates, key=lambda t: abs(t - time))

    # ----- Serialisation for the database cache -----

    def to_json(self) -> str:
        """Serialise the analysis to compact JSON for the database cache."""
        return json.dumps(asdict(self), separators=(",", ":"))

    @classmethod
    def from_json(cls, text: str) -> "StructureAnalysis":
        """Rebuild an analysis from the cached JSON (sections become Section objects again)."""
        data = json.loads(text)
        data["sections"] = [Section(**section) for section in data.get("sections", [])]
        return cls(**data)


def unavailable(reason: str) -> StructureAnalysis:
    """An analysis that failed, carrying the reason to show in the interface."""
    return StructureAnalysis(available=False, error=reason)


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

def analyze_file(path: str, max_seconds: float = 900.0) -> StructureAnalysis:
    """Analyze an audio file. Never raises: failures come back as available=False."""
    if not path or not os.path.isfile(path):
        return unavailable("Audio file not found")
    if not os.access(path, os.R_OK):
        return unavailable("Audio file is not readable")
    try:
        import librosa

        y, sr = librosa.load(path, sr=22050, mono=True, duration=max_seconds)
    except Exception as error:  # decoding errors, unsupported codecs, ...
        return unavailable(f"Could not decode audio ({type(error).__name__})")
    return analyze_signal(y, sr)


def analyze_signal(y: np.ndarray, sr: int) -> StructureAnalysis:
    """Analyse audio that is already loaded (used by analyze_file and by the tests' synthetic songs).

    Wraps the real work so any unexpected error becomes an "unavailable"
    result instead of crashing the background worker.
    """
    try:
        return _analyze(np.asarray(y, dtype=np.float32), sr)
    except Exception as error:
        return unavailable(f"Structure analysis failed ({type(error).__name__}: {error})")


# ---------------------------------------------------------------------------
# Implementation
# ---------------------------------------------------------------------------

HOP = 512


def _analyze(y: np.ndarray, sr: int) -> StructureAnalysis:
    """The structure-analysis pipeline described at the top of this module.

    1. Frame features: loudness (RMS), bass level (< 150 Hz), brightness
       (spectral centroid), rhythmic activity (onset strength) and harmony (chroma).
    2. Beat grid: beat tracking, then the bar phase is the beat position where
       bass hits are strongest; bars are 4 beats and phrases 8 bars. With too few
       beats, a fixed 120 BPM grid is used so the timeline can still be drawn.
    3. Features are averaged per bar and loudness/bass are made relative to the song.
    4. Novelty: 55% Foote checkerboard novelty (timbre/harmony changes) plus 45%
       loudness/bass jumps; peaks become section boundaries.
    5. Each section gets its average energy, bass and trend (slope) and is labelled
       by label_sections; neighbouring sections with the same label are merged.
    6. A 400-point loudness envelope is stored for drawing the timeline.
    """
    import librosa

    duration = float(len(y) / sr)
    if duration < 20.0:
        return unavailable("Song is too short to estimate structure")
    if float(np.max(np.abs(y))) < 1e-4:
        return unavailable("Audio is silent")

    # --- Frame-level features ---------------------------------------------
    stft = np.abs(librosa.stft(y, n_fft=2048, hop_length=HOP))
    power = stft ** 2
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    rms = librosa.feature.rms(S=stft, frame_length=2048, hop_length=HOP)[0]
    bass = np.sqrt(power[freqs < 150].sum(axis=0) / max(1, int((freqs < 150).sum())))
    centroid = librosa.feature.spectral_centroid(S=stft, sr=sr)[0]
    # Onset strength on a mel spectrogram (librosa's standard). On the linear STFT most bins
    # are above 2 kHz, so hi-hats dominate and the beat tracker locks onto the off-beats.
    onset = librosa.onset.onset_strength(y=y, sr=sr, hop_length=HOP)
    chroma = librosa.feature.chroma_stft(S=power, sr=sr)
    frame_count = rms.shape[0]

    # --- Beat grid ----------------------------------------------------------
    tempo, beat_frames = librosa.beat.beat_track(onset_envelope=onset, sr=sr, hop_length=HOP, trim=False)
    bpm = float(np.asarray(tempo).reshape(-1)[0]) if np.size(tempo) else 0.0
    beat_frames = _fix_offbeat_lock(np.asarray(beat_frames, dtype=int), bass, frame_count)
    if beat_frames.size >= 8:
        # The tracker's tempo is rounded to whole frames (126 BPM can come out as 123);
        # the average spacing of the beats it placed is far more precise.
        average_beat_frames = (beat_frames[-1] - beat_frames[0]) / (beat_frames.size - 1)
        bpm = 60.0 * sr / HOP / float(average_beat_frames)
    if beat_frames.size < BEATS_PER_BAR * MIN_SECTION_BARS * 2 or bpm <= 0:
        # Not enough of a beat to build bars: fall back to a fixed 120 BPM grid so the
        # timeline can still show loudness; sections will be coarse.
        bpm = bpm if bpm > 0 else 120.0
        step = 60.0 / bpm * sr / HOP
        beat_frames = np.arange(0, frame_count, step).astype(int)

    downbeats = _downbeats(beat_frames, bass, rms, chroma, frame_count)
    bar_step = (BEATS_PER_BAR * float(np.median(np.diff(beat_frames))) if beat_frames.size > 1
                else BEATS_PER_BAR * 60 / bpm * sr / HOP)
    bar_frames = _regular_bar_grid(downbeats, bar_step, frame_count)
    if bar_frames.size < MIN_SECTION_BARS * 2:
        return unavailable("Not enough bars detected")

    frames_to_time = lambda frames: librosa.frames_to_time(frames, sr=sr, hop_length=HOP)
    beat_times = frames_to_time(beat_frames)
    bar_times = frames_to_time(bar_frames)

    # --- Bar-level features -------------------------------------------------
    edges = list(bar_frames) + [frame_count]

    def per_bar(values: np.ndarray) -> np.ndarray:
        """Average a frame-level feature over each bar (frames from one bar start to the next)."""
        return np.array([float(np.mean(values[..., a:max(a + 1, b)])) for a, b in zip(edges[:-1], edges[1:])])

    rms_db = 20 * np.log10(np.maximum(rms, 1e-6))
    bass_db = 20 * np.log10(np.maximum(bass, 1e-6))
    bar_rms = per_bar(rms_db)
    bar_bass = per_bar(bass_db)
    bar_centroid = per_bar(centroid)
    bar_onset = per_bar(onset)
    bar_chroma = np.stack([np.mean(chroma[:, a:max(a + 1, b)], axis=1) for a, b in zip(edges[:-1], edges[1:])], axis=1)
    n_bars = bar_rms.size

    energy_rel = _relative(bar_rms)
    bass_rel = _relative(bar_bass)

    # --- Novelty and boundaries --------------------------------------------
    def zscore(row: np.ndarray) -> np.ndarray:
        """Standardise a feature row (mean 0, standard deviation 1) so all features weigh equally."""
        return (row - row.mean()) / (row.std() + 1e-9)

    timbre = np.vstack([zscore(bar_rms), zscore(bar_bass), zscore(bar_centroid), zscore(bar_onset),
                        *(zscore(row) * 0.5 for row in bar_chroma)])
    foote = _checkerboard_novelty(timbre, half_width=4)
    jump = _energy_jump(0.6 * energy_rel + 0.4 * bass_rel, half_width=2)
    novelty = 0.55 * _normalize(foote) + 0.45 * _normalize(jump)

    boundaries = _pick_boundaries(novelty, n_bars)
    bounds = [0, *boundaries, n_bars]

    # --- Sections and labels -----------------------------------------------
    raw = []
    for start_bar, end_bar in zip(bounds[:-1], bounds[1:]):
        segment = slice(start_bar, end_bar)
        energy = float(np.mean(energy_rel[segment]))
        bass_level = float(np.mean(bass_rel[segment]))
        values = energy_rel[segment]
        slope = float(np.polyfit(np.arange(values.size), values, 1)[0] * values.size) if values.size >= 3 else 0.0
        # Boundaries may have been snapped a bar away from the novelty peak, so use the
        # strongest novelty within a bar of the boundary.
        strength = (float(np.max(novelty[max(0, start_bar - 1):min(n_bars, start_bar + 2)]))
                    if 0 < start_bar < n_bars else 1.0)
        raw.append(dict(start_bar=start_bar, end_bar=end_bar, energy=energy, bass=bass_level,
                        slope=slope, strength=strength))

    labels = label_sections(raw)
    track_end = duration
    sections: list[Section] = []
    for info, (label, confidence) in zip(raw, labels):
        start = 0.0 if info["start_bar"] == 0 else float(bar_times[info["start_bar"]])
        end = track_end if info["end_bar"] >= n_bars else float(bar_times[info["end_bar"]])
        sections.append(Section(start=round(start, 3), end=round(end, 3), label=label,
                                energy=round(info["energy"], 3), bass=round(info["bass"], 3),
                                confidence=round(confidence, 2), start_bar=int(info["start_bar"]),
                                bars=int(info["end_bar"] - info["start_bar"])))

    sections = merge_adjacent(sections)

    # --- Envelope for drawing ----------------------------------------------
    envelope_db = np.interp(np.linspace(0, frame_count - 1, ENVELOPE_POINTS), np.arange(frame_count), rms_db)
    envelope = _relative(envelope_db, low_pct=5, high_pct=99)

    return StructureAnalysis(
        available=True,
        duration=round(duration, 3),
        bpm=round(bpm, 2),
        beat_times=[round(float(t), 3) for t in beat_times],
        bar_times=[round(float(t), 3) for t in bar_times],
        phrase_times=[round(float(t), 3) for t in bar_times[::BARS_PER_PHRASE]],
        envelope=[round(float(v), 3) for v in envelope],
        sections=sections,
    )


def _fix_offbeat_lock(beat_frames: np.ndarray, bass: np.ndarray, frame_count: int) -> np.ndarray:
    """Move the beats by half a beat if the tracker locked onto the off-beats.

    House and techno put open hi-hats between the kicks; the beat tracker sometimes
    follows those, so every "beat" sits half a beat late. The kick and bass land on
    the real beats, so compare bass hits *on* the tracked beats with bass hits
    *halfway between* them; if the halfway points clearly win, use them instead.
    Music without a steady kick shows no clear winner and is left alone.
    """
    if beat_frames.size < 8:
        return beat_frames
    bass_onset = np.maximum(0.0, np.diff(bass, prepend=bass[0]))

    def strength(frames: np.ndarray) -> float:
        """Mean bass hit at these frames, allowing one frame of timing slack either side."""
        frames = np.clip(frames, 1, frame_count - 2)
        return float(np.mean(np.maximum.reduce([bass_onset[frames - 1], bass_onset[frames], bass_onset[frames + 1]])))

    midpoints = np.round((beat_frames[:-1] + beat_frames[1:]) / 2).astype(int)
    if strength(midpoints) > OFFBEAT_RATIO * strength(beat_frames):
        return midpoints
    return beat_frames


def _downbeats(beat_frames: np.ndarray, bass: np.ndarray, rms: np.ndarray, chroma: np.ndarray,
               frame_count: int) -> np.ndarray:
    """The first beat of every bar, with beat 1 chosen separately for each steady run of beats.

    Where the music loses its pulse (a breakdown with no kick or bass, a tempo
    change) the beat tracker is guessing, and it often drifts by a beat before the
    kick returns. With a single beat-1 choice for the whole song, every bar after
    that point would start on the wrong beat. So the beats are split into runs,
    leaving out beatless stretches (two bars or more with almost no bass hits) and
    breaking at sudden jumps in beat spacing, and each run picks its own beat 1.
    Beatless stretches and runs too short to judge are left to the bar-grid filler.
    """
    if beat_frames.size < BEATS_PER_BAR * 2:
        return beat_frames[::BEATS_PER_BAR]
    cues = _beat_cues(beat_frames, bass, rms, chroma, frame_count)
    hits = cues[2]
    intervals = np.diff(beat_frames)
    typical = float(np.median(intervals))
    reference = float(np.median(hits[hits > 0])) if np.any(hits > 0) else 0.0
    weak = hits < BEATLESS_LEVEL * reference

    usable = np.ones(beat_frames.size, dtype=bool)
    weak_start = None
    for index, is_weak in enumerate([*weak, False]):      # mark stretches of >= 2 bars of weak beats
        if is_weak and weak_start is None:
            weak_start = index
        elif not is_weak and weak_start is not None:
            if index - weak_start >= BEATS_PER_BAR * 2:
                usable[weak_start:index] = False
            weak_start = None
    jump_after = np.abs(intervals - typical) > BEAT_GAP_TOLERANCE * typical

    runs: list[tuple[int, int]] = []          # [start, end) beat indices
    run_start = None
    for index in range(beat_frames.size + 1):
        ends_here = index == beat_frames.size or not usable[index]
        if run_start is None and not ends_here:
            run_start = index
        if run_start is not None and (ends_here or (index > run_start and jump_after[index - 1])):
            runs.append((run_start, index))
            run_start = None if ends_here else index

    downbeats: list[int] = []
    for start, end in runs:
        if end - start < BEATS_PER_BAR * 2:
            continue
        phase = _bar_phase(cues, start, end)
        downbeats.extend(int(frame) for frame in beat_frames[start + phase:end:BEATS_PER_BAR])
    if not downbeats:   # no steady run long enough: one beat 1 for the whole song
        phase = _bar_phase(cues, 0, beat_frames.size)
        return beat_frames[phase::BEATS_PER_BAR]
    return np.asarray(downbeats, dtype=int)


def _beat_cues(beat_frames: np.ndarray, bass: np.ndarray, rms: np.ndarray, chroma: np.ndarray,
               frame_count: int) -> np.ndarray:
    """Per-beat evidence that a bar starts there: [loudness change, chord change, bass hit].

    The changes are measured against the previous beat of the whole song, so the
    beat where a section starts keeps its evidence even when it opens a run.
    """
    edges = list(np.clip(beat_frames, 0, frame_count - 1)) + [frame_count]
    spans = [(a, max(a + 1, b)) for a, b in zip(edges[:-1], edges[1:])]
    beat_level = np.array([np.mean(20 * np.log10(np.maximum(rms[a:b], 1e-6))) for a, b in spans])
    beat_chroma = np.stack([np.mean(chroma[:, a:b], axis=1) for a, b in spans], axis=1)
    unit = beat_chroma / (np.linalg.norm(beat_chroma, axis=0) + 1e-9)

    level_change = np.abs(np.diff(beat_level, prepend=beat_level[0]))
    chroma_change = 1.0 - np.sum(unit * np.roll(unit, 1, axis=1), axis=0)
    chroma_change[0] = 0.0
    bass_onset = np.maximum(0.0, np.diff(bass, prepend=bass[0]))
    frames = np.clip(beat_frames, 1, frame_count - 2)
    hits = np.maximum.reduce([bass_onset[frames - 1], bass_onset[frames], bass_onset[frames + 1]])
    return np.vstack([level_change, chroma_change, hits])


def _bar_phase(cues: np.ndarray, start: int, end: int) -> int:
    """Which of the 4 beat positions (counted from beat ``start``) is beat 1 in beats [start, end).

    In four-on-the-floor music the kick (and so the bass hit) is equally strong on
    every beat, so bass hits alone pick an arbitrary beat. Bar lines are where things
    *change*: sections start on beat 1 (loudness jumps) and chords change on beat 1
    (chroma changes). Each cue is scored per beat position, divided by its average
    over the four positions so no cue dominates by scale, and summed; bass hits
    stay in as a weaker tie-breaker. The beat just after the run counts too: the
    change that ends a run (into a breakdown, say) also lands on a beat 1.
    """
    last = min(end + 1, cues.shape[1])
    positions = np.arange(last - start) % BEATS_PER_BAR
    total = np.zeros(BEATS_PER_BAR)
    for row, weight in zip(cues[:, start:last], (1.0, 1.0, 0.5)):
        scores = np.array([float(row[positions == p].mean()) if np.any(positions == p) else 0.0
                           for p in range(BEATS_PER_BAR)])
        average = float(scores.mean())
        if average > 1e-9:
            total += weight * scores / average
    return int(np.argmax(total))


def _regular_bar_grid(downbeats: np.ndarray, bar_step: float, frame_count: int) -> np.ndarray:
    """Bar starts covering the whole song, even where the beat tracker found no beats.

    Fills bars back to the start (pickup/intro) and on to the end (an ambient outro
    often has no beats), and fills any gap of 1.5 bars or more between detected
    downbeats (beatless breakdowns) with evenly spaced bars. Without this, one
    "bar" could stretch over 30 seconds and skew every per-bar measurement.
    """
    if downbeats.size == 0 or bar_step <= 0:
        return np.asarray(downbeats, dtype=int)
    bars: list[float] = []
    start = float(downbeats[0])
    while start - bar_step >= 0:
        start -= bar_step
    bars.append(start)
    for target in [float(d) for d in downbeats]:
        gap = target - bars[-1]
        if gap < bar_step * 0.5:
            continue            # duplicate or too close: keep the earlier bar line
        if gap >= bar_step * 1.5:
            count = int(round(gap / bar_step))
            base = bars[-1]
            bars.extend([base + gap * k / count for k in range(1, count)])
        bars.append(target)
    while bars[-1] + bar_step < frame_count - bar_step * 0.5:
        bars.append(bars[-1] + bar_step)
    return np.asarray(np.round(bars), dtype=int)


def _relative(values: np.ndarray, low_pct: float = 10, high_pct: float = 95) -> np.ndarray:
    """Scale to 0..1 relative to this song's own quiet (low_pct) and loud (high_pct) levels."""
    low, high = np.percentile(values, [low_pct, high_pct])
    if high - low < 1e-6:
        return np.full_like(values, 0.5, dtype=float)
    return np.clip((values - low) / (high - low), 0.0, 1.0)


def _normalize(values: np.ndarray) -> np.ndarray:
    """Divide by the maximum so the values run from 0 to 1 (all zeros if the input is flat)."""
    peak = float(np.max(values)) if values.size else 0.0
    return values / peak if peak > 1e-9 else np.zeros_like(values)


def _checkerboard_novelty(features: np.ndarray, half_width: int) -> np.ndarray:
    """Foote novelty: slide a checkerboard kernel along the self-similarity diagonal."""
    norms = np.linalg.norm(features, axis=0) + 1e-9
    unit = features / norms
    similarity = unit.T @ unit
    n = similarity.shape[0]
    sign = np.ones((2 * half_width, 2 * half_width))
    sign[:half_width, half_width:] = -1
    sign[half_width:, :half_width] = -1
    taper = np.outer(np.hanning(2 * half_width + 2)[1:-1], np.hanning(2 * half_width + 2)[1:-1])
    kernel = sign * taper
    padded = np.pad(similarity, half_width, mode="edge")
    novelty = np.zeros(n)
    for i in range(n):
        block = padded[i:i + 2 * half_width, i:i + 2 * half_width]
        novelty[i] = float(np.sum(block * kernel))
    return np.maximum(novelty, 0.0)


def _energy_jump(level: np.ndarray, half_width: int) -> np.ndarray:
    """|mean level of the bars after a point - mean level of the bars before it|."""
    n = level.size
    jump = np.zeros(n)
    for i in range(1, n):
        before = level[max(0, i - half_width):i]
        after = level[i:min(n, i + half_width)]
        jump[i] = abs(float(after.mean()) - float(before.mean()))
    return jump


def _pick_boundaries(novelty: np.ndarray, n_bars: int) -> list[int]:
    """Peaks of the novelty curve, strongest first, at least MIN_SECTION_BARS apart,
    snapped to 4-bar lines when a 4-bar line is within one bar."""
    threshold = float(np.mean(novelty) + 0.5 * np.std(novelty))
    peaks = [i for i in range(MIN_SECTION_BARS, n_bars - MIN_SECTION_BARS + 1)
             if novelty[i] >= threshold
             and novelty[i] >= novelty[max(0, i - 1)] and novelty[i] >= novelty[min(n_bars - 1, i + 1)]]
    chosen: list[int] = []
    for peak in sorted(peaks, key=lambda i: novelty[i], reverse=True):
        snapped = int(round(peak / 4) * 4)
        if abs(snapped - peak) > 1 or not MIN_SECTION_BARS <= snapped <= n_bars - MIN_SECTION_BARS:
            snapped = peak
        if all(abs(snapped - other) >= MIN_SECTION_BARS for other in chosen):
            chosen.append(snapped)
    return sorted(chosen)


def merge_adjacent(sections: list[Section]) -> list[Section]:
    """Join neighbouring sections that received the same label (bar-weighted averages)."""
    merged: list[Section] = []
    for section in sections:
        if merged and merged[-1].label == section.label:
            previous = merged[-1]
            total = max(1, previous.bars + section.bars)
            weight = lambda a, b: round((a * previous.bars + b * section.bars) / total, 3)
            merged[-1] = Section(start=previous.start, end=section.end, label=section.label,
                                 energy=weight(previous.energy, section.energy),
                                 bass=weight(previous.bass, section.bass),
                                 confidence=round(min(previous.confidence, section.confidence), 2),
                                 start_bar=previous.start_bar, bars=previous.bars + section.bars)
        else:
            merged.append(section)
    return merged


# Labelling thresholds (energy/bass are relative to the song itself, 0..1).
LOW_ENERGY = 0.42
HIGH_ENERGY = 0.68
LOW_BASS = 0.45
BREAKDOWN_BASS = 0.3
RISING_SLOPE = 0.25
BUILD_BASS_GAP = 0.2      # a build-up has at least this much less bass than what follows it
BUILD_ENERGY_GAP = 0.05   # ...and is at least slightly quieter than it
DROP_BASS = 0.6           # a drop is bass-heavy
PEAK_ENERGY = 0.85        # a drop straight after the intro must be among the song's loudest parts


def label_sections(sections: list[dict]) -> list[tuple[str, float]]:
    """Label raw sections (dicts with energy, bass, slope, strength) by explainable rules.

    Returns (label, confidence) for each section, in order.
    """
    n = len(sections)
    loud = [index for index, info in enumerate(sections) if info["energy"] >= HIGH_ENERGY]
    last_loud = loud[-1] if loud else None
    labels: list[tuple[str, float]] = []
    for index, info in enumerate(sections):
        energy, bass, slope = info["energy"], info["bass"], info["slope"]
        previous = labels[-1][0] if labels else None
        previous_info = sections[index - 1] if index > 0 else None
        following = sections[index + 1] if index + 1 < n else None
        strength = min(1.0, 0.5 + 0.5 * info.get("strength", 0.5))
        is_low = (bass < BREAKDOWN_BASS and energy < HIGH_ENERGY) or (energy < LOW_ENERGY and bass < LOW_BASS + 0.1)

        if index == 0 and n > 1 and (energy < HIGH_ENERGY or bass < LOW_BASS):
            label = "Intro"
            margin = max(HIGH_ENERGY - energy, LOW_BASS - bass)
        elif (index > 0 and n > 1 and energy < HIGH_ENERGY
              and (index == n - 1 or (last_loud is not None and index > last_loud))):
            # Everything quieter after the song's last loud section is the way out of it,
            # however many parts it has: that is where a DJ mixes out.
            label = "Outro"
            margin = HIGH_ENERGY - energy
        elif index == n - 1 and n > 1 and slope < -RISING_SLOPE:
            label = "Outro"
            margin = -slope - RISING_SLOPE
        elif (slope > RISING_SLOPE and following is not None
              and following["energy"] >= HIGH_ENERGY - 0.05
              and bass <= following["bass"] - BUILD_BASS_GAP
              and energy <= following["energy"] - BUILD_ENERGY_GAP):
            # A build-up rises toward a louder section while holding back the kick/bass
            # that the drop then brings in. Without that bass gap, a rising section is
            # usually the drop itself getting louder, not the build before it. Checked
            # before Breakdown, because most build-ups have no bass at all.
            label = "Build-up"
            margin = min(slope - RISING_SLOPE, following["bass"] - bass - BUILD_BASS_GAP + 0.1)
        elif is_low:
            # The bass dropping out is the clearest sign of a breakdown; sustained pads
            # can keep overall loudness fairly high while the kick and bass are gone.
            # (Quiet parts with nothing loud after them were made Outro above.)
            label = "Breakdown"
            margin = max(BREAKDOWN_BASS - bass, LOW_ENERGY - energy)
        elif energy >= HIGH_ENERGY and bass >= DROP_BASS and (
                previous in ("Breakdown", "Build-up")
                or (previous == "Intro" and energy >= PEAK_ENERGY
                    and previous_info is not None and bass - previous_info["bass"] >= BUILD_BASS_GAP)):
            # A drop is the loud, bass-heavy release after a breakdown or build-up, or
            # straight after the intro when the bass clearly arrives at full power.
            label = "Drop"
            margin = min(energy - HIGH_ENERGY, bass - DROP_BASS)
        elif energy >= HIGH_ENERGY:
            label = "High Energy"
            margin = energy - HIGH_ENERGY
        else:
            label = "Groove"
            margin = min(energy - LOW_ENERGY, HIGH_ENERGY - energy)

        confidence = float(np.clip(0.35 + 0.4 * strength * 0.5 + min(0.4, max(0.0, margin) * 1.2), 0.2, 0.95))
        labels.append((label, confidence))
    return labels
