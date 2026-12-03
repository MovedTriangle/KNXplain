"""CRC verification primitive for an explicitly supplied segment binding.

Family-specific allocation selection and capture evidence live with System 7.
"""
from knxplain.configuration.crc import crc16_ccitt_false
from knxplain.i18n import t


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def validate_segment_crc(raw: bytes, binding: dict) -> None:
    """Captured absolute0705 convention only; never select a System-B CRC."""
    _check(len(raw) == binding["size"] and crc16_ccitt_false(raw) == binding["crc16"],
           t("The device checksum of the memory region read does not match (MCB CRC)."))
