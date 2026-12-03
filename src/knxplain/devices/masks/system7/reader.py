"""System 7's selected memory/property procedures; 1900 uses a separate filter bitmap."""
from knxplain.devices.masks.system7.schema import APPLICATION_OBJECTS, address_table_size, association_table_size
from knxplain.devices.table_data import RawTables
from xknx.exceptions import ManagementConnectionError
from knxplain.devices.masks.resources import ResourceAccess, program, require_loaded
from knxplain.devices.masks.memory_tables import read_byte_tables
from knxplain.devices.masks.filter_table import read_filter


async def read_program(access, profile):
    if profile.mask != 0x0705:
        return await program(access, profile)
    return await access.program_at(profile.application_objects(APPLICATION_OBJECTS))


async def read_order(access, profile):
    return await ResourceAccess(access, profile).read('DeviceOrderId')


async def read_tables(access, profile):
    if profile.mask != 0x0705:
        resources = ResourceAccess(access, profile)
        await require_loaded(resources, ('GroupAddressTableLoadStatus', 'GroupAssociationTableLoadStatus'))
        return await read_byte_tables(resources)
    max_apdu = await access.max_apdu()
    for index in (1, 2):
        found = int.from_bytes(await access.property(index, 1), 'big')
        if found != index:
            raise ManagementConnectionError(
                f'Interface object {index} has type {found}, expected {index}'
            )  # i18n-ok: technical
        await access.loaded(index)

    async def table(index, size_of):
        reference = await access.property(index, 7, max_apdu=max_apdu)
        address = int.from_bytes(reference, 'big')
        count = (await access.memory(address, 1, max_apdu))[0]
        return address, await access.memory(address, size_of(count), max_apdu)
    address_location, addresses = await table(1, address_table_size)
    association_location, associations = await table(2, association_table_size)
    return RawTables('memory', addresses, associations, address_location, association_location)
