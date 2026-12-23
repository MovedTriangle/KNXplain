"""Products with stored parameters and device snapshots for the decoder tests.

A parameter n sits in the memory segment `SEGMENT` (0x100..0x1FF, mask MV-0020); `stored(n, kind, offset)` gives its
Parameter and ParameterRef XML. `snapshot(...)` builds the reading that the reader would store: a read log that covers
the segment, the segment record with its hash, the application and mask evidence and the load state before and after.
"""
import hashlib
import re

from configuration.activation_xml import TYPES, parameter, reference, memory, rid
from configuration.conftest import APP, SEGMENT, make_app
from knxplain.configuration.decoding import decode_snapshot

ADDRESS = '1.1.1'
PRODUCT_SHA = 'ab' * 32
PROGRAM = 'ApplicationNumber="176" ApplicationVersion="50"'
START = 0x100
SIZE = 256

TYPES_HERE = {
    **TYPES,
    'S8': '<TypeNumber Type="signedInt" SizeInBit="8" minInclusive="-100" maxInclusive="100"/>',
    'S16': '<TypeNumber Type="signedInt" SizeInBit="16"/>',
    'U2': '<TypeNumber Type="unsignedInt" SizeInBit="2" minInclusive="0" maxInclusive="3"/>',
    'U3': '<TypeNumber Type="unsignedInt" SizeInBit="3" minInclusive="0" maxInclusive="7"/>',
    'U7': '<TypeNumber Type="unsignedInt" SizeInBit="7" minInclusive="0" maxInclusive="127"/>',
    'U12': '<TypeNumber Type="unsignedInt" SizeInBit="12" minInclusive="0" maxInclusive="4095"/>',
    'U24': '<TypeNumber Type="unsignedInt" SizeInBit="24" minInclusive="0" maxInclusive="16777215"/>',
    'Time': '<TypeTime Unit="Seconds" SizeInBit="8" minInclusive="0" maxInclusive="200"/>',
    'Text16': '<TypeText SizeInBit="16"/>',
    'Text128': '<TypeText SizeInBit="128"/>',
    'Umlaut': '<TypeText SizeInBit="32" Pattern="[üö]+"/>',
    'E72': '<TypeRestriction Base="Value" SizeInBit="72"><Enumeration Text="a" Value="0"/></TypeRestriction>',
    'Digits': '<TypeText SizeInBit="32" Pattern="[0-9]+"/>',
    'E0': '<TypeRestriction Base="Value"><Enumeration Text="a" Value="0"/></TypeRestriction>',
    'E65': '<TypeRestriction Base="Value" SizeInBit="65"><Enumeration Text="a" Value="0"/></TypeRestriction>',
    'U64': '<TypeNumber Type="unsignedInt" SizeInBit="64"/>',
    'Huge': '<TypeNumber Type="unsignedInt" SizeInBit="65" minInclusive="0" maxInclusive="1"/>',
}


def types_xml(*names):
    return '<ParameterTypes>' + ''.join(
        f'<ParameterType Id="{APP}_PT-{name}">{TYPES_HERE[name]}</ParameterType>'
        for name in names) + '</ParameterTypes>'


def stored(n, kind='U8', offset=0, bit=0, segment=SEGMENT, value=None, **attributes):
    """(Parameter XML, ParameterRef XML) of parameter n, stored at `offset` of the segment."""
    return (parameter(n, kind, value, memory(offset, bit, segment), **attributes), reference(n))


def held(n, kind='U8', index=3, property_id=52, offset=0, bit=0, **attributes):
    """(Parameter XML, ParameterRef XML) of parameter n, held in a property of an interface object."""
    inner = f'<Property ObjectIndex="{index}" PropertyId="{property_id}" Offset="{offset}" BitOffset="{bit}"/>'
    return parameter(n, kind, None, inner, **attributes), reference(n)


def free(n, kind='E', value=None, **attributes):
    """(Parameter XML, ParameterRef XML) of a parameter without storage."""
    return parameter(n, kind, value, **attributes), reference(n)


def union(n, size_bits, *members, offset=0, bit=0, segment=SEGMENT):
    """(Union XML, ParameterRef XML of every member) with Memory at `offset`/`bit`; a member is
    (number, kind, offset in the union, bit offset in the union)."""
    inner = ''.join(parameter(m, kind, None, '', Offset=at, BitOffset=bit_at) for m, kind, at, bit_at in members)
    xml = f'<Union SizeInBit="{size_bits}">{memory(offset, bit, segment)}{inner}</Union>'
    return xml, ''.join(reference(m) for m, *_ in members)


def static_of(kinds, *pairs, extra=''):
    """The Static content: the named types and the (Parameter, ParameterRef) pairs."""
    return (types_xml(*kinds) + f'<Parameters>{"".join(p for p, _ in pairs)}</Parameters>'
            f'<ParameterRefs>{"".join(r for _, r in pairs)}</ParameterRefs>' + extra)


def product(*pairs, kinds=None, dynamic=None, extra='', **parts):
    """An application with the given (Parameter, ParameterRef) pairs. `kinds` defaults to every known type and
    `dynamic` to a page that shows every reference."""
    kinds = TYPES_HERE if kinds is None else kinds
    if dynamic is None:
        ids = [i for _, refs in pairs for i in re.findall(r'<ParameterRef Id="([^"]+)"', refs)]
        dynamic = ''.join(f'<ParameterRefRef RefId="{i}"/>' for i in ids)
    parts.setdefault('program', PROGRAM)
    return make_app(static=static_of(kinds, *pairs, extra=extra), dynamic=dynamic, **parts)


def image(*writes, size=SIZE):
    """The segment bytes: zeros with (offset, bytes) writes."""
    data = bytearray(size)
    for offset, raw in writes:
        data[offset:offset + len(raw)] = raw
    return bytes(data)


def reads(start=START, size=SIZE, step=63):
    """Memory reads in the log that cover [start, start + size)."""
    return [{'type': 'MemoryRead', 'address': a, 'count': min(step, start + size - a)}
            for a in range(start, start + size, step)]


def segment_record(data, segment_id=SEGMENT, start=START):
    return {'id': segment_id, 'kind': 'absolute', 'address': start, 'size': len(data), 'data_hex': data.hex(),
            'sha256': hashlib.sha256(data).hexdigest()}


def snapshot(data=None, **overrides):
    """A complete reading of one segment. `data` None builds no segment. Keyword arguments replace top-level keys."""
    result = {
        'address': ADDRESS, 'application': APP, 'source_sha256': PRODUCT_SHA, 'complete': True, 'written': False,
        'program': {'manufacturer': 0x83, 'number': 176, 'version': 50}, 'mask': '0x0020',
        'finished': '2026-01-01T00:00:00+00:00', 'audit': reads(),
        'segments': [] if data is None else [segment_record(data)],
        'application_load_state_before': '01', 'application_load_state_after': '01',
    }
    result.update(overrides)
    return result


def property_read(index, property_id, count, start=1):
    return {'type': 'PropertyValueRead', 'object_index': index, 'property_id': property_id, 'start_index': start,
            'count': count}


def resolved(*references):
    """Overrides of `snapshot` for MV-0020: the object resolution that proves the object types of `references`
    (each reference has the object type of its own number)."""
    return {'object_resolution': 'object_type', 'object_types': [[n, n] for n in references],
            'audit': [*reads(), *(property_read(n, 1, 1) for n in references)]}


def property_record(reference, property_id, data, count=None, index=None):
    """A captured parameter property with its hash; the runtime index is the reference (object_type procedure)."""
    return {'object_reference': reference, 'object_index': reference if index is None else index,
            'property_id': property_id, 'data_hex': data.hex(), 'sha256': hashlib.sha256(data).hexdigest(),
            'count': len(data) if count is None else count}


def with_properties(*records, reads_of=None, **overrides):
    """A snapshot that holds property records, the object resolution of their references and one read per property
    (`reads_of` replaces these reads)."""
    base = resolved(*sorted({r['object_reference'] for r in records}))
    own = reads_of if reads_of is not None else [property_read(r['object_index'], r['property_id'], r['count'])
                                                 for r in records if r['count']]
    base['audit'] = [*base['audit'], *own]
    return snapshot(image(), properties=list(records), **{**base, **overrides})


def decode(app, reading=None, **options):
    """decode_snapshot with the address and product hash that `snapshot` uses."""
    reading = snapshot(image()) if reading is None else reading
    return decode_snapshot(app, reading, address=ADDRESS, product_sha256=PRODUCT_SHA, **options)


def rows(report):
    """The parameter rows of a report by reference id."""
    return {row['id']: row for row in report['parameters']}


def row(report, n):
    return rows(report)[rid(n)]
