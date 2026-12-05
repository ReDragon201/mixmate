"""Structure-aware transition planning between two tracks.

Builds on the existing BPM, key (Camelot) and energy compatibility measures and adds
the predicted song structure (see mixmate.analysis.structure) to decide *how* and
*where* to mix: which technique suits this pair, and the approximate mixing window.

Every technique is scored 0–100 with explicit rules on measured values, so the same
pair always gives the same recommendation and each score can be explained.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from mixmate.algorithms.harmony import key_compatibility_score, overall_transition_score
from mixmate.analysis.structure import Section, StructureAnalysis

TECHNIQUES: dict[str, str] = {
    "Long Blend": "Run both tracks together for 16–32 bars, slowly trading volume and EQ.",
    "Short Blend": "A quick 4–8 bar overlap on a phrase boundary.",
    "Bass Swap": "Blend with the incoming bass cut, then swap the low end on a phrase boundary.",
    "Breakdown Transition": "Bring the incoming track in while the outgoing track is in a breakdown, "
                            "when there is little kick or bass to clash.",
    "Drop Transition": "Let the outgoing build-up or phrase finish, then land straight on the incoming drop.",
    "Echo Out": "Echo/delay the outgoing track out on a phrase end, then start the incoming track clean.",
    "Cut": "Switch instantly from one track to the other on the downbeat of a phrase.",
}

ASSUMED_BARS = 16   # used for intro/outro length when a song's structure is unknown


@dataclass(slots=True)
class MixWindow:
    """Where a transition happens in both songs.

    The outgoing track plays from ``out_start`` to ``out_end`` during the mix while
    the incoming track plays from ``in_start`` to ``in_end``; ``overlap_bars`` is how
    long both play together (0 for cuts, echoes and drop switches). ``swap_time`` is
    the moment to swap basslines, and ``instruction`` says all of this in words.
    """
    out_start: float            # seconds into the outgoing track where the transition begins
    out_end: float              # seconds into the outgoing track where it is gone
    in_start: float             # seconds into the incoming track to start it from
    in_end: float               # seconds into the incoming track when it plays alone
    overlap_bars: int
    swap_time: Optional[float] = None   # outgoing-time of a bass swap / key moment
    instruction: str = ""


@dataclass(slots=True)
class TechniqueResult:
    """One mixing technique's score (0–100) for this pair, the reasons behind it and its mixing window."""
    name: str
    score: float
    reasons: list[str]
    window: MixWindow

    @property
    def description(self) -> str:
        """The general description of this technique (from TECHNIQUES)."""
        return TECHNIQUES[self.name]


@dataclass(slots=True)
class TransitionPlan:
    """The full recommendation shown in the Transition Analyzer.

    ``best`` is the top-scoring technique and ``alternatives`` the other six in
    score order. ``factors`` are the measured facts (tempo, key, energy, intro and
    outro lengths); ``warnings`` say when the structure is missing so mixing
    points are only approximate.
    """
    best: TechniqueResult
    alternatives: list[TechniqueResult]
    compatibility: float
    factors: list[str]                  # BPM / key / energy / intro / outro facts
    warnings: list[str] = field(default_factory=list)
    structure_used: bool = True


# ---------------------------------------------------------------------------
# Measurements shared by all techniques
# ---------------------------------------------------------------------------

def tempo_gap_percent(bpm_out: float, bpm_in: float) -> float:
    """Smallest % tempo change needed to match, allowing half/double time."""
    if bpm_out <= 0 or bpm_in <= 0:
        return 100.0
    return min(abs(bpm_out - bpm_in * ratio) / bpm_out * 100.0 for ratio in (1.0, 2.0, 0.5))


def _fit(value: float, good: float, limit: float) -> float:
    """1.0 at or below ``good``, falling linearly to 0.0 at ``limit``."""
    if value <= good:
        return 1.0
    if value >= limit:
        return 0.0
    return (limit - value) / (limit - good)


def fmt_time(seconds: float) -> str:
    """Format seconds as m:ss (e.g. 95 → "1:35"), used for every time shown to the user."""
    seconds = max(0.0, seconds)
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


@dataclass(slots=True)
class _Context:
    """Every measurement the technique scorers need, computed once per song pair by _context.

    Includes the tempo gap, key score and energy change, bar lengths, where the
    outgoing track's usable ending starts (``tail_start``) and how many bars it
    has, the relevant sections (outro, late breakdown or build-up, incoming intro
    and drop), and whether each song's structure had to be assumed.
    """
    out_track: object
    in_track: object
    out_s: Optional[StructureAnalysis]
    in_s: Optional[StructureAnalysis]
    out_duration: float
    in_duration: float
    gap: float
    key_score: float
    energy_delta: int
    bar: float                      # outgoing bar length (seconds) — the mix runs at this tempo
    in_bar: float
    tail_start: float               # where the outgoing track's usable ending begins
    tail_bars: float
    outro: Optional[Section]
    breakdown_out: Optional[Section]
    buildup_out: Optional[Section]
    out_ends_energetic: bool
    intro: Optional[Section]
    intro_bars: float
    in_first_beat: float
    drop_in: Optional[Section]
    in_starts_energetic: bool
    assumed_out: bool
    assumed_in: bool


def _usable(structure: Optional[StructureAnalysis]) -> Optional[StructureAnalysis]:
    """The structure if it can be used (analysed successfully and has sections), otherwise None."""
    return structure if structure is not None and structure.available and structure.sections else None


def _context(out_track, in_track, out_s, in_s) -> _Context:
    """Measure everything about a song pair once, so each technique scorer can reuse it.

    Outgoing side: the outro counts only if it is the last section and in the
    second half. Without one, the "tail" is the phrase about 16 bars before the
    end (but at least 8 bars from the end and after the halfway point). Only
    breakdowns and build-ups in the last 60% are considered, because those are the
    ones near the mix-out point.
    Incoming side: the intro is the first section if it is labelled Intro; the drop
    is the first Drop, or else the first High Energy part after the intro.
    Missing structure falls back to assumed 16-bar intros/outros.
    """
    out_s, in_s = _usable(out_s), _usable(in_s)
    out_bpm = out_track.bpm or (out_s.bpm if out_s else 0.0)
    in_bpm = in_track.bpm or (in_s.bpm if in_s else 0.0)
    out_duration = (out_s.duration if out_s else 0.0) or float(out_track.duration or 0.0) or 240.0
    in_duration = (in_s.duration if in_s else 0.0) or float(in_track.duration or 0.0) or 240.0
    bar = out_s.bar_duration() if out_s else (240.0 / out_bpm if out_bpm > 0 else 2.0)
    in_bar = in_s.bar_duration() if in_s else (240.0 / in_bpm if in_bpm > 0 else 2.0)

    outro = breakdown_out = buildup_out = None
    if out_s:
        half = 0.5 * out_duration
        last = out_s.sections[-1]
        outro = last if last.label == "Outro" and last.start >= half else None
        breakdown_out = out_s.last("Breakdown", after=0.4 * out_duration)
        buildup_out = out_s.last("Build-up", after=0.4 * out_duration)
        out_ends_energetic = last.label != "Outro" and last.energy >= 0.6
        if outro:
            tail_start = outro.start
        else:
            tail_start = out_s.nearest_phrase(out_duration - ASSUMED_BARS * bar,
                                              not_after=out_duration - 8 * bar)
            tail_start = max(tail_start, half)
    else:
        out_ends_energetic = False
        tail_start = max(0.0, out_duration - ASSUMED_BARS * bar)
    tail_bars = max(0.0, (out_duration - tail_start) / bar)

    intro = drop_in = None
    if in_s:
        first = in_s.sections[0]
        intro = first if first.label == "Intro" else None
        drop_in = in_s.first("Drop") or in_s.first("High Energy", after=intro.end if intro else 0.0)
        in_first_beat = in_s.bar_times[0] if in_s.bar_times else 0.0
        intro_bars = ((intro.end - in_first_beat) / in_bar) if intro else 0.0
        in_starts_energetic = intro is None or first.energy >= 0.6
    else:
        in_first_beat = 0.0
        intro_bars = float(ASSUMED_BARS)
        in_starts_energetic = False

    return _Context(
        out_track=out_track, in_track=in_track, out_s=out_s, in_s=in_s,
        out_duration=out_duration, in_duration=in_duration,
        gap=tempo_gap_percent(out_bpm, in_bpm),
        key_score=key_compatibility_score(out_track.camelot, in_track.camelot),
        energy_delta=int(getattr(in_track, "energy_10", 5) or 5) - int(getattr(out_track, "energy_10", 5) or 5),
        bar=bar, in_bar=in_bar, tail_start=tail_start, tail_bars=tail_bars, outro=outro,
        breakdown_out=breakdown_out, buildup_out=buildup_out, out_ends_energetic=out_ends_energetic,
        intro=intro, intro_bars=max(0.0, intro_bars), in_first_beat=in_first_beat, drop_in=drop_in,
        in_starts_energetic=in_starts_energetic, assumed_out=out_s is None, assumed_in=in_s is None,
    )


def _key_level(score: float, strong: float, relative: float, adjacent: float, clash: float) -> float:
    """Translate a Camelot key score into a 0–1 suitability for one technique.

    Each technique passes its own values for each harmonic relationship, because
    key clashes matter much more in a 32-bar blend than in a quick cut.
    """
    if score >= 90:
        return strong
    if score >= 82:
        return relative
    if score >= 65:
        return adjacent
    return clash


def _bars_text(bars: float, bar: float) -> str:
    """Describe a number of bars with its approximate duration, e.g. "16 bars (≈ 0:31)"."""
    return f"{bars:.0f} bars (≈ {fmt_time(bars * bar)})"


# ---------------------------------------------------------------------------
# Techniques
# ---------------------------------------------------------------------------

def _blend_window(c: _Context, wanted_bars: int, minimum: int) -> MixWindow:
    """Choose the mixing window for an overlapping blend.

    The overlap is the shorter of the outgoing tail and the incoming intro,
    rounded down to a multiple of 4 bars and kept between ``minimum`` and
    ``wanted_bars``. It starts at the outgoing tail; if it would run past the end
    of the song, it is moved earlier onto a phrase boundary.
    """
    available = min(c.tail_bars, c.intro_bars) if c.intro_bars else c.tail_bars
    bars = int(max(minimum, min(wanted_bars, (available // 4) * 4 or minimum)))
    out_start = c.tail_start
    if out_start + bars * c.bar > c.out_duration:
        out_start = max(0.0, c.out_duration - bars * c.bar)
        if c.out_s:
            out_start = c.out_s.nearest_phrase(out_start, not_after=out_start) if c.out_s.phrase_times else out_start
    out_end = min(c.out_duration, out_start + bars * c.bar)
    in_start = c.in_first_beat
    return MixWindow(out_start=out_start, out_end=out_end, in_start=in_start,
                     in_end=min(c.in_duration, in_start + bars * c.in_bar), overlap_bars=bars)


def _long_blend(c: _Context) -> TechniqueResult:
    """Score a 16–32 bar blend.

    Weights: 35% tempo (within 1.5% is ideal, 4% unusable), 30% key, 25% overlap
    length (needs about 16 bars of intro/outro), 10% similar energy. If the tempo
    can't be matched or the keys clash, the score is cut to 30% because a long
    overlap would clearly sound wrong.
    """
    tempo = _fit(c.gap, 1.5, 4.0)
    key = _key_level(c.key_score, 1.0, 0.8, 0.3, 0.0)
    available = min(c.tail_bars, c.intro_bars)
    length = 0.0 if available < 12 else min(1.0, available / 16.0)
    energy = 1.0 if abs(c.energy_delta) <= 1 else 0.6 if abs(c.energy_delta) <= 2 else 0.2
    score = 100 * (0.35 * tempo + 0.30 * key + 0.25 * length + 0.10 * energy)
    if tempo == 0 or key == 0:
        score *= 0.3
    window = _blend_window(c, 32 if available >= 32 else 16, 16)
    window.swap_time = window.out_start + (window.overlap_bars // 2) * c.bar
    window.instruction = (f"Start the incoming track from {fmt_time(window.in_start)} when the outgoing track reaches "
                          f"{fmt_time(window.out_start)}, blend over {_bars_text(window.overlap_bars, c.bar)}, "
                          f"and hand over the low end around {fmt_time(window.swap_time)}.")
    reasons = []
    reasons.append("Tempos are close enough to hold a long overlap." if tempo >= 0.7
                   else "Tempo gap makes a long overlap drift out of time." if tempo < 0.3 else
                   "Tempo gap is manageable but needs careful pitch adjustment.")
    reasons.append("Keys are harmonically compatible for a long overlap." if key >= 0.8
                   else "Keys clash; a long overlap will sound out of tune." if key == 0 else
                   "Keys are only loosely related; keep melodic parts apart.")
    reasons.append(f"Outro/intro overlap available: {_bars_text(available, c.bar)}." if available >= 12
                   else f"Only {available:.0f} bars of intro/outro overlap; a long blend needs about 16.")
    return TechniqueResult("Long Blend", round(score, 1), reasons, window)


def _short_blend(c: _Context) -> TechniqueResult:
    """Score a quick 4–8 bar blend on a phrase boundary.

    It tolerates bigger tempo gaps (3–7%) and key differences than a long blend,
    because the overlap is brief. Weights: 40% tempo, 25% key, 15% overlap length, 10% energy.
    """
    tempo = _fit(c.gap, 3.0, 7.0)
    key = _key_level(c.key_score, 1.0, 1.0, 0.7, 0.25)
    available = min(c.tail_bars, c.intro_bars) if c.intro_bars else min(c.tail_bars, 8)
    length = min(1.0, available / 8.0)
    energy = 1.0 if abs(c.energy_delta) <= 2 else 0.5
    score = 100 * (0.40 * tempo + 0.25 * key + 0.15 * length + 0.10 * energy)
    if tempo == 0:
        score *= 0.3   # any overlap needs the beats matched
    window = _blend_window(c, 8, 4)
    window.instruction = (f"On the phrase at {fmt_time(window.out_start)} in the outgoing track, bring in the incoming "
                          f"track from {fmt_time(window.in_start)} and overlap for {_bars_text(window.overlap_bars, c.bar)}.")
    reasons = ["A short overlap hides small tempo and key differences." if tempo >= 0.6
               else "Tempo gap is large even for a short overlap."]
    if key < 0.5:
        reasons.append("Keys clash, so keep the overlap brief and filtered.")
    return TechniqueResult("Short Blend", round(score, 1), reasons, window)


def _bass_swap(c: _Context) -> TechniqueResult:
    """Score a blend where the basslines are swapped on a phrase boundary.

    Most useful when both the outgoing ending and the incoming intro have strong
    bass (two basslines together sound muddy). Weights: 35% tempo, 25% key, 20%
    overlap length (at least 8 bars), 20% how much a swap is needed. Cut to 30%
    if the tempo can't be matched or the keys clash.
    """
    tempo = _fit(c.gap, 2.0, 5.0)
    key = _key_level(c.key_score, 1.0, 0.9, 0.6, 0.1)
    available = min(c.tail_bars, c.intro_bars) if c.intro_bars else min(c.tail_bars, ASSUMED_BARS)
    length = 0.0 if available < 8 else min(1.0, available / 16.0)
    intro_bass = c.intro.bass >= 0.45 if c.intro else not c.assumed_in
    tail_bass = (c.outro.bass >= 0.45) if c.outro else True
    need = 1.0 if (intro_bass and tail_bass) else 0.6
    score = 100 * (0.35 * tempo + 0.25 * key + 0.20 * length + 0.20 * need) * 0.95
    if tempo == 0 or key <= 0.1:
        score *= 0.3   # a bass swap needs beatmatched tracks whose keys don't clash
    window = _blend_window(c, 16, 8)
    window.swap_time = window.out_start + (window.overlap_bars // 2) * c.bar
    window.instruction = (f"Mix the incoming track in from {fmt_time(window.in_start)} with its bass EQ cut while the "
                          f"outgoing track plays from {fmt_time(window.out_start)}; swap the bass at "
                          f"{fmt_time(window.swap_time)} (a phrase boundary), then fade the outgoing track.")
    reasons = []
    if intro_bass and tail_bass:
        reasons.append("Both the outgoing ending and the incoming intro carry bass, so two basslines would clash "
                       "without a swap.")
    else:
        reasons.append("One side has little bass, so a swap is optional rather than essential.")
    if length == 0:
        reasons.append("Overlap is shorter than 8 bars, too tight to set up a clean swap.")
    return TechniqueResult("Bass Swap", round(score, 1), reasons, window)


def _breakdown(c: _Context) -> TechniqueResult:
    """Score mixing in during the outgoing track's breakdown.

    Needs a breakdown in the outgoing track's second half; scores 0 without one.
    Weights: 25% tempo, 30% key (breakdowns are melodic, so clashes are audible),
    20% whether the incoming track starts gently, 25% breakdown length. Gets a
    bonus when the outgoing song has no outro, since the breakdown is then the
    cleanest way out.
    """
    section = c.breakdown_out
    if section is None:
        window = _blend_window(c, 8, 4)
        window.instruction = "No breakdown was predicted in the second half of the outgoing track."
        return TechniqueResult("Breakdown Transition", 0.0,
                               ["No breakdown predicted in the outgoing track's second half."], window)
    tempo = _fit(c.gap, 3.0, 8.0)
    key = _key_level(c.key_score, 1.0, 0.9, 0.6, 0.25)
    intro_fit = 1.0 if (c.intro is not None or not c.in_starts_energetic) else 0.5
    length = min(1.0, section.bars / 8.0)
    score = 100 * (0.25 * tempo + 0.30 * key + 0.20 * intro_fit + 0.25 * length) * 0.85
    if c.outro is None and c.out_ends_energetic:
        score = min(100.0, score + 8)   # no outro to blend over: the breakdown is the natural exit
    bars = int(min(16, max(4, section.bars)))
    window = MixWindow(out_start=section.start, out_end=min(section.end, section.start + bars * c.bar),
                       in_start=c.in_first_beat, in_end=min(c.in_duration, c.in_first_beat + bars * c.in_bar),
                       overlap_bars=bars)
    window.instruction = (f"When the outgoing breakdown starts at {fmt_time(section.start)}, bring the incoming track "
                          f"in from {fmt_time(window.in_start)} and let it take over before the outgoing track's next "
                          f"build ({_bars_text(bars, c.bar)}).")
    reasons = [f"Outgoing breakdown predicted at {fmt_time(section.start)}–{fmt_time(section.end)} "
               f"({section.bars} bars) with little kick or bass to clash."]
    if key < 0.5:
        reasons.append("Breakdowns are melodic, so the key clash will be noticeable.")
    if c.outro is None and c.out_ends_energetic:
        reasons.append("The outgoing track has no predicted outro, so leaving during the breakdown avoids its loud ending.")
    return TechniqueResult("Breakdown Transition", round(score, 1), reasons, window)


def _drop(c: _Context) -> TechniqueResult:
    """Score switching straight onto the incoming track's drop.

    The switch happens at the end of the outgoing build-up when there is one (the
    build's tension is released by the new drop), otherwise on a phrase boundary.
    Weights: 30% tempo, 25% energy (rising or level suits a drop), 15% key, 30%
    build-up setup. Gets a bonus when blending is risky (key clash or almost no
    intro/outro), because a clean switch avoids any overlap.
    """
    drop = c.drop_in
    if drop is None:
        window = MixWindow(c.tail_start, c.tail_start, c.in_first_beat, c.in_first_beat, 0)
        window.instruction = "No drop or high-energy section was predicted in the incoming track."
        return TechniqueResult("Drop Transition", 0.0, ["No drop predicted in the incoming track."], window)
    tempo = _fit(c.gap, 3.0, 8.0)
    energy = 1.0 if c.energy_delta >= 0 else 0.6 if c.energy_delta == -1 else 0.3
    key = 1.0 if c.key_score >= 65 else 0.6
    setup = 1.0 if c.buildup_out is not None else 0.55
    blend_poor = (c.key_score < 65) or (min(c.tail_bars, c.intro_bars) < 4)
    score = 100 * (0.30 * tempo + 0.25 * energy + 0.15 * key + 0.30 * setup) * 0.85
    if blend_poor:
        score = min(100.0, score + 8)
    if c.buildup_out is not None:
        out_point = c.buildup_out.end
        setup_text = f"the end of the outgoing build-up at {fmt_time(out_point)}"
    else:
        out_point = c.tail_start
        setup_text = f"the phrase boundary at {fmt_time(out_point)}"
    window = MixWindow(out_start=out_point, out_end=out_point, in_start=drop.start, in_end=drop.start,
                       overlap_bars=0)
    window.instruction = (f"Cue the incoming track at its drop ({fmt_time(drop.start)}) and switch to it exactly on "
                          f"{setup_text}, so the drop lands on the downbeat.")
    reasons = [f"Incoming {drop.label.lower()} predicted at {fmt_time(drop.start)}."]
    if c.buildup_out is not None:
        reasons.append("The outgoing build-up creates tension that the incoming drop can release.")
    if c.energy_delta >= 0:
        reasons.append("Energy rises or holds, which suits landing on a drop.")
    if blend_poor:
        reasons.append("Blending is risky here (key clash or almost no intro/outro), so a clean switch works better.")
    return TechniqueResult("Drop Transition", round(score, 1), reasons, window)


def _echo_out(c: _Context) -> TechniqueResult:
    """Score echoing the outgoing track out, then starting the incoming track clean.

    Works for any pair, so it starts at a base of 45 and rises when blending is
    hard: a large tempo gap, a key clash, or a drop in energy. Capped at 85 so a
    good blend still wins when one is possible.
    """
    tempo_problem = 1.0 - _fit(c.gap, 3.0, 8.0)
    key_problem = 1.0 if c.key_score < 65 else 0.0
    energy_drop = 1.0 if (c.energy_delta < -1 or c.out_ends_energetic) else 0.0
    score = min(85.0, 100 * (0.45 + 0.30 * tempo_problem + 0.15 * key_problem + 0.10 * energy_drop))
    echo_bars = 2
    window = MixWindow(out_start=c.tail_start, out_end=min(c.out_duration, c.tail_start + echo_bars * c.bar),
                       in_start=c.in_first_beat, in_end=c.in_first_beat, overlap_bars=0)
    window.instruction = (f"At {fmt_time(c.tail_start)} engage an echo/delay on the outgoing track and pull it out over "
                          f"about {echo_bars} bars, then start the incoming track from {fmt_time(window.in_start)} "
                          f"as the echo fades.")
    reasons = ["Works for any pair because the two tracks never play in time together."]
    if tempo_problem > 0.5:
        reasons.append("The tempo gap is too large to beatmatch comfortably.")
    if key_problem:
        reasons.append("The keys clash, so avoiding any overlap keeps it clean.")
    if energy_drop:
        reasons.append("The echo tail softens the change in energy.")
    return TechniqueResult("Echo Out", round(score, 1), reasons, window)


def _cut(c: _Context) -> TechniqueResult:
    """Score an instant cut on the downbeat.

    Base 40, higher when the tempo gap is too large to beatmatch, when the incoming
    track starts at full energy, and when the energy levels are close. Capped at
    85. If the outgoing track ends loud and the incoming one has a quiet intro, the
    cut skips that intro so the energy doesn't dip.
    """
    tempo_problem = 1.0 - _fit(c.gap, 4.0, 10.0)
    energetic_start = 1.0 if c.in_starts_energetic else 0.0
    close_energy = 1.0 if abs(c.energy_delta) <= 2 else 0.0
    score = 100 * (0.40 + 0.25 * tempo_problem + 0.20 * energetic_start + 0.15 * close_energy)
    score = min(85.0, score)
    in_start = c.in_first_beat
    if c.intro is not None and c.out_ends_energetic:
        in_start = c.intro.end   # don't drop the energy into a quiet intro
    window = MixWindow(out_start=c.tail_start, out_end=c.tail_start, in_start=in_start, in_end=in_start,
                       overlap_bars=0)
    window.instruction = (f"Cut from the outgoing track at {fmt_time(c.tail_start)} straight to the incoming track at "
                          f"{fmt_time(in_start)} on the downbeat.")
    reasons = ["Instant and reliable; no beatmatching needed."]
    if energetic_start:
        reasons.append("The incoming track starts at full energy, so a cut lands with impact.")
    if in_start != c.in_first_beat:
        reasons.append("Skips the incoming intro so the energy doesn't dip.")
    return TechniqueResult("Cut", round(score, 1), reasons, window)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def plan_transition(out_track, in_track, out_structure: Optional[StructureAnalysis] = None,
                    in_structure: Optional[StructureAnalysis] = None) -> TransitionPlan:
    """Recommend how and where to mix from ``out_track`` into ``in_track``.

    1. Measure the pair once (_context).
    2. Score all seven techniques with their rules.
    3. If either structure is unknown, halve the breakdown and drop techniques,
       since they depend entirely on predicted sections.
    4. Sort by score (ties broken by the fixed TECHNIQUES order, so the result is
       always the same for the same pair).
    5. Write the factual summary lines (tempo and pitch adjustment, key relation,
       energy change, outro and intro lengths) plus warnings about missing structure.
    """
    c = _context(out_track, in_track, out_structure, in_structure)
    results = [_long_blend(c), _short_blend(c), _bass_swap(c), _breakdown(c), _drop(c), _echo_out(c), _cut(c)]
    if c.assumed_out or c.assumed_in:
        # Structure-dependent techniques can't be judged without structure.
        for result in results:
            if result.name in ("Breakdown Transition", "Drop Transition") and result.score > 0:
                result.score = round(result.score * 0.5, 1)
    results.sort(key=lambda r: (-r.score, list(TECHNIQUES).index(r.name)))

    out_bpm, in_bpm = out_track.bpm, in_track.bpm
    factors = []
    if out_bpm > 0 and in_bpm > 0:
        direct_gap = abs(out_bpm - in_bpm) / out_bpm * 100
        tempo_line = f"Tempo: {out_bpm:.1f} → {in_bpm:.1f} BPM, {c.gap:.1f}% apart"
        if direct_gap > c.gap + 1e-9:
            tempo_line += " (half/double-time match)"
        else:
            change = (out_bpm / in_bpm - 1) * 100   # pitch adjustment that makes incoming match outgoing
            if abs(change) >= 0.1:
                tempo_line += f" — pitch the incoming track {change:+.1f}%"
        factors.append(tempo_line + ".")
    else:
        factors.append("Tempo: unknown for at least one track.")
    key_names = {100: "same key", 90: "adjacent on the Camelot wheel", 82: "relative major/minor",
                 65: "adjacent across major/minor", 0: "not harmonically related"}
    factors.append(f"Key: {out_track.camelot} → {in_track.camelot}, {key_names.get(int(c.key_score), 'unknown')} "
                   f"({c.key_score:.0f}/100).")
    direction = "lifts" if c.energy_delta > 0 else "lowers" if c.energy_delta < 0 else "keeps"
    factors.append(f"Energy: {out_track.energy_10} → {in_track.energy_10} ({c.energy_delta:+d}), {direction} the room.")
    if c.assumed_out:
        factors.append(f"Outgoing ending: structure unknown, assuming {ASSUMED_BARS} bars.")
    elif c.outro:
        factors.append(f"Outgoing outro: {_bars_text(c.outro.bars, c.bar)} from {fmt_time(c.outro.start)}.")
    else:
        factors.append(f"Outgoing track has no predicted outro; mixable ending from {fmt_time(c.tail_start)} "
                       f"({c.tail_bars:.0f} bars).")
    if c.assumed_in:
        factors.append(f"Incoming intro: structure unknown, assuming {ASSUMED_BARS} bars.")
    elif c.intro:
        factors.append(f"Incoming intro: {_bars_text(c.intro_bars, c.in_bar)}.")
    else:
        factors.append("Incoming track has no predicted intro; it starts at full energy.")

    warnings = []
    for label, structure in (("outgoing", out_structure), ("incoming", in_structure)):
        if structure is None:
            warnings.append(f"Structure for the {label} track is not analyzed yet; mixing points are approximate.")
        elif not structure.available:
            warnings.append(f"Structure for the {label} track is unavailable ({structure.error}); "
                            "mixing points are approximate.")

    return TransitionPlan(best=results[0], alternatives=results[1:],
                          compatibility=overall_transition_score(out_track, in_track),
                          factors=factors, warnings=warnings,
                          structure_used=not (c.assumed_out or c.assumed_in))
