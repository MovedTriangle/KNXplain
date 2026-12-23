"""A small reference reading with PID27 MCB records, and product files that hold its load recipe.

Objects 1 to 4 each have one relative resource of two MCB ranges (4 and 6 bytes). Element n of object o is written
by the recipe with ten bytes whose first six equal the MCB record (size, control, access) read from the device.
"""
import binascii
import hashlib
import io
import zipfile

APP = 'M-0083_A-00B0-32-0B5E'
FAMILY = 'M-0083_A-00B0-32-'
MEMBER = f'M-0083/{APP}.xml'
SIZES = (4, 6)
OBJECTS = (1, 2, 3, 4)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def resource_data(obj):
    return bytes(range(obj * 16, obj * 16 + sum(SIZES)))


def mcb_record(size, crc, control=0, access=0x32):
    return size.to_bytes(4, 'big') + bytes([control, access]) + crc.to_bytes(2, 'big')


def mcb_of(obj, *, initial=(0xFFFF, 0x1D0F), control=(0, 1)):
    """The MCB of object `obj`: element n carries the CRC with the n-th initial value."""
    data, cursor, records = resource_data(obj), 0, []
    for size, start, bits in zip(SIZES, initial, control):
        records.append(mcb_record(size, binascii.crc_hqx(data[cursor:cursor + size], start), bits))
        cursor += size
    return b''.join(records)


def recipe_data(obj, element):
    """Ten inline bytes: the first six equal the record of the device, the rest does not."""
    return mcb_of(obj)[(element - 1) * 8:][:6] + bytes([obj, element, 0xAA, 0xBB])


def capture(obj, read=None, **changes):
    mcb = mcb_of(obj)
    record = {'object_reference': obj, 'object_index': read if read is not None else obj, 'property_id': 27,
              'data_type': 24, 'count': 2, 'data_hex': mcb.hex(), 'sha256': sha(mcb)} | changes
    return {'before': record, 'after': dict(record)}


def description(obj):
    return {'type': 'PropertyDescriptionRead', 'object_index': obj, 'property_id': 27}


def values(obj, start=1, count=2):
    return {'type': 'PropertyValueRead', 'object_index': obj, 'property_id': 27, 'start_index': start,
            'count': count}


def audit(objects=OBJECTS):
    half = [description(o) for o in objects] + [values(o) for o in objects]
    return half + [{'type': 'MemoryRead'}, {'type': 'MemoryExtendedRead'}] + [dict(r) for r in half]


def segment(obj):
    data = resource_data(obj)
    return {'object_index': obj, 'offset': 0, 'data_hex': data.hex(), 'size': len(data), 'sha256': sha(data)}


def operation(obj, element, index):
    return {'operation': 'LdCtrlWriteProp', 'index': index, 'inline_data_hex': recipe_data(obj, element).hex(),
            'property_request': {'object_index': obj, 'property_id': 27, 'start_index': element, 'count': 1}}


def operations():
    rows = [operation(o, e, i) for i, (o, e) in enumerate((o, e) for o in OBJECTS for e in (1, 2))]
    other = {'operation': 'LdCtrlLoad', 'index': 8}
    foreign = {'operation': 'LdCtrlWriteProp', 'index': 9, 'property_request': {'property_id': 13}}
    return [other] + rows + [foreign]


def image(objects=OBJECTS):
    return {
        'application': APP, 'address': '1.1.5', 'sha256': 'image-hash', 'snapshot_sha256': 'snapshot-hash',
        'product_sha256': 'ab' * 32, 'parameters': {}, 'changes': [],
        'source_snapshot': {'complete': True, 'application_load_state_before': '01',
                            'application_load_state_after': '01', 'mask': '0x07B0', 'program': {'number': 1},
                            'audit': audit(objects), 'load_properties': [capture(o) for o in objects]},
        'download_resources': {'relative_segments': [segment(o) for o in objects]},
        'bound_load_plan': {'operations': operations()},
    }


def write_prop(obj, element, *, prop='27', data=None, extra=''):
    data = recipe_data(obj, element).hex() if data is None else data
    return (f'<LdCtrlWriteProp ObjIdx="{obj}" PropId="{prop}" StartElement="{element}" InlineData="{data}"{extra}/>')


def recipe():
    return ''.join(write_prop(o, e) for o in OBJECTS for e in (1, 2))


def program(body=None, application=APP):
    body = recipe() if body is None else body
    return f'<ApplicationProgram Id="{application}" Name="p"><Static>{body}</Static></ApplicationProgram>'


def product_xml(*programs):
    programs = programs or (program(),)
    return f'<KNX xmlns="http://knx.org/xml/project/20">{"".join(programs)}</KNX>'.encode()


def zipped(members, compression=zipfile.ZIP_DEFLATED):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=compression) as archive:
        for name, data in members:
            archive.writestr(name, data)
    return buffer.getvalue()


def product(*programs):
    return zipped([(MEMBER, product_xml(*programs))])
