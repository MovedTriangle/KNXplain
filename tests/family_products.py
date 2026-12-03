"""Synthetic application products and protocol peers for every mask family with group communication.

No hardware evidence. Table bytes and resource locations are literals (Resources 03.05.01, BCUs 09.04.01
§3.1.10.2.1.2, docs/developer/configuration/communication-tables.md), not derived from the schemas.
"""
import asyncio
from xml.etree import ElementTree as E

from knxplain.configuration.decoding import decode_snapshot
from knxplain.configuration.reader import read_configuration
from knxplain.devices.masks.inventory import DEFINITIONS
from knxplain.products.application import Application
from mask_peers import ADDRESS, ASSOCIATION, PROGRAM, Management, Peer, WirePeer

PL_ADDRESS = bytes.fromhex('03110189011234')
PARAMETER = 'M-0001_A-0102-03-0000_P-1_R-1'
SYSTEM_AREA = bytes(4) + PROGRAM[1:] + bytes(9) + b'\x80' + bytes(4)  # 0x100..0x115, 0x111 = 0x80
MEMORY_OBJECTS = bytes([8, 0]) + bytes(range(3 * 9))  # count, RAM flag pointer, 3-byte entries
M112_OBJECTS = bytes([9, 0, 0]) + bytes(range(4 * 9))  # count, RAM flag pointer, 4-byte entries 0..8
PROPERTY_OBJECTS = bytes(range(6 * 8))  # System 300: 6 bytes per object 1..8
SYSTEM_B_OBJECTS = bytes(range(2 * 8))
PROPERTY_ASSOCIATIONS = bytes.fromhex('000100040002000700010008')

# Product load procedure of the synthetic System 7 product: three LSMs, absolute segments with MCB (SegFlags 128)
M112_PROCEDURE = """<LoadProcedures><LoadProcedure>
  <LdCtrlConnect/>
  <LdCtrlUnload LsmIdx="1"/><LdCtrlUnload LsmIdx="2"/><LdCtrlUnload LsmIdx="3"/>
  <LdCtrlLoad LsmIdx="1"/>
  <LdCtrlAbsSegment LsmIdx="1" SegType="0" Address="16384" Size="9" Access="0" MemType="3" SegFlags="128"/>
  <LdCtrlTaskSegment LsmIdx="1" Address="16384"/>
  <LdCtrlLoadCompleted LsmIdx="1"/>
  <LdCtrlLoad LsmIdx="2"/>
  <LdCtrlAbsSegment LsmIdx="2" SegType="0" Address="16640" Size="9" Access="0" MemType="3" SegFlags="128"/>
  <LdCtrlTaskSegment LsmIdx="2" Address="16640"/>
  <LdCtrlLoadCompleted LsmIdx="2"/>
  <LdCtrlLoad LsmIdx="3"/>
  <LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="16896" Size="39" Access="0" MemType="3" SegFlags="128"/>
  <LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="4096" Size="1" Access="0" MemType="3" SegFlags="128"/>
  <LdCtrlTaskSegment LsmIdx="3" Address="4096"/>
  <LdCtrlLoadCompleted LsmIdx="3"/>
  <LdCtrlRestart/>
</LoadProcedure></LoadProcedures>"""


def _com_objects(numbers):
    """Always active 1-bit objects with communication, read and write flags; table, refs and channel refs."""
    objects = ''.join(f'<ComObject Id="O-{n}" Number="{n}" Text="O{n}" ObjectSize="1 Bit" CommunicationFlag="Enabled"'
                      f' ReadFlag="Enabled" WriteFlag="Enabled" Priority="Low"/>' for n in numbers)
    refs = ''.join(f'<ComObjectRef Id="O-{n}_R-1" RefId="O-{n}"/>' for n in numbers)
    channel = ''.join(f'<ComObjectRefRef RefId="O-{n}_R-1"/>' for n in numbers)
    return objects, f'<ComObjectRefs>{refs}</ComObjectRefs>' if numbers else '', channel


# The parameter property of the synthetic products: (reference in the product, runtime index the peer answers).
# System B: the device object, found through the IO list. System 300 property format: object type 3 (application),
# position 2 of its IO list. System 300 memory format: a fixed SystemProperty index.
SYSTEM_B_PARAMETER, SYSTEM300_PARAMETER, LEGACY_PARAMETER = (0, 0), (3, 2), (10, 10)
SYSTEM_B_IO_LIST = (2, bytes.fromhex('000000010002000900030004'))  # the profile objects 0..5 of the System B masks


def parameter_reference(mask_id):
    """The product reference of the parameter property, from the mask's declared interface objects: indexed objects
    (System B) take the device object, type-only objects (System 300 property format) the application type, none
    (System 300 memory format) a fixed SystemProperty index."""
    root = E.fromstring(DEFINITIONS[mask_id.upper()].DEFINITION_XML)
    objects = [n for n in root.iter() if n.tag.rsplit('}', 1)[-1] == 'InterfaceObject']
    if not objects:
        return LEGACY_PARAMETER[0]
    return SYSTEM_B_PARAMETER[0] if any(n.get('Index') is not None for n in objects) else SYSTEM300_PARAMETER[0]


def product(mask_id, segments, *, tables=True, property_parameter=False, extra_static='', attributes='',
            com_objects=(), property_object=None):
    if property_object is None:
        property_object = parameter_reference(mask_id)
    code = ''.join(f'<AbsoluteSegment Id="{i}" Address="{a}" Size="{s}"/>' for i, (a, s) in segments.items())
    objects, refs, channel = _com_objects(com_objects)
    # Property tables (tables=False) keep their objects in a ComObjectTable without code segment
    segment = ' CodeSegment="OT" Offset="0"' if tables else ''
    declared = ('<AddressTable CodeSegment="AT" Offset="0" MaxEntries="4"/>'
                '<AssociationTable CodeSegment="ZT" Offset="0" MaxEntries="4"/>' if tables else '')
    if tables or com_objects:
        declared += f'<ComObjectTable{segment}>{objects}</ComObjectTable>{refs}'
    storage = (f'<Property ObjectIndex="{property_object}" PropertyId="80" Offset="0" BitOffset="0"/>'
               if property_parameter
               else '<Memory CodeSegment="S1" Offset="0" BitOffset="0"/>')
    root = E.fromstring(f"""<ApplicationProgram Id="M-0001_A-0102-03-0000" Name="Synthetic full capture"
      ApplicationNumber="258" ApplicationVersion="3" MaskVersion="{mask_id}" PeiType="0" {attributes}><Static>
      <Code>{code}</Code>{declared}
      <ParameterTypes><ParameterType Id="U8"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0"
        maxInclusive="255"/></ParameterType></ParameterTypes>
      <Parameters><Parameter Id="P1" Name="Test value" Text="Test value" ParameterType="U8" Value="0">{storage}
        </Parameter></Parameters>
      <ParameterRefs><ParameterRef Id="{PARAMETER}" RefId="P1"/></ParameterRefs>{extra_static}</Static>
      <Dynamic><Channel Text="Test"><ParameterRefRef RefId="{PARAMETER}"/>{channel}</Channel></Dynamic>
      </ApplicationProgram>""")
    app = Application(root)
    app.mask_definition = E.fromstring(DEFINITIONS[mask_id.upper()].DEFINITION_XML)
    return app


def with_procedure_memory(app, memory, style=None):
    """Peer memory plus zeroed blocks for the ranges the mask procedure writes outside product segments.

    The ranges come from the mask file; blocks that touch a range merge with it, so every capture read still
    hits exactly one block and any other read fails."""
    from knxplain.downloads.mask_features import procedure_image_ranges
    blocks = dict(memory)
    for start, size in procedure_image_ranges(app, {'management_style': style} if style else {}):
        low, high = start, start + size
        touching = [b for b, data in blocks.items() if b <= high and low <= b + len(data)]
        low, high = min([low, *touching]), max([high, *(b + len(blocks[b]) for b in touching)])
        merged = bytearray(high - low)
        for base in touching:
            data = blocks.pop(base)
            merged[base - low:base - low + len(data)] = data
        blocks[low] = bytes(merged)
    return blocks


def padded(table):
    return table + bytes(9 - len(table))


def block(table, size):
    return table + bytes(size - len(table))


def header(pointer):
    """System area 0x100..0x115: program id at 0x104, association table pointer at 0x111."""
    raw = bytearray(bytes(4) + PROGRAM[1:] + bytes(14))
    raw[0x11] = pointer
    return bytes(raw)


OBJECTS = bytes([3, 0]) + bytes([0, 0x9F, 0]) * 3  # count, RAM flag pointer, (value pointer, config, type) 0..2
LINKED = [[1, '1/0/1'], [2, '1/0/2']]
# BCU1/BCU2 as ETS writes it: object 1 sends 1/0/1 from its reserved slot 1, slot 0 is free (FE)
BCU_ASSOCIATIONS = bytes.fromhex('02' + 'fe00' + '0101')


def static_bcu(mask):
    """BCU2 LSM with fixed tables: every byte the mask procedure writes lies in a product segment, the tables keep
    their product locations (association at 0x12A). RunError 0x10D holds FF, the value the procedure ends with."""
    segments = {'H': (256, 22), 'AT': (278, 20), 'ZT': (298, 20), 'OT': (318, 11), 'S1': (329, 807)}
    app = product(mask, segments, com_objects=(0, 1, 2))
    system = bytearray(header(298 & 0xFF))
    system[0x0D], system[0x12] = 0xFF, 318 & 0xFF  # RunError, object table pointer
    memory = {256: bytes(system), 278: block(bytes.fromhex('0211010801'), 20), 298: block(BCU_ASSOCIATIONS, 20),
              318: OBJECTS, 329: block(b'\x2a', 807)}
    props = {(3, 13): PROGRAM, (3, 5): b'\1', (1, 5): b'\1', (2, 5): b'\1', (1, 7): b'\1\x16', (2, 7): b'\1\x2a'}
    return app, Peer(memory=memory, properties=props)


def linked_bcu(mask):
    """Dynamic tables: addresses at 0x116, associations directly behind at 0x11B, objects at 0x12F. No product
    segment lies below 0x116, so the system area the mask procedure writes comes from the procedure capture."""
    segments = {'AT': (278, 5), 'ZT': (283, 20), 'OT': (303, 11), 'S1': (314, 822)}
    app = product(mask, segments, attributes='DynamicTableManagement="true"', com_objects=(0, 1, 2))
    system = bytearray(header(283 & 0xFF))
    system[0x12] = 303 & 0xFF  # object table pointer
    memory = {96: b'\x30', 256: bytes(system), 278: bytes.fromhex('0211010801'),
              283: block(BCU_ASSOCIATIONS, 20), 303: OBJECTS, 314: block(b'\x2a', 822)}
    props = {(3, 13): PROGRAM, (3, 5): b'\1', (1, 5): b'\1', (2, 5): b'\1', (1, 7): b'\1\x16', (2, 7): b'\1\x1b'}
    return app, Peer(memory=memory, properties=props if mask.startswith('MV-002') else {})  # BCU2 only


def system1(mask):
    address = PL_ADDRESS if mask in {'MV-1011', 'MV-1012', 'MV-1013'} else ADDRESS
    app = product(mask, {'SYS': (256, 22), 'AT': (278, 9), 'ZT': (384, 9), 'OT': (416, 29), 'S1': (4096, 1)})
    memory = {96: b'\x30', 256: SYSTEM_AREA, 278: padded(address), 384: padded(ASSOCIATION),
              416: MEMORY_OBJECTS, 4096: b'\x2a'}
    return app, Peer(memory=with_procedure_memory(app, memory))  # the procedure writes the gaps between tables


def system1_full(mask='MV-0011'):
    """Every byte the System 1 mask procedure writes (0x100..0x1FE) lies in a product segment."""
    segments = {'H': (256, 22), 'AT': (278, 16), 'ZT': (294, 16), 'OT': (310, 40), 'S1': (350, 161)}
    app = product(mask, segments)
    address = PL_ADDRESS if mask.startswith('MV-10') else ADDRESS
    memory = {96: b'\x30', 256: header(294 & 0xFF), 278: block(address, 16), 294: block(ASSOCIATION, 16),
              310: block(MEMORY_OBJECTS, 40), 350: block(b'\x2a', 161)}
    return app, Peer(memory=memory)


def system2(style_byte=0):
    app = product('MV-0020', {'AT': (512, 9), 'ZT': (768, 9), 'OT': (1024, 29), 'S1': (4096, 1)})
    memory = {277: bytes([style_byte]), 512: padded(ADDRESS), 768: padded(ASSOCIATION), 1024: MEMORY_OBJECTS,
              4096: b'\x2a'}
    props = {(3, 13): PROGRAM, (3, 5): b'\1', (1, 5): b'\1', (2, 5): b'\1', (1, 7): b'\2\0', (2, 7): b'\3\0'}
    return app, Peer(memory=with_procedure_memory(app, memory, 'lsm'), properties=props)  # LSM procedure memory


def system7():
    app = product('MV-0701', {'AT': (16384, 9), 'ZT': (16640, 9), 'OT': (16896, 39), 'S1': (4096, 1)})
    memory = {16384: padded(ADDRESS), 16640: padded(ASSOCIATION), 16896: M112_OBJECTS, 4096: b'\x2a',
              46826: b'\1\1', 46828: b'\1'}
    return app, Peer(memory=memory, properties={(3, 13): PROGRAM, (2, 7): b'\x41\0'})


def system300_legacy():
    app = product('MV-0300-01000000000000000000', {'AT': (278, 9), 'ZT': (384, 9), 'OT': (416, 29)},
                  property_parameter=True)
    props = {(0, 72): bytes.fromhex('01000000000000000000'), (7, 13): PROGRAM, (7, 5): b'\1', (1, 5): b'\1',
             (6, 5): b'\1', (1, 23): (1, ADDRESS), (6, 23): (1, ASSOCIATION), (10, 80): (1, b'\x2a')}
    memory = {278: padded(ADDRESS), 384: padded(ASSOCIATION), 416: MEMORY_OBJECTS}
    return app, Peer(memory=memory, properties=props, descriptions={(10, 80): 2})


def system300():
    app = product('MV-0300-01000001000000000000', {}, tables=False, property_parameter=True,
                  property_object=SYSTEM300_PARAMETER[0])
    at = SYSTEM300_PARAMETER[1], 80
    props = {(0, 72): bytes.fromhex('01000001000000000000'), (0, 71): (2, bytes.fromhex('00000009000300020001')),
             (2, 13): PROGRAM, (2, 5): b'\1', (4, 5): b'\1', (3, 5): b'\1', (4, 23): (2, ADDRESS[3:]),
             (3, 23): (4, PROPERTY_ASSOCIATIONS), (1, 51): (6, PROPERTY_OBJECTS), at: (1, b'\x2a')}
    descriptions = {(4, 23): 0x12, (3, 23): 20, (1, 51): 0x16, at: 2}  # PDT_GENERIC_02 as the mask declares
    return app, Peer(properties=props, descriptions=descriptions)


def system_b():
    app = product('MV-17B0', {}, tables=False, property_parameter=True, property_object=SYSTEM_B_PARAMETER[0])
    at = SYSTEM_B_PARAMETER[1], 80
    props = {(0, 56): b'\0\x0f', (0, 71): SYSTEM_B_IO_LIST, (1, 1): b'\0\1', (2, 1): b'\0\2', (3, 1): b'\0\x09',
             (4, 1): b'\0\3', (4, 13): (5, PROGRAM), (4, 5): b'\1', (1, 5): b'\1', (2, 5): b'\1',
             (1, 23): (2, ADDRESS[3:]), (2, 23): (4, PROPERTY_ASSOCIATIONS), (3, 23): (2, SYSTEM_B_OBJECTS),
             at: (1, b'\x2a'), (5, 1): b'\0\4', (5, 13): (5, bytes(5)), (1, 53): (1, b'\0')}
    # Program identity resources ApplicationId (object 4) and PeiprogId (object 5), PDT_GENERIC_05. 17B0 declares
    # the GroupAcknowledgeTable at object 1 PID 53 (PDT_BITSET8): no address is a PL group responder.
    descriptions = {(1, 23): 4, (2, 23): 20, (3, 23): 18, at: 2, (4, 13): 21, (5, 13): 21, (1, 53): 51}
    return app, Peer(properties=props, descriptions=descriptions)


def capture(app, peer):
    snapshot = asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, 'a' * 64))
    decoded = decode_snapshot(app, snapshot, address='1.1.1', product_sha256='a' * 64)
    assert decoded['values'] == {PARAMETER: '42'}
    assert snapshot['tables']['links'] == [[4, '1/1/1'], [7, '2/2/52'], [8, '1/1/1']]
    return snapshot


# System 300 products with their own load procedure (tests/downloads/test_system300_offline.py, tests/family_evidence.py)
LEGACY = 'MV-0300-01000000000000000000'
PROPERTY = 'MV-0300-01000001000000000000'
LEGACY_ADDRESSES, LEGACY_ASSOCIATIONS = bytes.fromhex('0211010801'), bytes.fromhex('010101')
# PDT_GENERIC_02/04/06: the mask declares 02 (object type 1, PID 23) and 06 (type 9, PID 51); type 2 is undeclared
GENERIC_02, GENERIC_04, GENERIC_06 = 0x12, 0x14, 0x16

LEGACY_PROCEDURE = """<LoadProcedures><LoadProcedure>
  <LdCtrlConnect/>
  <LdCtrlUnload LsmIdx="1"/><LdCtrlUnload LsmIdx="2"/><LdCtrlUnload LsmIdx="3"/>
  <LdCtrlLoad LsmIdx="1"/>
  <LdCtrlAbsSegment LsmIdx="1" SegType="0" Address="278" Size="9" Access="0" MemType="3" SegFlags="0"/>
  <LdCtrlTaskSegment LsmIdx="1" Address="278"/>
  <LdCtrlLoadCompleted LsmIdx="1"/>
  <LdCtrlLoad LsmIdx="2"/>
  <LdCtrlAbsSegment LsmIdx="2" SegType="0" Address="384" Size="9" Access="0" MemType="3" SegFlags="0"/>
  <LdCtrlTaskSegment LsmIdx="2" Address="384"/>
  <LdCtrlLoadCompleted LsmIdx="2"/>
  <LdCtrlLoad LsmIdx="3"/>
  <LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="416" Size="11" Access="0" MemType="3" SegFlags="0"/>
  <LdCtrlTaskSegment LsmIdx="3" Address="416"/>
  <LdCtrlLoadCompleted LsmIdx="3"/>
  <LdCtrlRestart/>
</LoadProcedure></LoadProcedures>"""

# Load controls addressed by object type like the mask's own Unload procedure; the object table (type 9, which has
# a load status but no load control in the mask) is written while the application loads
PROPERTY_PROCEDURE = """<LoadProcedures><LoadProcedure>
  <LdCtrlConnect/>
  <LdCtrlUnload ObjType="1" Occurrence="0"/><LdCtrlUnload ObjType="2" Occurrence="0"/>
  <LdCtrlUnload ObjType="3" Occurrence="0"/>
  <LdCtrlLoad ObjType="1" Occurrence="0"/>
  <LdCtrlWriteProp ObjType="1" Occurrence="0" PropId="23" StartElement="1" Count="1"/>
  <LdCtrlLoadCompleted ObjType="1" Occurrence="0"/>
  <LdCtrlLoad ObjType="2" Occurrence="0"/>
  <LdCtrlWriteProp ObjType="2" Occurrence="0" PropId="23" StartElement="1" Count="1"/>
  <LdCtrlLoadCompleted ObjType="2" Occurrence="0"/>
  <LdCtrlLoad ObjType="3" Occurrence="0"/>
  <LdCtrlWriteProp ObjType="9" Occurrence="0" PropId="51" StartElement="1" Count="1"/>
  <LdCtrlLoadCompleted ObjType="3" Occurrence="0"/>
  <LdCtrlRestart/>
</LoadProcedure></LoadProcedures>"""
PRODUCT_PROCEDURE = 'LoadProcedureStyle="ProductProcedure"'


def legacy(procedure=LEGACY_PROCEDURE):
    """Memory tables in product code segments; the device holds them at objects 1 and 6, the application at 7."""
    app = product(LEGACY, {'AT': (278, 9), 'ZT': (384, 9), 'OT': (416, 11)}, property_parameter=True,
                  com_objects=(0, 1, 2), extra_static=procedure, attributes=PRODUCT_PROCEDURE)
    props = {(0, 72): bytes.fromhex(LEGACY[8:]), (7, 13): PROGRAM, (7, 5): b'\1', (1, 5): b'\1', (6, 5): b'\1',
             (1, 23): (1, LEGACY_ADDRESSES), (6, 23): (1, LEGACY_ASSOCIATIONS), (10, 80): (1, b'\x2a')}
    memory = {278: block(LEGACY_ADDRESSES, 9), 384: block(LEGACY_ASSOCIATIONS, 9), 416: OBJECTS}
    return app, Peer(memory=memory, properties=props, descriptions={(10, 80): 2})


def property_tables(procedure=PROPERTY_PROCEDURE):
    """Objects 1 and 2 on 1/1/1; IO list: 0 device, 1 objects (9), 2 application (3), 3 associations, 4 addresses."""
    app = product(PROPERTY, {}, tables=False, property_parameter=True, com_objects=(1, 2), extra_static=procedure,
                  attributes=PRODUCT_PROCEDURE if procedure else '', property_object=SYSTEM300_PARAMETER[0])
    at = SYSTEM300_PARAMETER[1], 80
    props = {(0, 72): bytes.fromhex(PROPERTY[8:]), (0, 71): (2, bytes.fromhex('00000009000300020001')),
             (2, 13): PROGRAM, (2, 5): b'\1', (4, 5): b'\1', (3, 5): b'\1', (4, 23): (2, bytes.fromhex('0901')),
             (3, 23): (4, bytes.fromhex('0001000100010002')), (1, 51): (6, bytes.fromhex('aa1faaaaaaaa' * 2)),
             at: (1, b'\x2a')}
    descriptions = {(4, 23): GENERIC_02, (3, 23): GENERIC_04, (1, 51): GENERIC_06, at: 2}
    return app, Peer(properties=props, descriptions=descriptions)
