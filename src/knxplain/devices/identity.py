"""Read KNX serial identity without writing an address or programming state."""
import asyncio
import copy
from datetime import datetime, timezone

from xknx.management.procedures import dmp_interface_object_read_r
from xknx.telegram import IndividualAddress, apci

from knxplain.configuration.reader import ReadOnlyConnection, read_matching_program
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.reader import read_device_mask
from knxplain.i18n import t

SERIAL_ONLY = 'serial_only'


def serial_hex(raw):
    if type(raw) is not bytes or len(raw) != 6 or raw in {bytes(6), b'\xff' * 6}:
        raise ValueError(t("The device does not report a valid KNX serial number of six bytes."))
    return raw.hex()


def _expected_program(device, observation):
    """Program identity of an application device; None for an identity-only device, which is checked by mask."""
    if device.get('product_source') == 'identity':
        _check_identity_only(device, observation)
        return None
    app = device.get('application') or ''
    manufacturer, program = app.split('_A-', 1)
    number, version, *_ = program.split('-')
    expected = {'manufacturer': int(manufacturer[2:], 16), 'number': int(number, 16), 'version': int(version, 16)}
    if observation.get('program') != expected:
        raise ValueError(t("The recorded application does not match the project device."))
    return expected


def _check_identity_only(device, observation):
    if observation.get('program') is not None or observation.get('identity_kind') != SERIAL_ONLY:
        raise ValueError(t("An identity device has no program; the recording must be a pure serial number identity."))
    mask = observation.get('mask')
    stored = (device.get('knx_identity') or {}).get('mask')
    if stored is not None and stored != mask:
        raise ValueError(t("The recorded mask does not match the stored mask of the identity device."))
    try:
        _require_serial_only(int(mask, 16))
    except (TypeError, ValueError) as error:
        raise ValueError(t("The recorded mask is not allowed for an identity device: {error}", error=error)) from error


def _require_serial_only(mask):
    """A mask without program identity but with a remote serial number resource."""
    profile = MaskCatalog().resolve(mask)
    if profile.supports('program_identity'):
        raise ValueError(
            t(
                "The mask {mask} has a program identity; an identity by serial number alone is not allowed.",
                mask=f"0x{mask:04X}",
            )
        )
    profile.require('serial_identity')
    return profile


def attach_serial_identity(project, device_id, observation):
    """Attach a stable historical observation; it never grants write permission."""
    from knxplain.devices.keys import require_device_id
    require_device_id(device_id)
    device = project['devices'][device_id]
    address = device['individual_address']
    value = serial_hex(bytes.fromhex(observation['serial_number']))
    if (observation.get('address') != address or observation.get('complete') is not True
            or observation.get('read_only') is not True or observation.get('written') is not False
            or observation.get('serial_repeat_hex') != value or observation.get('serial_after_probe_hex') != value
            or observation.get('count_hex') != '0001'):
        raise ValueError(t("The serial number is not proven by a stable read recording."))
    _expected_program(device, observation)
    probe = observation['serial_address_read']
    responses = probe['responses']
    addresses = sorted({r['source_address'] for r in responses})
    if any(r['serial_number'] != value for r in responses) or addresses not in [[], [address]]:
        raise ValueError(t("The serial number was answered with a contradiction or from another address."))
    expected_status = 'confirmed_at_expected_address' if addresses else 'no_response'
    if (
        probe.get('status') != expected_status
        or probe.get('request_serial') != value
        or probe.get('addresses') != addresses
    ):
        raise ValueError(t("The serial number proof is inconsistent."))
    existing = device.get('knx_serial_number')
    if existing is not None and (type(existing) is not str or existing.lower() != value):
        raise ValueError(t("Another stored device identity must not be replaced automatically."))
    if any(a != device_id and isinstance(d.get('knx_serial_number'), str)
           and d['knx_serial_number'].lower() == value for a, d in project['devices'].items()):
        raise ValueError(t("This KNX serial number is already assigned to another device."))
    new = copy.deepcopy(project)
    new['devices'][device_id]['knx_serial_number'] = value
    new['devices'][device_id]['knx_identity'] = copy.deepcopy(observation)
    return new


async def read_serial_identity(management, address, *, expected_mask, expected_program):
    """Read the serial identity. `expected_program=None` is only for masks without program identity (serial_only)."""
    target = IndividualAddress(address)
    if str(target) != address or target.raw == 0:
        raise ValueError(t("Invalid target address for the identity query."))
    if expected_program is None:
        _require_serial_only(expected_mask)
    result = {'address': address, 'started': datetime.now(timezone.utc).isoformat(),
              'read_only': True, 'written': False, 'address_write_tested': False, 'audit': []}
    async with asyncio.timeout(45):
        async with management.connection(target) as connection:
            conn = ReadOnlyConnection(connection)
            result['audit'] = conn.audit
            mask = await read_device_mask(conn)
            if mask != expected_mask:
                raise ValueError(t("The fresh mask version contradicts the chosen device description."))
            program = await _read_program(conn, MaskCatalog().resolve(mask), expected_program)
            raw = await _read_serial(conn, result)
            result.update(mask=f'0x{mask:04X}', program=program)
            if program is None:
                result['identity_kind'] = SERIAL_ONLY
        # Addressed by serial number on the KNX broadcast transport. Collect all
        # responders instead of accepting the first reply as a uniqueness proof.
        await _read_serial_responders(management, raw, address, result)
        # Reopen the known address after the serial-address probe and confirm
        # that its serial and program identity still agree.
        async with management.connection(target) as connection:
            conn = ReadOnlyConnection(connection)
            if await read_device_mask(conn) != mask:
                raise ValueError(t("The mask version changed during the identity check."))
            await _read_program(conn, MaskCatalog().resolve(mask), expected_program)
            after = await dmp_interface_object_read_r(conn, 0, 11, 1, 1)
            result['audit'].extend(conn.audit)
            if after != raw:
                raise ValueError(t("The identity at the previous address is not stable."))
            result['serial_after_probe_hex'] = after.hex()
        result['complete'] = True
        result['finished'] = datetime.now(timezone.utc).isoformat()
        return result


async def _read_program(conn, profile, expected_program):
    if expected_program is None:
        return None
    _, program = await read_matching_program(conn, profile, expected_program)
    return program


async def _read_serial(conn, result):
    description = (await conn.request(apci.PropertyDescriptionRead(
        object_index=0, property_id=11, property_index=0))).payload
    if (description.object_index != 0 or description.property_id != 11
            or description.type_ & 63 != 22 or description.max_count != 1):
        raise ValueError(t("PID_SERIAL_NUMBER does not have the expected six-byte description."))
    count = await dmp_interface_object_read_r(conn, 0, 11, 1, 0)
    if count != b'\0\1':
        raise ValueError(t("PID_SERIAL_NUMBER does not report a single serial number."))
    raw = await dmp_interface_object_read_r(conn, 0, 11, 1, 1)
    value = serial_hex(raw)
    repeated = await dmp_interface_object_read_r(conn, 0, 11, 1, 1)
    if repeated != raw:
        raise ValueError(t("The serial number changed between two read replies."))
    result.update(serial_number=value, serial_repeat_hex=repeated.hex(), property_description={
        'object_index': 0, 'property_id': 11, 'data_type': 22, 'max_count': 1}, count_hex=count.hex())
    return raw


async def read_serial_responders(management, raw, timeout=3):
    """Collect every serial-address reply within the timeout; a single reply proves no uniqueness."""
    responses = []
    request = apci.IndividualAddressSerialRead(serial=raw)
    async for reply in management.broadcast.request(request, timeout=timeout):
        if type(reply.payload) is not apci.IndividualAddressSerialResponse:
            continue
        responses.append({
            'source_address': str(reply.source_address), 'serial_number': reply.payload.serial.hex(),
            'payload_address_raw': str(reply.payload.address)})
    return responses


async def _read_serial_responders(management, raw, address, result):
    responses = [r for r in await read_serial_responders(management, raw) if r['serial_number'] == raw.hex()]
    result['serial_address_read'] = {'request_serial': raw.hex(), 'responses': responses}
    addresses = sorted({r['source_address'] for r in responses})
    result['serial_address_read'].update(addresses=addresses,
        status='confirmed_at_expected_address' if addresses == [address] else
               'no_response' if not addresses else 'conflicting_responses')
