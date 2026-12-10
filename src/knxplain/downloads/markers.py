"""ETS download markers proven on hardware: bytes ETS writes and the firmware changes after the restart.

A real job may write such a segment although the reading holds it only as a supplemental segment, and the check after
the job accepts the written or the reset value. Each entry needs a capture of an ETS download as evidence.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class DownloadMarker:
    application: str
    segment: str
    address: int
    size: int
    written_hex: str
    readback_hex: str
    evidence: str


MARKERS: tuple[DownloadMarker, ...] = (
    DownloadMarker(
        application='M-0008_A-20CD-11-777D-O000A',
        segment='M-0008_A-20CD-11-777D-O000A_AS-4BAD',
        address=0x4BAD,
        size=2,
        written_hex='0101',
        readback_hex='0001',
        evidence='docs/developer/programming/download-markers.md',
    ),
)


def marker_for(application: str, segment: str) -> DownloadMarker | None:
    return next((m for m in MARKERS if (m.application, m.segment) == (application, segment)), None)


def marker_at(application: str, address: int, size: int) -> DownloadMarker | None:
    return next((m for m in MARKERS if (m.application, m.address, m.size) == (application, address, size)), None)


def accepted_after_restart(application: str, address: int, size: int, written_hex: str) -> set[str]:
    """Values a reading after the restart may hold for bytes the job wrote."""
    marker = marker_at(application, address, size)
    if marker is None or written_hex != marker.written_hex:
        return {written_hex}
    return {marker.written_hex, marker.readback_hex}
