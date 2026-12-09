"""Captured memory bytes of a snapshot, keyed by address and size, for before/after job comparisons."""

from knxplain.downloads.markers import marker_at
from knxplain.i18n import t


def memory_regions(source, kinds, skip=None):
    """(address, size, data_hex) of every captured segment of the named kinds, sorted.

    Older captures include group tables in segments; fresh captures name them separately. Every captured byte is
    compared regardless of its label. `skip(segment)` returns True for a segment the caller has checked itself.
    """
    result = {}
    for kind in kinds:
        for segment in source.get(kind, []):
            if skip is not None and skip(segment):
                continue
            key = segment['address'], segment['size']
            if key in result and result[key] != segment['data_hex']:
                raise ValueError(t("Contradictory memory regions."))
            result[key] = segment['data_hex']
    for segment in source.get('supplemental_segments', []):
        result.setdefault((segment['address'], segment['size']), segment['data_hex'])
    _settle_markers(result, source.get('application'))
    return sorted((address, size, data) for (address, size), data in result.items())


def _settle_markers(result, application):
    """A proven ETS download marker (downloads.markers) reads back reset after the restart: the written and the reset
    value compare as the reset value. Any other value stays as it is and differs."""
    for (address, size), data in result.items():
        marker = marker_at(application, address, size)
        if marker is not None and data in {marker.written_hex, marker.readback_hex}:
            result[address, size] = marker.readback_hex
