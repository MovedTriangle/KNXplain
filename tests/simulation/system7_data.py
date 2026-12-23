"""Offline archives of the System 7, System 1, System 2 and System 300 products for the simulator tests.

Everything is synthetic: a small product built in memory, the reading of a device that runs it, and the image and
archive the offline pipeline builds from both.
"""
import copy
import hashlib
import json
import inspect
from functools import lru_cache, wraps

from configuration.activation_xml import block, rr
from configuration.image_snapshots import (ADDRESS, ADDRESS_TABLE, ASSOCIATION_TABLE, FIELDS, PROGRAM, Product,
                                           device_data, read_log, reading, ref,
                                           SYSTEM300_MASK, object_property_reading)
from knxplain.configuration.archive import package_image
from knxplain.configuration.crc import crc16_ccitt_false
from knxplain.configuration.image import build_image

PRODUCT_STYLE = f'{PROGRAM} LoadProcedureStyle="ProductProcedure"'
# 0700 to 5705 keep the address table at 0x4000 (mask resource GroupAddressTable)
PARAMETERS_AT, ADDRESS_AT, ASSOCIATION_AT, OBJECTS_AT = 0x100, 0x4000, 0x4040, 0x180
OBJECT_REF = 'M-0083_A-00B0-32-0B5E_AS-'


def segment_id(address):
    return f'{OBJECT_REF}{address:04X}'


def code_and_tables(address_at, association_at):
    code = ''.join(f'<AbsoluteSegment Id="{segment_id(a)}" Address="{a}" Size="{size}"/>'
                   for a, size in ((PARAMETERS_AT, 22), (address_at, 16), (association_at, 16), (OBJECTS_AT, 16)))
    tables = (f'<AddressTable CodeSegment="{segment_id(address_at)}" MaxEntries="7"/>'
              f'<AssociationTable CodeSegment="{segment_id(association_at)}" MaxEntries="7"/>')
    return code, tables


HARDWARE = '000000000001'


def segment(lsm, address, size, flags=0):
    return (f'<LdCtrlAbsSegment LsmIdx="{lsm}" SegType="0" SegFlags="{flags}" MemType="3" Address="{address}" '
            f'Size="{size}" Access="0"/>')


def lsm(number, *body):
    return f'<LdCtrlLoad LsmIdx="{number}"/>{"".join(body)}<LdCtrlLoadCompleted LsmIdx="{number}"/>'


def procedure(*steps, connect=True):
    head, tail = ('<LdCtrlConnect/>', '<LdCtrlRestart/><LdCtrlDisconnect/>') if connect else ('', '')
    return f'<LoadProcedures><LoadProcedure>{head}{"".join(steps)}{tail}</LoadProcedure></LoadProcedures>'


UNLOAD = ''.join(f'<LdCtrlUnload LsmIdx="{n}"/>' for n in (1, 2, 3))
SYSTEM7_PROCEDURE = procedure(
    f'<LdCtrlCompareProp ObjIdx="0" PropId="78" InlineData="{HARDWARE}"/>', UNLOAD,
    lsm(1, segment(1, ADDRESS_AT, 16)), lsm(2, segment(2, ASSOCIATION_AT, 16)),
    lsm(3, segment(3, PARAMETERS_AT, 22, 128), segment(3, OBJECTS_AT, 16, 128)),
    '<LdCtrlLoadImageProp ObjIdx="3" PropId="27" Count="2"/>')


def once(build):
    """Build each archive once per argument values, however the call names them: the product file carries a zip
    time, so a second build would give other bytes."""
    cached = lru_cache(maxsize=None)(build)
    signature = inspect.signature(build)

    @wraps(build)
    def call(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        return cached(*bound.args)
    return call


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def mcb(data):
    """One record of PID 27: size, control, access and the CRC the device computed."""
    return len(data).to_bytes(4, 'big') + bytes(2) + crc16_ccitt_false(data).to_bytes(2, 'big')


def memory(address, size, address_at=ADDRESS_AT, change=()):
    """The captured bytes: parameters and object table from 0x100, the two table blocks at their own places.
    `change` sets single bytes of the parameter area."""
    raw = bytearray(device_data())
    raw[0x16:0x40] = b'\xee' * 0x2a
    raw[0x50:0x60] = b'\xee' * 16
    raw[0x80:0x90] = bytes(16)  # an object table without objects
    for at, value in change:
        raw[at - 0x100] = value
    if address in (PARAMETERS_AT, OBJECTS_AT):
        return bytes(raw[address - 0x100:address - 0x100 + size])
    table = ADDRESS_TABLE if address == address_at else ASSOCIATION_TABLE
    return (table + b'\xee' * size)[:size]


def region(address, size, address_at=ADDRESS_AT, change=(), **more):
    data = memory(address, size, address_at, change)
    return {'id': segment_id(address), 'address': address, 'size': size, 'data_hex': data.hex(),
            'sha256': digest(data), **more}


def product(mask, static, *, program=PRODUCT_STYLE, names=('byte', 'signed', 'high', 'low'),
            tables_at=(ADDRESS_AT, ASSOCIATION_AT), **parts):
    code, tables = code_and_tables(*tables_at)
    return Product(mask=mask, names=names, static=static, program=program, code=code, tables=tables,
                   object_table=f'CodeSegment="{segment_id(OBJECTS_AT)}"',
                   dynamic=block(*[rr(FIELDS[n][0]) for n in names]), **parts)


def base_reading(item, mask, tables_at=(ADDRESS_AT, ASSOCIATION_AT), change=(), **extra):
    """The reading of a memory-table device: parameter and object segments, the two table blocks."""
    address_at, association_at = tables_at
    snapshot = reading(item, mask=mask, tables=False)
    snapshot['segments'] = [region(PARAMETERS_AT, 22, address_at, change), region(OBJECTS_AT, 16, address_at)]
    snapshot['table_segments'] = [
        region(at, 16, address_at, object_index=index, code_segment=segment_id(at),
               extent_source='product_code_segment')
        for index, at in ((1, address_at), (2, association_at))]
    snapshot['tables'] = {'layout': 'memory', 'address_hex': ADDRESS_TABLE.hex(),
                          'association_hex': ASSOCIATION_TABLE.hex(), 'address_location': address_at,
                          'association_location': association_at, 'links': [[0, '1/0/1'], [2, '1/0/2']]}
    snapshot['audit'] = read_log(256, 0x100) + read_log(16, address_at) + read_log(16, association_at)
    snapshot.update(extra)
    return snapshot


def with_mcb(snapshot, *, proof=True):
    """The MCB property of object 3 (two CRC segments), read before and after the memory. `proof` marks it as the
    layout proof of a 0705 reading; the other masks keep it as load property only."""
    raw = b''.join(mcb(bytes.fromhex(s['data_hex'])) for s in snapshot['segments'])
    record = {'object_index': 3, 'property_id': 27, 'data_type': 24, 'count': 2, 'data_hex': raw.hex(),
              'sha256': digest(raw)}
    frame = [{'type': 'PropertyDescriptionRead', 'object_index': 3, 'property_id': 27},
             {'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 27, 'start_index': 1, 'count': 2}]
    if proof:
        snapshot.update(application_object=3, layout_validation={
            'mode': 'mcb_crc16', 'mcb_before': record, 'mcb_after': copy.deepcopy(record)})
    descriptor = {'object_reference': 3, 'object_index': 3, 'property_id': 27, 'data_type': 24, 'count': 2,
                  'data_hex': raw.hex(), 'sha256': digest(raw)}
    snapshot.setdefault('load_properties', []).append({'before': descriptor, 'after': dict(descriptor)})
    snapshot.setdefault('object_resolution', 'object_type')
    snapshot.setdefault('object_types', [[3, 3]])
    snapshot['audit'] = (copy.deepcopy(frame) + snapshot['audit'] + copy.deepcopy(frame)
                         + [{'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 1, 'start_index': 1,
                             'count': 1}])
    return snapshot


def archive(item, snapshot, parameters=None, **options):
    """(archive bytes, image) of the offline pipeline."""
    image = build_image(item.app, snapshot, parameters or {}, address=ADDRESS, product_sha256=item.sha256, **options)
    return package_image(image, item.bytes, json.dumps(snapshot).encode()), image


def evidence_reading(item, mask, **extra):
    """A reading of a mask whose application state is a memory resource (0700, 0701, BCU1)."""
    snapshot = base_reading(item, mask, **extra)
    del snapshot['application_load_state_before'], snapshot['application_load_state_after']
    return snapshot


@once
def system7_archive(mask='0705', static=SYSTEM7_PROCEDURE):
    """The archive bytes of a System 7 device.

    Masks 0700 and 0701 prove their state in memory; 0705 has the MCB proof, 2705 and 5705 only the load state."""
    item = product('MV-' + mask, static)
    if mask in {'0700', '0701'}:
        snapshot = evidence_reading(item, '0x' + mask, application_state_evidence={
            'resource': 'ApplicationLoadStatus', 'before': '01', 'after': '01'})
    else:
        snapshot = base_reading(item, '0x' + mask)
    snapshot = with_mcb(snapshot, proof=mask == '0705')
    return archive(item, snapshot)[0]


BCU_TABLES = (0x116, 0x150)


def write_mem(address, size, inline=None):
    data = f' InlineData="{inline}"' if inline is not None else ''
    return f'<LdCtrlWriteMem Address="{address}" Size="{size}" Verify="true"{data}/>'


SYSTEM2_PROCEDURE = procedure(
    UNLOAD, lsm(3, segment(3, PARAMETERS_AT, 22)), write_mem(0x116, 7), write_mem(0x150, 5))


@once
def system2_archive(static=SYSTEM2_PROCEDURE):
    """A BCU2 (mask 0025) with a product procedure: the application LSM and direct table writes after it."""
    item = product('MV-0025', static, tables_at=BCU_TABLES)
    snapshot = base_reading(item, '0x0025', BCU_TABLES, change=((0x111, 0x50),))
    return archive(item, snapshot)[0]


@once
def system1_archive(mask='0012', program=PROGRAM, run_status='30', names=('byte', 'signed', 'high', 'low')):
    """A BCU1: the Load procedure comes from the mask file."""
    item = Product(mask='MV-' + mask, program=program, names=names)
    data = bytearray(device_data())
    data[0x11], data[0x12] = 0x50, 0x80
    data[0x16:0x40] = b'\xee' * 0x2a
    data[0x16:0x16 + len(ADDRESS_TABLE)] = ADDRESS_TABLE
    snapshot = reading(item, bytes(data), mask='0x' + mask)
    del snapshot['application_load_state_before'], snapshot['application_load_state_after']
    snapshot['application_state_evidence'] = {'resource': 'ApplicationRunStatus', 'before': run_status,
                                              'after': run_status}
    return archive(item, snapshot)[0]


def styled_definition(original):
    """The mask file of a BCU2 as ETS ships it: LSM resources marked `lsm`, and the simple-style pointers (the
    association table pointer in byte 0x111, a constant address table) beside them. The bundled definition has no
    management style; `original` is `bundled_mask_definition`."""
    def definition(mask_id):
        node = original(mask_id)
        if mask_id != 'MV-0025':
            return node
        node = copy.deepcopy(node)
        resources = node.find('{*}HawkConfigurationData/{*}Resources')
        names = {e.get('Name'): e for e in resources}
        for name, element in names.items():
            if name.endswith('LoadControl') or name.endswith('TablePtr'):
                element.set('MgmtStyle', 'lsm')
        for name, space, start, flavour in (
                ('GroupAssociationTablePtr', 'StandardMemory', '273', 'Ptr_StandardMemory100'),
                ('GroupAddressTablePtr', 'Constant', '278', 'Ptr_StandardMemory')):
            simple = copy.deepcopy(names[name])
            simple.set('MgmtStyle', 'simple')
            simple.find('{*}Location').attrib.update(AddressSpace=space, StartAddress=start)
            simple.find('{*}ResourceType').set('Flavour', flavour)
            resources.append(simple)
        return node
    return definition


LEGACY_MASK = 'MV-0300-01000000000000000000'
LEGACY_PROCEDURE = procedure(
    UNLOAD, lsm(1, segment(1, ADDRESS_AT, 16)), lsm(2, segment(2, ASSOCIATION_AT, 16)),
    lsm(3, segment(3, PARAMETERS_AT, 22), segment(3, OBJECTS_AT, 16)))
PROPERTY_PROCEDURE = procedure(UNLOAD, lsm(1), lsm(2), lsm(3, segment(3, PARAMETERS_AT, 256)))
# device object indexes of the property descriptor: address table 1, association table 2, application 3, objects 4
TABLE_INDEXES = {'GroupAddressTable': 1, 'GroupAssociationTable': 2, 'GroupObjectTable': 4}
APPLICATION_OBJECT = 3
OBJECT_ELEMENTS = bytes(12)


@once
def legacy_archive(static=LEGACY_PROCEDURE):
    """System 300 with the legacy descriptor: memory tables through absolute LSM segments."""
    item = product(LEGACY_MASK, static)
    return archive(item, base_reading(item, '0x0300'))[0]


def property_descriptor_reading(item, indexes=TABLE_INDEXES, application=APPLICATION_OBJECT):
    """A reading of a System 300 with the property descriptor: the tables are properties of device objects."""
    snapshot = object_property_reading(item)
    moved = dict(zip((7, 8, 9), indexes.values()))
    for record in snapshot['table_properties']:
        record['object_index'] = indexes[record['resource']]
    for row in snapshot['audit']:
        if row['type'] == 'PropertyValueRead' and row.get('object_index') in moved:
            row['object_index'] = moved[row['object_index']]
    snapshot['group_object_table'].update(object_index=indexes['GroupObjectTable'],
                                          data_hex=OBJECT_ELEMENTS.hex(), sha256=digest(OBJECT_ELEMENTS))
    snapshot.update(mask='0x0300', application_object=application)
    return snapshot


@once
def property_archive(static=PROPERTY_PROCEDURE):
    """System 300 with the property descriptor (parameters in one absolute segment)."""
    item = Product(mask=SYSTEM300_MASK, program=PRODUCT_STYLE, static=static, tables='')
    return archive(item, property_descriptor_reading(item))[0]
