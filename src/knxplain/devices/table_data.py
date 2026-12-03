"""Raw tables retain their selected layout and dispatch to that layout's decoder."""
from dataclasses import dataclass
from typing import Literal
from knxplain.devices.tables import DeviceTables
from knxplain.devices.table_image import TableImage
from knxplain.devices.masks.system7.schema import parse_memory_tables, parse_memory_image
from knxplain.devices.masks.system_b.schema import (
    parse_property_tables,
    parse_compact_property_tables,
    parse_property_image,
    parse_compact_property_image,
)
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.i18n import t


@dataclass(frozen=True, slots=True)
class RawTables:
    """The tables exactly as stored in the device. For the memory layout also where they live in memory."""

    layout: Literal["property", "property_compact", "memory"]
    address: bytes
    association: bytes
    address_location: int | None = None
    association_location: int | None = None
    # PL memory tables (System 1 flavour Bcu1PL): bit 15 of a group address entry marks a group responder.
    pl: bool = False

    def __post_init__(self):
        if self.layout not in {'memory', 'property', 'property_compact'}:
            raise UnsupportedLayout(t("Unknown table layout {layout}.", layout=repr(self.layout)))
        if self.pl and self.layout != 'memory':
            raise UnsupportedLayout(t("PL group responders exist only in memory tables."))

    def decode(self) -> DeviceTables:
        if self.layout == "property":
            return parse_property_tables(self.address, self.association)
        if self.layout == "property_compact":
            return parse_compact_property_tables(self.address, self.association)
        return parse_memory_tables(self._addresses(), self.association)

    def _addresses(self) -> bytes:
        """Group address entries without the PL responder bit; the own address (entry 0) stays."""
        if not self.pl:
            return self.address
        raw = bytearray(self.address)
        for offset in range(3, len(raw) - 1, 2):
            raw[offset] &= 0x7F
        return bytes(raw)

    def image(self) -> TableImage:
        if self.layout == "property":
            return parse_property_image(self.address, self.association)
        if self.layout == "property_compact":
            return parse_compact_property_image(self.address, self.association)
        return parse_memory_image(self.address, self.association)
