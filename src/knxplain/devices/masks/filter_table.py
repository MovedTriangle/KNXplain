"""Coupler bitmaps, Resources §5: low bit first, broadcast zero excluded."""
from xml.etree import ElementTree as E
from knxplain.devices.masks.resources import ResourceAccess, require_loaded
from knxplain.devices.tables import format_group_address


def parse_filter(raw: bytes) -> frozenset[int]:
    """Group addresses set in the bit field: bit `GA % 8` of byte `GA // 8`; address 0 is never part of it."""
    return frozenset(octet * 8 + bit for octet, value in enumerate(raw) for bit in range(8)
                     if value & (1 << bit) and octet * 8 + bit != 0)


async def read_filter(access, profile):
    resources = ResourceAccess(access, profile)
    declared = {E.fromstring(r).get('Name') for r in profile.resources}
    state = 'GroupFilterTableLoadStatus' in declared
    if state:
        await require_loaded(resources, ('GroupFilterTableLoadStatus',))
    raw = await resources.read('GroupFilterTable')
    if state:
        await require_loaded(resources, ('GroupFilterTableLoadStatus',))
    use = await resources.read('GroupFilterTableUse') if 'GroupFilterTableUse' in declared else None
    return {'raw': raw.hex(), 'size': len(raw),
            'use': None if use is None else {'raw': use.hex(), 'in_use': any(use)},
            'group_addresses': [format_group_address(address) for address in sorted(parse_filter(raw))]}
