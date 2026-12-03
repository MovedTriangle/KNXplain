"""Read the descriptor first, then use the selected mask family's procedures."""
from dataclasses import dataclass

from xknx.exceptions import ManagementConnectionError
from xknx.management.procedures import dmp_connect_r_co, dmp_interface_object_read_r, dmp_mem_read_r_co

from knxplain.devices.masks.access import DeviceAccess
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.masks.model import MaskProfile
from knxplain.devices.masks.system7 import reader as system7
from knxplain.devices.masks.system_b import reader as system_b
from knxplain.devices.masks.system1 import reader as system1
from knxplain.devices.masks.system2 import reader as system2
from knxplain.devices.masks.system300 import reader as system300
from knxplain.devices.masks.cemi_server import reader as cemi_server
from knxplain.devices.masks.dummy import reader as dummy

# Standard property identifiers, used by read primitives and their callers.
PID_OBJECT_TYPE, PID_TABLE_REFERENCE, PID_TABLE, PID_MAX_APDU_LENGTH = 1, 7, 23, 56
PID_PROGRAM_VERSION, PID_ORDER_INFO, PID_LOAD_STATE_CONTROL = 13, 15, 5
READERS = {'system7': system7, 'system_b': system_b, 'system1': system1,
           'system2': system2, 'system300': system300, 'cemi_server': cemi_server, 'dummy': dummy}


def selected_profile(mask):
    return mask if isinstance(mask, MaskProfile) else MaskCatalog().resolve(mask)


def access_for(conn):
    return DeviceAccess(conn, dmp_interface_object_read_r, dmp_mem_read_r_co)


async def read_device_mask(conn) -> int:
    return await dmp_connect_r_co(conn)


async def resolve_live_profile(conn, mask, catalog=None):
    catalog = catalog if catalog is not None else MaskCatalog()
    profile = catalog.resolve(mask)
    if profile.supports('management_descriptor'):
        return await system300.resolve(access_for(conn), catalog)
    return profile


async def profile_for_read(conn, mask):
    """Integer callers also need live descriptor variants; resolved profiles retain their catalog authority."""
    profile = selected_profile(mask)
    if isinstance(mask, MaskProfile) or not profile.supports('management_descriptor'):
        return profile
    return await resolve_live_profile(conn, mask)


async def read_family_details(conn, mask):
    """Non-application capabilities selected by the mask, with raw data retained."""
    profile = await profile_for_read(conn, mask)
    access = access_for(conn)
    if profile.supports('filter_table'):
        return {'filter_table': await READERS[profile.family].read_filter(access, profile)}
    if profile.supports('cemi_server_info') or profile.supports('dummy'):
        return await READERS[profile.family].read_info(access, profile)
    if profile.supports('iot_resources'):
        from importlib import import_module
        reader = import_module(f'knxplain.devices.masks.{profile.family}.reader')
        return await reader.read_info(conn, profile)
    return {}


async def read_order_info(conn, mask) -> str:
    profile = await profile_for_read(conn, mask)
    profile.require('order_info')
    try:
        if profile.mask in {0x0705, 0x07B0}:
            data = await access_for(conn).property(0, PID_ORDER_INFO)
        else:
            data = await READERS[profile.family].read_order(access_for(conn), profile)
    except ManagementConnectionError:
        return ''
    return ''.join(chr(byte) for byte in data if 0x20 <= byte < 0x7F)


@dataclass(frozen=True, slots=True)
class ProgramVersion:
    manufacturer: int
    number: int
    version: int

    def as_dict(self):
        return {'manufacturer': self.manufacturer, 'number': self.number, 'version': self.version}


async def read_application_program(conn, mask):
    profile = await profile_for_read(conn, mask)
    profile.require('program_identity')
    found = await READERS[profile.family].read_program(access_for(conn), profile)
    if found is None:
        return None
    index, data = found
    return index, ProgramVersion(int.from_bytes(data[:2], 'big'), int.from_bytes(data[2:4], 'big'), data[4])


async def read_program_version(conn, mask) -> ProgramVersion | None:
    found = await read_application_program(conn, mask)
    return found[1] if found else None


async def read_raw_tables(conn, mask):
    profile = await profile_for_read(conn, mask)
    profile.require('tables')
    return await READERS[profile.family].read_tables(access_for(conn), profile)


async def read_tables(conn, mask):
    return (await read_raw_tables(conn, mask)).decode()
