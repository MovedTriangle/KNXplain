"""The reading keeps the property description of every plan-write target and names its state. Reading only."""
import asyncio
import copy
import hashlib
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from xknx.exceptions import ManagementConnectionError, ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.telegram import apci

from knxplain.configuration import reader
from knxplain.configuration.decoding import SnapshotError, decode_snapshot
from knxplain.downloads.evidence import validated_write_properties
from partial_checks import captured_property
from knxplain.downloads.partial import partial_modes, write_is_covered
from knxplain.programming.job import _require_planned_writes_unchanged, context_for, require_unchanged
from reference_evidence import (BUSCH_JAEGER_OUTSIDE_WRITES, BUSCH_JAEGER_PLAN_WRITES, add_write_properties,
                                archive_with_write_properties)
from configuration.test_configuration_reader import Connection, Management, tables
from cross_cutting.test_parameter_memory import fixture
from cross_cutting.test_plan_write_properties import ALL_MODES, PLAN_WRITES, SERIAL, source_of
from configuration.test_reference_properties import BUSCH_JAEGER, archive, source

pytestmark = pytest.mark.usefixtures('unproven_07b0')  # tests of the first-trial mechanism (conftest)

OUTSIDE = sorted(BUSCH_JAEGER_OUTSIDE_WRITES)
FREE = 0xFF  # read level 15 and write level 15: the level of an unauthorized connection
READABLE = {'type_': 0x84, 'max_count': 1, 'access': FREE, 'value': b'\x00\x64'}
NO_PROPERTY = {'type_': 0, 'max_count': 0, 'access': 0, 'value': None}


class DescribedConnection(Connection):
    """The fixture device plus plan-write properties of object 0 with a given description and value answer.

    value None answers the value read with nr_of_elem=0 (the negative answer of KNX), which the real xknx
    procedure turns into the ManagementConnectionError "returned nr_of_elem=0". raises makes the value read
    fail with another exception (a timeout, a refused connection). zero_read does the same for the element
    count (element 0) only: 'negative' or an exception. raises_one fails only the read of element 1."""
    def __init__(self, properties, session_level=15):
        super().__init__()
        self.properties = properties
        self.session_level = session_level

    async def request(self, payload, **kwargs):
        key = (getattr(payload, 'object_index', None), getattr(payload, 'property_id', None))
        if key not in self.properties:
            return await super().request(payload, **kwargs)
        spec = self.properties[key]
        self.sent.append(payload)
        if isinstance(payload, apci.PropertyDescriptionRead):
            return SimpleNamespace(payload=SimpleNamespace(
                object_index=key[0], property_id=key[1] if spec['max_count'] else 0, type_=spec['type_'],
                max_count=spec['max_count'], access=spec['access']))
        if payload.start_index == 0 and spec.get('zero_read') is not None:
            if spec['zero_read'] == 'negative':
                return SimpleNamespace(payload=SimpleNamespace(data=b'', count=0))
            raise spec['zero_read']
        if spec.get('raises') is not None:
            raise spec['raises']
        if payload.start_index == 1 and spec.get('raises_one') is not None:
            raise spec['raises_one']
        if spec['value'] is None:
            return SimpleNamespace(payload=SimpleNamespace(data=b'', count=0))
        if payload.start_index == 0:
            return SimpleNamespace(payload=SimpleNamespace(data=b'\0\1', count=1))
        return SimpleNamespace(payload=SimpleNamespace(data=spec['value'], count=1))


def read(monkeypatch, tmp_path, properties, session_level=15, connection_class=DescribedConnection):
    """The reading of the fixture product and the connection. Every snapshot also passes the offline validation."""
    _, app, sample = fixture(tmp_path)
    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    monkeypatch.setattr('knxplain.downloads.evidence.write_read_targets', lambda _app: sorted(properties))
    connection = connection_class(properties, session_level)
    snapshot = asyncio.run(reader.read_configuration(Management(connection), '1.1.1', app, sample['source_sha256']))
    validated_write_properties(app, snapshot)
    return snapshot, connection


def only_error(snapshot, key):
    return next(e for e in snapshot['write_read_errors'] if (e['object_index'], e['property_id']) == key)


NO_ACCESS = {'type_': 0x82, 'max_count': 1, 'access': 0x33, 'value': None}  # read level 3, negative value answer


def test_a_readable_target_keeps_its_description_and_the_state_captured(monkeypatch, tmp_path):
    snapshot, _ = read(monkeypatch, tmp_path, {(0, 86): READABLE})
    record = snapshot['write_properties'][0]
    assert record['state'] == 'captured' and record['before'] == record['after']
    assert record['before']['data_hex'] == '0064'
    assert record['description'] == {'data_type': 4, 'max_count': 1, 'read_level': 15, 'write_level': 15,
                                     'write_enable': True}
    assert snapshot['write_read_errors'] == [] and snapshot['complete']


def test_a_negative_value_answer_under_a_read_level_below_the_session_level_is_no_read_access(monkeypatch, tmp_path):
    snapshot, _ = read(monkeypatch, tmp_path, {(0, 51): NO_ACCESS}, session_level=15)
    error = only_error(snapshot, (0, 51))
    assert snapshot['session_level'] == 15
    assert (error['state'], error['reason']) == ('unreadable', 'no_read_access')
    assert error['description'] == {'data_type': 2, 'max_count': 1, 'read_level': 3, 'write_level': 3,
                                    'write_enable': True}
    assert 'nr_of_elem=0' in error['error'] and snapshot['write_properties'] == [] and snapshot['complete']


def test_a_negative_value_answer_that_the_session_level_would_allow_is_read_refused(monkeypatch, tmp_path):
    snapshot, _ = read(monkeypatch, tmp_path, {(0, 51): NO_ACCESS}, session_level=3)
    assert snapshot['session_level'] == 3
    assert only_error(snapshot, (0, 51))['reason'] == 'read_refused'


def test_an_unanswered_level_query_stores_no_level_and_refuses_the_read_without_a_guess(monkeypatch, tmp_path):
    snapshot, _ = read(monkeypatch, tmp_path, {(0, 51): NO_ACCESS}, session_level=None)
    assert snapshot['session_level'] is None and snapshot['complete']
    assert only_error(snapshot, (0, 51))['reason'] == 'read_refused'


def test_the_level_is_asked_once_with_the_free_key_before_the_target_reads(monkeypatch, tmp_path):
    snapshot, connection = read(monkeypatch, tmp_path, {(0, 51): NO_ACCESS, (0, 86): READABLE})
    asked = [p for p in connection.sent if type(p) is apci.AuthorizeRequest]
    assert [p.key for p in asked] == [0xFFFFFFFF]
    rows = [r['type'] for r in snapshot['audit']]
    targets = [i for i, r in enumerate(snapshot['audit']) if r.get('object_index') == 0 and r.get('property_id') in {51, 86}]
    assert rows.count('AuthorizeRequest') == 1 and rows.index('AuthorizeRequest') < min(targets)
    assert snapshot['audit'][rows.index('AuthorizeRequest')]['key'] == 0xFFFFFFFF


def test_a_product_without_plan_write_targets_asks_no_level(monkeypatch, tmp_path):
    _, app, sample = fixture(tmp_path)
    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    connection = Connection()
    snapshot = asyncio.run(reader.read_configuration(Management(connection), '1.1.1', app, sample['source_sha256']))
    assert not [p for p in connection.sent if type(p) is apci.AuthorizeRequest]
    assert all(r['type'] != 'AuthorizeRequest' for r in snapshot['audit']) and 'session_level' not in snapshot


@pytest.mark.parametrize('failure', [ManagementConnectionTimeout('no answer'), ManagementConnectionRefused('refused'),
                                     ManagementConnectionError('Sending failed')])
def test_a_failure_of_the_value_read_other_than_the_negative_answer_is_read_refused(monkeypatch, tmp_path, failure):
    """The read level 3 is below the session level 15, but only the negative answer says the access is missing."""
    snapshot, _ = read(monkeypatch, tmp_path, {(0, 51): {**NO_ACCESS, 'raises': failure}}, session_level=15)
    assert only_error(snapshot, (0, 51))['reason'] == 'read_refused'


def test_a_description_without_a_property_is_absent_and_no_value_is_read(monkeypatch, tmp_path):
    snapshot, connection = read(monkeypatch, tmp_path, {(0, 52): NO_PROPERTY})
    error = only_error(snapshot, (0, 52))
    assert (error['state'], error['reason']) == ('unreadable', 'absent')
    assert error['description']['max_count'] == 0
    assert not [p for p in connection.sent if isinstance(p, apci.PropertyValueRead)
                and (p.object_index, p.property_id) == (0, 52)]


def test_a_readable_description_with_a_refused_value_read_is_read_refused(monkeypatch, tmp_path):
    snapshot, _ = read(monkeypatch, tmp_path, {(0, 52): {**READABLE, 'type_': 0x91, 'value': None}})
    error = only_error(snapshot, (0, 52))
    assert (error['state'], error['reason']) == ('unreadable', 'read_refused')
    assert error['description']['read_level'] == 15 and error['description']['data_type'] == 17


def test_a_description_that_cannot_be_read_is_read_refused_without_description(monkeypatch, tmp_path):
    class Silent(DescribedConnection):
        async def request(self, payload, **kwargs):
            if isinstance(payload, apci.PropertyDescriptionRead) and payload.property_id == 52:
                raise ManagementConnectionError('timeout')
            return await super().request(payload, **kwargs)
    snapshot, _ = read(monkeypatch, tmp_path, {(0, 52): READABLE}, connection_class=Silent)
    error = only_error(snapshot, (0, 52))
    assert (error['state'], error['reason']) == ('unreadable', 'read_refused') and 'description' not in error


class ZeroElements(DescribedConnection):
    """The element count (element 0) of PID 86 is zero and answered normally."""
    async def request(self, payload, **kwargs):
        if (getattr(payload, 'property_id', None) == 86 and isinstance(payload, apci.PropertyValueRead)
                and payload.start_index == 0):
            return SimpleNamespace(payload=SimpleNamespace(data=b'\0\0', count=1))
        return await super().request(payload, **kwargs)


def test_an_element_count_of_zero_is_the_state_empty(monkeypatch, tmp_path):
    snapshot, _ = read(monkeypatch, tmp_path, {(0, 86): READABLE}, connection_class=ZeroElements)
    record = snapshot['write_properties'][0]
    assert record['state'] == 'empty' and record['before']['count'] == 0 and record['before']['data_hex'] == ''
    assert snapshot['write_read_errors'] == []


# Older snapshots and the guards

def test_an_older_snapshot_without_description_and_state_still_decodes_and_behaves_as_before():
    app, image = source_of(archive_with_write_properties(archive(BUSCH_JAEGER), BUSCH_JAEGER_PLAN_WRITES))
    snapshot = image['source_snapshot']
    assert all('state' not in r and 'description' not in r for r in snapshot['write_properties'])
    assert decode_snapshot(app, snapshot, address=image['address'], product_sha256=image['product_sha256'])['values']
    assert partial_modes(app, image) == ALL_MODES
    older_errors = archive_with_write_properties(archive(BUSCH_JAEGER), {}, errors=OUTSIDE)
    assert 'state' not in source_of(older_errors)[1]['source_snapshot']['write_read_errors'][0]
    assert partial_modes(*source_of(older_errors)) == ['grp']


def with_session_level(snapshot, level):
    """The capture as the reader stores the asked session level: the key and the audit row of the free-key query."""
    snapshot['session_level'] = level
    if level is not None:
        snapshot['audit'].append({'type': 'AuthorizeRequest', 'key': 0xFFFFFFFF})
    return snapshot


def described_errors(snapshot, state_of):
    """The four outside targets stored as unreadable with the given reason and a description that fits it."""
    descriptions = {'absent': {'data_type': 0, 'max_count': 0, 'read_level': 0, 'write_level': 0, 'write_enable': False},
                    'no_read_access': {'data_type': 4, 'max_count': 1, 'read_level': 3, 'write_level': 3,
                                       'write_enable': True},
                    'read_refused': {'data_type': 4, 'max_count': 1, 'read_level': 15, 'write_level': 15,
                                     'write_enable': True}}
    snapshot['write_read_errors'] = [
        {'object_index': o, 'object_reference': o, 'property_id': p, 'error': 'x', 'state': 'unreadable', 'reason': state_of,
         'description': descriptions[state_of]} for o, p in OUTSIDE]
    return snapshot


@pytest.mark.parametrize('reason', ['absent', 'no_read_access', 'read_refused'])
def test_the_guards_stay_closed_for_every_unreadable_state(reason):
    app, image = source(archive(BUSCH_JAEGER))
    held = {key: value for key, value in BUSCH_JAEGER_PLAN_WRITES.items() if key not in OUTSIDE}
    snapshot = with_session_level(described_errors(add_write_properties(image['source_snapshot'], held), reason), 15)
    assert decode_snapshot(app, snapshot, address=image['address'], product_sha256=image['product_sha256'])['values']
    image = {**image, 'source_snapshot': snapshot}
    assert not any(captured_property(image, *key) for key in OUTSIDE)
    assert partial_modes(app, image) == ['grp']


def test_the_guards_stay_closed_for_the_state_empty():
    app, image = source(archive(BUSCH_JAEGER))
    snapshot = add_write_properties(image['source_snapshot'], BUSCH_JAEGER_PLAN_WRITES)
    record = next(r for r in snapshot['write_properties'] if r['before']['property_id'] == 86)
    for side in ('before', 'after'):
        record[side].update(count=0, data_hex='', sha256=hashlib.sha256(b'').hexdigest())
    record['state'] = 'empty'
    assert decode_snapshot(app, snapshot, address=image['address'], product_sha256=image['product_sha256'])['values']
    assert partial_modes(app, {**image, 'source_snapshot': snapshot}) == ['grp']


def test_the_first_trial_stays_closed_for_an_unreadable_state():
    held = {key: value for key, value in BUSCH_JAEGER_PLAN_WRITES.items() if key not in OUTSIDE}
    raw = archive_with_write_properties(archive(BUSCH_JAEGER), held, errors=OUTSIDE)
    with pytest.raises(ValueError, match='Auslesung nicht enthält'):
        context_for(raw, {}, SERIAL, first_hardware_trial=True)


# Offline validation of the new fields

def invalid(change):
    app, image = source(archive(BUSCH_JAEGER))
    held = {key: value for key, value in BUSCH_JAEGER_PLAN_WRITES.items() if key not in OUTSIDE}
    snapshot = described_errors(add_write_properties(image['source_snapshot'], held), 'read_refused')
    for record in snapshot['write_properties']:
        record.update(state='captured', description={'data_type': 2, 'max_count': 1, 'read_level': 15,
                                                      'write_level': 15, 'write_enable': True})
    change(snapshot)
    with pytest.raises(SnapshotError):
        decode_snapshot(app, snapshot, address=image['address'], product_sha256=image['product_sha256'])


def test_valid_states_and_descriptions_are_accepted():
    app, image = source(archive(BUSCH_JAEGER))
    held = {key: value for key, value in BUSCH_JAEGER_PLAN_WRITES.items() if key not in OUTSIDE}
    snapshot = with_session_level(
        described_errors(add_write_properties(image['source_snapshot'], held), 'no_read_access'), 15)
    snapshot['write_properties'][0].update(state='captured', description={'data_type': 2, 'max_count': 1})
    assert decode_snapshot(app, snapshot, address=image['address'], product_sha256=image['product_sha256'])['values']


@pytest.mark.parametrize('change', [
    lambda s: s['write_properties'][0].update(state='mystery'),
    lambda s: s['write_read_errors'][0].update(state='captured'),
    lambda s: s['write_read_errors'][0].update(reason='mystery'),
    lambda s: s['write_read_errors'][0].pop('reason'),
    lambda s: s['write_read_errors'][0].pop('state'),
    lambda s: s['write_read_errors'][0].update(reason='absent'),
    lambda s: s['write_read_errors'][0].update(reason='no_read_access'),
    lambda s: s['write_read_errors'][0]['description'].update(max_count=-1),
    lambda s: s['write_read_errors'][0]['description'].update(read_level=16),
    lambda s: s['write_read_errors'][0]['description'].update(write_enable='yes'),
    lambda s: s['write_read_errors'][0]['description'].update(data_type=64),
    lambda s: s['write_read_errors'][0].update(property_id=99),
    lambda s: s['write_read_errors'].append(copy.deepcopy(s['write_read_errors'][0])),
    lambda s: s['write_properties'][0].update(description='no'),
    lambda s: s['write_read_errors'][0].update(state=None),
    lambda s: s.update(session_level=16),
    lambda s: s.update(session_level='15'),
    lambda s: s.update(session_level=15),
])
def test_an_unknown_or_inconsistent_state_description_or_error_is_rejected(change):
    invalid(change)


def test_a_captured_state_without_a_value_is_rejected():
    def empty_value(snapshot):
        record = snapshot['write_properties'][0]
        for side in ('before', 'after'):
            record[side].update(count=0, data_hex='', sha256=hashlib.sha256(b'').hexdigest())
    invalid(empty_value)


def test_an_empty_state_with_a_value_is_rejected():
    invalid(lambda s: s['write_properties'][0].update(state='empty'))


def test_a_target_that_is_both_captured_and_an_error_is_rejected():
    def both(snapshot):
        record = snapshot['write_properties'][0]['before']
        snapshot['write_read_errors'][0].update(object_index=record['object_index'], property_id=record['property_id'],
                                                object_reference=record['object_reference'])
    invalid(both)


def no_read_access_snapshot(session_level, read_level=3):
    app, image = source(archive(BUSCH_JAEGER))
    held = {key: value for key, value in BUSCH_JAEGER_PLAN_WRITES.items() if key not in OUTSIDE}
    snapshot = described_errors(add_write_properties(image['source_snapshot'], held), 'no_read_access')
    for error in snapshot['write_read_errors']:
        error['description']['read_level'] = read_level
    return app, image, with_session_level(snapshot, session_level)


def decode(app, image, snapshot):
    return decode_snapshot(app, snapshot, address=image['address'], product_sha256=image['product_sha256'])


def test_no_read_access_is_accepted_only_below_the_stored_session_level():
    app, image, snapshot = no_read_access_snapshot(15)
    assert decode(app, image, snapshot)['values']


@pytest.mark.parametrize('session_level,read_level', [(None, 3), (3, 3), (3, 4), (15, 15)])
def test_no_read_access_without_a_lower_read_level_than_the_session_level_is_rejected(session_level, read_level):
    app, image, snapshot = no_read_access_snapshot(session_level, read_level)
    with pytest.raises(SnapshotError):
        decode(app, image, snapshot)


def test_a_session_level_without_the_free_key_query_in_the_audit_is_rejected():
    app, image, snapshot = no_read_access_snapshot(15)
    snapshot['audit'] = [r for r in snapshot['audit'] if r['type'] != 'AuthorizeRequest']
    with pytest.raises(SnapshotError):
        decode(app, image, snapshot)


def test_an_authorize_request_with_another_key_in_the_audit_is_rejected():
    app, image, snapshot = no_read_access_snapshot(15)
    snapshot['audit'].append({'type': 'AuthorizeRequest', 'key': 0x12345678})
    with pytest.raises(SnapshotError):
        decode(app, image, snapshot)


def test_an_unknown_session_level_is_accepted_and_older_snapshots_have_none():
    app, image, snapshot = no_read_access_snapshot(None)
    for error in snapshot['write_read_errors']:
        error.update(reason='read_refused')
    assert decode(app, image, snapshot)['values'] and snapshot['session_level'] is None


# An empty record never covers a write: a zero-byte plan write stays uncovered

def empty_record(snapshot_key='write_properties'):
    record = {'object_index': 0, 'object_reference': 0, 'property_id': 86, 'count': 0, 'data_hex': '', 'data_type': 4,
              'sha256': hashlib.sha256(b'').hexdigest()}
    return {'before': record, 'after': dict(record), 'state': 'empty'}


def zero_byte_write():
    return {'operation': 'LdCtrlWriteProp', 'inline_data_hex': '',
            'attributes': {'ObjIdx': '0', 'PropId': '86', 'StartElement': '1'},
            'property_request': {'object_index': 0, 'property_id': 86, 'start_index': 1, 'count': 1}}


def test_an_empty_record_does_not_cover_a_zero_byte_write():
    image = {'source_snapshot': {'write_properties': [empty_record()]}}
    assert not write_is_covered(image, zero_byte_write(), selected={4, 5})
    assert not captured_property(image, 0, 86)


def test_a_captured_or_older_record_of_zero_bytes_is_not_filtered():
    """Only the state empty is filtered. A record without state keeps its old behaviour."""
    record = empty_record()
    del record['state']
    image = {'source_snapshot': {'write_properties': [record]}}
    assert write_is_covered(image, zero_byte_write(), selected={4, 5})


def test_the_first_trial_refuses_a_zero_byte_plan_write_against_an_empty_record():
    snapshot = {'write_properties': [empty_record()]}
    image = {'source_snapshot': snapshot, 'bound_load_plan': {'operations': [zero_byte_write()]}}
    with pytest.raises(ValueError, match='Auslesung nicht enthält'):
        _require_planned_writes_unchanged(image)


def test_the_first_trial_still_accepts_a_zero_byte_plan_write_against_an_older_record_without_state():
    record = empty_record()
    del record['state']
    image = {'source_snapshot': {'write_properties': [record]},
             'bound_load_plan': {'operations': [zero_byte_write()]}}
    _require_planned_writes_unchanged(image)


# Element 1 when the device refuses the element count (task 10c)

ELEMENT_ONE = {'type_': 0x82, 'max_count': 1, 'access': 0x30, 'value': b'\x60', 'zero_read': 'negative'}
THROUGH_ELEMENT_ONE = {(0, 51), (0, 52)}


def value_reads(connection, key, start):
    return [p for p in connection.sent if type(p) is apci.PropertyValueRead and p.start_index == start
            and (p.object_index, p.property_id) == key]


def test_a_refused_element_count_is_read_through_element_one(monkeypatch, tmp_path):
    snapshot, connection = read(monkeypatch, tmp_path, {(0, 51): ELEMENT_ONE}, session_level=0)
    record = snapshot['write_properties'][0]
    assert record['state'] == 'captured' and snapshot['write_read_errors'] == [] and snapshot['complete']
    assert record['before']['count'] == 1 and record['before']['data_hex'] == '60'
    assert record['before']['data_type'] == 2 and record['before']['count_source'] == 'element_1'
    assert record['description']['read_level'] == 3 and record['description']['max_count'] == 1
    assert [(p.start_index, p.count) for p in value_reads(connection, (0, 51), 1)][0] == (1, 1)


def test_the_verify_read_uses_the_same_path_so_before_equals_after(monkeypatch, tmp_path):
    snapshot, connection = read(monkeypatch, tmp_path, {(0, 51): ELEMENT_ONE})
    record = snapshot['write_properties'][0]
    assert record['before'] == record['after'] and record['after']['count_source'] == 'element_1'
    assert len(value_reads(connection, (0, 51), 0)) == 2 and len(value_reads(connection, (0, 51), 1)) == 2
    rows = [r for r in snapshot['audit'] if r['type'] == 'PropertyValueRead' and r.get('property_id') == 51]
    assert [(r['start_index'], r['count']) for r in rows] == [(0, 1), (1, 1), (0, 1), (1, 1)]


@pytest.mark.parametrize('failure', [{'raises_one': ManagementConnectionTimeout('no answer')},
                                     {'raises_one': ManagementConnectionError('Sending failed')}])
def test_a_failed_element_one_read_leaves_the_target_unreadable_with_the_first_error(monkeypatch, tmp_path, failure):
    snapshot, connection = read(monkeypatch, tmp_path, {(0, 51): {**ELEMENT_ONE, **failure}}, session_level=15)
    error = only_error(snapshot, (0, 51))
    assert (error['state'], error['reason']) == ('unreadable', 'read_refused')
    assert 'index 0 returned nr_of_elem=0' in error['error'] and snapshot['write_properties'] == []
    assert value_reads(connection, (0, 51), 1) and snapshot['complete']


def test_a_second_negative_answer_is_the_same_refusal_and_keeps_its_reason(monkeypatch, tmp_path):
    """Element 0 and element 1 both refused: the access is missing, decided as before (read level 3 < session 15)."""
    snapshot, connection = read(monkeypatch, tmp_path, {(0, 51): {**ELEMENT_ONE, 'value': None}}, session_level=15)
    error = only_error(snapshot, (0, 51))
    assert (error['state'], error['reason']) == ('unreadable', 'no_read_access')
    assert 'index 0 returned nr_of_elem=0' in error['error'] and value_reads(connection, (0, 51), 1)
    snapshot, _ = read(monkeypatch, tmp_path, {(0, 51): {**ELEMENT_ONE, 'value': None}}, session_level=0)
    assert only_error(snapshot, (0, 51))['reason'] == 'read_refused'


def test_an_element_one_answer_of_the_wrong_size_is_no_capture(monkeypatch, tmp_path):
    snapshot, _ = read(monkeypatch, tmp_path, {(0, 51): {**ELEMENT_ONE, 'value': b'\x00\x60'}})
    assert only_error(snapshot, (0, 51))['reason'] == 'read_refused' and snapshot['write_properties'] == []


def test_a_property_with_more_than_one_element_gets_no_fallback(monkeypatch, tmp_path):
    snapshot, connection = read(monkeypatch, tmp_path, {(0, 51): {**ELEMENT_ONE, 'max_count': 2}}, session_level=15)
    assert only_error(snapshot, (0, 51))['state'] == 'unreadable' and snapshot['write_properties'] == []
    assert not value_reads(connection, (0, 51), 1)


@pytest.mark.parametrize('failure', [ManagementConnectionTimeout('no answer'), ManagementConnectionRefused('refused'),
                                     ManagementConnectionError('Sending failed')])
def test_an_element_count_that_fails_other_than_by_the_negative_answer_gets_no_fallback(monkeypatch, tmp_path, failure):
    snapshot, connection = read(monkeypatch, tmp_path, {(0, 51): {**ELEMENT_ONE, 'zero_read': failure}})
    assert only_error(snapshot, (0, 51))['reason'] == 'read_refused' and snapshot['write_properties'] == []
    assert not value_reads(connection, (0, 51), 1)


def test_a_normal_element_count_needs_no_fallback_and_has_no_marker(monkeypatch, tmp_path):
    snapshot, connection = read(monkeypatch, tmp_path, {(0, 86): READABLE})
    assert 'count_source' not in snapshot['write_properties'][0]['before']
    assert len(value_reads(connection, (0, 86), 0)) == 2


def test_other_callers_keep_the_negative_element_count_as_an_error(monkeypatch, tmp_path):
    """The fallback belongs to the plan-write targets: a load-image property with the same answer stays an error."""
    _, app, sample = fixture(tmp_path)
    procedure = ElementTree.SubElement(ElementTree.SubElement(app.program.find('Static'), 'LoadProcedures'), 'LoadProcedure')
    ElementTree.SubElement(procedure, 'LdCtrlLoadImageProp', ObjIdx='1', PropId='28')
    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    connection = DescribedConnection({(1, 28): ELEMENT_ONE})
    snapshot = asyncio.run(reader.read_configuration(Management(connection), '1.1.1', app, sample['source_sha256']))
    error = next(e for e in snapshot['metadata_read_errors'] if (e['object_index'], e['property_id']) == (1, 28))
    assert 'nr_of_elem=0' in error['error'] and snapshot['load_properties'] == []
    assert not value_reads(connection, (1, 28), 1)


# The guards with a value captured through element one

def element_one_archive(changes=None):
    return archive_with_write_properties(archive(BUSCH_JAEGER), {**BUSCH_JAEGER_PLAN_WRITES, **(changes or {})},
                                         element_one=THROUGH_ELEMENT_ONE)


def test_values_captured_through_element_one_open_the_modes_and_the_first_trial_when_they_equal_the_plan():
    raw = element_one_archive()
    app, image = source_of(raw)
    marked = [r for r in image['source_snapshot']['write_properties'] if 'count_source' in r['before']]
    assert {(r['before']['object_index'], r['before']['property_id']) for r in marked} == THROUGH_ELEMENT_ONE
    assert decode(app, image, image['source_snapshot'])['values']
    assert partial_modes(app, image) == ALL_MODES
    require_unchanged(context_for(raw, {}, SERIAL, first_hardware_trial=True).candidate())


def test_a_value_through_element_one_that_differs_from_the_plan_keeps_both_guards_closed():
    raw = element_one_archive({(0, 51): ('61', 2)})
    app, image = source_of(raw)
    assert partial_modes(app, image) == ['grp']
    with pytest.raises(ValueError, match='Ein erster Hardwareversuch darf nichts ändern.'):
        context_for(raw, {}, SERIAL, first_hardware_trial=True)


def mark(snapshot, **fields):
    for side in ('before', 'after'):
        snapshot['write_properties'][0][side].update(fields)


EMPTY_DATA = dict(count=0, data_hex='', sha256=hashlib.sha256(b'').hexdigest())


@pytest.mark.parametrize('change', [
    lambda s: mark(s, count_source='element_2'),
    lambda s: mark(s, count_source=None),
    lambda s: mark(s, count_source='element_1', **EMPTY_DATA),
    lambda s: s['write_properties'][0]['before'].update(count_source='element_1'),
    lambda s: (mark(s, count_source='element_1'), s['write_properties'][0]['description'].update(max_count=2)),
])
def test_a_marker_that_does_not_fit_its_record_is_rejected(change):
    invalid(change)


def test_a_valid_marker_is_accepted():
    app, image, snapshot = no_read_access_snapshot(15)
    mark(snapshot, count_source='element_1')
    snapshot['write_properties'][0]['description'] = {'data_type': 2, 'max_count': 1}
    assert decode(app, image, snapshot)['values']
