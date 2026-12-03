"""Test helper: a sealed archive whose capture also holds the table reference of the second program.

The base address is a test value. The helper adds the bracketing audit rows the validation demands. The archives
it extends (1.1.7, 1.1.11) carry the IO list of the System B profile in profile order, so every reference is read
at the runtime index of the same number: records name both, like the reader stores them.
"""
import copy
import hashlib
import io
import json
import zipfile

from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.products.application import Application

MEMORY = {'MemoryRead', 'MemoryExtendedRead'}


def reference_record(base, object_index=5):
    raw = base.to_bytes(4, 'big')
    return {'object_index': object_index, 'property_id': 7, 'count': 1, 'data_hex': raw.hex(), 'data_type': 9,
            'sha256': hashlib.sha256(raw).hexdigest(), 'object_reference': object_index}


def reads(object_index=5):
    return [{'type': 'PropertyDescriptionRead', 'object_index': object_index, 'property_id': 7},
            {'type': 'PropertyValueRead', 'object_index': object_index, 'property_id': 7, 'start_index': 1, 'count': 1}]


def add_reference(snapshot, base, object_index=5):
    """The capture with a stable table reference and reads before and after the memory ranges."""
    result = copy.deepcopy(snapshot)
    record = reference_record(base, object_index)
    result['reference_properties'] = [{'before': record, 'after': dict(record)}]
    audit = result['audit']
    memory = [i for i, row in enumerate(audit) if row['type'] in MEMORY]
    audit[max(memory) + 1:max(memory) + 1] = reads(object_index)
    audit[min(memory):min(memory)] = reads(object_index)
    return result


def archive_with_reference(raw, base=0x30000):
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        image = json.loads(outer.read('offline-image.json'))
        product = outer.read('product.knxprod')
    with zipfile.ZipFile(io.BytesIO(product)) as inner:
        app = Application.from_archive(inner, image['application'])
    snapshot = add_reference(image['source_snapshot'], base)
    rebuilt = build_image(app, snapshot, {}, address=image['address'], product_sha256=image['product_sha256'])
    return package_image(rebuilt, product, json.dumps(snapshot).encode())


# Standard properties of object 0 that the 1.1.11 load plan writes in every parameter mode, with the data
# the plan writes and the property data type of its contract: (value as hex, data type).
BUSCH_JAEGER_OUTSIDE_WRITES = {(0, 86): ('0064', 4), (0, 52): ('33', 17), (0, 51): ('60', 2), (0, 85): ('4268', 4)}


def add_properties(snapshot, properties):
    """The capture with extra properties that the product writes outside its program objects.

    properties maps (object index, property id) to (value as hex, property data type), each with the one value
    read the capture validation demands.
    """
    result = copy.deepcopy(snapshot)
    for (object_index, property_id), (data_hex, data_type) in properties.items():
        raw = bytes.fromhex(data_hex)
        result['properties'].append({'object_index': object_index, 'property_id': property_id, 'count': 1,
                                     'data_hex': data_hex, 'data_type': data_type, 'sha256': hashlib.sha256(raw).hexdigest(),
                                     'object_reference': object_index})
        result['audit'].append({'type': 'PropertyValueRead', 'object_index': object_index,
                                'property_id': property_id, 'start_index': 1, 'count': 1})
    return result


# Everything the 1.1.11 load plan writes beside the identities and the load recipes: the four standard properties
# of object 0 and PID 16 of the second program object, with the plan data and its property data type.
BUSCH_JAEGER_PLAN_WRITES = {**BUSCH_JAEGER_OUTSIDE_WRITES, (4, 16): ('ff', 2)}


def write_property_record(object_index, property_id, data_hex, data_type):
    raw = bytes.fromhex(data_hex)
    return {'object_index': object_index, 'property_id': property_id, 'count': 1, 'data_hex': data_hex,
            'data_type': data_type, 'sha256': hashlib.sha256(raw).hexdigest(), 'object_reference': object_index}


def add_write_properties(snapshot, properties, element_one=()):
    """The capture with the properties a load plan writes, as the reader stores them (own key, before and after).

    properties maps (object index, property id) to (value as hex, property data type). The helper adds the
    description reads before and after the value reads that the capture validation demands. element_one lists
    the keys that the reader captured through element 1 because the device refused the element count.
    """
    result = copy.deepcopy(snapshot)
    result['write_properties'], result['write_read_errors'] = [], []
    for (object_index, property_id), (data_hex, data_type) in properties.items():
        record = write_property_record(object_index, property_id, data_hex, data_type)
        if (object_index, property_id) in element_one:
            record['count_source'] = 'element_1'
        result['write_properties'].append({'before': record, 'after': dict(record)})
        description = {'type': 'PropertyDescriptionRead', 'object_index': object_index, 'property_id': property_id}
        value = {'type': 'PropertyValueRead', 'object_index': object_index, 'property_id': property_id,
                 'start_index': 1, 'count': 1}
        result['audit'][:0] = [description, value]
        result['audit'].extend([dict(description), dict(value)])
    return result


def with_write_read_errors(snapshot, keys, error='Property fehlt'):
    """The capture as the reader stores properties it could not read: a problem each and no value."""
    result = copy.deepcopy(snapshot)
    result['write_read_errors'] = [{'object_index': obj, 'object_reference': obj, 'property_id': pid, 'error': error}
                                   for obj, pid in keys]
    return result


def archive_with_write_properties(raw, properties, *, errors=(), element_one=(), base=0x30000):
    """A sealed archive whose capture holds the table reference and the properties its load plan writes.

    errors lists the (object index, property id) pairs that the reader could not read: they are stored in
    write_read_errors and have no value, whatever properties holds. element_one marks keys captured through
    element 1 (the device refused the element count).
    """
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        image = json.loads(outer.read('offline-image.json'))
        product = outer.read('product.knxprod')
    with zipfile.ZipFile(io.BytesIO(product)) as inner:
        app = Application.from_archive(inner, image['application'])
    snapshot = add_write_properties(add_reference(image['source_snapshot'], base), properties, element_one)
    if errors:
        snapshot = with_write_read_errors(snapshot, errors)
    rebuilt = build_image(app, snapshot, {}, address=image['address'], product_sha256=image['product_sha256'])
    return package_image(rebuilt, product, json.dumps(snapshot).encode())


def archive_with_properties(raw, properties, *, base=0x30000):
    """A sealed archive whose capture holds the table reference and the given outside properties."""
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        image = json.loads(outer.read('offline-image.json'))
        product = outer.read('product.knxprod')
    with zipfile.ZipFile(io.BytesIO(product)) as inner:
        app = Application.from_archive(inner, image['application'])
    snapshot = add_properties(add_reference(image['source_snapshot'], base), properties)
    rebuilt = build_image(app, snapshot, {}, address=image['address'], product_sha256=image['product_sha256'])
    return package_image(rebuilt, product, json.dumps(snapshot).encode())
