"""The facts of a device live in its profile. The project file carries only the project's own view."""
import copy
import json

import pytest
from conftest import RAW

from knxplain.devices.facts import FACT_KEYS, facts_of
from knxplain.devices.profile_store import DeviceProfileStore
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore

DEVICE = '2917dbd20f7b5633ba519ca8077600e1'


def create(tmp_path):
    return ProjectStore.create(tmp_path / 'project.json', copy.deepcopy(RAW), 'Facts')


def profile_file(tmp_path, store):
    return tmp_path / 'device-profiles' / (store.data['devices'][DEVICE]['profile_name'] + '.json')


def test_project_file_has_no_facts_and_the_profile_has_them(tmp_path):
    store = create(tmp_path)
    document = json.loads((tmp_path / 'project.json').read_text())
    assert not {'manufacturer', 'hardware', 'order_number'} & set(document['devices'][DEVICE])
    profile = json.loads(profile_file(tmp_path, store).read_text())
    assert profile['device']['manufacturer_name'] == 'Acme' and profile['device']['hardware_name'] == RAW['devices'][DEVICE]['hardware_name']
    assert 'reading' not in profile and profile['device_id'] == DEVICE
    assert ProjectStore.open(tmp_path / 'project.json').data['devices'] == store.data['devices']


def test_changed_facts_go_to_the_profile_and_keep_its_reading(tmp_path):
    store = create(tmp_path)
    profiles = DeviceProfileStore(tmp_path / 'device-profiles')
    device = store.data['devices'][DEVICE]
    record = {'format': 'knxplain-device-reading', 'version': 2, 'device_id': DEVICE,
              'profile_name': device['profile_name'], 'snapshot': {'address': '1.1.1'}}
    profiles.write_reading(device, record)
    changed = copy.deepcopy(store.data)
    changed['devices'][DEVICE]['knx_serial_number'] = '000112345678'
    changed['devices'][DEVICE]['knx_identity'] = {'serial_number': '000112345678', 'mask': '0x0705'}
    store.save('test', ['serial number'], changed)
    stored = json.loads(profile_file(tmp_path, store).read_text())
    assert stored['device']['knx_serial_number'] == '000112345678' and stored['reading'] == record
    assert 'knx_serial_number' not in json.loads((tmp_path / 'project.json').read_text())['devices'][DEVICE]
    assert ProjectStore.open(tmp_path / 'project.json').data['devices'][DEVICE]['knx_serial_number'] == '000112345678'


def test_a_new_reading_keeps_the_facts(tmp_path):
    store = create(tmp_path)
    profiles = DeviceProfileStore(tmp_path / 'device-profiles')
    device = store.data['devices'][DEVICE]
    record = {'format': 'knxplain-device-reading', 'version': 2, 'device_id': DEVICE,
              'profile_name': device['profile_name'], 'snapshot': {'address': '1.1.1'}}
    profiles.write_reading({'device_id': DEVICE, 'profile_name': device['profile_name']}, record)
    assert profiles.facts(device) == facts_of(device)
    assert set(profiles.facts(device)) <= set(FACT_KEYS)


def test_unchanged_facts_are_not_rewritten(tmp_path):
    store = create(tmp_path)
    path = profile_file(tmp_path, store)
    before = path.stat().st_mtime_ns
    store.save('test', ['no change'])
    assert path.stat().st_mtime_ns == before


@pytest.fixture
def opened_without_a_profile(tmp_path):
    store = create(tmp_path)
    profile_file(tmp_path, store).unlink()
    return store, ProjectStore.open(tmp_path / 'project.json')


def test_a_device_without_its_profile_is_marked_missing_when_the_project_opens(opened_without_a_profile):
    _, opened = opened_without_a_profile
    assert opened.data['devices'][DEVICE]['profile_problem']['status'] == 'missing'


def test_the_device_summary_reports_the_missing_profile(opened_without_a_profile):
    _, opened = opened_without_a_profile
    assert ProjectModel(opened.data).device_summaries()[0]['profile_problem']['status'] == 'missing'


def test_other_devices_have_no_profile_problem_when_one_profile_is_missing(opened_without_a_profile):
    _, opened = opened_without_a_profile
    other = next(d for k, d in opened.data['devices'].items() if k != DEVICE)
    assert 'profile_problem' not in other


def test_saving_does_not_recreate_a_missing_profile_or_store_the_placeholder(tmp_path, opened_without_a_profile):
    store, opened = opened_without_a_profile
    opened.save('test', ['rename'], {**opened.data, 'info': {**opened.data['info'], 'name': 'Neu'}})
    assert not profile_file(tmp_path, store).exists()  # placeholders are never stored as facts
    assert 'profile_problem' not in json.dumps(json.loads((tmp_path / 'project.json').read_text()))


def test_a_project_opens_when_the_profile_is_broken_and_the_file_stays(tmp_path):
    store = create(tmp_path)
    path = profile_file(tmp_path, store)
    path.write_text('{broken')
    opened = ProjectStore.open(tmp_path / 'project.json')
    assert opened.data['devices'][DEVICE]['profile_problem']['status'] == 'corrupt'
    opened.save('test', ['edit'], copy.deepcopy(opened.data))
    assert path.read_text() == '{broken'
    assert ProjectModel(opened.data).device_detail(DEVICE)['profile_problem']['detail']


def test_an_incomplete_profile_is_reported(tmp_path):
    store = create(tmp_path)
    device = store.data['devices'][DEVICE]
    DeviceProfileStore(tmp_path / 'device-profiles').path(device).write_bytes(
        DeviceProfileStore(tmp_path / 'device-profiles').render(device, None, facts={'application': 'x'}))
    assert ProjectStore.open(tmp_path / 'project.json').data['devices'][DEVICE]['profile_problem']['status'] == 'incomplete'


def test_an_explicit_write_replaces_a_broken_profile_and_keeps_the_broken_file(tmp_path):
    store = create(tmp_path)
    path = profile_file(tmp_path, store)
    path.write_text('{broken')
    device = store.data['devices'][DEVICE]  # facts of a healthy device, as a new adoption would supply
    DeviceProfileStore(tmp_path / 'device-profiles').write_facts(device)
    assert ProjectStore.open(tmp_path / 'project.json').data['devices'][DEVICE].get('profile_problem') is None
    assert list((tmp_path / 'device-readings' / 'history').glob('*-broken-*.broken'))
