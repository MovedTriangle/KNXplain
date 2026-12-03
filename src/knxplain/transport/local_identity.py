"""Local device management (cEMI) of router and tunnel addresses of a KNXnet/IP gateway.

The reader only sends `M_PropRead`. The separate `LocalAddressWriter` is the single write path (planned addresses only).
"""
from __future__ import annotations

import asyncio

from xknx.cemi import (CEMIFrame, CEMIMessageCode, CEMIMPropInfo, CEMIMPropReadRequest, CEMIMPropReadResponse,
                       CEMIMPropWriteRequest, CEMIMPropWriteResponse)
from xknx.profile.const import ResourceObjectType
from xknx.telegram import IndividualAddress

from knxplain.devices.identity import serial_hex
from knxplain.downloads.path import LocalPropertyProblem
from knxplain.i18n import t
from knxplain.transport.apdu import check

# KNX 3/5/1 Resources, Device Object (type 0): PID 11 serial number, PID 57 subnet address, PID 58 device address.
DEVICE_OBJECT, SERIAL_NUMBER, SUBNET_ADDRESS, DEVICE_ADDRESS = 0, 11, 57, 58
# KNXnet/IP Parameter Object (type 11): PID 52 KNX_INDIVIDUAL_ADDRESS, PID 53 ADDITIONAL_INDIVIDUAL_ADDRESSES
# (xknx.profile.const; numbers to be confirmed against KNX 3/8/... in the hardware inventory).
PARAMETER_OBJECT, KNX_INDIVIDUAL_ADDRESS, ADDITIONAL_INDIVIDUAL_ADDRESSES = 11, 52, 53
ELEMENT_WIDTHS = {
    (DEVICE_OBJECT, SERIAL_NUMBER): 6,
    (DEVICE_OBJECT, SUBNET_ADDRESS): 1,
    (DEVICE_OBJECT, DEVICE_ADDRESS): 1,
    (PARAMETER_OBJECT, KNX_INDIVIDUAL_ADDRESS): 2,
    (PARAMETER_OBJECT, ADDITIONAL_INDIVIDUAL_ADDRESSES): 2,
}
MAX_ADDITIONAL_ADDRESSES = 15  # the cEMI element count has four bits


def _problem_text(code: int) -> str:
    return t("Local device management reports problem code {code}.", code=code)


class LocalIdentityReader:
    """Only the bounded reads of this identity inventory; requests are M_PropRead, there is no write method.

    The tunnel's client address plays no role: local management addresses the server itself.
    """

    def __init__(self, connection, timeout):
        self.connection, self.timeout, self.audit = connection, timeout, []

    async def read(self, object_type, pid, *, start=1, count=1):
        check((object_type, pid) in ELEMENT_WIDTHS, 'Local read outside identity allowlist')
        check(start == 1 or (start == 0 and (object_type, pid) == (PARAMETER_OBJECT, ADDITIONAL_INDIVIDUAL_ADDRESSES)),
              'Local read start index outside identity allowlist')
        check(1 <= count <= MAX_ADDITIONAL_ADDRESSES, 'Local read count outside identity allowlist')
        info = CEMIMPropInfo(object_type=ResourceObjectType(object_type), object_instance=1, property_id=pid,
                             number_of_elements=count, start_index=start)
        request = CEMIFrame(code=CEMIMessageCode.M_PROP_READ_REQ, data=CEMIMPropReadRequest(property_info=info))
        record = {'object_type': object_type, 'object_instance': 1, 'property_id': pid, 'start_index': start,
                  'count': count, 'request_hex': request.to_knx().hex()}
        self.audit.append(record)
        try:
            return await self._exchange(request, info, record, ELEMENT_WIDTHS[object_type, pid] * count)
        except (Exception, asyncio.CancelledError) as error:
            record['error'] = type(error).__name__ + ': ' + str(error)
            raise

    async def _exchange(self, request, info, record, width):
        def matches(frame):
            if frame.code != CEMIMessageCode.M_PROP_READ_CON or type(frame.data) is not CEMIMPropReadResponse:
                return False
            other = frame.data.property_info
            return (other.object_type, other.object_instance, other.property_id) == (
                info.object_type,
                1,
                info.property_id,
            )

        reply = await asyncio.wait_for(self.connection.request(request, matches=matches), self.timeout)
        check(matches(reply), 'Local response type/object/property mismatch')
        record['response_hex'] = reply.to_knx().hex()
        other = reply.data.property_info
        check(other.start_index == info.start_index, 'Local response start mismatch')
        if other.number_of_elements == 0:
            check(len(reply.data.data) == 1, 'Malformed local problem response')
            record['problem_code'] = int(reply.data.error_code)
            raise LocalPropertyProblem(_problem_text(record['problem_code']))
        check(other.number_of_elements == info.number_of_elements, 'Local response count mismatch')
        check(
            isinstance(reply.data.data, bytes) and len(reply.data.data) == width, 'Local response data width mismatch'
        )
        return reply.data.data


class LocalAddressWriter:
    """The only write path of local device management: the planned address properties with exactly planned values.

    Separate from `LocalIdentityReader`. Allowed are PID 52 (router address, one element) and PID 53 (additional
    addresses) of the KNXnet/IP parameter object. Filter tables and other router properties have no path here (K10).
    Every call sends one `M_PropWrite` and returns only after the matching `.con`; a negative `.con` is a result with
    `confirmed: False`, never an exception, so the caller stops and journals it.
    """
    STEPS = {'router_address': KNX_INDIVIDUAL_ADDRESS, 'tunnel_addresses': ADDITIONAL_INDIVIDUAL_ADDRESSES}

    def __init__(self, connection, timeout, *, router_address, additional_addresses=()):
        check(IndividualAddress(router_address).raw & 255 == 0, 'Router address must be a coupler address')
        check(len(additional_addresses) <= MAX_ADDITIONAL_ADDRESSES, 'Too many additional addresses')
        self.connection, self.timeout, self.audit = connection, timeout, []
        self.values = {'router_address': [router_address], 'tunnel_addresses': list(additional_addresses)}

    async def write(self, step):
        check(step in self.STEPS, 'Local write outside address allowlist')
        values = self.values[step]
        check(values, 'Nothing planned for this local write')
        pid = self.STEPS[step]
        info = CEMIMPropInfo(object_type=ResourceObjectType(PARAMETER_OBJECT), object_instance=1, property_id=pid,
                             number_of_elements=len(values), start_index=1)
        data = b''.join(IndividualAddress(a).raw.to_bytes(2, 'big') for a in values)
        request = CEMIFrame(code=CEMIMessageCode.M_PROP_WRITE_REQ,
                            data=CEMIMPropWriteRequest(property_info=info, data=data))
        record = {'step': step, 'property_id': pid, 'values': values, 'request_hex': request.to_knx().hex()}
        self.audit.append(record)

        def matches(frame):
            other = getattr(frame.data, 'property_info', None)
            return (frame.code == CEMIMessageCode.M_PROP_WRITE_CON and type(frame.data) is CEMIMPropWriteResponse
                    and (other.object_type, other.object_instance, other.property_id) == (info.object_type, 1, pid))
        reply = await asyncio.wait_for(self.connection.request(request, matches=matches), self.timeout)
        check(matches(reply), 'Local write confirmation type/object/property mismatch')
        record['confirmation_hex'] = reply.to_knx().hex()
        other = reply.data.property_info
        if other.number_of_elements == 0:
            record['problem_code'] = int(reply.data.error_code or 0)
            return {'step': step, 'confirmed': False, 'detail': _problem_text(record['problem_code'])}
        confirmed = other.start_index == 1 and other.number_of_elements == len(values)
        return {'step': step, 'confirmed': confirmed,
                'detail': '' if confirmed else t("The confirmation names another element count or another index.")}


def _address(raw, no_address_text):
    address = IndividualAddress(int.from_bytes(raw, 'big'))
    if address.raw == 0:
        raise LocalPropertyProblem(no_address_text)
    return str(address)


async def _attempt(result, key, read):
    try:
        result[key] = await read()
    except LocalPropertyProblem as problem:
        result[key] = None
        result['problems'][key] = str(problem)


async def _additional_addresses(reader):
    count = int.from_bytes(await reader.read(PARAMETER_OBJECT, ADDITIONAL_INDIVIDUAL_ADDRESSES, start=0), 'big')
    check(count <= MAX_ADDITIONAL_ADDRESSES, 'Implausible number of additional individual addresses')
    if count == 0:
        return []
    raw = await reader.read(PARAMETER_OBJECT, ADDITIONAL_INDIVIDUAL_ADDRESSES, count=count)
    entries = (IndividualAddress(int.from_bytes(raw[i:i + 2], 'big')) for i in range(0, len(raw), 2))
    return [str(address) for address in entries if address.raw != 0]  # unused slots stay out


async def _router_address(reader):
    subnet = await reader.read(DEVICE_OBJECT, SUBNET_ADDRESS)
    return _address(
        subnet + await reader.read(DEVICE_OBJECT, DEVICE_ADDRESS), t("The device object reports no address (0.0.0).")
    )


async def read_local_identity(reader):
    """Router and tunnel addresses as the gateway itself reports them. A property problem stays a problem."""
    result = {'problems': {}, 'read_only': True, 'audit': reader.audit}
    await _attempt(result, 'serial_number', lambda: _serial(reader))
    await _attempt(result, 'router_address_device_object', lambda: _router_address(reader))
    await _attempt(result, 'router_address_parameter_object', lambda: _parameter_address(reader))
    await _attempt(result, 'additional_addresses', lambda: _additional_addresses(reader))
    return result


async def _serial(reader):
    return serial_hex(await reader.read(DEVICE_OBJECT, SERIAL_NUMBER))


async def _parameter_address(reader):
    return _address(
        await reader.read(PARAMETER_OBJECT, KNX_INDIVIDUAL_ADDRESS),
        t("The KNXnet/IP parameter object reports no address (0.0.0)."),
    )
