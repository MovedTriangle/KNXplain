"""Editable image of a device's address and association tables, with byte exact serialization.

Layouts seen in this installation, verified against real devices:
- "property" (mask 0x07B0): group addresses as 2 byte elements, associations as 2+2 byte elements (TSAP, ASAP).
- "memory" (mask 0x0705): address table = 1 byte count (including the device's own address), own address,
  then group addresses; association table = 1 byte count, then 1+1 byte pairs (TSAP, ASAP).
TSAP is the 1 based position of the group address in the group address list (without the own address),
ASAP is the group object number. Both lists are kept sorted: addresses ascending, associations by object number.
"""
from __future__ import annotations

from collections.abc import Iterable
from knxplain.i18n import t
from dataclasses import dataclass
from typing import Literal

Layout = Literal["property", "property_compact", "memory"]
FREE_SLOT = 0xFE


def is_free_slot(tsap: int, count: int) -> bool:
    """A BCU1/BCU2 reserved slot without address: index 0xFE beyond the `count` group addresses links nothing."""
    return tsap == FREE_SLOT and tsap > count


class TableError(ValueError):
    """The tables cannot be decoded, extended or serialized."""


def parse_group_address(text: str) -> int:
    try:
        main, middle, sub = (int(part) for part in text.split("/"))
    except ValueError as error:
        raise TableError(t("Invalid group address {address}.", address=text)) from error
    if not (0 <= main <= 31 and 0 <= middle <= 7 and 0 <= sub <= 255):
        raise TableError(t("Invalid group address {address}.", address=text))
    return (main << 11) | (middle << 8) | sub


def format_group_address(raw: int) -> str:
    return f"{raw >> 11}/{(raw >> 8) & 0x7}/{raw & 0xFF}"


@dataclass(frozen=True, slots=True)
class TableImage:
    layout: Layout
    own_address: int | None
    addresses: tuple[int, ...]
    associations: tuple[tuple[int, int], ...]

    def links(self) -> frozenset[tuple[int, int]]:
        """Pairs (object number, raw group address); a reserved slot without address links nothing."""
        return frozenset((asap, self._address(tsap)) for tsap, asap in self.associations
                         if not is_free_slot(tsap, len(self.addresses)))

    def _address(self, tsap: int) -> int:
        if not 1 <= tsap <= len(self.addresses):
            raise TableError(
                t(
                    "The association points to address index {index}, but the table has {size} addresses.",
                    index=tsap,
                    size=len(self.addresses),
                )
            )
        return self.addresses[tsap - 1]


def serialize(image: TableImage) -> tuple[bytes, bytes]:
    """Encode using the schema that owns this layout; never guess a fallback."""
    from knxplain.devices.masks.system7 import schema as system7
    from knxplain.devices.masks.system_b import schema as system_b
    for schema in (system7, system_b):
        if image.layout in schema.TABLE_LAYOUTS:
            return schema.serialize_tables(image)
    raise TableError(t("Unknown table layout {layout}.", layout=repr(image.layout)))


def add_links(image: TableImage, additions: Iterable[tuple[int, int]]) -> TableImage:
    """Add links (object number, raw group address). Keeps addresses sorted and renumbers the address indices."""
    existing = [(asap, image._address(tsap)) for tsap, asap in image.associations]
    present = set(existing)
    new = [pair for pair in dict.fromkeys(additions) if pair not in present]
    addresses = sorted({*image.addresses, *(address for _, address in new)})
    index = {address: position + 1 for position, address in enumerate(addresses)}
    ordered = sorted(enumerate([*existing, *new]), key=lambda item: (item[1][0], item[0]))
    return TableImage(
        image.layout,
        image.own_address,
        tuple(addresses),
        tuple((index[address], asap) for _, (asap, address) in ordered),
    )
