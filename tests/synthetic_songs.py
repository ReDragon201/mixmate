"""Synthetic dance track with a known structure, for checking the structure analysis."""
import numpy as np

SR = 22050
BPM = 128.0
BEAT = 60.0 / BPM
BAR = 4 * BEAT


def _kick(n):
    t = np.arange(n) / SR
    return np.sin(2 * np.pi * (50 + 80 * np.exp(-t * 30)) * t) * np.exp(-t * 9)


def _hat(n, rng):
    t = np.arange(n) / SR
    noise = rng.standard_normal(n)
    noise = np.diff(noise, prepend=0)  # crude high-pass
    return noise * np.exp(-t * 60) * 0.25


def render(plan, seed=0, beatless_gap=False):
    """plan: list of (label, bars, dict(kick, hat, bass, pad, riser, gain))."""
    rng = np.random.default_rng(seed)
    total_bars = sum(bars for _, bars, _ in plan)
    n = int(total_bars * BAR * SR) + SR
    y = np.zeros(n)
    bar_index = 0
    truth = []
    for label, bars, parts in plan:
        start = bar_index * BAR
        truth.append((label, bar_index, bars, round(start, 2)))
        for b in range(bars):
            bar_start = (bar_index + b) * BAR
            progress = (b + 1) / bars
            for beat in range(4):
                t0 = int((bar_start + beat * BEAT) * SR)
                if parts.get("kick"):
                    k = _kick(int(0.3 * SR)) * parts["kick"]
                    y[t0:t0 + k.size] += k[: max(0, min(k.size, n - t0))]
                if parts.get("hat"):
                    h0 = int((bar_start + (beat + 0.5) * BEAT) * SR)
                    h = _hat(int(0.08 * SR), rng) * parts["hat"]
                    y[h0:h0 + h.size] += h[: max(0, min(h.size, n - h0))]
            s0, s1 = int(bar_start * SR), int((bar_start + BAR) * SR)
            t = np.arange(s1 - s0) / SR
            if parts.get("bass"):
                y[s0:s1] += parts["bass"] * 0.5 * np.sign(np.sin(2 * np.pi * 55 * t)) * (0.6 + 0.4 * np.sin(2 * np.pi * t / BEAT) ** 2)
            if parts.get("pad"):
                chord = sum(np.sin(2 * np.pi * f * t) for f in (220, 277.2, 329.6, 440))
                y[s0:s1] += parts["pad"] * 0.08 * chord
            if parts.get("riser"):
                level = parts["riser"] * (0.15 + 0.85 * progress)
                y[s0:s1] += level * 0.35 * np.diff(rng.standard_normal(s1 - s0 + 1))
                for sixteenth in range(16 if progress > 0.5 else 8):
                    r0 = int((bar_start + sixteenth * BAR / (16 if progress > 0.5 else 8)) * SR)
                    snare = rng.standard_normal(int(0.05 * SR)) * level * 0.4 * np.exp(-np.arange(int(0.05 * SR)) / SR * 50)
                    y[r0:r0 + snare.size] += snare[: max(0, min(snare.size, n - r0))]
        bar_index += bars
    y /= np.max(np.abs(y)) + 1e-9
    return (y * 0.9).astype(np.float32), truth


EDM = [
    ("Intro", 16, dict(kick=1.0, hat=0.6)),
    ("Groove", 16, dict(kick=1.0, hat=1.0, bass=0.5, pad=0.4)),
    ("Breakdown", 16, dict(pad=1.0)),
    ("Build-up", 8, dict(riser=1.0, pad=0.6)),
    ("Drop", 16, dict(kick=1.3, hat=1.0, bass=1.2, pad=0.8)),
    ("Groove", 16, dict(kick=1.0, hat=1.0, bass=0.5, pad=0.4)),
    ("Outro", 16, dict(kick=1.0, hat=0.5)),
]
# Long, quiet tail after the last drop (common in extended mixes).
TAIL = [
    ("Intro", 16, dict(kick=1.0, hat=0.6)),
    ("Breakdown", 8, dict(pad=1.0)),
    ("Build-up", 8, dict(riser=1.0, pad=0.4)),
    ("Drop", 24, dict(kick=1.3, hat=1.0, bass=1.2, pad=0.8)),
    ("Outro", 8, dict(kick=0.8, hat=0.6, pad=0.3)),
    ("Outro", 8, dict(pad=0.6)),
]
# Intro straight into a drop, and bass-less build-ups (the common real-world shape).
CLASSIC = [
    ("Intro", 16, dict(kick=1.0, hat=0.6)),
    ("Drop", 16, dict(kick=1.3, hat=1.0, bass=1.2, pad=0.6)),
    ("Breakdown", 16, dict(pad=1.0)),
    ("Build-up", 8, dict(riser=0.8, pad=0.3)),
    ("Drop", 16, dict(kick=1.3, hat=1.0, bass=1.2, pad=0.8)),
    ("Outro", 16, dict(kick=1.0, hat=0.5)),
]
