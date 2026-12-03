"""BCU2: property program ID, separate simple and LSM memory pointers."""
from knxplain.devices.masks.resources import ResourceAccess, program, require_loaded, child
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.i18n import t
from knxplain.devices.masks.memory_tables import read_byte_tables


async def read_program(access, profile):
    return await program(access, profile, style='lsm')


async def read_order(access, profile):
    return await ResourceAccess(access, profile, style='lsm').read('DeviceOrderId')


async def management_style(access, profile):
    resources = ResourceAccess(access, profile)
    resource = resources.resource('ManagementStyle')
    raw = await resources.read_resource(resource)
    if child(resource, 'ResourceType').get('Flavour') == 'ManagementStyle_Bcu2':
        # Hawk DeviceManagement.ReadDeviceDescriptor: zero retains LSM;
        # a nonzero legacy UsrSavPtr selects simple management.
        return 'lsm' if raw == b'\0' else 'simple'
    if child(resource, 'Location').get('AddressSpace') == 'Constant' and raw == b'\2':
        return 'lsm'  # 0025 has no simple-pointer variant.
    raise UnsupportedLayout(t("Unknown BCU2 management style resource."))


async def read_tables(access, profile, *, style=None):
    if style is None:
        style = await management_style(access, profile)
    if style not in {'simple', 'lsm'}:
        raise ValueError(
            'BCU2 management style must be simple or lsm'
        )  # i18n-ok: internal check, the style comes from the code
    resources = ResourceAccess(access, profile, style=style)
    if style == 'lsm':
        await require_loaded(resources, ('GroupAddressTableLoadStatus', 'GroupAssociationTableLoadStatus'))
    return await read_byte_tables(resources)
