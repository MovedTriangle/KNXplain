"""BCU1: four-byte program ID, page-1 byte pointers, PL responder flags.

09xx couplers use the router-memory service and a filter bitmap instead of
application tables; they deliberately expose no program_identity capability.
Their identity is the mask plus the serial number (serial_identity, only where the
mask file declares a remote DeviceSerialNumber), and their address can be set by
serial number (coupler_address) instead of a programming button.
"""
from knxplain.devices.masks.resources import ResourceAccess, program
from knxplain.devices.masks.memory_tables import read_byte_tables
from knxplain.devices.masks.filter_table import read_filter


async def read_program(access, profile):
    return await program(access, profile)


async def read_tables(access, profile):
    return await read_byte_tables(ResourceAccess(access, profile), pl=profile.mask in {0x1011, 0x1012, 0x1013})
