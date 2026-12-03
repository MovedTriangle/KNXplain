"""Determine the character encoding of text parameter values from the encodings KNX allows.

The KNX schema gives TypeText only a size and an optional regex Pattern, no encoding. The device
memory holds raw bytes, so the encoding is read from the data: an encoding stays a candidate only if
every value decodes strictly and fits its Pattern. The verdict names an encoding only when the data
leaves exactly one candidate, or when every value is plain ASCII, which all candidates read alike.
"""
from dataclasses import dataclass
import re
import unicodedata

ALLOWED_ENCODINGS = ("ascii", "utf-8", "iso-8859-1")


@dataclass(frozen=True)
class EncodingVerdict:
    encoding: str | None
    candidates: tuple[str, ...]
    reason: str


def text_bytes(raw: bytes) -> bytes:
    """Text ends at the first zero byte. Padding behind it is not part of the value."""
    return raw.split(b"\0", 1)[0]


def decode_text(text: bytes, encoding: str) -> str | None:
    """Strict decoding. Control characters are not text, so such a value does not fit the encoding."""
    try:
        decoded = text.decode(encoding)
    except UnicodeDecodeError:
        return None
    return None if any(unicodedata.category(char) == "Cc" for char in decoded) else decoded


def fits_pattern(text: str, pattern: str | None) -> bool:
    """The Pattern of a TypeText lists the allowed values. A pattern that cannot be evaluated excludes nothing."""
    if not pattern:
        return True
    try:
        return re.fullmatch(pattern, text) is not None
    except re.error:
        return True


def _fits(encoding: str, text: bytes, pattern: str | None) -> bool:
    decoded = decode_text(text, encoding)
    return decoded is not None and fits_pattern(decoded, pattern)


def determine_encoding(values, patterns=None) -> EncodingVerdict:
    """Encoding for all raw values of one device reading. `patterns` aligns with `values`."""
    texts = [text_bytes(raw) for raw in values]
    patterns = list(patterns) if patterns is not None else [None] * len(texts)
    filled = [(text, pattern) for text, pattern in zip(texts, patterns) if text]
    if not filled:
        return EncodingVerdict(None, ALLOWED_ENCODINGS, "no_values")
    candidates = tuple(
        name for name in ALLOWED_ENCODINGS if all(_fits(name, text, pattern) for text, pattern in filled)
    )
    if all(decode_text(text, "ascii") is not None for text, _ in filled) and "ascii" in candidates:
        return EncodingVerdict("ascii", candidates, "all_ascii")
    if len(candidates) == 1:
        return EncodingVerdict(candidates[0], candidates, "only_candidate")
    return EncodingVerdict(None, candidates, "ambiguous" if candidates else "no_candidate")


def decode_value(raw: bytes, verdict: EncodingVerdict, pattern: str | None = None) -> str | None:
    """Value under the verdict. Without a determined encoding only plain ASCII is certain."""
    text = decode_text(text_bytes(raw), verdict.encoding or "ascii")
    return text if text is not None and fits_pattern(text, pattern) else None
