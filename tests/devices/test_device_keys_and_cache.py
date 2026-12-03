"""Address-independent identity and persistent profiles, using only local copies."""
from fixture_data import current_archive, current_project
import copy
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from knxplain.web.app import create_app
from knxplain.configuration.reader import save_reading
from knxplain.devices.keys import with_device_keys
from knxplain.devices.profile import DeviceProfile
from knxplain.devices.profile_store import DeviceProfileStore
from knxplain.i18n import using_language
from knxplain.projects.format import read_project, encode_project
from knxplain.projects.storage import ProjectStore


def setup(tmp_path):
    raw = current_archive('1.1.7')
    joined = DeviceProfile.from_archive(raw)
    store = ProjectStore.create(tmp_path / 'project.json', current_project(), 'Identity test')
    device = store.data['devices']['929a318b0985597bb2521292262c1dee']
    reading = tmp_path / 'device-profiles' / (device['profile_name'] + '.json')
    save_reading(reading.parent, joined.snapshot, joined.application, device=device)
    cache = DeviceProfileStore(tmp_path / 'device-profiles')
    return joined, store, reading, cache


def load(joined, store, reading, cache):
    return cache.load(joined.application, address='1.1.7',
        product_sha256=joined.product_sha256, device=store.data['devices']['929a318b0985597bb2521292262c1dee'])


def test_profile_is_readable_and_does_not_rebuild_unchanged_input(tmp_path, monkeypatch):
    joined, store, reading, cache = setup(tmp_path)
    decoded, profile = load(joined, store, reading, cache)
    filename = cache.path(store.data['devices']['929a318b0985597bb2521292262c1dee'])
    assert filename.is_file() and filename.name.startswith('schneider_electric_industries_sas_mtn6185_60xx_')
    assert '1.1.7' not in filename.name
    original = filename.read_bytes()
    def forbidden(*args, **kwargs):
        raise AssertionError('Unchanged profile rebuilt')
    monkeypatch.setattr('knxplain.devices.profile_store.DeviceProfile', forbidden)
    assert load(joined, store, reading, cache) == (decoded, profile)
    assert filename.read_bytes() == original


def test_profile_cache_does_not_reuse_translated_reasons_across_languages(tmp_path):
    joined, store, reading, cache = setup(tmp_path)
    german, _ = load(joined, store, reading, cache)
    with using_language('en'):
        english, _ = load(joined, store, reading, cache)
    assert english['parameters'] != german['parameters']
    assert load(joined, store, reading, cache)[0] == german


def test_duplicate_names_get_distinct_ids_and_names_are_not_identity(tmp_path):
    device = {'name': 'Wohnzimmer', 'manufacturer_name': 'MDT', 'hardware_name': 'Aktor'}
    raw, _ = with_device_keys({'devices': {'2917dbd20f7b5633ba519ca8077600e1': {**device, 'device_id': '2917dbd20f7b5633ba519ca8077600e1', 'individual_address':'1.1.1'}, 'd956304dff2b56398d1da7d0929d43d1': {**device, 'device_id':'d956304dff2b56398d1da7d0929d43d1', 'individual_address':'1.1.2'}}})
    a, b = raw['devices'].values()
    assert a['device_id'] != b['device_id'] and a['profile_name'] != b['profile_name']
    a['name'] = 'Keller'
    a['manufacturer_name'] = 'Neuer Anzeigename'
    same, changed = with_device_keys(raw)
    assert not changed and same['devices']['2917dbd20f7b5633ba519ca8077600e1']['device_id'] == a['device_id']
    assert same['devices']['2917dbd20f7b5633ba519ca8077600e1']['profile_name'] == a['profile_name']
    b['device_id'] = a['device_id']
    with pytest.raises(ValueError):
        with_device_keys(raw)


def test_address_move_keeps_identity_and_cannot_rebind_historical_reading(tmp_path):
    joined, store, reading, cache = setup(tmp_path)
    _, before = load(joined, store, reading, cache)
    device = copy.deepcopy(store.data['devices']['929a318b0985597bb2521292262c1dee'])
    filename = cache.path(device)
    device['individual_address'] = '1.1.200'
    # Same stable filename regardless of KNX routing address or human label.
    assert cache.path(device) == filename
    with pytest.raises(ValueError):
        cache.load(joined.application, address='1.1.200', product_sha256=joined.product_sha256, device=device)
    assert json.loads(filename.read_text())['derived']['profile']['address'] == before['address'] == '1.1.7'
    # Source history remains byte-for-byte unchanged; no fake capture is created.
    assert json.loads(reading.read_text())['reading']['snapshot']['address'] == '1.1.7'


def test_cache_refreshes_after_a_new_capture_and_keeps_the_previous_one_in_the_history(tmp_path):
    joined, store, reading, cache = setup(tmp_path)
    device = store.data['devices']['929a318b0985597bb2521292262c1dee']
    _, before = load(joined, store, reading, cache)
    previous = json.loads(reading.read_text())['derived']['source']['reading_sha256']
    changed = copy.deepcopy(joined.snapshot)
    changed['finished'] = '2030-01-01T00:00:00+00:00'
    save_reading(reading.parent, changed, joined.application, device=device)
    assert 'derived' not in json.loads(reading.read_text())
    after = load(joined, store, reading, cache)[1]
    assert after['device_id'] == before['device_id']
    assert json.loads(reading.read_text())['derived']['source']['reading_sha256'] != previous
    assert list((tmp_path / 'device-readings' / 'history').glob('*-previous-*.json'))


def test_loading_with_a_wrong_product_sha256_is_rejected(tmp_path):
    joined, store, reading, cache = setup(tmp_path)
    device = store.data['devices']['929a318b0985597bb2521292262c1dee']
    load(joined, store, reading, cache)
    with pytest.raises(ValueError):
        cache.load(joined.application, address='1.1.7', product_sha256='0' * 64, device=device)


def test_a_corrupt_reading_file_is_reported_and_the_history_stays(tmp_path):
    joined, store, reading, cache = setup(tmp_path)
    load(joined, store, reading, cache)
    # The reading is the only source of the device state. A broken file is reported, never silently replaced.
    reading.write_text('{broken')
    with pytest.raises(ValueError, match='beschädigt'):
        load(joined, store, reading, cache)
    assert list((tmp_path / 'device-readings' / 'history').glob('*.json'))


def test_ids_survive_storage_roundtrip(tmp_path):
    _, store, _, _ = setup(tmp_path)
    assert ProjectStore.open(store.path).data == store.data

@pytest.mark.integration



def test_api_exposes_the_same_persisted_device_id(tmp_path):
    joined, store, _, _ = setup(tmp_path)
    raw = current_archive('1.1.7')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        (store.product_data_folder / 'device.knxprod').write_bytes(archive.read('product.knxprod'))
    app = create_app(store=store, products=[tmp_path], configuration_path=tmp_path / 'configuration-draft.json')
    with TestClient(app) as client:
        a = client.get('/api/devices/929a318b0985597bb2521292262c1dee/configuration').json()
        b = client.get('/api/devices/929a318b0985597bb2521292262c1dee/configuration').json()
        assert a['device_id'] == b['device_id'] == a['device_profile']['device_id']
        assert a['profile_name'] == a['device_profile']['profile_name']
        stored = json.loads((tmp_path / 'device-profiles' / (a['profile_name'] + '.json')).read_text())
        assert stored['device_id'] == a['device_id'] and 'derived' in stored and stored['device']['application']
        assert not a['device_profile']['write_authorized']


def test_verified_local_address_transition_preserves_the_stable_key(tmp_path):
    import asyncio
    from projects.test_address_commissioning import setup as address_setup
    from knxplain.commissioning.project_update import project_plan, readdress_project
    from knxplain.commissioning.serial import AddressJob
    from knxplain.commissioning.adapter.virtual import VirtualAddressAdapter
    store, _, _, _ = address_setup(tmp_path)
    before = copy.deepcopy(store.data['devices']['2917dbd20f7b5633ba519ca8077600e1'])
    plan = project_plan(store.data, '2917dbd20f7b5633ba519ca8077600e1', '1.1.50', '127.0.0.1', '0.0.240')
    report = asyncio.run(AddressJob(plan, VirtualAddressAdapter(plan), lambda r: None).run(plan.digest))
    moved, _ = readdress_project(store.data, report, simulated=True)
    store.save('test_local_address_transition', ['Synthetic project copy only'], data=moved)
    device = ProjectStore.open(store.path).data['devices']['2917dbd20f7b5633ba519ca8077600e1']
    assert device['device_id'] == before['device_id']
    assert device['profile_name'] == before['profile_name']
    assert device['individual_address'] == '1.1.50'
    # There is no rewriting of the old capture to pretend a fresh acquisition.
    assert json.loads((tmp_path / 'device-profiles' / (device['profile_name'] + '.json')).read_text())['reading']['snapshot']['address'] == '1.1.1'
    assert not (tmp_path / 'device-profiles/1.1.50.json').exists()


def test_decoder_revision_invalidates_the_cache(tmp_path, monkeypatch):
    joined, store, reading, cache = setup(tmp_path)
    decoded, _ = load(joined, store, reading, cache)
    import knxplain.devices.profile_store as module
    import knxplain.configuration.decoding as decoder
    revision = decoded['decoder_version'] + 1
    monkeypatch.setattr(module, 'DECODER_VERSION', revision)
    monkeypatch.setattr(decoder, 'DECODER_VERSION', revision)
    refreshed, _ = load(joined, store, reading, cache)
    assert refreshed['decoder_version'] == revision


def test_a_profile_name_cannot_escape_the_profile_folder(tmp_path):
    joined, store, reading, cache = setup(tmp_path)
    device = copy.deepcopy(store.data['devices']['929a318b0985597bb2521292262c1dee'])
    device['profile_name'] = '../escape_' + device['device_id']
    with pytest.raises(ValueError):
        cache.path(device)
