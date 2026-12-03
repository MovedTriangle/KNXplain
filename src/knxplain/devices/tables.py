"""Decode a device's address and association tables and compare them with the project. Pure logic, no I/O."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

Raw = dict[str, Any]


@dataclass(frozen=True, slots=True)
class DeviceTables:
    """What a device holds: group addresses and links (group object number, group address)."""

    own_address: str | None
    group_addresses: tuple[str, ...]
    links: frozenset[tuple[int, str]]


@dataclass(frozen=True, slots=True)
class TableDiff:
    missing_in_device: tuple[tuple[int, str], ...]
    extra_in_device: tuple[tuple[int, str], ...]

    @property
    def matches(self) -> bool:
        return not self.missing_in_device and not self.extra_in_device


def format_group_address(raw: int) -> str:
    return f"{raw >> 11}/{(raw >> 8) & 0x7}/{raw & 0xFF}"


def format_individual_address(raw: int) -> str:
    return f"{raw >> 12}.{(raw >> 8) & 0xF}.{raw & 0xFF}"


def _words(data: bytes) -> list[int]:
    return [int.from_bytes(data[i : i + 2], "big") for i in range(0, len(data) - 1, 2)]


def _links(group_addresses: list[str], pairs: list[tuple[int, int]]) -> frozenset[tuple[int, str]]:
    """Resolve (address index, object number) pairs. Index 1 is the first group address."""
    return frozenset((obj, group_addresses[index - 1]) for index, obj in pairs if 1 <= index <= len(group_addresses))


def expected_tables(raw: Raw, device_id: str) -> DeviceTables:
    """The tables the project says this device should hold."""
    links: set[tuple[int, str]] = set()
    for object_id in raw["devices"][device_id]["communication_object_ids"]:
        obj = raw["communication_objects"][object_id]
        links.update((obj["number"], address) for address in obj["group_address_links"])
    return DeviceTables(
        raw["devices"][device_id]["individual_address"], tuple(sorted({a for _, a in links})), frozenset(links)
    )


def compare_tables(actual: DeviceTables, expected: DeviceTables) -> TableDiff:
    return TableDiff(
        missing_in_device=tuple(sorted(expected.links - actual.links)),
        extra_in_device=tuple(sorted(actual.links - expected.links)),
    )
