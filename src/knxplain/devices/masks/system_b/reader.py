"""System B table properties and observed compact-table variants."""
from xknx.exceptions import ManagementConnectionError

from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.masks.system_b.schema import APPLICATION_OBJECTS
from knxplain.devices.masks.system_b.rules import table_object
from knxplain.devices.table_data import RawTables
from knxplain.devices.masks.resources import ResourceAccess, exact
from knxplain.devices.masks.filter_table import read_filter
from knxplain.i18n import t

ASSOCIATION_LAYOUTS = {20: ('property', 4), 18: ('property_compact', 2)}


async def read_program(access, profile):
    return await access.program_at(profile.application_objects(APPLICATION_OBJECTS))


async def read_order(access, profile):
    return await ResourceAccess(access, profile).read('DeviceOrderId')


async def _check_type(access, index, expected, *, allow_observed_exception=True):
    try:
        found = int.from_bytes(await access.property(index, 1), 'big')
    except ManagementConnectionError:
        if not allow_observed_exception:
            raise
        # Observed on the Enertex supply: only a matching property description
        # may stand in for the missing table-object type response.
        description = await access.description(index, 23)
        if description.property_id != 23 or description.type_ & 63 != {1: 4, 2: 20}[expected]:
            raise ManagementConnectionError(
                f'Interface object {index} does not look like table object type {expected}'
            )  # i18n-ok: technical
        return
    if found != expected:
        raise ManagementConnectionError(
            f'Interface object {index} has type {found}, expected {expected}'
        )  # i18n-ok: technical


async def _table(access, index, width, capacity, max_apdu):
    count = int.from_bytes(await access.property(index, 23, start=0, max_apdu=max_apdu), 'big')
    if count <= capacity:
        return (await access.property(index, 23, count, max_apdu=max_apdu))[:count * width] if count else b''
    # The observed MDT compact layout reports an implausible count. Read only
    # the described capacity and drop trailing zero elements, never guess bytes.
    data = await access.property(index, 23, capacity, max_apdu=max_apdu)
    elements = [data[i:i + width] for i in range(0, capacity * width, width)]
    while elements and not any(elements[-1]):
        elements.pop()
    return b''.join(elements)


async def read_tables(access, profile):
    indices = (table_object(profile, 'GroupAddressTable', 1), table_object(profile, 'GroupAssociationTable', 2))
    max_apdu = await access.max_apdu()
    if profile.mask != 0x07B0:
        max_apdu = min(max_apdu, 15)
    for expected, index in enumerate(indices, 1):
        await _check_type(access, index, expected, allow_observed_exception=profile.mask == 0x07B0)
        await access.loaded(index)
    descriptions = [await access.description(index, 23) for index in indices]
    if any(d.property_id != 23 for d in descriptions):
        raise ManagementConnectionError('Interface object has no table property')  # i18n-ok: technical
    address_pdt, association_pdt = (d.type_ & 63 for d in descriptions)
    if address_pdt != 4 or association_pdt not in ASSOCIATION_LAYOUTS:
        raise UnsupportedLayout(
            t(
                "Unknown table element types {address_type} and {association_type}.",
                address_type=address_pdt,
                association_type=association_pdt,
            )
        )
    if profile.mask != 0x07B0:
        if association_pdt != 20:
            raise UnsupportedLayout(t("Compact tables are allowed only for the assigned 07B0 devices."))
        data = []
        for index, width, description in zip(indices, (2, 4), descriptions):
            raw_count = await access.property(index, 23, start=0, max_apdu=max_apdu)
            count = int.from_bytes(raw_count, 'big')
            if len(raw_count) not in {2, 4} or not 0 <= count <= min(description.max_count, 4095):
                raise UnsupportedLayout(t("The table counter exceeds the described capacity."))
            data.append(
                exact(await access.property(index, 23, count, max_apdu=max_apdu), count * width) if count else b''
            )
            if await access.property(index, 23, start=0, max_apdu=max_apdu) != raw_count:
                raise UnsupportedLayout(t("The table counter changed during reading."))
        return RawTables('property', *data)
    layout, width = ASSOCIATION_LAYOUTS[association_pdt]
    addresses = await _table(access, indices[0], 2, descriptions[0].max_count, max_apdu)
    associations = await _table(access, indices[1], width, descriptions[1].max_count, max_apdu)
    return RawTables(layout, addresses, associations)
