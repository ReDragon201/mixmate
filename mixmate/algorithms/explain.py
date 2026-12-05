"""Explanations built directly from the recommendation engine's own calculations.

Nothing here uses canned text about *why* a song is good: every sentence is produced
from the StepScore components that Greedy Search and Beam Search compute when they
choose songs (mixmate.algorithms.scoring.score_step).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from mixmate.algorithms.harmony import compatibility_score
from mixmate.algorithms.narrative import Curve
from mixmate.algorithms.scoring import (
    ARTIST_REPEAT_PENALTY, DURATION_MAX_POINTS, ENERGY_STEP_WEIGHT, HARMONIC_WEIGHT, NARRATIVE_WEIGHT_PER_SONG,
    TEMPO_WEIGHT, StepScore, artist_key, score_step, track_duration, walk,
)
from mixmate.algorithms.transitions import fmt_time, tempo_gap_percent
from mixmate.models.track import Track

CAMELOT_RELATION = {100: "same key", 90: "adjacent on the Camelot wheel", 82: "relative major/minor",
                    65: "adjacent across major/minor", 0: "keys clash"}

# Weights of the overall set-quality score (0–100) shown to the user. Components that
# don't apply (no narrative, songs mode) are left out and the rest re-normalised.
QUALITY_WEIGHTS = {"transitions": 0.50, "narrative": 0.30, "diversity": 0.10, "duration": 0.10}


# ---------------------------------------------------------------------------
# Factors of a single step
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class Factor:
    """One measured part of a step score, ready to show to the user.

    ``score`` is how good this part is on its own (0–100), ``points`` is how much it
    actually contributed to the step total after weighting, ``max_points`` is the
    most it could contribute, and ``detail`` states what was measured.
    """
    key: str
    label: str
    score: float            # 0–100 quality of this factor
    points: float           # contribution to the step total
    max_points: float
    detail: str             # what was measured, e.g. "8A → 9A, adjacent on the Camelot wheel"


def band(score: float) -> str:
    """Turn a 0–100 score into a word (excellent / good / fair / poor) for sentences."""
    if score >= 90:
        return "excellent"
    if score >= 75:
        return "good"
    if score >= 55:
        return "fair"
    return "poor"


def factors(step: StepScore) -> list[Factor]:
    """Every component of a step score, with the measurement behind it."""
    out: list[Factor] = []
    previous, track = step.previous, step.candidate
    if previous is not None:
        relation = CAMELOT_RELATION.get(int(step.harmonic), "keys clash")
        if previous.camelot == "--" or track.camelot == "--":
            relation = "key unknown"
        out.append(Factor("harmonic", "Harmonic compatibility", step.harmonic, HARMONIC_WEIGHT * step.harmonic,
                          HARMONIC_WEIGHT * 100, f"{previous.camelot} → {track.camelot}, {relation}"))
        gap = tempo_gap_percent(previous.bpm, track.bpm)
        direct = abs(previous.bpm - track.bpm)
        tempo_detail = f"{previous.bpm:.1f} → {track.bpm:.1f} BPM ({direct:.1f} BPM"
        tempo_detail += f", {gap:.1f}% as half/double time)" if previous.bpm and direct / previous.bpm * 100 > gap + 0.01 else ")"
        out.append(Factor("tempo", "BPM compatibility", step.tempo, TEMPO_WEIGHT * step.tempo, TEMPO_WEIGHT * 100, tempo_detail))
        delta = int(track.energy_10) - int(previous.energy_10)
        out.append(Factor("energy_step", "Energy step", step.energy_step, ENERGY_STEP_WEIGHT * step.energy_step,
                          ENERGY_STEP_WEIGHT * 100, f"energy {previous.energy_10} → {track.energy_10} ({delta:+d})"))
    if step.narrative_fit is not None:
        out.append(Factor("narrative", "Energy narrative", step.narrative_fit, step.narrative_points,
                          NARRATIVE_WEIGHT_PER_SONG * 100,
                          f"energy {track.energy_10} vs target {step.target_energy:.1f} at this point; "
                          f"set alignment becomes {step.narrative_fit:.0f}/100"))
    out.append(Factor("artist", "Artist diversity", 0.0 if step.artist_repeat else 100.0, step.artist_points, 0.0,
                      f"repeats {track.artist} (−{ARTIST_REPEAT_PENALTY:.0f})" if step.artist_repeat
                      else f"{track.artist} not yet in the set"))
    return out


def duration_factor(step: StepScore, elapsed_after: float, target: Optional[float]) -> Optional[Factor]:
    """The "Duration" factor for minutes mode, or None when the set is sized in songs.

    ``elapsed_after`` is how long the set would run with this candidate added.
    """
    if not target:
        return None
    return Factor("duration", "Duration", step.duration_points / DURATION_MAX_POINTS * 100, step.duration_points,
                  DURATION_MAX_POINTS, f"set would run {fmt_time(elapsed_after)} of a {fmt_time(target)} target")


def _label_in_sentence(label: str) -> str:
    """Lower-case a factor label for use mid-sentence, but keep the acronym "BPM" capitalised."""
    return label if label.startswith("BPM") else label[0].lower() + label[1:]


def strengths(items: list[Factor], limit: int = 2) -> list[str]:
    """Sentences for the best factors (score ≥ 75), strongest first, at most ``limit``."""
    good = sorted((f for f in items if f.score >= 75), key=lambda f: f.score, reverse=True)[:limit]
    return [f"{band(f.score).capitalize()} {_label_in_sentence(f.label)}: {f.detail}" for f in good]


def weaknesses(items: list[Factor], limit: int = 2) -> list[str]:
    """Sentences for the weakest factors (score < 70), weakest first, at most ``limit``."""
    bad = sorted((f for f in items if f.score < 70), key=lambda f: f.score)[:limit]
    return [f"{band(f.score).capitalize()} {_label_in_sentence(f.label)}: {f.detail}" for f in bad]


# ---------------------------------------------------------------------------
# One slot of a set: why this song, and how the alternatives scored
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class Candidate:
    """One song considered for a slot, with its rank, full step score and the explanation pieces.

    ``versus_chosen`` lists the largest point differences between this candidate
    and the song that was actually chosen, which explains why it won or lost.
    """
    rank: int
    step: StepScore
    factors: list[Factor]
    strengths: list[str]
    weaknesses: list[str]
    is_chosen: bool
    versus_chosen: list[str] = field(default_factory=list)   # why it lost (or won) against the chosen song

    @property
    def track(self) -> Track:
        """The song this candidate represents."""
        return self.step.candidate

    def factor(self, key: str) -> Optional[Factor]:
        """The factor with the given key (e.g. "tempo"), or None if it doesn't apply."""
        return next((f for f in self.factors if f.key == key), None)


@dataclass(slots=True)
class SlotExplanation:
    """Everything the "Why?" panel shows for one position in the set.

    Holds the chosen song, the top alternatives, how many songs were eligible,
    the narrative alignment before this slot, the transition into the next song
    and a one-paragraph summary.
    """
    position: int                      # 0-based
    chosen: Candidate
    candidates: list[Candidate]        # top N by step total, plus the chosen song if outside the top N
    total_candidates: int
    alignment_before: Optional[float]  # narrative alignment of the songs before this slot
    next_track: Optional[Track]
    next_transition: Optional[float]   # compatibility of chosen → next song
    summary: str


def _state_before(tracks: list[Track], position: int, length: int, curve, target):
    """Rebuild the algorithm's state just before ``position``.

    Re-scores the songs before the slot with walk(), giving the same narrative
    alignment, set of artists used and elapsed time the generator had when it
    filled this slot, so candidates can be scored exactly as it scored them.
    """
    steps = walk(tracks[:position], length=length, narrative_curve=curve, target_duration_seconds=target)
    from mixmate.algorithms.narrative import Alignment
    alignment = steps[-1].alignment if steps else Alignment()
    artists = {artist_key(t) for t in tracks[:position]}
    elapsed = sum(track_duration(t) for t in tracks[:position])
    return alignment, artists, elapsed


def explain_slot(tracks: list[Track], position: int, pool: list[Track], *, length: Optional[int] = None,
                 narrative_curve: Optional[Curve] = None, target_duration_seconds: Optional[float] = None,
                 top: int = 5, algorithm: str = "Beam Search", edited: bool = False) -> SlotExplanation:
    """Rank every eligible candidate for ``position`` exactly as the generators score them."""
    length = length or len(tracks)
    alignment, artists, elapsed = _state_before(tracks, position, length, narrative_curve, target_duration_seconds)
    previous = tracks[position - 1] if position > 0 else None
    elsewhere = {t.id for i, t in enumerate(tracks) if i != position}
    chosen_track = tracks[position]

    scored: list[StepScore] = []
    for candidate in pool:
        if candidate.id in elsewhere:
            continue
        scored.append(score_step(previous, candidate, position=position, length=length, elapsed_seconds=elapsed,
                                 alignment=alignment, artists=artists, narrative_curve=narrative_curve,
                                 target_duration_seconds=target_duration_seconds))
    if not any(s.candidate.id == chosen_track.id for s in scored):
        scored.append(score_step(previous, chosen_track, position=position, length=length, elapsed_seconds=elapsed,
                                 alignment=alignment, artists=artists, narrative_curve=narrative_curve,
                                 target_duration_seconds=target_duration_seconds))
    scored.sort(key=lambda s: (-s.total, s.candidate.id or 0))

    def build(rank: int, step: StepScore) -> Candidate:
        """Turn one StepScore into a Candidate (factors, strengths and weaknesses)."""
        items = factors(step)
        extra = duration_factor(step, elapsed + track_duration(step.candidate), target_duration_seconds)
        if extra:
            items.append(extra)
        return Candidate(rank, step, items, strengths(items), weaknesses(items),
                         is_chosen=step.candidate.id == chosen_track.id)

    everything = [build(rank, step) for rank, step in enumerate(scored, start=1)]
    chosen = next(c for c in everything if c.is_chosen)
    shown = everything[:top]
    if chosen not in shown:
        shown.append(chosen)
    for candidate in shown:
        if not candidate.is_chosen:
            candidate.versus_chosen = compare_candidates(candidate, chosen)

    next_track = tracks[position + 1] if position + 1 < len(tracks) else None
    next_transition = compatibility_score(chosen_track, next_track) if next_track else None
    explanation = SlotExplanation(
        position=position, chosen=chosen, candidates=shown, total_candidates=len(everything),
        alignment_before=alignment.score if narrative_curve and position > 0 else None,
        next_track=next_track, next_transition=next_transition, summary="")
    explanation.summary = summarize_slot(explanation, algorithm=algorithm, edited=edited)
    return explanation


def compare_candidates(other: Candidate, chosen: Candidate) -> list[str]:
    """Largest point differences between a candidate and the chosen song, as sentences."""
    lines = []
    for factor in other.factors:
        mine = chosen.factor(factor.key)
        if mine is None:
            continue
        diff = factor.points - mine.points
        if abs(diff) < 0.5:
            continue
        direction = "more" if diff > 0 else "fewer"
        lines.append((abs(diff), f"{abs(diff):.1f} {direction} points on {_label_in_sentence(factor.label)} ({factor.detail})"))
    lines.sort(key=lambda item: item[0], reverse=True)
    return [text for _, text in lines[:3]]


def summarize_slot(slot: SlotExplanation, algorithm: str = "Beam Search", edited: bool = False) -> str:
    """Write the summary sentence for a slot from its actual numbers.

    Says where the chosen song ranked and why (its strongest factor). If it wasn't
    the top-scoring candidate, explains the reason: Beam Search optimises the
    whole set rather than each slot, an earlier edit changed the scores, or the
    user placed the song manually.
    """
    chosen = slot.chosen
    step = chosen.step
    name = chosen.track.display_name
    if slot.position == 0:
        parts = [f"{name} opens the set"]
        if step.target_energy is not None:
            parts.append(f"with energy {chosen.track.energy_10} against a narrative starting target of "
                         f"{step.target_energy:.1f}")
        return " ".join(parts) + "."
    text = f"{name} ranked #{chosen.rank} of {slot.total_candidates} candidates for this slot with " \
           f"{step.total:.1f} points"
    if chosen.strengths:
        text += f", chosen mainly for its {chosen.strengths[0][0].lower() + chosen.strengths[0][1:]}"
    text += "."
    if edited:
        text += " You placed this song here manually."
    elif chosen.rank > 1:
        best = slot.candidates[0]
        text += f" {best.track.display_name} scored higher for this slot alone ({best.step.total:.1f})"
        if algorithm == "Beam Search":
            text += ("; Beam Search keeps several partial sets and judged the complete set better with this song "
                     "(use “What if?” to see the difference).")
        else:
            text += "; an earlier change to the set altered this slot's scores since it was generated."
    return text


# ---------------------------------------------------------------------------
# Whole-set evaluation (used for Greedy vs Beam and for manual replacements)
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class SetEvaluation:
    """Scores for a complete set, used by the "Whole set" and "Greedy vs Beam" tabs and for edits.

    Holds the per-slot step scores plus averages (transitions, harmonic, tempo,
    energy step), the narrative score, artist diversity, duration fit, the
    weighted overall quality and Beam Search's objective for the same set.
    """
    tracks: list[Track]
    steps: list[StepScore]
    transitions: float              # mean transition score (0–100) between consecutive songs
    harmonic: float
    tempo: float
    energy_step: float
    narrative: Optional[float]      # energy-progression score of the whole set (0–100)
    repeats: int
    diversity: float                # 0–100
    total_seconds: float
    duration_fit: Optional[float]   # 0–100 (minutes mode)
    overall: float                  # weighted quality score (0–100)
    objective: float                # Beam Search's ranking value for this exact set

    def components(self) -> list[tuple[str, Optional[float]]]:
        """(label, value) pairs in display order; indented labels are sub-parts of Transitions."""
        return [("Overall quality", self.overall), ("Transitions", self.transitions), ("  Harmonic", self.harmonic),
                ("  BPM", self.tempo), ("  Energy step", self.energy_step), ("Energy narrative", self.narrative),
                ("Artist diversity", self.diversity), ("Duration fit", self.duration_fit)]


def evaluate_set(tracks: list[Track], *, narrative_curve: Optional[Curve] = None,
                 target_duration_seconds: Optional[float] = None) -> SetEvaluation:
    """Score a finished set the same way the generators would.

    1. walk() re-scores every slot with the shared step score.
    2. Transitions = average transition points between neighbouring songs.
    3. Narrative = alignment of the whole set with the energy curve.
    4. Diversity = share of transitions that don't repeat an artist.
    5. Duration fit (minutes mode) = 100 minus the percentage off target.
    6. Overall = QUALITY_WEIGHTS-weighted average of the parts that apply.
    7. Objective = Beam Search's ranking value, so sets can be compared on it.
    """
    from mixmate.algorithms.setlist import SetlistGenerator

    steps = walk(tracks, length=len(tracks), narrative_curve=narrative_curve,
                 target_duration_seconds=target_duration_seconds)
    links = [s for s in steps if s.previous is not None]
    mean = lambda values: sum(values) / len(values) if values else 100.0
    transitions = mean([s.transition_points for s in links])
    narrative = steps[-1].alignment.score if (narrative_curve and steps) else None
    repeats = sum(1 for s in steps if s.artist_repeat)
    diversity = 100.0 * (1 - repeats / max(1, len(steps) - 1)) if len(steps) > 1 else 100.0
    total_seconds = sum(track_duration(t) for t in tracks)
    duration_fit = None
    if target_duration_seconds:
        duration_fit = max(0.0, 100.0 * (1 - abs(total_seconds - target_duration_seconds) / target_duration_seconds))
    parts = {"transitions": transitions, "narrative": narrative, "diversity": diversity, "duration": duration_fit}
    weights = {k: w for k, w in QUALITY_WEIGHTS.items() if parts[k] is not None}
    overall = sum(parts[k] * w for k, w in weights.items()) / sum(weights.values()) if weights else 0.0
    base = sum(s.transition_points + s.artist_points + s.duration_points for s in steps)
    objective = SetlistGenerator.objective(base, steps[-1].alignment, len(steps), narrative_curve) if steps else 0.0
    return SetEvaluation(
        tracks=list(tracks), steps=steps, transitions=round(transitions, 1),
        harmonic=round(mean([s.harmonic for s in links]), 1), tempo=round(mean([s.tempo for s in links]), 1),
        energy_step=round(mean([s.energy_step for s in links]), 1),
        narrative=round(narrative, 1) if narrative is not None else None, repeats=repeats,
        diversity=round(diversity, 1), total_seconds=total_seconds,
        duration_fit=round(duration_fit, 1) if duration_fit is not None else None,
        overall=round(overall, 1), objective=round(objective, 1))


def limit_to_duration(tracks: list[Track], target_duration_seconds: Optional[float]) -> list[Track]:
    """Minutes mode: stop before the song that would overrun the target (always keep one)."""
    if not target_duration_seconds:
        return list(tracks)
    kept, total = [], 0.0
    for track in tracks:
        if kept and total + track_duration(track) > target_duration_seconds:
            break
        kept.append(track)
        total += track_duration(track)
    return kept


def replace_track(tracks: list[Track], position: int, replacement: Track) -> list[Track]:
    """Return a copy of the set with ``replacement`` at ``position``.

    Raises ValueError if that song already appears elsewhere in the set,
    because a set never plays the same song twice.
    """
    if any(t.id == replacement.id for i, t in enumerate(tracks) if i != position):
        raise ValueError("That song is already elsewhere in the set")
    updated = list(tracks)
    updated[position] = replacement
    return updated


def impact(before: SetEvaluation, after: SetEvaluation) -> list[tuple[str, float, float, float]]:
    """(label, before, after, change) for every component that applies."""
    rows = []
    for (label, old), (_, new) in zip(before.components(), after.components()):
        if old is None or new is None:
            continue
        rows.append((label, old, new, round(new - old, 1)))
    rows.append(("Beam objective", before.objective, after.objective, round(after.objective - before.objective, 1)))
    return rows


def what_if(generator, algorithm: str, pool: list[Track], tracks: list[Track], position: int, alternative: Track, *,
            length: int, beam_width: int = 20, narrative_curve: Optional[Curve] = None,
            target_duration_seconds: Optional[float] = None) -> SetEvaluation:
    """Re-run the same algorithm with ``alternative`` forced at ``position`` and evaluate the result."""
    prefix = [*tracks[:position], alternative]
    if algorithm == "Beam Search":
        result = generator.generate_beam_search(pool, length=length, beam_width=beam_width,
                                                narrative_curve=narrative_curve,
                                                target_duration_seconds=target_duration_seconds, fixed_prefix=prefix)
    else:
        result = generator.generate(pool, length=length, narrative_curve=narrative_curve,
                                    target_duration_seconds=target_duration_seconds, fixed_prefix=prefix)
    completed = limit_to_duration([entry.track for entry in result], target_duration_seconds)
    return evaluate_set(completed, narrative_curve=narrative_curve, target_duration_seconds=target_duration_seconds)


def compare_sets(first_name: str, first: SetEvaluation, second_name: str, second: SetEvaluation) -> str:
    """One-paragraph comparison built from the two evaluations' component differences."""
    if abs(first.overall - second.overall) < 0.05:
        verdict = f"{first_name} and {second_name} score the same overall ({first.overall:.1f})."
    else:
        winner, loser = (first_name, second_name) if first.overall > second.overall else (second_name, first_name)
        verdict = (f"{winner} scores {abs(first.overall - second.overall):.1f} points higher overall "
                   f"({max(first.overall, second.overall):.1f} vs {min(first.overall, second.overall):.1f}).")
    diffs = []
    for (label, a), (_, b) in zip(first.components()[1:], second.components()[1:]):
        if a is None or b is None or label.startswith("  "):
            continue
        diffs.append((label, b - a))
    gains = [(label, d) for label, d in diffs if d > 0.5]
    losses = [(label, d) for label, d in diffs if d < -0.5]
    detail = []
    if gains:
        detail.append(f"{second_name} is better on " + ", ".join(f"{l.lower()} (+{d:.1f})" for l, d in gains))
    if losses:
        detail.append(f"{first_name} is better on " + ", ".join(f"{l.lower()} (+{-d:.1f})" for l, d in losses))
    same = sum(1 for a, b in zip(first.tracks, second.tracks) if a.id == b.id)
    detail.append(f"the sets share {same} of {min(len(first.tracks), len(second.tracks))} positions")
    sentence = "; ".join(detail)
    return verdict + " " + sentence[0].upper() + sentence[1:] + "."
