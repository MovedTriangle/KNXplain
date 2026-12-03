"""Lossless eight-octet PID27 records, independent of memory addressing.

Resources v01.10.01 §4.2.27, Tables 12/13: size, control, access, CRC.
Numeric fields use the existing KNX big-endian decoding convention. Parsing
does not validate addresses, grant access, select a CRC algorithm, or approve
reserved control bits. Keep the raw record even when its semantics are unknown.
"""
from dataclasses import dataclass

from knxplain.i18n import t


@dataclass(frozen=True)
class MCBRecord:
    raw: bytes

    def __post_init__(self):
        if type(self.raw) is not bytes:
            raise TypeError('Immutable MCB bytes required')  # i18n-ok: technical
        if len(self.raw) != 8:
            raise ValueError(t("An MCB element must contain exactly eight octets"))

    @property
    def size(self) -> int:
        return int.from_bytes(self.raw[:4], 'big')

    @property
    def crc_control(self) -> int:
        return self.raw[4]

    @property
    def reserved_control_bits(self) -> int:
        return self.crc_control & 0xfe

    @property
    def mutable_after_load(self) -> bool:
        return bool(self.crc_control & 1)

    @property
    def read_level(self) -> int:
        return self.raw[5] >> 4

    @property
    def write_level(self) -> int:
        return self.raw[5] & 15

    @property
    def crc16(self) -> int:
        return int.from_bytes(self.raw[6:], 'big')


def parse_mcb_records(raw: bytes, *, count: int) -> tuple[MCBRecord, ...]:
    """Parse element data only; no count prefix, headers or padding are removed.

    Count is supplied explicitly by the property capture. Zero-sized segments
    and reserved control bits remain inspectable; callers must independently
    reject unsupported values before using a record's range or CRC.
    """
    if type(raw) is not bytes:
        raise TypeError('Immutable MCB bytes required')  # i18n-ok: technical
    if type(count) is not int or count < 1:
        raise ValueError(t("Positive integer MCB element count required"))
    if len(raw) != count * 8:
        raise ValueError(t("MCB data length must equal count times eight octets"))
    return tuple(MCBRecord(raw[offset:offset + 8]) for offset in range(0, len(raw), 8))
