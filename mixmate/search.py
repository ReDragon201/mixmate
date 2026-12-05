"""Library search: accent-insensitive matching of a query against a song's title, artist and album."""
import re
import unicodedata


def normalize_search_text(value: str) -> str:
    """Convert accented/Unicode text to a lowercase English-searchable form."""
    if not value:
        return ""

    value = str(value).translate(str.maketrans({
        "Æ": "AE", "æ": "ae", "Œ": "OE", "œ": "oe",
        "Ø": "O", "ø": "o", "Ł": "L", "ł": "l",
        "Ð": "D", "ð": "d", "Þ": "TH", "þ": "th", "ß": "ss",
    }))

    decomposed = unicodedata.normalize("NFKD", value)
    ascii_approximation = decomposed.encode("ascii", "ignore").decode("ascii")

    # Unicode transliteration handles common Latin names but cannot transliterate
    # all scripts. Retain original letters only when they remain non-punctuation.
    folded = ascii_approximation if ascii_approximation else unicodedata.normalize("NFKC", str(value))
    folded = folded.casefold()

    return " ".join(re.sub(r"[^a-z0-9]+", " ", folded).split())


def matches_search(query: str, *values: str) -> bool:
    """Return whether a normalized query appears in normalized searchable values."""
    normalized_query = normalize_search_text(query)
    if not normalized_query:
        return True
    normalized_values = normalize_search_text(" ".join(str(value or "") for value in values))
    return normalized_query in normalized_values
