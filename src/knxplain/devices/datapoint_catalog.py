"""Shared, versioned DPT reference data; never a device capability or write grant."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any

from knxplain.i18n import t


@lru_cache(maxsize=1)
def datapoint_catalog() -> dict[str, Any]:
    """Load the reference once, independently of projects and bus state."""
    resource = files("knxplain.devices").joinpath("data/datapoint_catalog.json")
    return json.loads(resource.read_text(encoding="utf-8"))


def canonical_dpt(value: str) -> str | None:
    """Normalize an explicit main/subtype without guessing a missing subtype."""
    match = re.fullmatch(r"([0-9]{1,5})\.([0-9]{1,5})", value.strip())
    if not match:
        return None
    main, sub = (int(part) for part in match.groups())
    if main > 65535 or sub > 65535:
        return None
    return f"{main}.{sub:03d}"


@lru_cache(maxsize=1)
def _by_id() -> dict[str, dict[str, Any]]:
    return {entry["id"]: entry for entry in datapoint_catalog()["entries"]}


def describe_datapoint(value: str) -> dict[str, Any] | None:
    """Return an exact catalog match; unknown and main-only types stay unknown."""
    return _by_id().get(canonical_dpt(value))


def datapoint_source_path() -> Path:
    """Installed wheels unpack resources alongside this package."""
    return Path(str(files("knxplain.devices").joinpath("data/datapoint_types.pdf")))


@lru_cache(maxsize=1)
def _entries_with_codec_support() -> tuple[dict[str, Any], ...]:
    from xknx.dpt import DPTBase

    entries = []
    for entry in datapoint_catalog()["entries"]:
        main, sub = (int(part) for part in entry["id"].split("."))
        codec = DPTBase.transcoder_by_dpt(main, sub)
        entries.append({**entry, "library_codec_available": codec is not None})
    return tuple(entries)


def catalog_with_codec_support() -> dict[str, Any]:
    """Report installed library coverage separately from normative documentation. Only the entries are cached: the note
    is text."""
    entries = list(_entries_with_codec_support())
    return {
        "source": datapoint_catalog()["source"],
        "entries": entries,
        "codec_note_de": t(
            "Library support is not a complete proof by tests. This catalog does not implement an automatic "
            "conversion between different DPTs."
        ),
        "library_codec_count": sum(entry["library_codec_available"] for entry in entries),
    }
