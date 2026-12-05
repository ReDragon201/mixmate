"""Audio analysis with librosa: tempo (BPM), musical key, energy and danceability."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Bump whenever the analysis changes in a way that makes saved results stale, so the
# app can offer to re-analyze older tracks. 2 = new danceability formula.
ANALYSIS_VERSION = 2


@dataclass(slots=True)
class AnalysisResult:
    """What AudioAnalyzer.analyze measured for one song.

    ``available`` is False when the file could not be decoded; the other fields
    then hold safe placeholder values (BPM 0, key "Unknown").
    """
    bpm: float
    key: str
    mode: str
    camelot: str
    duration: float
    energy: float
    energy_10: int
    danceability: float
    available: bool = True


class AudioAnalyzer:
    """Estimate tempo, key, energy, and danceability with librosa."""

    PITCH_CLASSES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

    MAJOR_TO_CAMELOT = {"C":"8B", "C#":"3B", "D":"10B", "D#":"5B", "E":"12B", "F":"7B", "F#":"2B", "G":"9B", "G#":"4B", "A":"11B", "A#":"6B", "B":"1B"}
    MINOR_TO_CAMELOT = {"C":"5A", "C#":"12A", "D":"7A", "D#":"2A", "E":"9A", "F":"4A", "F#":"11A", "G":"6A", "G#":"1A", "A":"8A", "A#":"3A", "B":"10A"}

    def analyze(self, path: str) -> AnalysisResult:
        """Analyse one audio file and never raise: failures return available=False.

        Steps (on the first 3 minutes, mono, 22 050 Hz, which is plenty for these features):
        1. Tempo: librosa's beat tracker gives the BPM and the beat positions;
           normalize_bpm folds half/double-time readings into 70–160.
        2. Key: a chromagram gives how much of each of the 12 pitch classes is
           present. That profile is correlated with the Krumhansl–Schmuckler major
           and minor key profiles rotated to every tonic; the best match is the key,
           which is then converted to its Camelot code.
        3. Energy: loudness (RMS), rhythmic activity (onset strength) and brightness
           (spectral centroid) are combined by calculate_energy into 0–1, then mapped to 1–10.
        4. Danceability: beat periodicity, bass share and tempo suitability.
        """
        try:
            import librosa

            y, sr = librosa.load(path, sr=22050, mono=True, duration=180)
            if y.size == 0:
                raise ValueError("Audio file contained no samples")

            tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
            bpm = self.normalize_bpm(float(np.asarray(tempo).reshape(-1)[0]))

            chroma = librosa.feature.chroma_cqt(y=y, sr=sr)
            pitch_profile = np.mean(chroma, axis=1)
            major_profile = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
            minor_profile = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

            major_scores = np.array([np.corrcoef(pitch_profile, np.roll(major_profile, pitch))[0, 1] for pitch in range(12)])
            minor_scores = np.array([np.corrcoef(pitch_profile, np.roll(minor_profile, pitch))[0, 1] for pitch in range(12)])
            major_tonic = int(np.argmax(major_scores))
            minor_tonic = int(np.argmax(minor_scores))

            if float(np.max(major_scores)) >= float(np.max(minor_scores)):
                tonic = major_tonic
                mode = "major"
            else:
                tonic = minor_tonic
                mode = "minor"

            pitch = self.PITCH_CLASSES[tonic]
            camelot = self.MAJOR_TO_CAMELOT[pitch] if mode == "major" else self.MINOR_TO_CAMELOT[pitch]

            duration = float(len(y) / sr)
            rms = librosa.feature.rms(y=y)[0]
            onset = librosa.onset.onset_strength(y=y, sr=sr)
            centroid = librosa.feature.spectral_centroid(y=y, sr=sr)[0]
            energy_fraction = self.calculate_energy(rms, onset, centroid)
            energy_10 = max(1, min(10, int(round(1 + energy_fraction * 9))))

            danceability = self.calculate_danceability(
                self.beat_periodicity(onset, beat_frames),
                self.low_end_share(y, sr),
                bpm,
            )

            return AnalysisResult(
                bpm=bpm,
                key=f"{pitch} {mode}",
                mode=mode,
                camelot=camelot,
                duration=duration,
                energy=energy_fraction,
                energy_10=energy_10,
                danceability=danceability,
                available=True,
            )
        except Exception:
            return AnalysisResult(
                bpm=0.0, key="Unknown", mode="Unknown", camelot="--",
                duration=0.0, energy=0.0, energy_10=1,
                danceability=0.0, available=False,
            )

    @staticmethod
    def normalize_bpm(bpm: float) -> float:
        """Fold a tempo into the 70–160 BPM range by doubling or halving it.

        Beat trackers often report half or double the tempo a DJ would count
        (e.g. 62 instead of 124); doubling/halving fixes that without changing the beat grid.
        """
        if bpm <= 0:
            return 0.0
        while bpm < 70:
            bpm *= 2
        while bpm > 160:
            bpm /= 2
        return round(bpm, 1)

    @staticmethod
    def calculate_energy(rms, onset=None, centroid=None) -> float:
        """Estimate DJ energy using loudness, rhythmic intensity, and brightness."""
        rms = np.asarray(rms, dtype=float)
        if rms.size == 0:
            return 0.0

        mean_rms = float(np.mean(rms))
        rms_db = 20.0 * np.log10(max(mean_rms, 1e-8))
        loudness_score = float(np.clip((rms_db + 45.0) / 35.0, 0.0, 1.0))

        onset_score = 0.0
        if onset is not None:
            onset_values = np.asarray(onset, dtype=float)
            if onset_values.size:
                onset_mean = float(np.mean(onset_values))
                onset_score = float(np.clip(onset_mean / 2.0, 0.0, 1.0))

        brightness_score = 0.0
        if centroid is not None:
            centroid_values = np.asarray(centroid, dtype=float)
            if centroid_values.size:
                mean_centroid = float(np.mean(centroid_values))
                brightness_score = float(np.clip(mean_centroid / 5000.0, 0.0, 1.0))

        energy = 0.55 * loudness_score + 0.30 * onset_score + 0.15 * brightness_score
        return round(float(np.clip(energy, 0.0, 1.0)), 3)

    @staticmethod
    def energy_to_scale(energy: float) -> int:
        """Convert energy float [0,1] to a scale of 1-10."""
        return int(np.clip(energy * 10, 0, 10))

    # ----- Danceability ---------------------------------------------------
    # Three parts, each scaled to 0..1:
    #   groove (50%): how strongly the song's hits repeat at the beat period
    #   bass   (30%): how much of the sound is kick/bass (below 150 Hz)
    #   tempo  (20%): whether the BPM is in a comfortable dancing range
    # The ranges below were chosen so typical dance/pop tracks land around 60–95%
    # while beatless or irregular audio lands near 0–20%.
    GROOVE_RANGE = (0.10, 0.75)
    BASS_RANGE = (0.10, 0.75)
    BASS_CUTOFF_HZ = 150.0
    DANCE_TEMPO_RANGE = (95.0, 135.0)

    @staticmethod
    def _scale(value: float, low: float, high: float) -> float:
        """Map ``value`` linearly from [low, high] onto [0, 1], clamping values outside the range."""
        return float(np.clip((value - low) / (high - low), 0.0, 1.0))

    @staticmethod
    def beat_periodicity(onset, beat_frames) -> float:
        """How strongly the onset envelope repeats every beat (0..1).

        Autocorrelation compares the rhythm with a copy of itself shifted by one beat.
        A song whose drums hit in the same place every beat correlates strongly; random
        or sustained sound does not. Unlike checking that beat *times* are evenly spaced
        (the beat tracker always produces an even grid, even for noise), this measures
        whether the audio itself actually has a repeating pulse.
        """
        onset = np.asarray(onset, dtype=float)
        beat_frames = np.asarray(beat_frames)
        if onset.size < 4 or beat_frames.size < 3:
            return 0.0
        period = float(np.median(np.diff(beat_frames)))
        if period < 1:
            return 0.0
        envelope = onset - onset.mean()
        autocorrelation = np.correlate(envelope, envelope, mode="full")[envelope.size - 1:]
        if autocorrelation[0] <= 0:
            return 0.0
        autocorrelation = autocorrelation / autocorrelation[0]
        low = int(max(1, period - 2))
        high = int(min(autocorrelation.size - 1, period + 2))
        if high < low:
            return 0.0
        return float(np.clip(np.max(autocorrelation[low:high + 1]), 0.0, 1.0))

    @classmethod
    def low_end_share(cls, y, sr: int) -> float:
        """Fraction of the song's power below BASS_CUTOFF_HZ (kick drum and bass)."""
        import librosa

        power = np.abs(librosa.stft(np.asarray(y, dtype=np.float32), n_fft=2048, hop_length=512)) ** 2
        total = float(power.sum())
        if total <= 0:
            return 0.0
        freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
        return float(power[freqs < cls.BASS_CUTOFF_HZ].sum() / total)

    @classmethod
    def tempo_suitability(cls, bpm: float) -> float:
        """1.0 inside the comfortable dance range, easing to 0.5 about 25 BPM outside it."""
        if bpm <= 0:
            return 0.0
        low, high = cls.DANCE_TEMPO_RANGE
        if low <= bpm <= high:
            return 1.0
        distance = (low - bpm) if bpm < low else (bpm - high)
        return float(max(0.0, 1.0 - 0.5 * distance / 25.0))

    @classmethod
    def calculate_danceability(cls, periodicity: float, low_share: float, bpm: float) -> float:
        """Combine the three danceability measurements into one 0–1 score.

        Each raw measurement is first rescaled to 0–1 with its calibrated range, then
        weighted: 50% groove (beat periodicity), 30% bass share, 20% tempo suitability.
        """
        groove = cls._scale(periodicity, *cls.GROOVE_RANGE)
        bass = cls._scale(low_share, *cls.BASS_RANGE)
        tempo = cls.tempo_suitability(bpm)
        return round(float(np.clip(0.5 * groove + 0.3 * bass + 0.2 * tempo, 0.0, 1.0)), 3)
