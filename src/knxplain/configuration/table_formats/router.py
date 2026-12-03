"""Router group filter table: model and bytes, offline only.

Rules: docs/developer/configuration/communication-tables.md, section 2 (Router). Bit logic is shared with the reader of
the filter table.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.masks.filter_table import parse_filter
from knxplain.devices.table_image import TableError, format_group_address, parse_group_address
from knxplain.i18n import t

if TYPE_CHECKING:
    from knxplain.projects.model import ProjectModel

__all__ = ['configured_filter', 'filter_addresses', 'filter_applies', 'filter_configuration', 'format_filter',
           'parse_filter', 'require_coupler_address']

_BITS = 8


def format_filter(addresses: frozenset[int], length: int) -> bytes:
    """Bit field of `length` bytes; address 0 is dropped, an address beyond the field is rejected."""
    result = bytearray(length)
    for address in sorted(addresses - {0}):
        if address >= length * _BITS:
            raise UnsupportedLayout(
                t('The group address {address} does not fit in the filter table of {length} bytes.', address=address,
                  length=length))
        result[address // _BITS] |= 1 << address % _BITS
    return bytes(result)


def filter_addresses(project_model: ProjectModel, coupler_address: str) -> frozenset[int]:
    """Group addresses of all object links of devices below the coupler; 0 is excluded like in the table.

    A line coupler `a.l.0` covers the devices `a.l.x`, an area coupler `a.0.0` all devices of area `a`.
    The coupler's own address never counts as a device below it.
    """
    area, line = _coupler_scope(coupler_address)
    addresses: set[int] = set()
    for info in project_model.objects.values():
        if _below(project_model.individual_address(info.device), area, line):
            addresses.update(_group_address(text) for text in info.group_addresses)
    return frozenset(addresses - {0})


def filter_configuration(project_model: ProjectModel, coupler_address: str) -> dict:
    """Table configuration of a coupler image: the sorted group addresses of its filter table."""
    return {'filter': [format_group_address(a) for a in sorted(filter_addresses(project_model, coupler_address))]}


def configured_filter(configuration) -> frozenset[int]:
    """Group addresses of a coupler table configuration `{'filter': [...]}`; 0 is dropped like in the table."""
    if type(configuration) is not dict or set(configuration) != {'filter'} or type(configuration['filter']) is not list:
        raise TableError(t('A coupler configuration holds exactly the list of the filter table.'))
    return frozenset(_group_address(text) for text in configuration['filter']) - {0}


def require_coupler_address(address: str) -> None:
    """It writes the filter table only for a coupler address `a.l.0` (`IA & 0xFF == 0`, `:281`)."""
    _coupler_scope(address)


def _group_address(text: str) -> int:
    try:
        return parse_group_address(text)
    except (ValueError, AttributeError) as error:
        raise TableError(t('Invalid group address {address} for the filter table.', address=repr(text))) from error


def filter_applies(use: dict | None) -> bool:
    """It skips the filter table only if `GroupFilterTableUse` exists and its value is 0."""
    return use is None or bool(use['in_use'])


def _coupler_scope(address: str) -> tuple[int, int | None]:
    """(area, line) of a coupler address; line is None for an area coupler `a.0.0`."""
    parts = _individual(address)
    if parts is None or parts[2] != 0:
        raise UnsupportedLayout(t('{address} is not a coupler address (line a.l.0 or area a.0.0).', address=address))
    return parts[0], parts[1] or None


def _below(address: str, area: int, line: int | None) -> bool:
    parts = _individual(address)
    if parts is None or parts[2] == 0 or parts[0] != area:
        return False
    return line is None or parts[1] == line


def _individual(address: str) -> tuple[int, int, int] | None:
    try:
        area, line, device = (int(part) for part in address.split('.'))
    except ValueError:
        return None
    return area, line, device
