"""Selection of the communication table formatter.

Rules: docs/developer/configuration/communication-tables.md, section 3. Families whose formatter is not implemented yet
are rejected.
"""
from __future__ import annotations

from knxplain.configuration.group_objects import FLAG_BITS
from knxplain.configuration.table_formats.base import (
    Formatter,
    TableBytes,
    TableCapacityError,
    resource_flavour,
    table_address,
)
from knxplain.configuration.table_formats.system1 import System1, configuration_bits, pl_group_responders
from knxplain.configuration.table_formats.system2 import System2, System300Legacy
from knxplain.configuration.table_formats.system7 import System7
from knxplain.configuration.table_formats.system300 import System300
from knxplain.configuration.table_formats.system_b import SystemB
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.i18n import t
from knxplain.products.application import _local_name, management_model

__all__ = ['ASSOCIATION_POINTER', 'Formatter', 'TableBytes', 'TableCapacityError', 'fixed_flags', 'formatter_for',
           'formatter_name', 'has_association_pointer', 'pl_group_responders']

ASSOCIATION_POINTER = 0x111
POINTER_PAGE = range(0x100, 0x200)
_ROUTER_MASK, _ROUTER_FAMILY = 0x0F00, 0x0900
_MODELS = {'Bcu1': 'System1', 'Bcu2': 'System2', 'BimM112': 'System7', 'SystemB': 'SystemB'}
_FORMATTERS = {'SystemB': SystemB, 'System7': System7, 'System2': System2, 'System300Legacy': System300Legacy,
               'System1': System1, 'System300': System300}
_SEGMENT_SELECTOR = 0x20
_FIXED_BITS = {'SystemB': 0, 'System7': _SEGMENT_SELECTOR, 'System2': _SEGMENT_SELECTOR,
               'System300Legacy': _SEGMENT_SELECTOR, 'System300': _SEGMENT_SELECTOR}


def formatter_name(app) -> str | None:
    """Formatter of the application's mask; None when it has none for its management model."""
    if app.mask_version is not None and app.mask_version & _ROUTER_MASK == _ROUTER_FAMILY:
        return 'Router'
    model = management_model(app)
    if model == 'PropertyBased':
        return _property_based(app)
    return _MODELS.get(model)


def _property_based(app) -> str | None:
    """Selected by the mask's table flavours."""
    if _has_flavour(app, 'GroupObjectTable_System300'):
        return 'System300'
    return 'System300Legacy' if _has_flavour(app, 'GroupObjectTable_Bcu2') else None


def formatter_for(app, *, four_byte_associations: bool = False) -> Formatter:
    """Formatter instance; `four_byte_associations` of the device."""
    name = formatter_name(app)
    factory = _FORMATTERS.get(name)
    if factory is None:
        if name is None:
            raise UnsupportedLayout(t('The mask has no table formatter (none).'))
        raise UnsupportedLayout(t('The mask has no table formatter ({name}).', name=name))
    return factory(four_byte_associations=four_byte_associations)


def fixed_flags(app) -> frozenset[str]:
    """Flags whose bit the mask's formatter sets or keeps from the device; a project change of them has no effect."""
    name = formatter_name(app)
    if name == 'System1':
        bits = sum(configuration_bits(resource_flavour(app, 'GroupObjectTable')))
    else:
        bits = _FIXED_BITS.get(name, 0)
    return frozenset(flag for flag, bit in FLAG_BITS.items() if bits & 1 << (bit - 8))


def has_association_pointer(app) -> bool:
    """SetByte 273: System 1 always, System 2 only for a nominal association table in page 1."""
    name = formatter_name(app)
    return name == 'System1' or name == 'System2' and table_address(app, 'AssociationTable') in POINTER_PAGE


def _has_flavour(app, flavour: str) -> bool:
    """System300 masks with property tables declare `GroupObjectTable_System300`; others use the memory format."""
    definition = app.mask_definition
    return definition is not None and any(
        _local_name(e.tag) == 'ResourceType' and e.get('Flavour') == flavour for e in definition.iter())
