"""The read plan also reads the table reference (PID 7) of a real second program. Nothing is invented."""
from fixture_data import current_archive
import asyncio
import copy
import io
import json
import zipfile
from types import SimpleNamespace

import pytest
from xknx.exceptions import ManagementConnectionError
from xknx.telegram import apci

from knxplain.configuration import reader
from knxplain.configuration.decoding import SnapshotError, decode_snapshot
from knxplain.configuration.reader import ConfigurationReadError, compile_read_plan
from knxplain.devices.profile import DeviceProfile
from knxplain.downloads.evidence import reference_read_targets, validated_reference_properties
from partial_checks import captured_property
from knxplain.downloads.partial import (captured_reference, partial_modes, partial_profile,
                                        writes_stay_in_selected_objects)
from knxplain.products.application import Application
from knxplain.simulation.system_b import SystemBDevice, SystemBExecution
from knxplain.simulation.system_b_reading import SystemBReading
from reference_evidence import add_reference, archive_with_reference, reference_record
from configuration.test_configuration_reader import Connection, Management, tables
from cross_cutting.test_parameter_memory import fixture

SCHNEIDER, BUSCH_JAEGER, ENERTEX, MDT_0705 = '1.1.7', '1.1.11', '1.1.19', '1.1.1'


def archive(address):
    return current_archive(address)


def source(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        image = json.loads(outer.read('offline-image.json'))
        with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
            return Application.from_archive(product, image['application']), image


@pytest.mark.parametrize('address,targets', [(BUSCH_JAEGER, [(5, 7)]), (SCHNEIDER, []), (ENERTEX, []), (MDT_0705, [])])
def test_only_a_real_second_program_has_a_table_reference_to_read(address, targets):
    app, _ = source(archive(address))
    assert reference_read_targets(app) == targets
    assert compile_read_plan(app)['reference_properties'] == targets


def test_a_capture_with_the_reference_is_valid_and_seeds_the_model_allocation():
    raw = archive_with_reference(archive(BUSCH_JAEGER), base=0x30000)
    app, image = source(raw)
    snapshot = image['source_snapshot']
    assert captured_property(image, 5, 7)
    assert decode_snapshot(app, snapshot, address=image['address'], product_sha256=image['product_sha256'])['values']
    device = SystemBDevice(SystemBExecution(raw))
    SystemBReading(device, app, image)
    assert device.allocations[5] == (0x30000, bytearray()) and device.bases[5] == 0x30000
    asyncio.run(device.exchange({'service': 'Connect'}))
    answer = asyncio.run(device.exchange({'service': 'ReadProperty', 'object_index': 5, 'property_id': 7,
                                          'start_index': 1, 'count': 1}))
    assert answer['data'] == (0x30000).to_bytes(4, 'big')


def broken(change):
    app, image = source(archive(BUSCH_JAEGER))
    snapshot = add_reference(image['source_snapshot'], 0x30000)
    change(snapshot)
    return app, snapshot, image


def invalid(mutation):
    app, snapshot, image = broken(mutation)
    with pytest.raises(SnapshotError):
        decode_snapshot(app, snapshot, address=image['address'], product_sha256=image['product_sha256'])


def test_an_unstable_reference_is_rejected():
    invalid(lambda s: s['reference_properties'][0]['after'].update(data_hex='00040000'))


def test_a_reference_of_another_object_is_rejected():
    def move(snapshot):
        for side in ('before', 'after'):
            snapshot['reference_properties'][0][side]['object_index'] = 4
    invalid(move)


@pytest.mark.parametrize('field,value', [('data_type', 21), ('count', 2), ('data_hex', '0000'), ('sha256', '0' * 64)])
def test_a_reference_with_a_wrong_type_width_or_checksum_is_rejected(field, value):
    invalid(lambda s: [s['reference_properties'][0][side].update({field: value}) for side in ('before', 'after')])


@pytest.mark.parametrize('base', [1 << 24, (1 << 32) - 1])
def test_a_reference_outside_the_address_range_is_rejected(base):
    def change(snapshot):
        record = reference_record(base)
        snapshot['reference_properties'] = [{'before': record, 'after': dict(record)}]
    invalid(change)


@pytest.mark.parametrize('base,usable', [(0, None), (0x30000, 0x30000), ((1 << 20) - 1, (1 << 20) - 1), (1 << 20, None)])
def test_zero_and_oversized_references_are_valid_readings_but_no_usable_allocation(base, usable):
    app, image = source(archive_with_reference(archive(BUSCH_JAEGER), base=base))
    assert captured_property(image, 5, 7)
    assert captured_reference(image, 5) == usable
    assert partial_modes(app, image) == ['grp']


def test_a_capture_without_the_reference_has_none():
    _, image = source(archive(BUSCH_JAEGER))
    assert captured_reference(image, 5) is None and not captured_property(image, 5, 7)


def test_a_reference_without_reads_before_and_after_the_memory_is_rejected():
    invalid(lambda s: s.update(audit=[r for r in s['audit'] if not (r.get('object_index') == 5 and r.get('property_id') == 7)]))


def test_a_second_reference_record_for_the_same_object_is_rejected():
    invalid(lambda s: s['reference_properties'].append(copy.deepcopy(s['reference_properties'][0])))


def test_two_references_for_one_model_object_are_ambiguous():
    raw = archive_with_reference(archive(BUSCH_JAEGER))
    app, image = source(raw)
    device = SystemBDevice(SystemBExecution(raw))
    reading = SystemBReading(device, app, image)
    with pytest.raises(ValueError, match='Mehrdeutige'):
        reading.seed_reference(image['source_snapshot']['reference_properties'][0]['before'])


def test_the_parameter_modes_of_busch_jaeger_need_more_than_the_reference():
    app, image = source(archive(BUSCH_JAEGER))
    assert partial_modes(app, image) == ['grp']
    app, image = source(archive_with_reference(archive(BUSCH_JAEGER)))
    assert not writes_stay_in_selected_objects(app, image, 'par') and writes_stay_in_selected_objects(app, image, 'grp')


@pytest.mark.parametrize('address', [SCHNEIDER, ENERTEX])
def test_profiles_whose_writes_stay_in_the_selected_objects_keep_every_mode(address):
    app, image = source(archive(address))
    assert all(writes_stay_in_selected_objects(app, image, mode) for mode in ('par', 'grp', 'par,grp'))
    assert partial_profile(app, image)['modes'] == ['par', 'grp', 'par,grp']


# The fixture product has mask 0705, whose profile declares objects 0..4; object 4 (type 4) carries the reference
REFERENCE_OBJECT = 4


class ReferenceConnection(Connection):
    """The fixture device plus a readable table reference at object 4, PID 7."""
    def __init__(self, *, value=0x30000, later=None, failing=False):
        super().__init__()
        self.value, self.later, self.failing, self.reference_reads = value, later, failing, 0

    async def request(self, payload, **kwargs):
        is_reference = (getattr(payload, 'object_index', None) == REFERENCE_OBJECT
                        and getattr(payload, 'property_id', None) == 7)
        if is_reference and self.failing:
            raise ManagementConnectionError('no such property')
        if is_reference and isinstance(payload, apci.PropertyDescriptionRead):
            self.sent.append(payload)
            return SimpleNamespace(payload=SimpleNamespace(object_index=REFERENCE_OBJECT, property_id=7, type_=9,
                                                           max_count=1))
        if is_reference and isinstance(payload, apci.PropertyValueRead):
            self.sent.append(payload)
            if payload.start_index == 0:
                return SimpleNamespace(payload=SimpleNamespace(data=b'\0\1', count=1))
            self.reference_reads += 1
            value = self.later if self.later is not None and self.reference_reads > 1 else self.value
            return SimpleNamespace(payload=SimpleNamespace(data=value.to_bytes(4, 'big'), count=1))
        return await super().request(payload, **kwargs)


def read_with(monkeypatch, tmp_path, connection):
    _, app, sample = fixture(tmp_path)
    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    monkeypatch.setattr('knxplain.downloads.evidence.reference_read_targets', lambda _app: [(REFERENCE_OBJECT, 7)])
    return app, sample, asyncio.run(reader.read_configuration(Management(connection), '1.1.1', app, sample['source_sha256']))


def test_the_reader_brackets_the_reference_with_reads_before_and_after_the_memory(monkeypatch, tmp_path):
    connection = ReferenceConnection()
    _, _, snapshot = read_with(monkeypatch, tmp_path, connection)
    record = snapshot['reference_properties'][0]
    assert record['before'] == record['after'] and record['before']['data_hex'] == '00030000'
    assert record['before']['data_type'] == 9 and snapshot['reference_read_errors'] == [] and snapshot['complete']
    audit = snapshot['audit']
    memory = [i for i, row in enumerate(audit) if row['type'] in {'MemoryRead', 'MemoryExtendedRead'}]
    descriptions = [i for i, row in enumerate(audit) if row['type'] == 'PropertyDescriptionRead' and row.get('property_id') == 7]
    assert len(descriptions) == 2 and descriptions[0] < min(memory) and max(memory) < descriptions[1]
    assert all(type(p) in reader.READ_APCI for p in connection.sent)


def test_a_reference_that_cannot_be_read_does_not_spoil_the_reading(monkeypatch, tmp_path):
    _, _, snapshot = read_with(monkeypatch, tmp_path, ReferenceConnection(failing=True))
    assert snapshot['reference_properties'] == [] and snapshot['complete'] and snapshot['metadata_read_errors'] == []
    assert snapshot['reference_read_errors'][0]['object_index'] == REFERENCE_OBJECT
    assert snapshot['reference_read_errors'][0]['property_id'] == 7


def test_a_reference_that_changes_during_the_reading_fails_the_reading(monkeypatch, tmp_path):
    with pytest.raises(ConfigurationReadError, match='Tabellenreferenz'):
        read_with(monkeypatch, tmp_path, ReferenceConnection(later=0x40000))


def test_the_valid_reading_of_a_fixture_product_passes_the_new_validation(monkeypatch, tmp_path):
    app, sample, snapshot = read_with(monkeypatch, tmp_path, ReferenceConnection())
    assert validated_reference_properties(app, snapshot) is None
