"""Pure KNX management APCI/data bytes for offline download simulation.

The first two bytes contain APCI with TPCI bits cleared. This is NOT a complete
TPDU/cEMI frame or a transport. Size limits are explicitly supplied by the model.
"""
from __future__ import annotations

from dataclasses import dataclass
from knxplain.i18n import t


class APDUError(ValueError):
    """Malformed or mismatched application-layer message."""


class PropertyDescriptionProblem(APDUError):
    """Valid negative description; AL §3.4.3.1 does not identify its cause."""


class PropertyAccessError(APDUError):
    """The known property access level does not permit this operation."""


class PropertyReadRefused(PropertyAccessError):
    """The device answered a property read with zero elements.

    The protocol does not name the cause: a missing property, an insufficient access level
    or an index outside the range all look the same.
    """


PROPERTY_READ, PROPERTY_RESPONSE, PROPERTY_WRITE = 0x3d5, 0x3d6, 0x3d7
DESCRIPTION_READ, DESCRIPTION_RESPONSE = 0x3d8, 0x3d9
MEMORY_READ, MEMORY_RESPONSE, MEMORY_WRITE = 0x200, 0x240, 0x280
USER_READ, USER_RESPONSE, USER_WRITE = 0x2c0, 0x2c1, 0x2c2
FUNCTION_EXT_STATE_READ, FUNCTION_EXT_STATE_RESPONSE = 0x1d5, 0x1d6
# AL §3.4.8.2: 16 bit object type, 12 bit instance, 12 bit PID. Only the fixed ETS security mode query (17, 1, 51).
SECURITY_MODE_TARGET = bytes.fromhex('0011001033')
SECURITY_MODE_QUERY = bytes(2)
SUPPORTED = {'ReadProperty', 'WriteProperty', 'LoadEvent', 'ObjectType', 'Description',
             'MemoryRead', 'MemoryWrite', 'UserMemoryRead', 'UserMemoryWrite', 'SecurityModeRead'}
MEMORY_WRITES = {'MemoryWrite', 'UserMemoryWrite'}


def check(condition, message):
    if not condition:
        raise APDUError(message)


def integer(value, maximum, label, minimum=0):
    check(type(value) is int and minimum <= value <= maximum, f'Invalid {label}')
    return value


def header(code):
    return code.to_bytes(2, 'big')


def bounded(raw, limit):
    integer(limit, 255, 'APDU limit', 2)
    check(isinstance(raw, bytes) and 2 <= len(raw) <= limit, 'Invalid APDU length')
    check(raw[0] & 0xfc == 0, 'TPCI bits must be removed before APCI decoding')
    return raw


def canonical(request):
    r = dict(request)
    if r['service'] == 'ObjectType':
        r.update(service='ReadProperty', property_id=1, start_index=1, count=1)
    if r['service'] == 'LoadEvent': r['service'] = 'WriteProperty'
    return r


def property_fields(r):
    obj = integer(r['object_index'], 255, 'object index')
    pid = integer(r['property_id'], 255, 'property ID')
    start = integer(r['start_index'], 4095, 'property start')
    count = integer(r['count'], 15, 'property count', 1)
    check(start + count - 1 <= 4095, 'Property range overflow')
    return bytes([obj, pid, count << 4 | start >> 8, start & 255])


def encode_request(request, *, limit=255):
    r = canonical(request)
    service = r['service']
    check(service in SUPPORTED, 'Unsupported APDU request')
    if service in {'ReadProperty', 'WriteProperty'}:
        raw = header(PROPERTY_READ if service == 'ReadProperty' else PROPERTY_WRITE) + property_fields(r)
        if service == 'WriteProperty':
            check(isinstance(r['data'], bytes) and bool(r['data']), 'Empty property write')
            raw += r['data']
    elif service == 'Description':
        raw = header(DESCRIPTION_READ) + bytes([integer(r['object_index'], 255, 'object index'),
                                               integer(r['property_id'], 255, 'property ID'),
                                               integer(r.get('property_index', 0), 255, 'property index')])
    elif service == 'SecurityModeRead':
        check(set(r) == {'service'}, 'The security mode query has fixed fields')
        raw = header(FUNCTION_EXT_STATE_READ) + SECURITY_MODE_TARGET + SECURITY_MODE_QUERY
    else:
        user = service.startswith('User')
        address = integer(r['address'], 0xfffff if user else 0xffff, 'memory address')
        count = integer(r['count'], 15 if user else 63, 'memory count', 1)
        check(address + count <= (0x100000 if user else 0x10000), 'Memory range overflow')
        write = service.endswith('Write')
        code = (USER_WRITE if write else USER_READ) if user else (MEMORY_WRITE if write else MEMORY_READ)
        if user:
            raw = header(code) + bytes([(address >> 16) << 4 | count]) + (address & 65535).to_bytes(2, 'big')
        else:
            raw = header(code | count) + address.to_bytes(2, 'big')
        if write:
            check(isinstance(r['data'], bytes) and len(r['data']) == count, 'Memory data/count mismatch')
            raw += r['data']
    return bounded(raw, limit)


def decode_request(raw, *, limit=255):
    bounded(raw, limit)
    code = int.from_bytes(raw[:2], 'big')
    if code in {PROPERTY_READ, PROPERTY_WRITE}:
        check(len(raw) >= 6, 'Truncated property header')
        r = {'service': 'ReadProperty' if code == PROPERTY_READ else 'WriteProperty',
             'object_index': raw[2], 'property_id': raw[3], 'count': raw[4] >> 4,
             'start_index': (raw[4] & 15) << 8 | raw[5]}
        if code == PROPERTY_WRITE: r['data'] = raw[6:]
    elif code == DESCRIPTION_READ:
        check(len(raw) == 5, 'Invalid description request length')
        r = {'service': 'Description', 'object_index': raw[2], 'property_id': raw[3], 'property_index': raw[4]}
    elif code == FUNCTION_EXT_STATE_READ:
        r = {'service': 'SecurityModeRead'}
    else:
        user = code in {USER_READ, USER_WRITE}
        memory = code & 0x3c0 in {MEMORY_READ, MEMORY_WRITE}
        check(user or memory, 'Unsupported request APCI')
        check(len(raw) >= (5 if user else 4), 'Truncated memory header')
        write = code == USER_WRITE if user else code & 0x3c0 == MEMORY_WRITE
        size = 5 if user else 4
        address = ((raw[2] >> 4) << 16 | int.from_bytes(raw[3:5], 'big')) if user else int.from_bytes(raw[2:4], 'big')
        count = raw[2] & 15 if user else raw[1] & 63
        r = {'service': ('UserMemory' if user else 'Memory') + ('Write' if write else 'Read'),
             'address': address, 'count': count}
        if write: r['data'] = raw[size:]
    # Canonical round-trip rejects trailing bytes, zero counts and out-of-range fields.
    check(encode_request(r, limit=limit) == raw, 'Non-canonical request')
    return r


def encode_response(request, data, *, limit=255, verify_mode=False):
    """Model-side serializer. Data lengths are checked by the receiving client."""
    r = canonical(request)
    service = r['service']
    if service in MEMORY_WRITES:
        if not verify_mode:
            check(data == b'', 'Memory write has no application response with inactive Verify Mode')
            return None
        service = service.replace('Write', 'Read')
        r['service'] = service
    if service == 'ReadProperty' and r['start_index'] == 0: r['count'] = 1
    if service in {'ReadProperty', 'WriteProperty'}:
        raw = header(PROPERTY_RESPONSE) + property_fields(r) + data
    elif service == 'Description':
        raw = header(DESCRIPTION_RESPONSE) + data
    elif service == 'SecurityModeRead':
        check(isinstance(data, bytes) and bool(data), 'The security mode response needs a return code')
        raw = header(FUNCTION_EXT_STATE_RESPONSE) + SECURITY_MODE_TARGET + data
    elif service in {'MemoryRead', 'UserMemoryRead'}:
        address, count = r['address'], r['count']
        if service == 'MemoryRead':
            raw = header(MEMORY_RESPONSE | count) + address.to_bytes(2, 'big') + data
        else:
            raw = (
                header(USER_RESPONSE)
                + bytes([(address >> 16) << 4 | count])
                + (address & 65535).to_bytes(2, 'big')
                + data
            )
    else:
        raise APDUError('Unsupported response service')  # i18n-ok: technical
    return bounded(raw, limit)


def _is_negative_property_response(raw, expected_header):
    """A_PropertyValue_Response with zero elements, same APCI, object, property and start index, no data."""
    return (len(raw) == 6 and raw[:4] == expected_header[:4] and raw[4] >> 4 == 0
            and raw[4:6] == bytes([expected_header[4] & 0x0f, expected_header[5]]))


def decode_response(request, raw, *, element_width=None, limit=255, verify_mode=False):
    """Match the actual response header, counts and exact payload width."""
    r = canonical(request)
    service = r['service']
    if service in MEMORY_WRITES:
        if not verify_mode:
            check(raw is None, 'Unexpected application response to memory write with inactive Verify Mode')
            return b''
        service = service.replace('Write', 'Read')
        r['service'] = service
    bounded(raw, limit)
    if service == 'ReadProperty' and r['start_index'] == 0:
        r['count'], element_width = 1, 2
    if service in {'ReadProperty', 'WriteProperty'}:
        expected_header = header(PROPERTY_RESPONSE) + property_fields(r)
        if service == 'ReadProperty' and _is_negative_property_response(raw, expected_header):
            raise PropertyReadRefused(t("Device refused the property read: zero elements, cause unspecified"))
        check(raw[:6] == expected_header, 'Property response APCI/target/count mismatch')
        data = raw[6:]
        if request['service'] == 'LoadEvent':
            check(len(data) == 1, 'Load-event response must contain one state byte')
        else:
            check(type(element_width) is int and element_width > 0, 'Property element width required')
            check(len(data) == r['count'] * element_width, 'Property response data length mismatch')
    elif service == 'Description':
        check(len(raw) == 9 and raw[:2] == header(DESCRIPTION_RESPONSE), 'Invalid description response')
        check(raw[2] == r['object_index'], 'Description object mismatch')
        if r['property_id'] != 0: check(raw[3] == r['property_id'], 'Description property mismatch')
        # With PID != 0, returned property_index identifies its real table position.
        if r['property_id'] == 0: check(raw[4] == r.get('property_index', 0), 'Description index mismatch')
        # Bit 6 of type is a legacy array marker: management clients MUST ignore it.
        check(raw[6] & 0xf0 == 0, 'Reserved description capacity bits set')
        if int.from_bytes(raw[6:8], 'big') == 0:
            # AL §3.4.3.1: all four metadata fields shall be zero on a
            # problem. Bit6 remains ignored for legacy implementations.
            check(raw[5] & 0xbf == 0 and raw[8] == 0, 'Inconsistent negative description metadata')
            raise PropertyDescriptionProblem(t("Negative Property Description: cause unspecified"))
        data = raw[2:]
    elif service == 'SecurityModeRead':
        # Return code and function data; the caller decides the state (devices.security_mode).
        check(len(raw) >= 8 and raw[:7] == header(FUNCTION_EXT_STATE_RESPONSE) + SECURITY_MODE_TARGET,
              'Security mode response APCI/target mismatch')
        data = raw[7:]
    elif service in {'MemoryRead', 'UserMemoryRead'}:
        expected = encode_response(r, b'', limit=limit)
        check(raw[:len(expected)] == expected, 'Memory response APCI/address/count mismatch')
        data = raw[len(expected):]
        check(len(data) == r['count'], 'Memory response data length mismatch')
    else:
        raise APDUError('Unsupported response service')  # i18n-ok: technical
    return data


@dataclass(frozen=True)
class APDUCapacity:
    """Explicit model budgets in APCI/data bytes, including both APCI octets.

    Directions are from the client's perspective. These are configured simulator
    capabilities, not values negotiated with or read from a real device.
    """
    request_limit: int = 16
    response_limit: int = 16

    def __post_init__(self):
        integer(self.request_limit, 255, 'request APDU limit', 2)
        integer(self.response_limit, 255, 'response APDU limit', 2)

    @classmethod
    def from_management_limits(cls, *, local, target, couplers):
        """Translate explicit PID-length evidence to this codec's byte units.

        RES §4.3.7: absent PID56 means standard (15), 255 is an escape.
        The additional carrier byte is included by this codec. Every path
        component must be supplied; this helper performs no discovery.
        """
        values = (local, target, *couplers)
        normalized = [15 if value is None else integer(value, 254, 'management APDU length', 15)
                      for value in values]
        return cls(min(normalized) + 1, min(normalized) + 1)

    def memory_chunk_size(self, service=None):
        if service is not None:
            check(
                service in {'MemoryRead', 'MemoryWrite', 'UserMemoryRead', 'UserMemoryWrite'}, 'Invalid memory service'
            )
            user = service.startswith('User')
            header_size = 5 if user else 4
            count = min(15 if user else 63, self.request_limit - header_size,
                        self.response_limit - header_size)
            check(count > 0, 'APDU capacity cannot hold a memory byte')
            return count
        # UserMemory has a five-byte header in each data-bearing direction.
        count = min(12, self.request_limit - 5, self.response_limit - 5)
        check(count > 0, 'APDU capacity cannot hold a memory byte')
        return count


def property_read_requests(object_index, property_id, start_index, count, *, element_width, capacity):
    """Plan the whole logical range before sending, splitting only at elements.

    Read request and response headers occupy six bytes each; a response count
    has four bits. A single element must fit in one response. No partial reads
    or invented byte-level slicing of a Property element are permitted.
    """
    check(type(capacity) is APDUCapacity, 'Explicit APDU capacity required')
    integer(object_index, 255, 'object index')
    integer(property_id, 255, 'property ID')
    integer(start_index, 4095, 'property start')
    integer(count, 4096, 'logical property count', 1)
    integer(element_width, 249, 'property element width', 1)
    check(start_index + count - 1 <= 4095, 'Logical property range overflow')
    check(start_index != 0 or count == 1, 'Element zero is a single array-length read')
    check(capacity.request_limit >= 6, 'APDU capacity cannot hold property read header')
    per_request = min(15, (capacity.response_limit - 6) // element_width)
    check(per_request > 0, 'APDU capacity cannot hold one property element')
    requests = []
    for offset in range(0, count, per_request):
        part = {'service': 'ReadProperty', 'object_index': object_index, 'property_id': property_id,
                'start_index': start_index + offset, 'count': min(per_request, count - offset)}
        encode_request(part, limit=capacity.request_limit)
        requests.append(part)
    return requests


def property_write_requests(
    object_index, property_id, start_index, count, data, *, element_width, capacity, atomic=False
):
    """AL §3.4: whole elements, four-bit counts and both directional budgets.

    Control properties must be explicitly atomic. A split never slices an
    element and never changes the caller's count or start to fit bad data.
    """
    check(type(capacity) is APDUCapacity and type(atomic) is bool, 'Invalid property transfer context')
    integer(object_index, 255, 'object index'); integer(property_id, 255, 'property ID')
    integer(start_index, 4095, 'property start', 1)
    integer(count, 4095, 'property count', 1); integer(element_width, 249, 'property width', 1)
    check(start_index + count - 1 <= 4095, 'Logical property range overflow')
    check(type(data) is bytes and len(data) == count * element_width, 'Property write data width mismatch')
    per_request = min(15, (min(capacity.request_limit, capacity.response_limit) - 6) // element_width)
    check(per_request > 0 and (not atomic or count <= per_request), 'Atomic property/element exceeds APDU budget')
    requests = []
    for offset in range(0, count, per_request):
        n = min(per_request, count - offset)
        r = {'service':'WriteProperty', 'object_index':object_index, 'property_id':property_id,
             'start_index':start_index + offset, 'count':n, 'data':data[offset*element_width:(offset+n)*element_width]}
        encode_request(r, limit=capacity.request_limit)
        requests.append(r)
    return requests
