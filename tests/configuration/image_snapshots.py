"""A small System 2 product with one parameter of each stored kind and the readings of a device that runs it.

The product holds one absolute segment (0x100 to 0x1FF, see conftest) with the parameters at fixed places in its
first 16 bytes and the communication tables from offset 22 (address table) and 80 (association table). A reading is
a complete, valid capture: every memory region is covered by logged reads and the load state is reported.
"""
import copy
import hashlib
import io
import zipfile

from xknx.dpt import DPT2ByteFloat

from configuration.activation_xml import block, choose, otherwise, parameter, reference, rid, rr, static_of, when
from configuration.conftest import APP, CODE, NS, SEGMENT, application_xml
from knxplain.configuration.crc import crc16_ccitt_false
from knxplain.products.application import Application, application_entry

ADDRESS = '1.1.5'
PROGRAM = 'ApplicationNumber="176" ApplicationVersion="11"'
TYPES = {
    'Byte': '<TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="200"/>',
    'Signed': '<TypeNumber Type="signedInt" SizeInBit="8" minInclusive="-100" maxInclusive="100"/>',
    'Nibble': '<TypeNumber Type="unsignedInt" SizeInBit="4" minInclusive="0" maxInclusive="15"/>',
    'Mode': '<TypeRestriction Base="Value" SizeInBit="2"><Enumeration Text="a" Value="0"/>'
            '<Enumeration Text="b" Value="1"/><Enumeration Text="c" Value="2"/></TypeRestriction>',
    'Bit': '<TypeNumber Type="unsignedInt" SizeInBit="1" minInclusive="0" maxInclusive="1"/>',
    'Word': '<TypeNumber Type="unsignedInt" SizeInBit="16" minInclusive="0" maxInclusive="60000"/>',
    'Temp': '<TypeFloat Encoding="DPT 9" minInclusive="-20" maxInclusive="40"/>',
    'Text': '<TypeText SizeInBit="32"/>',
    'Time': '<TypeTime Unit="Seconds" SizeInBit="8" maxInclusive="100"/>',
}
# name: (parameter number, type, offset or None for no storage, bit offset, product default)
FIELDS = {
    'byte': (1, 'Byte', 0, 0, '0'), 'signed': (2, 'Signed', 1, 0, '0'), 'high': (3, 'Nibble', 2, 0, '0'),
    'low': (4, 'Nibble', 2, 4, '0'), 'mode': (5, 'Mode', 3, 0, '0'), 'flag': (6, 'Bit', 3, 7, '0'),
    'word': (7, 'Word', 4, 0, '0'), 'temp': (8, 'Temp', 6, 0, '0'), 'text': (9, 'Text', 8, 0, 'xxxx'),
    'delay': (10, 'Time', 12, 0, '0'),
    # not part of the standard product: a byte over both nibbles of `high` and `low`, a byte that is stored in
    # another segment, a selector, a helper without storage and a text without storage
    'overlap': (11, 'Byte', 2, 0, '0'), 'far': (12, 'Byte', 0, 0, '0'), 'selector': (13, 'Mode', 13, 0, '0'),
    'helper': (14, 'Byte', None, 0, '5'), 'label': (15, 'Text', None, 0, 'abc'),
    # a download option: a selector of the load procedure that the device does not store
    'option': (16, 'Mode', None, 0, '0'),
    # a byte in the property 9 of object 5, at offset 1 of the property data
    'prop': (17, 'Byte', 'property', 0, '0'),
    # a byte over the bits of `mode` and `flag`
    'overlap3': (18, 'Byte', 3, 0, '0'),
}
PROPERTY_DATA = bytes([0x11, 0x22, 0x33, 0x44])
STANDARD = ('byte', 'signed', 'high', 'low', 'mode', 'flag', 'word', 'temp', 'text', 'delay')
FAR_SEGMENT = f'{APP}_AS-0200'
FAR_CODE = f'<AbsoluteSegment Id="{FAR_SEGMENT}" Address="512" Size="16"/>'
ADDRESS_TABLE = bytes.fromhex('03' '1105' '0801' '0802')
ASSOCIATION_TABLE = bytes.fromhex('02' '0100' '0202')
ADDRESS_TABLE_AT, ASSOCIATION_TABLE_AT = 0x116, 0x150


def ref(name):
    """Parameter reference id of a field, the key of a requested change."""
    return rid(FIELDS[name][0])


def device_data(**changes):
    """The 256 bytes of the segment: values in the parameter bytes, 0xEE elsewhere, the tables at their places."""
    raw = bytearray(b'\xee' * 256)
    raw[0:2] = bytes([10, 0xfb])
    raw[2] = 0x37
    raw[3] = 0x55  # mode 1 in the top two bits, the other bits noise (0x15) that edits must keep
    raw[4:6] = (256).to_bytes(2, 'big')
    raw[6:8] = DPT2ByteFloat.to_knx(20.0).value
    raw[8:12] = b'abcd'
    raw[12] = 30
    raw[13] = 0x40  # the selector: mode 1
    for offset, value in changes.items():
        raw[int(offset)] = value
    for at, table in ((ADDRESS_TABLE_AT, ADDRESS_TABLE), (ASSOCIATION_TABLE_AT, ASSOCIATION_TABLE)):
        raw[at - 0x100:at - 0x100 + len(table)] = table
    return bytes(raw)


def option_procedure():
    """A load procedure whose steps depend on the download option."""
    return (f'<LoadProcedures><LoadProcedure MergeId="2">'
            f'{choose(16, when("1", "<LdCtrlConnect/>"), otherwise("<LdCtrlDisconnect/>"))}'
            f'</LoadProcedure></LoadProcedures>')


def calculation_rule(left, right, *, lr=None, rl=None, number=1, language=None):
    """One ParameterCalculation over the fields `left` (alias a) and `right` (alias b) with the given formulas."""
    formulas = ''.join(f'<{tag}>{text}</{tag}>' for tag, text in
                       (('LRTransformation', lr), ('RLTransformation', rl)) if text is not None)
    language = '' if language is None else f' Language="{language}"'
    sides = [f'<ParameterRefRef RefId="{ref(name)}" AliasName="{alias}"/>'
             for alias, name in (('a', left), ('b', right))]
    return (f'<ParameterCalculation Id="{APP}_PC-{number}"{language}><LParameters>{sides[0]}</LParameters>'
            f'<RParameters>{sides[1]}</RParameters>{formulas}</ParameterCalculation>')


def calculations(*rules):
    return f'<ParameterCalculations>{"".join(rules)}</ParameterCalculations>'


def calculation(left, right, **formulas):
    """The ParameterCalculations part with one rule."""
    return calculations(calculation_rule(left, right, **formulas))


def memory(name):
    """Memory element of a field; `far` lies in the segment that a reading usually does not hold."""
    if FIELDS[name][2] == 'property':
        return '<Property ObjectIndex="5" PropertyId="9" Offset="1" BitOffset="0"/>'
    segment = FAR_SEGMENT if name == 'far' else SEGMENT
    return f'<Memory CodeSegment="{segment}" Offset="{FIELDS[name][2]}" BitOffset="{FIELDS[name][3]}"/>'


def product_xml(*, names=STANDARD, program=PROGRAM, mask='MV-0020', dynamic=None, static='', code=None, **parts):
    """The application XML with the named fields as editable, visible parameters. `dynamic` replaces the default
    page that shows every field, `static` adds elements to the Static part."""
    kinds = sorted({FIELDS[n][1] for n in names})
    types = '<ParameterTypes>' + ''.join(
        f'<ParameterType Id="{APP}_PT-{k}">{TYPES[k]}</ParameterType>' for k in kinds) + '</ParameterTypes>'
    parameters = [parameter(FIELDS[n][0], FIELDS[n][1], FIELDS[n][4],
                            inner=memory(n) if FIELDS[n][2] is not None else '', Text=f'Text {n}')
                  for n in names]
    references = [reference(FIELDS[n][0], access='ReadWrite') for n in names]
    body = types + static_of([], parameters, references) + static
    if dynamic is None:
        dynamic = block(*[rr(FIELDS[n][0]) for n in names])
    if code is None:
        code = CODE + (FAR_CODE if 'far' in names else '')
    return application_xml(mask, program=program, static=body, dynamic=dynamic, code=code, **parts)


def knxprod(xml):
    """The bytes of a product file that holds only this application."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr(application_entry(APP), xml)
    return buffer.getvalue()


class Product:
    """The application, its file bytes and their SHA-256 (the reading names the file it was made for)."""

    def __init__(self, xml=None, **kwargs):
        self.xml = xml if xml is not None else product_xml(**kwargs)
        self.bytes = knxprod(self.xml)
        self.sha256 = hashlib.sha256(self.bytes).hexdigest()
        with zipfile.ZipFile(io.BytesIO(self.bytes)) as archive:
            self.app = Application.from_archive(archive, APP)


def read_log(size=256, start=0x100):
    """Memory reads that cover [start, start + size) in requests of at most 63 bytes."""
    return [{'type': 'MemoryRead', 'address': start + at, 'count': min(63, size - at)} for at in range(0, size, 63)]


def reading(product, data=None, *, tables=True, **extra):
    """A complete reading of the device, as the reader stores it. `extra` replaces or adds snapshot keys."""
    data = data if data is not None else device_data()
    snapshot = {
        'address': ADDRESS, 'application': APP, 'source_sha256': product.sha256, 'complete': True, 'written': False,
        'program': {'manufacturer': 131, 'number': 176, 'version': 11}, 'mask': '0x0020',
        'finished': '2026-01-01T00:00:00+00:00', 'audit': read_log(),
        'segments': [{'id': SEGMENT, 'address': 0x100, 'size': 256, 'data_hex': data.hex(),
                      'sha256': hashlib.sha256(data).hexdigest()}],
        'application_load_state_before': '01', 'application_load_state_after': '01',
    }
    if tables:
        snapshot['tables'] = {'layout': 'memory', 'address_hex': ADDRESS_TABLE.hex(),
                              'association_hex': ASSOCIATION_TABLE.hex(), 'address_location': ADDRESS_TABLE_AT,
                              'association_location': ASSOCIATION_TABLE_AT, 'links': [[0, '1/0/1'], [2, '1/0/2']]}
    snapshot.update(extra)
    return snapshot


def with_property(snapshot, data=PROPERTY_DATA):
    """The reading of a System 2 device that also read the property data of object 5 (the field `prop`), with the
    proof of the object type that the object resolution needs."""
    snapshot.update(object_resolution='object_type', object_types=[[5, 0]], properties=[
        {'object_reference': 5, 'object_index': 5, 'property_id': 9, 'count': len(data), 'data_hex': data.hex(),
         'sha256': hashlib.sha256(data).hexdigest()}])
    snapshot['audit'] += [
        {'type': 'PropertyValueRead', 'object_index': 5, 'property_id': 1, 'start_index': 1, 'count': 1},
        {'type': 'PropertyValueRead', 'object_index': 5, 'property_id': 9, 'start_index': 1, 'count': len(data)}]
    return snapshot


PROPERTY_ADDRESSES = bytes.fromhex('1105' '0801' '0802')
PROPERTY_ASSOCIATIONS = bytes.fromhex('0001' '0001' '0002' '0002')
GROUP_OBJECTS = bytes(4)
SYSTEM_B_MASK = 'MV-07B0'


def property_reading(product, **extra):
    """A reading of a System B device: the tables come from the property reads of objects 1 to 3 (PID 23).
    The product must have been made with `mask=SYSTEM_B_MASK`."""
    snapshot = reading(product, tables=False, mask='0x07B0')
    snapshot['tables'] = {'layout': 'property', 'address_hex': PROPERTY_ADDRESSES.hex(),
                          'association_hex': PROPERTY_ASSOCIATIONS.hex(), 'links': [[1, '2/1/5'], [2, '1/0/1']]}
    snapshot['group_object_table'] = {'object_index': 3, 'property_id': 23, 'count': 2,
                                      'data_hex': GROUP_OBJECTS.hex(),
                                      'sha256': hashlib.sha256(GROUP_OBJECTS).hexdigest()}
    snapshot['audit'] += [{'type': 'PropertyValueRead', 'object_index': index, 'property_id': 23, 'start_index': 1,
                           'count': count} for index, count in ((1, 3), (2, 2), (3, 2))]
    snapshot.update(extra)
    return snapshot


ETS5 = f'{PROGRAM} MinEtsVersion="5.0"'


def project_xml(options, *, application=APP, number='176', version='11', mask='MV-0020'):
    """The application XML of a project (bytes) that carries only the download options of its program."""
    return (f'<KNX xmlns="{NS}"><ManufacturerData><Manufacturer RefId="M-0083"><ApplicationPrograms>'
            f'<ApplicationProgram Id="{application}" ApplicationNumber="{number}" ApplicationVersion="{version}" '
            f'MaskVersion="{mask}"><Static><Options {options}/></Static></ApplicationProgram></ApplicationPrograms>'
            f'</Manufacturer></ManufacturerData></KNX>').encode()


def linked_device():
    """(product, reading) of a device with the group objects 0 and 1, both shown by the product, and the one link
    object 0 to 1/0/1. The table bytes come from the formatter of the mask, so the reading is consistent."""
    from knxplain.configuration.communication_tables import build_tables
    from knxplain.configuration.table_formats import formatter_for
    from knxplain.configuration.table_formats.base import TableBytes
    from configuration.activation_xml import obj
    dynamic = block(*[rr(FIELDS[n][0]) for n in STANDARD], obj(0), obj(1))
    product = Product(objects=(0, 1), dynamic=dynamic)
    model = build_tables(product.app, flags={}, links=[(0, '1/0/1', True)], active={0, 1}, reset_unlinked=False)
    base = TableBytes(bytes([1, 0x11, 0x05]) + bytes(0x31), bytes(0x30), bytes([2, 0x80]) + bytes(6),
                      {'address': ADDRESS_TABLE_AT, 'association': ASSOCIATION_TABLE_AT, 'objects': 0x180})
    written = formatter_for(product.app).format(product.app, model, base)
    address = written.address[:1 + 2 * written.address[0]]
    association = written.association[:1 + 2 * written.association[0]]
    data = bytearray(device_data())
    for at, raw in ((ADDRESS_TABLE_AT, address), (ASSOCIATION_TABLE_AT, association), (0x180, written.objects)):
        data[at - 0x100:at - 0x100 + len(raw)] = raw
    snapshot = reading(product, bytes(data))
    snapshot['tables'].update(address_hex=address.hex(), association_hex=association.hex(), links=[[0, '1/0/1']])
    return product, snapshot


TABLE_A, TABLE_B, TABLE_OBJECTS = f'{APP}_AS-A', f'{APP}_AS-B', f'{APP}_AS-C'


def block_device(*, dynamic=False):
    """(product, reading) of a device whose address and association tables have segments of their own.

    The blocks are the product's code segments (extent source product_code_segment) or, with `dynamic`, extents that
    the device located under dynamic table management (extent source device_pointer, byte 0x111 names the table).
    The reading holds only the table blocks and a small segment with byte 0x111."""
    if dynamic:
        sizes, association_at, source, program = (7, 0x180 - 0x11D), 0x11D, 'device_pointer', DYNAMIC
        code = (f'<AbsoluteSegment Id="{TABLE_A}" Address="278" Size="58"/>'
                f'<AbsoluteSegment Id="{TABLE_B}" Address="336" Size="48"/>'
                f'<AbsoluteSegment Id="{TABLE_OBJECTS}" Address="384" Size="64"/>')
    else:
        sizes, association_at, source, program = (58, 48), 0x150, 'product_code_segment', PROGRAM
        code = (f'<AbsoluteSegment Id="{TABLE_A}" Address="278" Size="58"/>'
                f'<AbsoluteSegment Id="{TABLE_B}" Address="336" Size="48"/>'
                f'<AbsoluteSegment Id="{TABLE_OBJECTS}" Address="384" Size="64"/>')
    tables = (f'<AddressTable CodeSegment="{TABLE_A}" MaxEntries="8"/>'
              f'<AssociationTable CodeSegment="{TABLE_B}" MaxEntries="8"/>')
    product = Product(names=(), code=code, tables=tables, object_table=f'CodeSegment="{TABLE_OBJECTS}"',
                      program=program)
    memory = bytearray(b'\xee' * 0x80)
    memory[0x16:0x16 + len(ADDRESS_TABLE)] = ADDRESS_TABLE
    memory[association_at - 0x100:association_at - 0x100 + len(ASSOCIATION_TABLE)] = ASSOCIATION_TABLE
    memory[0x11] = association_at & 0xff
    snapshot = reading(product, tables=False)
    pointer = bytes(memory[0x10:0x14])
    snapshot['segments'] = [{'id': 'pointer', 'kind': 'absolute', 'address': 0x110, 'size': 4,
                             'data_hex': pointer.hex(), 'sha256': hashlib.sha256(pointer).hexdigest()}]
    snapshot['table_segments'] = []
    for index, (code_segment, start, size) in enumerate(((TABLE_A, 0x116, sizes[0]),
                                                           (TABLE_B, association_at, sizes[1])), 1):
        raw = bytes(memory[start - 0x100:start - 0x100 + size])
        snapshot['table_segments'].append({
            'object_index': index, 'code_segment': code_segment, 'address': start, 'size': size,
            'extent_source': source, 'data_hex': raw.hex(), 'sha256': hashlib.sha256(raw).hexdigest()})
    snapshot['tables'] = {'layout': 'memory', 'address_hex': ADDRESS_TABLE.hex(),
                          'association_hex': ASSOCIATION_TABLE.hex(), 'address_location': 0x116,
                          'association_location': association_at, 'links': [[0, '1/0/1'], [2, '1/0/2']]}
    snapshot['audit'] = read_log(0x80, 0x100)
    return product, snapshot


DYNAMIC = f'{PROGRAM} DynamicTableManagement="true"'
TABLE_PROCEDURE = ('<LoadProcedures><LoadProcedure><LdCtrlLoadImageProp ObjIdx="1" PropId="27" Count="1"/>'
                   '<LdCtrlLoadImageProp ObjIdx="2" PropId="27" Count="1"/></LoadProcedure></LoadProcedures>')


def mcb_table_device():
    """(product, reading) of a System 7 device whose two table blocks (16 bytes each, in the segment of the standard
    product) are checked by the MCB properties 27 of the objects 1 and 2, read before and after the memory."""
    product = Product(mask=SYSTEM7_MASK, static=TABLE_PROCEDURE)
    snapshot = reading(product, mask='0x0705')
    data = device_data()
    blocks = {1: (0x116, data[0x16:0x26]), 2: (0x150, data[0x50:0x60])}
    snapshot['table_segments'] = [
        {'object_index': index, 'address': start, 'size': len(raw), 'data_hex': raw.hex(),
         'sha256': hashlib.sha256(raw).hexdigest()} for index, (start, raw) in blocks.items()]
    snapshot['load_properties'] = []
    frame = []
    for index, (_, raw) in blocks.items():
        metadata = len(raw).to_bytes(4, 'big') + bytes([0, 0]) + crc16_ccitt_false(raw).to_bytes(2, 'big')
        record = {'object_reference': index, 'object_index': index, 'property_id': 27, 'data_type': 24, 'count': 1,
                  'data_hex': metadata.hex(), 'sha256': hashlib.sha256(metadata).hexdigest()}
        snapshot['load_properties'].append({'before': record, 'after': dict(record)})
        frame += [{'type': 'PropertyDescriptionRead', 'object_index': index, 'property_id': 27},
                  {'type': 'PropertyValueRead', 'object_index': index, 'property_id': 27, 'start_index': 1,
                   'count': 1}]
    snapshot.update(object_resolution='object_type', object_types=[[1, 1], [2, 2]])
    snapshot['audit'] = (copy.deepcopy(frame) + snapshot['audit'] + copy.deepcopy(frame) +
                         [{'type': 'PropertyValueRead', 'object_index': i, 'property_id': 1, 'start_index': 1,
                           'count': 1} for i in (1, 2)])
    return product, snapshot


EEPROM_PROCEDURE = ('<LoadProcedures><LoadProcedure>'
                    '<LdCtrlAbsSegment LsmIdx="1" SegType="0" SegFlags="0" MemType="3" Address="278" Size="16" '
                    'Access="0"/>'
                    '<LdCtrlAbsSegment LsmIdx="2" SegType="0" SegFlags="0" MemType="3" Address="336" Size="16" '
                    'Access="0"/></LoadProcedure></LoadProcedures>')


def eeprom_table_device():
    """(product, reading) of a System 7 device whose table blocks are the product's EEPROM segments (16 bytes each)
    that are read twice, together with the reference property 7 of their objects 1 and 2."""
    code = (f'<AbsoluteSegment Id="{TABLE_A}" Address="278" Size="16"/>'
            f'<AbsoluteSegment Id="{TABLE_B}" Address="336" Size="16"/>'
            f'<AbsoluteSegment Id="{TABLE_OBJECTS}" Address="384" Size="64"/>')
    tables = (f'<AddressTable CodeSegment="{TABLE_A}" MaxEntries="8"/>'
              f'<AssociationTable CodeSegment="{TABLE_B}" MaxEntries="8"/>')
    product = Product(mask=SYSTEM7_MASK, names=(), code=code, tables=tables,
                      object_table=f'CodeSegment="{TABLE_OBJECTS}"', static=EEPROM_PROCEDURE)
    memory = bytearray(b'\xee' * 0x100)
    memory[0x16:0x16 + len(ADDRESS_TABLE)] = ADDRESS_TABLE
    memory[0x50:0x50 + len(ASSOCIATION_TABLE)] = ASSOCIATION_TABLE
    snapshot = reading(product, tables=False, mask='0x0705')
    snapshot['segments'] = []
    snapshot['table_segments'] = []
    for index, code_segment, start, active in ((1, TABLE_A, 278, ADDRESS_TABLE), (2, TABLE_B, 336, ASSOCIATION_TABLE)):
        raw = bytes(memory[start - 0x100:start - 0x100 + 16])
        reference = start.to_bytes(2, 'big').hex()
        snapshot['table_segments'].append({
            'object_index': index, 'code_segment': code_segment, 'address': start, 'size': 16,
            'extent_source': 'product_eeprom', 'data_hex': raw.hex(), 'sha256': hashlib.sha256(raw).hexdigest(),
            'reference_before_hex': reference, 'reference_after_hex': reference, 'active_after_hex': active.hex()})
    snapshot['tables'] = {'layout': 'memory', 'address_hex': ADDRESS_TABLE.hex(),
                          'association_hex': ASSOCIATION_TABLE.hex(), 'address_location': 278,
                          'association_location': 336, 'links': [[0, '1/0/1'], [2, '1/0/2']]}
    snapshot['audit'] = [{'type': 'MemoryRead', 'address': start, 'count': 16} for start in (278, 278, 336, 336)]
    for index in (1, 2):
        snapshot['audit'] += [{'type': 'PropertyValueRead', 'object_index': index, 'property_id': 7,
                               'start_index': 1, 'count': 1}] * 2
    return product, snapshot


def moved_tables_device():
    """(product, reading) of the standard product whose association table the device keeps at 0x11D instead of the
    product's 0x150."""
    data = bytearray(device_data())
    data[0x50:0x55] = b'\xee' * 5
    data[0x1d:0x22] = ASSOCIATION_TABLE
    product = Product()
    snapshot = reading(product, bytes(data))
    snapshot['tables']['association_location'] = 0x11d
    return product, snapshot


SYSTEM300_MASK = 'MV-0300-01000001000000000000'
TABLE_RESOURCES = ('GroupAddressTable', 'GroupAssociationTable', 'GroupObjectTable')
# object type and PID of the table resources in the mask file of the System 300 above
TABLE_PROPERTIES = {'GroupAddressTable': (1, 23), 'GroupAssociationTable': (2, 23), 'GroupObjectTable': (9, 51)}
TABLE_INDEXES = {'GroupAddressTable': 7, 'GroupAssociationTable': 8, 'GroupObjectTable': 9}


def object_property_reading(product):
    """A reading of a System 300 device: the tables are properties of device objects (object type 1, 2 and 9) that
    the capture resolved to the runtime indexes 7, 8 and 9. The product must have been made with
    `mask=SYSTEM300_MASK`."""
    snapshot = property_reading(product)
    snapshot['table_properties'] = [
        {'resource': name, 'object_type': TABLE_PROPERTIES[name][0], 'property_id': TABLE_PROPERTIES[name][1],
         'object_index': TABLE_INDEXES[name]} for name in TABLE_RESOURCES]
    snapshot['audit'] = [r for r in snapshot['audit'] if not (
        r['type'] == 'PropertyValueRead' and r.get('property_id') == 23 and r.get('object_index') in (1, 2, 3))]
    for name, count in zip(TABLE_RESOURCES, (3, 2, 2)):
        snapshot['audit'].append({'type': 'PropertyValueRead', 'object_index': TABLE_INDEXES[name],
                                  'property_id': TABLE_PROPERTIES[name][1], 'start_index': 1, 'count': count})
    snapshot['group_object_table'].update(object_index=9, property_id=51)
    return snapshot


SYSTEM7_MASK = 'MV-0705'
MCB_OBJECT = 4
LOAD_PROPERTY = (3, 7)
MCB_PROCEDURE = (f'<LoadProcedures><LoadProcedure><LdCtrlLoadImageProp ObjIdx="{MCB_OBJECT}" PropId="27" Count="1"/>'
                 f'<LdCtrlAbsSegment LsmIdx="{MCB_OBJECT}" SegType="0" SegFlags="128" MemType="3" Address="256" '
                 f'Size="256" Access="0"/></LoadProcedure></LoadProcedures>')
LOAD_PROCEDURE = MCB_PROCEDURE.replace(
    '<LdCtrlAbsSegment', '<LdCtrlLoadImageProp ObjIdx="3" PropId="7"/><LdCtrlAbsSegment')


def mcb_record(data):
    """The MCB property of one segment: size, access 0 and the CRC of the bytes (what the device reports)."""
    raw = (256).to_bytes(4, 'big') + bytes([0, 0]) + crc16_ccitt_false(data).to_bytes(2, 'big')
    return {'object_index': MCB_OBJECT, 'property_id': 27, 'data_type': 24, 'count': 1, 'data_hex': raw.hex(),
            'sha256': hashlib.sha256(raw).hexdigest()}


def system7_reading(product, data=None, *, load_property=False):
    """A reading of a System 7 device (mask 0705): the CRC of the segment comes from the MCB property of the
    application object, read before and after the memory. With `load_property` it also holds the metadata
    property of object 3 (PID 7); the product must then have been made with `static=LOAD_PROCEDURE`."""
    data = data if data is not None else device_data()
    snapshot = reading(product, data, mask='0x0705')
    description = {'type': 'PropertyDescriptionRead', 'object_index': MCB_OBJECT, 'property_id': 27}
    value = {'type': 'PropertyValueRead', 'object_index': MCB_OBJECT, 'property_id': 27, 'start_index': 1, 'count': 1}
    frame = [description, value]
    snapshot['layout_validation'] = {'mode': 'mcb_crc16', 'mcb_before': mcb_record(data),
                                     'mcb_after': mcb_record(data)}
    snapshot['application_object'] = MCB_OBJECT
    if load_property:
        metadata = bytes(8)
        record = {'object_reference': 3, 'object_index': 3, 'property_id': 7, 'data_type': 24, 'count': 1,
                  'data_hex': metadata.hex(), 'sha256': hashlib.sha256(metadata).hexdigest()}
        frame += [{'type': 'PropertyDescriptionRead', 'object_index': 3, 'property_id': 7},
                  {'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 7, 'start_index': 1, 'count': 1}]
        snapshot.update(load_properties=[{'before': record, 'after': dict(record)}], object_resolution='object_type',
                        object_types=[[3, 3]])
        snapshot['audit'].append({'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 1,
                                  'start_index': 1, 'count': 1})
    snapshot['audit'] = copy.deepcopy(frame) + snapshot['audit'] + copy.deepcopy(frame)
    return snapshot
