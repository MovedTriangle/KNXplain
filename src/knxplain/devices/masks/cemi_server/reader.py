"""cEMI server object (type 8), Resources §4.7; no application tables."""
from xml.etree.ElementTree import Element

from knxplain.devices.masks.resources import ResourceAccess, exact


async def read_info(access, profile):
    index = await ResourceAccess(access, profile).object_index(
        Element('Location', AddressSpace='Property', InterfaceObjectRef='8')
    )
    result = {'object_index': index, 'properties': {}}
    for name, pid, width in (('medium_type', 51, 2), ('communication_mode', 52, 1), ('medium_availability', 53, 2)):
        raw = exact(await access.property(index, pid), width)
        result['properties'][name] = {'raw': raw.hex(), 'value': int.from_bytes(raw, 'big'), 'pid': pid}
    return result
