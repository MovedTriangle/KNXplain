"""Minimal source readings keep decoding, provenance and archive checks intact."""
import copy
import io
import json
import zipfile

import pytest

from device_fixtures import key, reading_device, saved_record
from knxplain.configuration.service import ConfigurationDraft
from knxplain.configuration.archive import verify_archive
from knxplain.configuration.reader import save_reading
from knxplain.projects.model import ProjectModel
from knxplain.devices.readings import minimal_reading, reading_bytes
from knxplain.projects.storage import ProjectStore
from cross_cutting.test_configuration import LIMIT, project_raw
from cross_cutting.test_parameter_memory import fixture


def test_new_reading_keeps_capture_and_returns_values_without_storing_catalogue(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    before = copy.deepcopy(snapshot)
    directory = tmp_path / 'device-profiles'
    result = save_reading(directory, snapshot, app, device=reading_device(snapshot))
    assert result['decoded']['values'][LIMIT] == '-2'
    log = list((tmp_path / 'device-readings').rglob('*.json'))
    assert log
    for path in log:
        record = json.loads(path.read_bytes())
        assert 'decoded' not in record and record['snapshot'] == before
        assert record['device_id'] == key('1.1.1')
    profile = json.loads((directory / (reading_device(snapshot)['profile_name'] + '.json')).read_bytes())
    assert profile['reading']['snapshot'] == before and 'decoded' not in profile['reading'] and 'derived' not in profile
    assert snapshot == before


def test_encoding_preserves_source_and_provenance_fields(tmp_path):
    _, _, snapshot = fixture(tmp_path)
    record = saved_record(snapshot)
    record.update(source_snapshot='original.json', identity_binding={'hardware_verified':False},
                  decoded={'redundant_catalogue':'x' * 1_000_000})
    original = copy.deepcopy(record)
    encoded = reading_bytes(record)
    restored = json.loads(encoded)
    assert restored['snapshot'] == snapshot
    assert restored['source_snapshot'] == 'original.json'
    assert restored['identity_binding'] == {'hardware_verified':False}
    assert set(restored) == set(record) - {'decoded'}
    assert record == original and len(encoded) < len(json.dumps(record)) / 100


def test_a_reading_of_format_version_1_is_refused_as_minimal_reading(tmp_path):
    _, _, snapshot = fixture(tmp_path)
    record = saved_record(snapshot)
    with pytest.raises(ValueError, match='Format 2'):
        minimal_reading({**record,'version':1})


def test_profiles_and_offline_archive_use_minimal_reading(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    store = ProjectStore.create(tmp_path / 'project.json', project_raw(), 'Reading storage')
    directory = tmp_path / 'device-profiles'
    save_reading(directory, snapshot, app, device=reading_device(snapshot))
    model = ProjectModel(store.data)
    config = ConfigurationDraft(lambda:model,store.product_directories(),profiles_directory=directory)
    description = config.describe(key('1.1.1'))
    assert description['device_profile'] and description['reading']['complete']
    image = config.offline_image(key('1.1.1'),{LIMIT:'-1'},description['fingerprint'])
    assert image['source_snapshot'] == snapshot
    archive = config.offline_archive(key('1.1.1'),{LIMIT:'-1'},description['fingerprint'])
    assert verify_archive(archive)['checks'] == image['checks']
    with zipfile.ZipFile(io.BytesIO(archive)) as opened:
        reading = json.loads(opened.read('reading.json'))
        assert 'decoded' not in reading and reading['snapshot'] == snapshot


def test_failed_capture_only_extends_history_and_never_replaces_good_reading(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    directory = tmp_path / 'device-profiles'
    device = reading_device(snapshot)
    save_reading(directory,snapshot,app,device=device)
    latest = directory/(device['profile_name']+'.json')
    before = latest.read_bytes()
    failed = copy.deepcopy(snapshot); failed.update(complete=False,error='timeout')
    saved = save_reading(directory,failed,app,device=device,activate=False)
    record = json.loads((tmp_path/'device-readings'/'history'/saved['snapshot']).read_bytes())
    assert record['snapshot'] == failed and 'decoded' not in record
    assert latest.read_bytes() == before
