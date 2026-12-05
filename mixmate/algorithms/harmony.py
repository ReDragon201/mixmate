"""Harmonic mixing rules: converting keys to the Camelot wheel and scoring how well two songs mix (key, tempo, energy)."""
from __future__ import annotations

from typing import Optional


PITCH_TO_MAJOR = {"C":8,"C#":3,"D":10,"D#":5,"E":12,"F":7,"F#":2,"G":9,"G#":4,"A":11,"A#":6,"B":1}
PITCH_TO_MINOR = {"C":5,"C#":12,"D":7,"D#":2,"E":9,"F":4,"F#":11,"G":6,"G#":1,"A":8,"A#":3,"B":10}


def camelot_code(key: str) -> str:
    """Convert a pitch/mode string such as 'C major' to Camelot notation."""
    if not key or key.strip().lower() in {"unknown", "--"}:
        return "--"
    parts = key.strip().replace("♯", "#").replace("♭", "b").split()
    pitch = parts[0]
    mode = parts[-1].lower() if len(parts) > 1 else "major"

    # The same pitch has separate major (B) and minor (A) Camelot positions.
    number = PITCH_TO_MINOR.get(pitch) if mode.startswith("min") else PITCH_TO_MAJOR.get(pitch)
    letter = "A" if mode.startswith("min") else "B"
    return f"{number}{letter}" if number else "--"


def parse_camelot(code: str) -> Optional[tuple[int, str]]:
    """Parse a Camelot code and reject malformed or unknown values."""
    if not code or code == "--":
        return None
    try:
        number = int(code[:-1])
        letter = code[-1].upper()
        if 1 <= number <= 12 and letter in {"A", "B"}:
            return number, letter
    except (TypeError, ValueError):
        pass
    return None


def circular_key_distance(number_a: int, number_b: int) -> int:
    """Shortest distance around the 12-position Camelot circle.

    The modulo expression handles wraparound: 12 and 1 are adjacent.
    """
    return min(abs(number_a - number_b), 12 - abs(number_a - number_b))


def key_compatibility_score(code_a: str, code_b: str) -> float:
    """Return a 0–100 harmonic compatibility score.

    100: identical code
     90: adjacent number on the same wheel letter
     82: same number, changing major/minor letter
     65: adjacent number across wheel letters
      0: unrelated position
    """
    parsed_a = parse_camelot(code_a)
    parsed_b = parse_camelot(code_b)
    if parsed_a is None or parsed_b is None:
        return 0.0

    number_a, letter_a = parsed_a
    number_b, letter_b = parsed_b

    if number_a == number_b and letter_a == letter_b:
        return 100.0

    distance = circular_key_distance(number_a, number_b)
    if distance == 1 and letter_a == letter_b:
        return 90.0
    if number_a == number_b:
        return 82.0
    if distance == 1:
        return 65.0
    return 0.0


def bpm_compatibility_score(bpm_a: float, bpm_b: float) -> float:
    """Score tempo compatibility, including half-time/double-time mixing.

    Closely matched tempos score highest. A 2:1 or 1:2 relationship is useful
    for DJs mixing, for example 128 BPM with 64 BPM or 64 BPM with 128 BPM.
    """
    if bpm_a <= 0 or bpm_b <= 0:
        return 0.0

    differences = (
        abs(bpm_a - bpm_b),
        abs(bpm_a - bpm_b * 2.0),
        abs(bpm_a - bpm_b / 2.0),
        abs(bpm_a * 2.0 - bpm_b),
        abs(bpm_a / 2.0 - bpm_b),
    )
    close = min(differences)

    if close <= 3:
        return 100.0
    if close <= 8:
        return 75.0
    if close <= 14:
        return 45.0
    return 0.0


def energy_compatibility_score(energy_a: float, energy_b: float) -> float:
    """Score energy difference on a 1–10 scale.

    A difference of zero is maximally smooth. Differences of one remain strong;
    larger differences are gradually penalized to a minimum of 30 points.
    """
    if energy_a <= 0 or energy_b <= 0:
        return 0.0
    difference = abs(float(energy_a) - float(energy_b))
    if difference <= 1:
        return 100.0
    if difference <= 2:
        return 75.0
    if difference <= 4:
        return 55.0
    return 30.0


def overall_transition_score(track_a, track_b) -> float:
    """Combine harmonic, tempo, and energy estimates into a 0–100 score."""
    harmonic = key_compatibility_score(track_a.camelot, track_b.camelot)
    tempo = bpm_compatibility_score(track_a.bpm, track_b.bpm)
    energy_a = getattr(track_a, "energy_10", 0)
    energy_b = getattr(track_b, "energy_10", 0)
    energy = energy_compatibility_score(energy_a, energy_b)

    # 50% key, 35% tempo, 15% energy reflects DJ transition importance.
    return round(max(0.0, min(100.0, 0.50 * harmonic + 0.35 * tempo + 0.15 * energy)), 1)


# Backward-compatible name used by setlist and existing UI code.
compatibility_score = overall_transition_score


def key_relationship(code_a: str, code_b: str) -> str:
    """A DJ-friendly verdict for mixing from key ``code_a`` into ``code_b``.

    Uses the same rules as key_compatibility_score, so the wording always agrees
    with the score: same key, neighbour on the wheel, relative major/minor and
    diagonal moves are named; anything else is a clash, with its distance.
    """
    parsed_a = parse_camelot(code_a)
    parsed_b = parse_camelot(code_b)
    if parsed_a is None or parsed_b is None:
        return "Unknown — track needs analysis"
    number_a, letter_a = parsed_a
    number_b, letter_b = parsed_b
    distance = circular_key_distance(number_a, number_b)
    if distance == 0 and letter_a == letter_b:
        return "Strong — same key"
    if distance == 1 and letter_a == letter_b:
        return f"Strong — neighbouring key ({code_a} → {code_b})"
    if distance == 0:
        return "Strong — relative major/minor"
    if distance == 1:
        return f"Workable — diagonal move ({code_a} → {code_b}), keep the blend short and check by ear"
    return f"Clash — {distance} steps apart on the wheel; use a quick cut or an effect"
