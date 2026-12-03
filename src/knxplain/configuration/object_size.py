"""Size, priority and flag codes of a communication object.

Source: docs/developer/configuration/communication-tables.md, sections `GetObjectSizeCode` and `PackObjectFlags`.
"""
import re

from knxplain.configuration.group_objects import FLAG_BITS

_SIZE = re.compile(r"(\d+) (Bit|Bytes?)")
_BYTE_CODES = (1, 2, 3, 4, 6, 8, 10, 14, 5, 7, 9, 11, 12, 13)
_FIRST_BYTE_CODE = 7
_LONG_BYTES, _LONG_OFFSET = range(15, 249), 6
_LONGEST_BYTES, _LONGEST_CODE = 252, 255
_LEGACY_VAR_DATA_CODE = 15
_PRIORITY_CODES = {"High": 1, "Alert": 2, "Low": 3}
_FLAG_MASKS = {name: 1 << (bit - 8) for name, bit in FLAG_BITS.items()}


def size_code(object_size: str | None) -> int:
    """Size code for the `ObjectSize` text of the product, 0 when it is missing or not a known size."""
    if object_size == "LegacyVarData":
        return _LEGACY_VAR_DATA_CODE
    match = _SIZE.fullmatch(object_size or "")
    if match is None:
        return 0
    amount = int(match.group(1))
    if match.group(2) == "Bit":
        return amount - 1 if 1 <= amount <= 7 else 0
    if amount in _BYTE_CODES:
        return _FIRST_BYTE_CODE + _BYTE_CODES.index(amount)
    if amount in _LONG_BYTES:
        return amount + _LONG_OFFSET
    return _LONGEST_CODE if amount == _LONGEST_BYTES else 0


def priority_code(priority: str | None) -> int:
    """Two-bit priority code, 0 for an absent or unknown priority."""
    return _PRIORITY_CODES.get(priority or "", 0)


def pack_flags(flags: dict[str, bool], priority: str | None) -> int:
    """Flag byte of one object: the six flags in bits 7..2 and the priority code in bits 1..0."""
    value = sum(mask for name, mask in _FLAG_MASKS.items() if flags.get(name))
    return value | priority_code(priority)
