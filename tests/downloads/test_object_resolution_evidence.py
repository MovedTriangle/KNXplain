"""A reading proves where it read each property; consumers take the product reference, never the runtime index."""
from fixture_data import current_archive
import asyncio
import copy
import io
import json
import zipfile

import pytest

from configuration.test_reader_object_resolution import swapped_write_target
from family_products import Management, WirePeer
from knxplain.configuration.decoding import SnapshotError, decode_snapshot
from knxplain.configuration.reader import read_configuration
from knxplain.products.application import Application

GROUPS = ('properties', 'load_properties', 'resource_properties', 'reference_properties', 'write_properties')


def schneider():
    raw = current_archive('1.1.7')
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        image = json.loads(outer.read('offline-image.json'))
        with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
            return Application.from_archive(product, image['application']), image


def decode(app, image, snapshot):
    return decode_snapshot(app, snapshot, address=image['address'], product_sha256=image['product_sha256'])


def without_resolution(snapshot):
    """The form of a reading made before plan B3: no procedure, no IO list, no references, no PID 71 reads."""
    old = copy.deepcopy(snapshot)
    for key in ('object_resolution', 'io_list', 'object_types'):
        old.pop(key, None)
    for group in GROUPS:
        for row in old.get(group, []):
            for record in ([row['before'], row['after']] if 'before' in row else [row]):
                record.pop('object_reference', None)
    for segment in old['segments']:
        segment.pop('object_reference', None)
    old['audit'] = [r for r in old['audit'] if (r.get('object_index'), r.get('property_id')) != (0, 71)]
    return old


def test_the_regenerated_reading_is_valid():
    app, image = schneider()
    assert decode(app, image, image['source_snapshot'])['values']


def test_a_reading_without_object_resolution_is_refused():
    app, image = schneider()
    with pytest.raises(SnapshotError, match='neu auslesen'):
        decode(app, image, without_resolution(image['source_snapshot']))


def test_a_runtime_index_that_contradicts_the_io_list_is_refused():
    app, image = schneider()
    snapshot = copy.deepcopy(image['source_snapshot'])
    snapshot['io_list'] = [0, 1, 2, 9, 4, 3]  # the application (type 3) now claims index 5
    with pytest.raises(SnapshotError, match='Laufzeitindex'):
        decode(app, image, snapshot)


def test_a_procedure_other_than_the_family_procedure_is_refused():
    app, image = schneider()
    snapshot = dict(copy.deepcopy(image['source_snapshot']), object_resolution='object_type')
    with pytest.raises(SnapshotError, match='Verfahren'):
        decode(app, image, snapshot)


def test_load_properties_are_checked_against_the_resolution():
    app, image = schneider()
    snapshot = copy.deepcopy(image['source_snapshot'])
    for side in ('before', 'after'):
        snapshot['load_properties'][0][side]['object_index'] = 5  # not where reference 4 sits in the IO list
    from knxplain.configuration.image import build_image
    with pytest.raises(ValueError, match='Laufzeitindex'):
        build_image(app, snapshot, {}, address=image['address'], product_sha256=image['product_sha256'])


# A reading of a device whose application (reference 4) sits at runtime index 2 and whose address table
# (reference 1) sits at runtime index 5; the image names references (configuration/image.py)
MOVED_SEGMENTS = [{'id': 'APP', 'kind': 'relative', 'object_index': 2, 'object_reference': 4, 'offset': 0,
                   'reference_hex': '00010000', 'data_hex': ''},
                  {'id': 'AT', 'kind': 'relative', 'object_index': 5, 'object_reference': 1, 'offset': 0,
                   'reference_hex': '00020000', 'data_hex': ''}]


def test_the_table_area_selects_table_segments_by_reference():
    from knxplain.programming.scope import TABLE_REBUILD, TABLE_TARGET, table_area
    image = {'changes': [{'kind': TABLE_REBUILD, 'target': TABLE_TARGET}],
             'source_snapshot': {'segments': copy.deepcopy(MOVED_SEGMENTS), 'tables': {'layout': 'property'}}}
    assert table_area(None, image)[0] == {'AT'}


def test_the_unchanged_rebuild_compares_segments_by_reference():
    from knxplain.programming.scope import _bytes
    rebuilt = [{**s, 'object_index': s['object_reference']} for s in copy.deepcopy(MOVED_SEGMENTS)]
    assert _bytes(rebuilt) == _bytes(MOVED_SEGMENTS)


def moved_property_image(data_hex):
    """An image and its reading (property 16 of reference 4, read at runtime index 2) with the property bytes `data_hex`."""
    captured = {'object_index': 2, 'object_reference': 4, 'property_id': 16, 'data_hex': 'ff'}
    return {'parameters': {}, 'changes': [], 'segments': [], 'properties': [{**captured, 'object_index': 4, 'data_hex': data_hex}],
            'source_snapshot': {'properties': [captured], 'segments': []}, 'bound_load_plan': {'operations': []}}


def test_an_unchanged_image_has_the_device_content_of_its_moved_reading():
    from knxplain.programming.job import require_unchanged
    require_unchanged(moved_property_image('ff'))


def test_an_image_with_another_property_value_than_its_moved_reading_is_changed():
    from knxplain.programming.job import require_unchanged
    with pytest.raises(ValueError, match='nichts ändern'):
        require_unchanged(moved_property_image('fe'))


def test_the_virtual_retention_check_maps_each_reference_once():
    from types import SimpleNamespace
    from knxplain.simulation.virtual_partial import verify_retention
    reads = []

    async def prop(obj, pid, expected=None):
        reads.append((obj, pid))
    engine = SimpleNamespace(virtual_context=SimpleNamespace(mode='par'), objects={1: 5, 4: 2}, prop=prop,
                             image={'source_snapshot': {'segments': copy.deepcopy(MOVED_SEGMENTS)}}, report={},
                             index=0)
    asyncio.run(verify_retention(engine))
    assert reads == [(5, 7)]  # the address table at its runtime index; the application belongs to the mode
    assert [c['object_index'] for c in engine.report['retention_checks']] == [5]


def unchanged_image_writing(snapshot, reference, data_hex):
    """The reading as an unchanged image whose plan writes property 52 of the object `reference`."""
    write = {'operation': 'LdCtrlWriteProp', 'attributes': {'ObjIdx': reference, 'PropId': '52'}, 'inline_data_hex': data_hex}
    return {**snapshot, 'parameters': {}, 'changes': [], 'source_snapshot': snapshot, 'bound_load_plan': {'operations': [write]}}


@pytest.fixture
def moved_reading(monkeypatch):
    """A reading in which property 52 of reference 2 holds 0x33 and was read at runtime index 1."""
    app, peer = swapped_write_target(monkeypatch)
    return asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, 'a' * 64))


def test_a_planned_write_repeats_the_value_the_reading_holds_for_its_reference(moved_reading):
    from knxplain.programming.job import require_unchanged
    require_unchanged(unchanged_image_writing(moved_reading, '2', '33'))
    with pytest.raises(ValueError, match='nichts ändern'):
        require_unchanged(unchanged_image_writing(moved_reading, '2', '34'))


def test_a_planned_write_to_the_runtime_index_of_the_reading_finds_no_value(moved_reading):
    from knxplain.programming.job import require_unchanged
    with pytest.raises(ValueError, match='1/52'):
        require_unchanged(unchanged_image_writing(moved_reading, '1', '33'))
