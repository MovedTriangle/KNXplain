"""Synthetic data for the tests of `devices/masks/system7`: small product programs with absolute segments and
load procedures, MCB records (PID 27) and readings with their audit log. Nothing here reads a real store or a bus."""
import copy
import hashlib

from configuration.conftest import make_app
from knxplain.configuration.crc import crc16_ccitt_false

OBJECT = 4
FIRST, GAP, SECOND = 'M-0083_A-0001-01-0000_AS-A', 'M-0083_A-0001-01-0000_AS-G', 'M-0083_A-0001-01-0000_AS-B'


def attributes(**values):
    """XML attributes; a value of None leaves the attribute out."""
    return ' '.join(f'{name}="{value}"' for name, value in values.items() if value is not None)


def absolute_segment(identifier, address=None, size=None):
    return f'<AbsoluteSegment {attributes(Id=identifier, Address=address, Size=size)}/>'


def table_nodes(address_table=(FIRST, None), association_table=(SECOND, None)):
    """AddressTable and AssociationTable nodes: (code segment, offset), or None for no node."""
    nodes = ''
    for name, spec in (('AddressTable', address_table), ('AssociationTable', association_table)):
        if spec is not None:
            nodes += f'<{name} {attributes(CodeSegment=spec[0], Offset=spec[1], MaxEntries=8)}/>'
    return nodes


def image_property(object_index, count=None, prop=27):
    return f'<LdCtrlLoadImageProp {attributes(ObjIdx=object_index, PropId=prop, Count=count)}/>'


def load_segment(object_index, address, size, *, flags=128, access=0, segment_type=0, memory_type=3):
    return ('<LdCtrlAbsSegment ' + attributes(LsmIdx=object_index, SegType=segment_type, SegFlags=flags,
                                              MemType=memory_type, Address=address, Size=size, Access=access) + '/>')


def procedure(*parts):
    return f'<LoadProcedure>{"".join(parts)}</LoadProcedure>'


def program_app(segments=(), procedures=(), tables='', mask='MV-0705'):
    """An application whose Static part holds the given segment, table and load procedure XML texts."""
    return make_app(mask, code=''.join(segments), tables=tables, object_table='',
                    static=f'<LoadProcedures>{"".join(procedures)}</LoadProcedures>')


def mcb_block(size, crc, access=0, control=0):
    return size.to_bytes(4, 'big') + bytes([control, access]) + crc.to_bytes(2, 'big')


def mcb_record(blocks, *, object_index=OBJECT, count=None):
    """The record of PID 27 as the capture stores it: one 8 byte block per entry of the MCB."""
    raw = b''.join(blocks)
    return {'object_index': object_index, 'property_id': 27, 'data_type': 24,
            'count': len(blocks) if count is None else count, 'data_hex': raw.hex(),
            'sha256': hashlib.sha256(raw).hexdigest()}


def read_requests(object_index=OBJECT, count=2):
    """What the capture asks for around the memory: the description and the whole table of PID 27."""
    return [{'type': 'PropertyDescriptionRead', 'object_index': object_index, 'property_id': 27},
            {'type': 'PropertyValueRead', 'object_index': object_index, 'property_id': 27, 'start_index': 1,
             'count': count}]


# The standard device: two CRC segments with a declared gap of 8 bytes between them.
FIRST_DATA, SECOND_DATA = bytes(range(16)), bytes(range(100, 116))
GAP_DATA = bytes(range(200, 208))
FIRST_AT, GAP_AT, SECOND_AT = 256, 272, 280


def standard_segments():
    return (absolute_segment(FIRST, FIRST_AT, 16), absolute_segment(GAP, GAP_AT, 8),
            absolute_segment(SECOND, SECOND_AT, 16))


def standard_procedure(*extra, count=2, gap=True):
    """MCB of the object 4 with the segments FIRST and SECOND (and the gap as a plain segment)."""
    parts = [image_property(OBJECT, count), load_segment(OBJECT, FIRST_AT, 16), load_segment(OBJECT, SECOND_AT, 16)]
    if gap:
        parts.append(load_segment(OBJECT, GAP_AT, 8, flags=0))
    return procedure(*parts, *extra)


def standard_app():
    return program_app(standard_segments(), [standard_procedure()])


def standard_blocks():
    return [mcb_block(16, crc16_ccitt_false(FIRST_DATA)), mcb_block(16, crc16_ccitt_false(SECOND_DATA))]


def standard_snapshot():
    """A valid reading of `standard_app()`; each call returns a new object that a test may change."""
    record = mcb_record(standard_blocks())
    frame = read_requests()
    audit = (copy.deepcopy(frame)
             + [{'type': 'MemoryRead', 'address': FIRST_AT, 'count': 16},
                {'type': 'MemoryRead', 'address': GAP_AT, 'count': 8},
                {'type': 'MemoryRead', 'address': SECOND_AT, 'count': 16},
                {'type': 'MemoryRead', 'address': GAP_AT, 'count': 8}]
             + copy.deepcopy(frame))
    return {
        'application_object': OBJECT,
        'layout_validation': {'mode': 'mcb_crc16', 'mcb_before': record, 'mcb_after': copy.deepcopy(record)},
        'segments': [{'id': FIRST, 'address': FIRST_AT, 'size': 16, 'data_hex': FIRST_DATA.hex()},
                     {'id': SECOND, 'address': SECOND_AT, 'size': 16, 'data_hex': SECOND_DATA.hex()}],
        'supplemental_segments': [{
            'id': GAP, 'address': GAP_AT, 'size': 8, 'left_anchor': FIRST, 'right_anchor': SECOND,
            'data_hex': GAP_DATA.hex(), 'sha256': hashlib.sha256(GAP_DATA).hexdigest(),
            'repeat_hex': GAP_DATA.hex(), 'mapping_verified': False}],
        'audit': audit,
    }
