"""Song-structure analysis checked against synthetic dance tracks whose structure is known.

The songs (tests/synthetic_songs.py) are built bar by bar at 128 BPM, with
four-on-the-floor kicks, off-beat hi-hats, beatless breakdowns and bass-less
build-ups: the cases that previously threw the bar grid off by a beat.
"""
import numpy as np
import pytest

from mixmate.analysis.structure import _regular_bar_grid, analyze_signal, label_sections

from synthetic_songs import BAR, BEAT, CLASSIC, EDM, SR, TAIL, render


@pytest.fixture(scope="module", params=["EDM", "TAIL", "CLASSIC"])
def song(request):
    plan = {"EDM": EDM, "TAIL": TAIL, "CLASSIC": CLASSIC}[request.param]
    audio, truth = render(plan)
    return request.param, analyze_signal(audio, SR), truth


def test_bars_start_on_the_real_downbeats(song):
    name, analysis, _ = song
    assert analysis.available, analysis.error
    bars = np.asarray(analysis.bar_times)
    error = np.abs(bars - np.round(bars / BAR) * BAR)
    # Previously the grid sat a whole beat (0.47 s) or half a beat off.
    assert float(np.median(error)) < 0.1, name
    assert abs(analysis.bpm - 128.0) < 1.5, name


def test_section_boundaries_land_on_the_true_changes(song):
    name, analysis, truth = song
    found = [section.start for section in analysis.sections]
    true_starts = sorted({start for _, _, _, start in truth})
    for start in found:
        assert min(abs(start - t) for t in true_starts) < BEAT, (name, start, true_starts)


def test_labels_follow_the_song(song):
    name, analysis, _ = song
    labels = [section.label for section in analysis.sections]
    assert labels[0] == "Intro" and labels[-1] == "Outro", (name, labels)
    assert "Drop" in labels, (name, labels)
    for index, label in enumerate(labels):     # a build-up always leads into a drop
        if label == "Build-up":
            assert labels[index + 1] == "Drop", (name, labels)
    if name == "CLASSIC":     # intro straight into a drop, then breakdown, build-up and drop again
        assert labels == ["Intro", "Drop", "Breakdown", "Build-up", "Drop", "Outro"], labels
    if name == "TAIL":        # everything quieter after the last drop is outro
        assert labels == ["Intro", "Breakdown", "Build-up", "Drop", "Outro"], labels


def test_bar_grid_fills_beatless_gaps_and_the_tail():
    bars = _regular_bar_grid(np.array([100, 120, 200, 220]), 20.0, 300)
    # Back-filled to the start, the 80-frame gap filled with 3 bars, and extended to the end
    # (the bar at 280 runs to the end of the song at 300).
    assert list(bars) == [0, 20, 40, 60, 80, 100, 120, 140, 160, 180, 200, 220, 240, 260, 280]


def section(energy, bass, slope=0.0):
    return dict(energy=energy, bass=bass, slope=slope, strength=0.8)


def test_bassless_build_up_is_not_called_a_breakdown():
    labels = [label for label, _ in label_sections([
        section(0.3, 0.5), section(0.4, 0.1, slope=0.6), section(0.95, 0.95), section(0.3, 0.4)])]
    assert labels == ["Intro", "Build-up", "Drop", "Outro"]


def test_quiet_parts_after_the_last_drop_are_outro_not_breakdown():
    labels = [label for label, _ in label_sections([
        section(0.3, 0.5), section(0.95, 0.95), section(0.3, 0.1), section(0.2, 0.0)])]
    assert labels == ["Intro", "Drop", "Outro", "Outro"]     # merged into one Outro later
