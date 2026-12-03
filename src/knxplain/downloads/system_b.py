"""Source-backed System-B preparation and device-generated MCB lifecycle.

Resources §4.2.27 and ETS6.4.8718.0 static observations are distinct authorities.
No bus access or write approval; recipe buffers never redefine a wire PDT.
"""
import copy

from knxplain.configuration.mcb import parse_mcb_records
from knxplain.i18n import t


def prepare_mcb_recipe(raw: bytes, *, count: int) -> bytes:
    """Select the explicitly audited recipe prefix, not arbitrary wire data.

    Exact-size input is unchanged. The only overlong case admitted here is
    the investigated ten-byte buffer for one eight-byte System-B MCB element.
    Unknown buffers/counts fail; the raw property codec still rejects ten bytes.
    """
    if type(raw) is not bytes or type(count) is not int or count < 1:
        raise ValueError(t("The MCB recipe needs immutable bytes and a positive MCB count."))
    if len(raw) == 8 * count:
        return raw
    if count == 1 and len(raw) == 10:
        return raw[:8]
    raise ValueError(t("The length of the MCB recipe buffer is not supported."))


def prepare_mcb_plan(plan, contract):
    """Return a separate execution plan; preserve original recipe attributes."""
    prepared = copy.deepcopy(plan)
    records = []
    allocations, descriptors = {}, {}
    for op in prepared['operations']:
        name = op['operation']
        attrs = op.get('prepared_attributes', op['attributes'])
        if name == 'LdCtrlUnload':
            ref = int(attrs['LsmIdx'])
            allocations.pop(ref, None)
            descriptors.pop(ref, None)
        elif name == 'LdCtrlRelSegment':
            allocations[int(attrs['LsmIdx'])] = int(attrs['Size'])
        elif name == 'LdCtrlLoadCompleted':
            ref = int(attrs['LsmIdx'])
            if ref in descriptors:
                elements = descriptors[ref]
                if sorted(elements) != list(range(1, len(elements) + 1)) or ref not in allocations:
                    raise ValueError(t("The allocation or an element range of the MCB recipe is incomplete."))
                mcb_ranges(b''.join(elements[i] for i in sorted(elements)), count=len(elements),
                           base=1, allocated_size=allocations[ref])
        request = op.get('property_request')
        if op['operation'] != 'LdCtrlWriteProp' or not request or request['property_id'] != 27:
            continue
        key = request['object_index'], 27
        if contract['properties'].get(key) != {'pdt': 24, 'width': 8} or request['start_index'] < 1:
            raise ValueError(t("The MCB preparation needs PDT_GENERIC_08 and data elements."))
        raw = bytes.fromhex(op['inline_data_hex'])
        wire = prepare_mcb_recipe(raw, count=request['count'])
        validate_loaded_mcb(wire, None, count=request['count'])
        elements = descriptors.setdefault(request['object_index'], {})
        for offset in range(0, len(wire), 8):
            index = request['start_index'] + offset // 8
            if index in elements:
                raise ValueError(t("The element ranges of the MCB recipe overlap."))
            elements[index] = wire[offset:offset + 8]
        if op.get('prepared_data_hex', wire.hex()) != wire.hex():
            raise ValueError(t("The prepared MCB bytes differ from the prefix of the source recipe."))
        op['prepared_data_hex'] = wire.hex()
        records.append({'operation_index': op['index'], 'recipe_data_hex': raw.hex(),
                        'wire_data_hex': wire.hex(), 'count': request['count'],
                        'authority': 'ETS6.4.8718.0 GetSizeAsync/Splice; build-specific'})
    return prepared, records


def mcb_ranges(raw, *, count, base, allocated_size):
    """Bind validated descriptors to the object's current PID7 allocation."""
    if (type(base) is not int or type(allocated_size) is not int
            or not 0 < base < 0x100000 or not 0 < allocated_size <= 0x100000 - base):
        raise ValueError(t("The current MCB allocation is invalid."))
    records = parse_mcb_records(raw, count=count)
    cursor, result = 0, []
    for index, record in enumerate(records, 1):
        if record.reserved_control_bits or record.size < 1 or record.size > allocated_size - cursor:
            raise ValueError(t("An MCB descriptor is not supported or a segment lies outside the allocation."))
        result.append({'element': index, 'offset': cursor, 'address': base + cursor,
                       'size': record.size, 'crc16_hex': f'{record.crc16:04x}',
                       'mutable_after_load': record.mutable_after_load,
                       'usable_for_differential_stamp': not record.mutable_after_load})
        cursor += record.size
    if cursor != allocated_size:
        raise ValueError(t("The MCB segments do not cover the allocated resource."))
    return result


def validate_loaded_mcb(actual, expected, *, count):
    """Compare descriptors; CRCs belong to the device, never recipe placeholders.

    If expected is a previously read stamp, immutable CRC comparison is the
    caller's separate responsibility; mutable segments cannot prove equality.
    """
    records = parse_mcb_records(actual, count=count)
    if expected is not None:
        wanted = parse_mcb_records(expected, count=count)
        if any(a.raw[:6] != b.raw[:6] for a, b in zip(records, wanted)):
            raise ValueError(t("The MCB descriptors of the device differ from the intended descriptors."))
    if any(r.reserved_control_bits or r.size < 1 for r in records):
        raise ValueError(t("The loaded MCB descriptor is not supported."))
    return records


def validate_mcb_stamp(actual, previous, *, count):
    records = validate_loaded_mcb(actual, previous, count=count)
    wanted = parse_mcb_records(previous, count=count)
    if any(not a.mutable_after_load and a.crc16 != b.crc16 for a, b in zip(records, wanted)):
        raise ValueError(t("The immutable MCB stamp of the device changed."))
    return records


class RelativeBaseCache:
    """Session-local PID7 observations, invalidated before load mutations."""

    def __init__(self):
        self._values = {}

    def observe(self, obj, raw):
        if type(raw) is not bytes or len(raw) != 4:
            raise ValueError(t("PID 7 must contain four bytes."))
        self._values[obj] = raw

    def get(self, obj):
        return self._values[obj]

    def invalidate(self, obj=None):
        if obj is None:
            self._values.clear()
        else:
            self._values.pop(obj, None)
