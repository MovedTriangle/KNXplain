"""A new device reading is the base of every pending flag change: fulfilled drafts vanish, open ones follow the device."""
import copy

import pytest
from conftest import RAW

from knxplain.projects.object_flags import pending_flag_changes, reconcile_flag_changes, set_object_flags

DEVICE = '2917dbd20f7b5633ba519ca8077600e1'
OBJECT = DEVICE + '/O-1'
OTHER = DEVICE + '/O-2'


def flags(raw, object_id=OBJECT):
    return copy.deepcopy(raw['communication_objects'][object_id]['flags'])


def drafted(raw, **change):
    current = flags(raw)
    return set_object_flags(raw, DEVICE, OBJECT, {**current, **change}, current)[0]


def test_a_reading_that_equals_the_draft_removes_the_pending_entry_and_the_project_follows_the_device():
    raw = drafted(copy.deepcopy(RAW), transmit=True)
    device = flags(raw)
    new, notes = reconcile_flag_changes(raw, DEVICE, {1: device})
    assert pending_flag_changes(new, DEVICE) == {}
    assert 'communication_flag_changes' not in new['knxplain'].get('settings', {})
    assert flags(new) == device
    assert notes == ['Objekt 1: Die Flag-Änderung ist im Gerät angekommen.']


def test_a_reading_that_differs_from_base_and_request_keeps_the_draft_against_the_new_base():
    raw = drafted(copy.deepcopy(RAW), transmit=True)
    device = {**flags(raw), 'transmit': False, 'update': True}
    new, notes = reconcile_flag_changes(raw, DEVICE, {1: device})
    assert pending_flag_changes(new, DEVICE) == {OBJECT: {'before': device, 'requested': flags(raw)}}
    assert flags(new) == flags(raw)
    assert any('Objekt 1' in note and 'Basis' in note for note in notes)


def test_hardware_sequence_programmed_draft_then_rollback_is_expressible():
    raw = drafted(copy.deepcopy(RAW), transmit=True)  # object 8 transmit false -> true, programmed and verified
    after_read, _ = reconcile_flag_changes(raw, DEVICE, {1: flags(raw)})
    current = flags(after_read)
    rolled_back, _ = set_object_flags(after_read, DEVICE, OBJECT, {**current, 'transmit': False}, current)
    assert pending_flag_changes(rolled_back, DEVICE) == {OBJECT: {'before': current, 'requested': {**current, 'transmit': False}}}


def test_an_object_without_a_pending_entry_takes_the_device_flags():
    raw = copy.deepcopy(RAW)
    device = {**flags(raw, OTHER), 'read': True}
    new, notes = reconcile_flag_changes(raw, DEVICE, {2: device})
    assert flags(new, OTHER) == device
    assert notes == ['Objekt 2: Flags aus dem Gerät übernommen.']
    assert raw['communication_objects'][OTHER]['flags']['read'] is False  # the input stays untouched


def test_objects_missing_in_the_reading_stay_untouched():
    raw = drafted(copy.deepcopy(RAW), transmit=True)
    new, notes = reconcile_flag_changes(raw, DEVICE, {})
    assert new == raw and notes == []


def test_a_stale_entry_without_a_real_draft_gives_way_to_the_device():
    raw = drafted(copy.deepcopy(RAW), transmit=True)
    raw['knxplain']['settings']['communication_flag_changes'][OBJECT] = flags(raw)  # base == requested
    device = {**flags(raw), 'read': True}
    new, _ = reconcile_flag_changes(raw, DEVICE, {1: device})
    assert flags(new) == device and pending_flag_changes(new, DEVICE) == {}
    assert 'communication_flag_changes' not in new['knxplain'].get('settings', {})


def test_flags_the_mask_does_not_store_are_not_compared_and_keep_the_project_value():
    raw = drafted(copy.deepcopy(RAW), transmit=True)
    device = {**flags(raw), 'read_on_init': True}
    new, notes = reconcile_flag_changes(raw, DEVICE, {1: device}, fixed=frozenset({'read_on_init'}))
    assert pending_flag_changes(new, DEVICE) == {}
    assert flags(new)['read_on_init'] is False and notes == ['Objekt 1: Die Flag-Änderung ist im Gerät angekommen.']


@pytest.mark.parametrize('captured', [{1: {'read': True}}, {1: None}])
def test_an_incomplete_captured_object_is_ignored(captured):
    raw = copy.deepcopy(RAW)
    assert reconcile_flag_changes(raw, DEVICE, captured) == (raw, [])


def test_captured_object_flags_come_from_the_stored_object_table_of_a_reading():
    from knxplain.configuration.tables import captured_object_flags
    from configuration.test_communication_table_image import captured_flags, source
    app, _, snapshot = source('1.1.1')
    found = captured_object_flags(app, snapshot)
    assert found[7] == captured_flags(snapshot, 7)
    assert all(set(row) == set(found[7]) for row in found.values())


def test_a_reading_without_group_object_tables_has_no_captured_flags():
    from knxplain.configuration.tables import captured_object_flags
    from configuration.test_communication_table_image import source
    app, _, snapshot = source('1.1.1')
    snapshot['tables'] = {'links': []}
    assert captured_object_flags(app, snapshot) is None


def read_with_captured(tmp_path, monkeypatch, prepare, captured):
    """Run the real read endpoint on a temp project; the object table of the reading is supplied by `captured`."""
    from fastapi.testclient import TestClient
    from cross_cutting.test_configuration import project_raw
    from configuration.test_configuration_reader import Connection, Management, tables
    from cross_cutting.test_controls import FakeBus
    from cross_cutting.test_parameter_memory import fixture

    from knxplain.configuration import reader
    from knxplain.projects.storage import ProjectStore
    from knxplain.web import app as app_module
    fixture(tmp_path)
    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    bus = FakeBus()
    bus.management = Management(Connection())
    monkeypatch.setattr(app_module, 'BusMonitor', lambda *a, **kw: bus)
    monkeypatch.setattr('knxplain.configuration.reading_reconcile.captured_object_flags', captured)
    store = ProjectStore.create(tmp_path / 'project.json', project_raw(), 'Test')
    prepared = prepare(store.data)
    store.save('prepare', ['draft'], data=prepared, meta_update={'settings': prepared['knxplain'].get('settings', {})})
    assert OBJECT in pending_flag_changes(ProjectStore.open(store.path).data, DEVICE)  # the draft is on disk before the read
    with TestClient(app_module.create_app(store=store, products=[tmp_path / 'product-data'], gateway_ip='test')) as client:
        url = f'/api/devices/{DEVICE}/configuration'
        response = client.post(url + '/read', json={'fingerprint': client.get(url).json()['fingerprint']})
        assert response.status_code == 200, response.text
    return response.json(), ProjectStore.open(store.path).data


def test_the_read_endpoint_clears_a_fulfilled_flag_draft_and_adopts_device_flags(tmp_path, monkeypatch):
    on = {'communication': True, 'read': False, 'write': True, 'transmit': True, 'update': False, 'read_on_init': False}
    result, saved = read_with_captured(tmp_path, monkeypatch, lambda raw: drafted(raw, transmit=True),
                                       lambda app, snapshot: {1: on, 2: {**on, 'update': True}})
    assert pending_flag_changes(saved, DEVICE) == {}
    assert saved['communication_objects'][OBJECT]['flags'] == on
    assert saved['communication_objects'][OTHER]['flags']['update'] is True
    assert 'Objekt 2: Flags aus dem Gerät übernommen.' in result['object_changes']
    assert result['draft_outcomes'] == []  # a flag note is no parameter draft: it has no kind


def test_the_read_endpoint_without_object_table_leaves_flag_drafts_alone(tmp_path, monkeypatch):
    result, saved = read_with_captured(tmp_path, monkeypatch, lambda raw: drafted(raw, transmit=True), lambda app, snapshot: None)
    assert OBJECT in pending_flag_changes(saved, DEVICE)


def test_adopting_a_device_again_forgets_the_flag_changes_of_its_replaced_objects():
    from knxplain.devices.adoption import adopt_device
    from knxplain.devices.reader import ProgramVersion
    from knxplain.devices.tables import DeviceTables
    raw = drafted(copy.deepcopy(RAW), transmit=True)
    address = raw['devices'][DEVICE]['individual_address']
    new, messages = adopt_device(raw, address, mask=0x0705, program=ProgramVersion(1, 1, 1), tables=DeviceTables(None, (), frozenset()),
                                 app=None, device_id=DEVICE)
    assert 'communication_flag_changes' not in new['knxplain'].get('settings', {})
    assert any('Flag-Änderungen' in message for message in messages)


def test_the_communication_flag_of_an_unlinked_object_is_not_taken_from_the_device():
    """The device clears it on every unlinked object (ETS reset rule); it is no setting of the user."""
    raw = copy.deepcopy(RAW)
    assert not raw['communication_objects'][OTHER]['group_address_links'] and flags(raw, OTHER)['communication']
    device = {**flags(raw, OTHER), 'communication': False, 'read': True}
    new, notes = reconcile_flag_changes(raw, DEVICE, {2: device})
    assert flags(new, OTHER) == {**device, 'communication': True} and notes == ['Objekt 2: Flags aus dem Gerät übernommen.']


def test_the_communication_flag_of_a_linked_object_is_taken_from_the_device():
    raw = copy.deepcopy(RAW)
    linked = {**flags(raw), 'communication': False}
    new, _ = reconcile_flag_changes(raw, DEVICE, {1: linked})
    assert flags(new)['communication'] is False


UNLINKED_OBJECT = 4  # first object of the 1.1.1 fixture without a link and with a decided activation (the others need an activation context)


def test_a_newly_linked_object_gets_the_default_communication_flag_in_the_table_build():
    from knxplain.configuration.tables import captured_object_flags
    from configuration.test_communication_table_image import build, source
    app, old, snapshot = source('1.1.1')
    captured = captured_object_flags(app, snapshot)
    links = copy.deepcopy(snapshot['tables']['links']) + [[UNLINKED_OBJECT, '7/7/7']]
    assert captured[UNLINKED_OBJECT]['communication'] is False
    image = build(app, old, snapshot, {'links': links, 'flags': {}})
    assert captured_object_flags(app, image)[UNLINKED_OBJECT]['communication'] is True
    off = {str(UNLINKED_OBJECT): {**captured[UNLINKED_OBJECT], 'communication': False}}
    assert captured_object_flags(app, build(app, old, snapshot, {'links': links, 'flags': off}))[UNLINKED_OBJECT]['communication'] is False


def test_settings_update_replaces_only_the_flag_changes_of_the_current_settings():
    from knxplain.projects.object_flags import settings_update
    raw = drafted(copy.deepcopy(RAW), transmit=True)
    current = {'communication': {'host': '10.0.0.1'}, 'communication_flag_changes': {'stale': {}}}
    merged = settings_update(raw, current)['settings']
    assert merged['communication'] == {'host': '10.0.0.1'} and OBJECT in merged['communication_flag_changes']
    assert 'stale' not in merged['communication_flag_changes']
    cleared = settings_update(copy.deepcopy(RAW), current)['settings']
    assert cleared == {'communication': {'host': '10.0.0.1'}}


def test_a_mask_that_does_not_reset_unlinked_objects_lets_the_device_value_win():
    raw = copy.deepcopy(RAW)
    device = {**flags(raw, OTHER), 'communication': False}
    new, notes = reconcile_flag_changes(raw, DEVICE, {2: device}, reset_unlinked=False)
    assert flags(new, OTHER) == device and notes == ['Objekt 2: Flags aus dem Gerät übernommen.']


def test_a_mask_that_does_not_reset_unlinked_objects_keeps_the_captured_communication_flag_on_a_first_link(monkeypatch):
    from knxplain.configuration.tables import captured_object_flags
    from configuration.test_communication_table_image import build, source
    monkeypatch.setattr('knxplain.configuration.tables.reset_unlinked_communication', lambda app: False)
    app, old, snapshot = source('1.1.1')
    captured = captured_object_flags(app, snapshot)
    links = copy.deepcopy(snapshot['tables']['links']) + [[UNLINKED_OBJECT, '7/7/7']]
    image = build(app, old, snapshot, {'links': links, 'flags': {}})
    assert captured[UNLINKED_OBJECT]['communication'] is False
    assert captured_object_flags(app, image)[UNLINKED_OBJECT]['communication'] is False
