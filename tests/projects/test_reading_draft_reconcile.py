"""A new reading is the base of every draft: fulfilled changes go, open ones follow the device, impossible ones are named."""
import copy
import hashlib
import zipfile

import pytest
from conftest import RAW
from device_fixtures import reading_device
from cross_cutting.test_configuration import A, ENABLE, LIMIT, project_raw
from cross_cutting.test_parameter_memory import fixture

from knxplain.configuration.reader import save_reading
from knxplain.configuration.service import ConfigurationDraft
from knxplain.products.application import Application
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore

DEVICE = '2917dbd20f7b5633ba519ca8077600e1'


def with_bytes(snapshot, data):
    changed = copy.deepcopy(snapshot)
    segment = changed['segments'][0]
    segment.update(data_hex=data.hex(), sha256=hashlib.sha256(data).hexdigest())
    return changed


@pytest.fixture
def setup(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    store = ProjectStore.create(tmp_path / 'project.json', project_raw(), 'Drafts')
    directory = tmp_path / 'device-profiles'
    device = reading_device(snapshot)
    save_reading(directory, snapshot, app, device=device)
    draft = ConfigurationDraft(lambda: ProjectModel(store.data), store.product_directories(), tmp_path / 'configuration-draft.json',
                               profiles_directory=directory)

    def propose(values):
        draft.save(DEVICE, values, draft.describe(DEVICE)['fingerprint'])

    def read(data):
        product = tmp_path / 'product-data' / 'read.knxprod'
        stored = with_bytes(snapshot, data)
        stored['source_sha256'] = hashlib.sha256(product.read_bytes()).hexdigest()  # a reading belongs to the product file it was decoded with
        save_reading(directory, stored, Application.load(product, A), device=device)
    return draft, propose, read


def test_a_parameter_draft_the_device_now_shows_is_fulfilled_and_removed(setup):
    draft, propose, read = setup
    propose({LIMIT: '3'})
    read(bytes.fromhex('01 00 03 00 aa'))
    assert draft.rebase() == [] and draft.entries() == {}
    assert any('Konfigurationsentwurf' in note and 'Gerät' in note for note in draft.take_notes())
    assert draft.describe(DEVICE)['reading']['available']


def test_a_parameter_draft_the_device_does_not_show_is_kept_against_the_new_reading(setup):
    draft, propose, read = setup
    propose({LIMIT: '7'})
    read(bytes.fromhex('01 00 03 00 aa'))
    assert draft.rebase() == []
    description = draft.describe(DEVICE)  # the stored draft is valid again: no fingerprint mismatch
    assert description['proposals'] == {LIMIT: '7'}
    edit = description['plan']['edits'][0]
    assert edit['device_value'] == '3' and edit['requested'] == '7'


def test_only_the_still_open_part_of_a_parameter_draft_stays(setup):
    draft, propose, read = setup
    propose({LIMIT: '7', ENABLE: '1'})
    read(bytes.fromhex('01 00 03 00 aa'))  # ENABLE was on already, LIMIT moved but not to the request
    assert draft.rebase() == []
    assert draft.entries()[DEVICE]['parameters'] == {LIMIT: '7'}


def test_a_parameter_draft_for_a_parameter_the_new_reading_hides_is_dropped_with_a_note(setup):
    draft, propose, read = setup
    propose({LIMIT: '7'})
    read(bytes.fromhex('00 ff fe 00 aa'))  # ENABLE off: LIMIT is no longer visible
    assert draft.rebase() == ['config-' + DEVICE] and draft.entries() == {}
    assert any('Verzögerung = 7 verworfen' in note for note in draft.take_notes())


def test_a_draft_bound_to_a_changed_product_file_is_still_invalidated(setup, tmp_path):
    draft, propose, _ = setup
    propose({LIMIT: '7'})
    (tmp_path / 'product-data' / 'read.knxprod').write_bytes(b'not the product any more')
    assert draft.rebase() == ['config-' + DEVICE]


O2, O4 = 'd956304dff2b56398d1da7d0929d43d1/O-2', DEVICE + '/O-4'
SWITCH = {'main': 1, 'sub': 1}


def device_reports(base, *object_ids, address='1/0/10', name=None):
    """The base after a reading in which the device holds the links already (device wins: unknown group addresses appear)."""
    raw = copy.deepcopy(base)
    raw['group_addresses'].setdefault(address, {'name': name or f'Unbenannt {address}', 'dpt': {'main': 5, 'sub': None}, 'data_secure': False,
                                                'communication_object_ids': []})
    for object_id in object_ids:
        raw['group_addresses'][address]['communication_object_ids'].append(object_id)
        raw['communication_objects'][object_id]['group_address_links'].append(address)
    return ProjectModel(raw)


def link_draft():
    """One plan: the new group address 1/0/10 linked to two objects."""
    from knxplain.projects.changes import CreateGroupAddress, LinkObject
    from knxplain.projects.draft import DraftStore
    from knxplain.projects.linking import LinkPlan
    store = DraftStore(ProjectModel(copy.deepcopy(RAW)))
    store.add(LinkPlan(O2, O4, '1/0/10', changes=(CreateGroupAddress('1/0/10', 'Neu', SWITCH), LinkObject(O2, '1/0/10'),
                                                  LinkObject(O4, '1/0/10')), descriptions=('Neu verbinden',)))
    return store


def test_a_link_draft_the_device_already_holds_is_fulfilled_and_removed():
    store = link_draft()
    assert store.rebase(device_reports(RAW, O2, O4, name='Neu')) == [] and store.plans() == []
    assert any('Verknüpfungsentwurf' in note and 'Gerät' in note for note in store.take_notes())


def test_a_link_draft_the_device_holds_only_in_part_keeps_the_open_link():
    store = link_draft()
    assert store.rebase(device_reports(RAW, O4, name='Neu')) == []
    (plan,) = store.plans()
    assert [(change['kind'], change.get('object_id')) for change in plan['changes']] == [('link_object', O2)]
    assert any('Verknüpfungsentwurf' in note and '1 Änderung' in note for note in store.take_notes())


def test_a_link_draft_that_does_not_fit_the_new_reading_is_dropped_by_id_and_named_in_a_note():
    store = link_draft()
    (plan,) = store.plans()
    smaller = copy.deepcopy(RAW)
    del smaller['communication_objects'][O4]
    smaller['devices'][DEVICE]['communication_object_ids'].remove(O4)
    assert store.rebase(ProjectModel(smaller)) == [plan['id']] and store.plans() == []
    objects = ProjectModel(RAW).objects
    sender, receiver = (f'{objects[i].device_name} › {objects[i].label}' for i in (O2, O4))
    assert f'Verknüpfungsentwurf {sender} → {receiver} verworfen: passt nicht mehr zum Gerätestand.' in store.take_notes()
    assert 'O-2' not in sender and O2 not in sender


def test_the_read_endpoint_follows_a_parameter_draft_and_reports_it(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from configuration.test_configuration_reader import Connection, Management, tables
    from cross_cutting.test_controls import FakeBus

    from knxplain.configuration import reader
    from knxplain.web import app as app_module
    fixture(tmp_path)
    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    bus = FakeBus()
    bus.management = Management(Connection())
    monkeypatch.setattr(app_module, 'BusMonitor', lambda *a, **kw: bus)
    store = ProjectStore.create(tmp_path / 'project.json', project_raw(), 'Drafts')
    with TestClient(app_module.create_app(store=store, products=[tmp_path / 'product-data'], gateway_ip='test')) as client:
        url = f'/api/devices/{DEVICE}/configuration'
        fingerprint = client.get(url).json()['fingerprint']
        assert client.put(url, json={'fingerprint': fingerprint, 'parameters': {ENABLE: '1', LIMIT: '7'}}).status_code == 200
        response = client.post(url + '/read', json={'fingerprint': client.get(url).json()['fingerprint']})
        assert response.status_code == 200, response.text  # the device shows ENABLE 1 and LIMIT -2
        assert any('Konfigurationsentwurf' in note and 'offen' in note for note in response.json()['object_changes'])
        assert response.json()['dropped_plans'] == []
        assert client.get(url).json()['proposals'] == {LIMIT: '7'}


def test_a_group_address_the_device_only_holds_as_a_placeholder_keeps_the_name_and_type_of_the_user():
    """sync_links_from_device creates "Unbenannt x/y/z" for a group address the project does not know."""
    store = link_draft()
    assert store.rebase(device_reports(RAW, O2, O4)) == []
    (plan,) = store.plans()
    assert [change['kind'] for change in plan['changes']] == ['create_group_address']
    address = store.model.group_addresses['1/0/10']
    assert address.name == 'Neu' and address.dpt.startswith('1.')  # the project itself still holds the placeholder
    assert store.rebase(device_reports(RAW, O2, O4)) == [] and len(store.plans()) == 1  # and the draft survives again


def test_a_dropped_function_draft_names_the_function():
    from knxplain.projects.draft import DraftStore
    from knxplain.projects.functions import plan_function
    store = DraftStore(ProjectModel(copy.deepcopy(RAW)))
    store.add(plan_function(store.model, template_id='switch', name='Küchenlicht', room_id='R-1', bindings={'switch': [O2, O4]}))
    smaller = copy.deepcopy(RAW)
    del smaller['communication_objects'][O4]
    smaller['devices'][DEVICE]['communication_object_ids'].remove(O4)
    store.rebase(ProjectModel(smaller))
    assert 'Funktionsentwurf Küchenlicht verworfen: passt nicht mehr zum Gerätestand.' in store.take_notes()


def test_a_function_draft_whose_first_device_is_programmed_keeps_the_function_and_the_open_link():
    """Job dbbf8c1a: the motion detector held 1/0/10 after its job; the function and the actuator link were dropped."""
    from knxplain.projects.draft import DraftStore
    from knxplain.projects.functions import plan_function
    store = DraftStore(ProjectModel(copy.deepcopy(RAW)))
    store.add(plan_function(store.model, template_id='switch', name='Küchenlicht', room_id='R-1', bindings={'switch': [O2, O4]}))
    (before,) = store.plans()
    address = before['function']['roles']['switch']['address']
    assert store.rebase(device_reports(RAW, O2, address=address)) == []
    (plan,) = store.plans()
    assert plan['id'] == before['id'] and plan['function'] == before['function']
    kinds = [(c['kind'], c.get('object_id')) for c in plan['changes']]
    assert ('link_object', O4) in kinds and ('link_object', O2) not in kinds and ('add_function_unit', None) in kinds
    assert any('Küchenlicht' in note and 'offen' in note for note in store.take_notes())
    assert store.model.group_addresses[address].name != f'Unbenannt {address}'


def test_only_the_parameter_that_no_longer_validates_leaves_the_draft_and_the_note_names_it(setup, tmp_path):
    draft, propose, read = setup
    propose({LIMIT: '7', ENABLE: '1'})
    product = tmp_path / 'product-data' / 'read.knxprod'
    with zipfile.ZipFile(product) as archive:
        xml = archive.read(f'M-0001/{A}.xml')
    narrowed = xml.replace(b'maxInclusive="10"', b'maxInclusive="5"')  # the new product no longer allows 7
    assert narrowed != xml
    with zipfile.ZipFile(product, 'w') as archive:
        archive.writestr(f'M-0001/{A}.xml', narrowed)
    read(bytes.fromhex('00 00 03 00 aa'))  # ENABLE is off: both values of the draft are still open
    assert draft.rebase() == []
    assert draft.entries()[DEVICE]['parameters'] == {ENABLE: '1'}
    assert any('Verzögerung' in note and '7' in note and 'verworfen' in note for note in draft.take_notes())
