"""Audio analysis: tag reading, tempo/key/energy/danceability, and song-structure prediction."""
from .audio import AudioAnalyzer
from .metadata import extract_metadata

__all__ = ["AudioAnalyzer", "extract_metadata"]
