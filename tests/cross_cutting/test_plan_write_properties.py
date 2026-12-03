"""The reading captures every property that the application's load plan writes. Reading only, nothing is guessed."""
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
from knxplain.downloads import partial
from knxplain.downloads.engine import DownloadWorkflow
from partial_checks import captured_property
from knxplain.downloads.partial import (PartialExecution, captured_data, partial_modes,
                                        write_is_covered)
from knxplain.simulation.adapter.simulator import SimulatorAdapter
from knxplain.simulation.system_b import SystemBDevice, SystemBExecution
from knxplain.simulation.system_b_reading import SystemBReading
from knxplain.programming.job import context_for, require_unchanged
from knxplain.products.application import Application
from reference_evidence import (BUSCH_JAEGER_OUTSIDE_WRITES, BUSCH_JAEGER_PLAN_WRITES, add_write_properties,
                                archive_with_write_properties)
from configuration.test_configuration_reader import Connection, Management, tables
from cross_cutting.test_parameter_memory import fixture
from configuration.test_reference_properties import BUSCH_JAEGER, ENERTEX, SCHNEIDER, archive, source

pytestmark = pytest.mark.usefixtures('unproven_07b0')  # tests of the first-trial mechanism (conftest)

SERIAL = '0007f62e0e28'
ALL_MODES = ['par', 'grp', 'par,grp']
PLAN_WRITES = sorted(BUSCH_JAEGER_PLAN_WRITES)


def source_of(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        image = json.loads(outer.read('offline-image.json'))
        with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
            return Application.from_archive(product, image['application']), image


def test_the_read_plan_of_busch_jaeger_holds_every_property_the_load_plan_writes():
    app, _ = source(archive(BUSCH_JAEGER))
    assert [tuple(t) for t in compile_read_plan(app)['write_properties']] == PLAN_WRITES


@pytest.mark.parametrize('address', [SCHNEIDER, ENERTEX])
def test_a_product_whose_plan_writes_stay_in_known_properties_reads_nothing_extra(address):
    app, _ = source(archive(address))
    assert 'write_properties' not in compile_read_plan(app)


def test_a_reading_with_the_plan_writes_opens_the_parameter_modes():
    raw = archive_with_write_properties(archive(BUSCH_JAEGER), BUSCH_JAEGER_PLAN_WRITES)
    app, image = source_of(raw)
    assert all(captured_property(image, *key) for key in PLAN_WRITES)
    assert captured_data(image, 0, 86) == '0064'
    assert partial_modes(app, image) == ALL_MODES


def test_a_reading_with_the_plan_writes_admits_a_first_trial():
    raw = archive_with_write_properties(archive(BUSCH_JAEGER), BUSCH_JAEGER_PLAN_WRITES)
    context = context_for(raw, {}, SERIAL, first_hardware_trial=True)
    require_unchanged(context.candidate())


# (4, 16) lies in a selected program object: only the first trial needs it
@pytest.mark.parametrize('missing, modes', [((0, 51), ['grp']), ((0, 52), ['grp']), ((0, 85), ['grp']), ((0, 86), ['grp']),
                                            ((4, 16), ALL_MODES)])
def test_one_missing_plan_write_keeps_the_modes_and_the_first_trial_closed(missing, modes):
    captured = dict(BUSCH_JAEGER_PLAN_WRITES)
    del captured[missing]
    raw = archive_with_write_properties(archive(BUSCH_JAEGER), captured)
    app, image = source_of(raw)
    assert partial_modes(app, image) == modes
    with pytest.raises(ValueError, match='Auslesung nicht enthält'):
        context_for(raw, {}, SERIAL, first_hardware_trial=True)


def test_a_plan_write_that_the_reading_holds_with_another_value_keeps_both_closed():
    changed = {**BUSCH_JAEGER_PLAN_WRITES, (0, 86): ('0065', 4)}
    raw = archive_with_write_properties(archive(BUSCH_JAEGER), changed)
    app, image = source_of(raw)
    assert partial_modes(app, image) == ['grp']
    with pytest.raises(ValueError, match='Ein erster Hardwareversuch darf nichts ändern.'):
        context_for(raw, {}, SERIAL, first_hardware_trial=True)


def test_a_reading_with_a_problem_code_instead_of_a_value_keeps_both_closed():
    """The reader records the problem and no value. Nothing is guessed, so the guards keep refusing."""
    outside = sorted(BUSCH_JAEGER_OUTSIDE_WRITES)
    held = {key: value for key, value in BUSCH_JAEGER_PLAN_WRITES.items() if key not in outside}
    raw = archive_with_write_properties(archive(BUSCH_JAEGER), held, errors=outside)
    app, image = source_of(raw)
    stored = image['source_snapshot']
    assert [(e['object_index'], e['property_id']) for e in stored['write_read_errors']] == outside
    assert not any(captured_property(image, *key) for key in outside) and captured_property(image, 4, 16)
    assert partial_modes(app, image) == ['grp']
    with pytest.raises(ValueError, match='Auslesung nicht enthält'):
        context_for(raw, {}, SERIAL, first_hardware_trial=True)


def test_an_older_reading_without_the_key_stays_valid():
    app, image = source(archive(BUSCH_JAEGER))
    snapshot = image['source_snapshot']
    assert 'write_properties' not in snapshot
    assert decode_snapshot(app, snapshot, address=image['address'], product_sha256=image['product_sha256'])['values']
    assert not captured_property(image, 0, 86)


def invalid(change):
    app, image = source(archive(BUSCH_JAEGER))
    snapshot = add_write_properties(image['source_snapshot'], BUSCH_JAEGER_PLAN_WRITES)
    change(snapshot)
    with pytest.raises(SnapshotError):
        decode_snapshot(app, snapshot, address=image['address'], product_sha256=image['product_sha256'])


def test_a_valid_capture_of_the_plan_writes_is_accepted():
    app, image = source(archive(BUSCH_JAEGER))
    snapshot = add_write_properties(image['source_snapshot'], BUSCH_JAEGER_PLAN_WRITES)
    assert decode_snapshot(app, snapshot, address=image['address'], product_sha256=image['product_sha256'])['values']


def test_an_unstable_plan_write_is_rejected():
    invalid(lambda s: s['write_properties'][0]['after'].update(data_hex='ff'))


def test_a_plan_write_with_a_wrong_checksum_is_rejected():
    invalid(lambda s: [s['write_properties'][0][side].update(sha256='0' * 64) for side in ('before', 'after')])


def test_a_property_that_no_load_plan_writes_is_rejected():
    def foreign(snapshot):
        for side in ('before', 'after'):
            snapshot['write_properties'][0][side]['property_id'] = 99
    invalid(foreign)


def test_a_plan_write_without_the_value_read_after_the_memory_is_rejected():
    def drop_last_value_read(snapshot):
        audit = snapshot['audit']
        last = max(i for i, r in enumerate(audit) if r['type'] == 'PropertyValueRead'
                   and (r['object_index'], r['property_id']) == PLAN_WRITES[0])
        del audit[last]
    invalid(drop_last_value_read)


def test_a_plan_write_with_a_value_read_of_another_count_is_rejected():
    def shorten(snapshot):
        for row in snapshot['audit']:
            if row['type'] == 'PropertyValueRead' and (row['object_index'], row['property_id']) == PLAN_WRITES[0]:
                row['count'] = 2
    invalid(shorten)


@pytest.mark.parametrize('field,value', [('count', 2), ('data_type', 2),('data_type', 99), ('count', -1)])
def test_a_plan_write_whose_length_does_not_fit_count_and_type_is_rejected(field, value):
    """(0, 86) holds two bytes of a two-byte type. Another count or a one-byte type no longer fits."""
    def change(snapshot):
        record = next(r for r in snapshot['write_properties'] if r['before']['property_id'] == 86)
        for side in ('before', 'after'):
            record[side][field] = value
    invalid(change)


def test_a_plan_write_target_outside_the_address_range_is_refused_by_the_read_plan():
    app, _ = source(archive(BUSCH_JAEGER))
    write = next(e for e in app.program.iter() if e.tag.endswith('LdCtrlWriteProp') and e.get('PropId') == '86')
    write.set('ObjIdx', '256')
    with pytest.raises(ConfigurationReadError, match='Ladeplan geschriebene Property'):
        compile_read_plan(app)


def outside_write(start_index):
    """A compiled plan write the way compile_load_plan builds its property_request (plan.py), same bytes."""
    return {'operation': 'LdCtrlWriteProp', 'inline_data_hex': '0064',
            'property_request': {'object_index': 0, 'property_id': 86, 'start_index': start_index, 'count': 1}}


@pytest.mark.parametrize('start_index,covered', [(1, True), (2, False), (0, False)])
def test_a_write_covered_by_the_capture_must_start_at_the_element_the_capture_was_read_from(start_index, covered):
    """The capture reads from element 1. The same bytes at another start element are no unchanged value."""
    image = {'source_snapshot': {'write_properties': [{'before': {'object_index': 0, 'object_reference': 0,
                                                                 'property_id': 86, 'data_hex': '0064'}}]}}
    assert write_is_covered(image, outside_write(start_index), selected={4, 5}) is covered


def test_a_write_without_a_start_element_in_its_request_starts_at_element_one():
    request = {'object_index': 0, 'property_id': 86, 'count': 1}
    image = {'source_snapshot': {'properties': [{'object_index': 0, 'object_reference': 0, 'property_id': 86,
                                                 'data_hex': '0064'}]}}
    assert write_is_covered(image, {**outside_write(1), 'property_request': request}, selected={4, 5})


def test_a_duplicate_plan_write_is_rejected():
    invalid(lambda s: s['write_properties'].append(copy.deepcopy(s['write_properties'][0])))


def test_a_plan_write_without_reads_around_the_memory_is_rejected():
    first = PLAN_WRITES[0]
    invalid(lambda s: s.update(audit=[r for r in s['audit']
                                      if not (r.get('type') == 'PropertyDescriptionRead'
                                              and (r['object_index'], r['property_id']) == first)]))


class WriteConnection(Connection):
    """The fixture device plus readable plan-write properties (object 0, PIDs 86 and 52). Others answer an error.
    The object type (PID 1) answers like the fixture device: the 0705 resolution checks it at the reference."""
    VALUES = {(0, 86): (b'\x00\x64', 4), (0, 52): (b'\x33', 17)}

    def __init__(self, *, failing=(), later=None):
        super().__init__()
        self.failing, self.later, self.reads = set(failing), later, {}

    async def request(self, payload, **kwargs):
        key = (getattr(payload, 'object_index', None), getattr(payload, 'property_id', None))
        if (key not in self.VALUES and key[0] != 0) or (isinstance(payload, apci.PropertyValueRead) and key[1] == 1):
            return await super().request(payload, **kwargs)
        if key in self.failing or key not in self.VALUES:
            raise ManagementConnectionError('no such property')
        raw, data_type = self.VALUES[key]
        self.sent.append(payload)
        if isinstance(payload, apci.PropertyDescriptionRead):
            return SimpleNamespace(payload=SimpleNamespace(object_index=key[0], property_id=key[1], type_=data_type,
                                                           max_count=1))
        if payload.start_index == 0:
            return SimpleNamespace(payload=SimpleNamespace(data=b'\0\1', count=1))
        self.reads[key] = self.reads.get(key, 0) + 1
        if self.later is not None and key == self.later[0] and self.reads[key] > 1:
            raw = self.later[1]
        return SimpleNamespace(payload=SimpleNamespace(data=raw, count=1))


def read_with(monkeypatch, tmp_path, connection):
    _, app, sample = fixture(tmp_path)
    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    monkeypatch.setattr('knxplain.downloads.evidence.write_read_targets', lambda _app: [(0, 86), (0, 52)])
    return app, asyncio.run(reader.read_configuration(Management(connection), '1.1.1', app, sample['source_sha256']))


def test_the_reader_brackets_the_plan_writes_with_reads_before_and_after_the_memory(monkeypatch, tmp_path):
    connection = WriteConnection()
    _, snapshot = read_with(monkeypatch, tmp_path, connection)
    assert snapshot['complete'] and snapshot['write_read_errors'] == [] and snapshot['metadata_read_errors'] == []
    records = {(r['before']['object_index'], r['before']['property_id']): r for r in snapshot['write_properties']}
    assert sorted(records) == [(0, 52), (0, 86)]
    assert records[0, 86]['before'] == records[0, 86]['after'] and records[0, 86]['before']['data_hex'] == '0064'
    assert records[0, 86]['before']['data_type'] == 4 and records[0, 52]['before']['data_hex'] == '33'
    audit = snapshot['audit']
    memory = [i for i, row in enumerate(audit) if row['type'] in {'MemoryRead', 'MemoryExtendedRead'}]
    descriptions = [i for i, row in enumerate(audit) if row['type'] == 'PropertyDescriptionRead'
                    and row.get('object_index') == 0 and row.get('property_id') == 86]
    assert len(descriptions) == 2 and descriptions[0] < min(memory) and max(memory) < descriptions[1]
    # Reads only, apart from the one free-key level query that plan-write targets bring along
    assert all(type(p) in reader.READ_APCI or (type(p) is apci.AuthorizeRequest and p.key == 0xFFFFFFFF)
               for p in connection.sent)
    assert snapshot['load_properties'] == []


def test_a_plan_write_that_cannot_be_read_is_a_problem_code_and_no_value(monkeypatch, tmp_path):
    _, snapshot = read_with(monkeypatch, tmp_path, WriteConnection(failing={(0, 52)}))
    assert [r['before']['property_id'] for r in snapshot['write_properties']] == [86]
    assert snapshot['complete'] and snapshot['metadata_read_errors'] == []
    assert [(e['object_index'], e['property_id']) for e in snapshot['write_read_errors']] == [(0, 52)]
    assert snapshot['write_read_errors'][0]['error']


def test_a_plan_write_that_changes_during_the_reading_fails_the_reading(monkeypatch, tmp_path):
    with pytest.raises(ConfigurationReadError, match='Ladeplan'):
        read_with(monkeypatch, tmp_path, WriteConnection(later=((0, 86), b'\x00\x65')))


def test_a_product_with_nothing_extra_to_read_keeps_its_plan_and_snapshot_unchanged(monkeypatch, tmp_path):
    _, app, sample = fixture(tmp_path)
    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    snapshot = asyncio.run(reader.read_configuration(Management(Connection()), '1.1.1', app, sample['source_sha256']))
    assert snapshot['complete'] and 'write_properties' not in snapshot and 'write_read_errors' not in snapshot
    assert 'write_properties' not in snapshot['read_plan']


def test_the_simulated_device_holds_the_captured_plan_writes():
    raw = archive_with_write_properties(archive(BUSCH_JAEGER), {**BUSCH_JAEGER_PLAN_WRITES, (0, 86): ('0065', 4)})
    app, image = source_of(raw)
    device = SystemBDevice(SystemBExecution(raw))
    SystemBReading(device, app, image)
    assert device.properties[0, 86, 1] == b'\x00\x65' and device.properties[4, 16, 1] == b'\xff'


def test_a_changing_stored_plan_write_is_no_model_value():
    raw = archive_with_write_properties(archive(BUSCH_JAEGER), BUSCH_JAEGER_PLAN_WRITES)
    app, image = source_of(raw)
    image['source_snapshot']['write_properties'][0]['after']['data_hex'] = '00'
    with pytest.raises(ValueError, match='Instabile'):
        SystemBReading(SystemBDevice(SystemBExecution(raw)), app, image)


def simulated_report(mode, captured):
    """A partial mode of 1.1.11 on the System B model, seeded from a reading with the stored plan writes."""
    raw = archive_with_write_properties(archive(BUSCH_JAEGER), captured)
    partial = PartialExecution(raw, mode, ((10, 42),))
    app, original, _ = partial.source()
    device = SystemBDevice(SystemBExecution(raw))
    SystemBReading(device, app, original)
    engine = DownloadWorkflow(partial.candidate(), SimulatorAdapter(device), .25, contract=partial.contract(),
                              partial_context=partial, capacity=device.capacity)
    return asyncio.run(engine.run())


@pytest.mark.parametrize('mode', ['par', 'par,grp'])
def test_a_parameter_job_roundtrips_in_simulation_from_the_stored_plan_writes(mode):
    report = simulated_report(mode, BUSCH_JAEGER_PLAN_WRITES)
    assert report['success'], report['error']
    read_back = {(r['object_index'], r['property_id']) for r in report['property_reads']}
    assert set(BUSCH_JAEGER_PLAN_WRITES) <= read_back


def test_a_forced_parameter_job_refuses_a_stored_plan_write_with_another_value(monkeypatch):
    monkeypatch.setattr(partial, 'writes_stay_in_selected_objects', lambda *args: True)
    report = simulated_report('par', {**BUSCH_JAEGER_PLAN_WRITES, (0, 86): ('0065', 4)})
    assert not report['success'] and not report['mutation_attempted']
    assert 'outside selected application' in report['error']['message']
