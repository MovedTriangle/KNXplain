from fixture_data import current_archive_path
from device_fixtures import reading_device
from fixture_data import fixture_path
import base64
import copy
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import zipfile
from xml.etree import ElementTree as E

import pytest

from knxplain.products.application import Application
from knxplain.configuration.service import ConfigurationDraft, ConfigurationError
from knxplain.configuration.archive import verify_archive
from knxplain.configuration.image import build_image, verify_image, digest
from knxplain.configuration.reader import save_reading
from knxplain.projects.model import ProjectModel
from cross_cutting.test_configuration import A, project_raw
from cross_cutting.test_parameter_memory import fixture


def case(tmp_path, *, mask='ffffffffff'):
    path, app, snapshot = fixture(tmp_path)
    raw = bytes.fromhex('00fffe00aa')  # ENABLE 0: P2 is inactive, so the inactive policy decides its bytes (ETS6)
    snapshot['segments'][0].update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())
    app.program.set('PreEts4Style', 'true')
    app.program.set('MinEtsVersion','5.0')
    app.program.find('.//Parameter[@Id="P2"]').set('Access', 'None')
    code = app.program.find('.//Code/AbsoluteSegment')
    E.SubElement(code, 'Data').text = base64.b64encode(bytes.fromhex('00123400aa')).decode()
    E.SubElement(code, 'Mask').text = base64.b64encode(bytes.fromhex(mask)).decode()
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('M-0001/' + A + '.xml', E.tostring(app.program))
    snapshot['source_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    app = Application.load(path, A)
    project = copy.deepcopy(app.program)
    E.SubElement(project.find('Static'), 'Options', DownloadInvisibleParameters='Background')
    return path, app, snapshot, E.tostring(project)


def build(app, snapshot, source=None):
    return build_image(app, snapshot, {}, address='1.1.1', product_sha256=snapshot['source_sha256'],
                       project_application_xml=source)


def test_project_background_changes_actual_candidate_bits_and_preserves_inputs(tmp_path):
    _, app, snapshot, source = case(tmp_path)
    original, program = copy.deepcopy(snapshot), E.tostring(app.program)
    baseline = build(app, snapshot)
    corrected = build(app, snapshot, source)
    assert baseline['segments'][0]['data_hex'] == '00fffe00aa'
    assert corrected['segments'][0]['data_hex'] == '00123400aa'
    assert corrected['project_download_policy']['options'] == {'DownloadInvisibleParameters': 'Background'}
    assert corrected['project_download_policy']['applied_to_candidate'] is True
    assert corrected['legacy_parameter_image']['applied_to_download'] is True
    assert corrected['checks']['project_parameter_policy_complete'] is True
    assert corrected['checks']['unrequested_bits_preserved'] is False
    assert len(corrected['changes']) == 2
    assert 'project_parameter_policy_derived_effects_unverified' in {r['code'] for r in corrected['blockers']}
    assert snapshot == original and E.tostring(app.program) == program
    assert corrected['source_snapshot'] == snapshot and not corrected['written']
    assert verify_image(app, corrected, address='1.1.1', product_sha256=snapshot['source_sha256']) == corrected['checks']


def test_unknown_background_mask_blocks_all_policy_changes_instead_of_guessing(tmp_path):
    _, app, snapshot, source = case(tmp_path, mask='ffff00ffff')
    corrected = build(app, snapshot, source)
    assert corrected['segments'][0]['data_hex'] == snapshot['segments'][0]['data_hex']
    assert corrected['project_download_policy']['applied_to_candidate'] is False
    assert 'project_parameter_policy_preparation_unresolved' in {r['code'] for r in corrected['blockers']}
    assert not corrected['checks']['project_parameter_policy_complete']


@pytest.mark.parametrize('mutate,message', [
    pytest.param(lambda project: project.set('Id', 'M-0002_A-0001-10-AAAA'), 'Applikationsfamilie der Projektregel', id='family'),
    pytest.param(lambda project: project.set('ApplicationVersion', '17'), 'Identität der Projektregel weicht ab: ApplicationVersion', id='version'),
    pytest.param(lambda project: E.SubElement(project.find('Static'), 'Options'), 'genau ein ausdrückliches Options-Element', id='ambiguous'),
    pytest.param(lambda project: project.find('.//Options').set('DownloadInvisibleParameters', 'Guess'),
                 'ausdrücklich unterstützte Parameterregeln', id='unknown_policy'),
    pytest.param(lambda project: project.find('Static').remove(project.find('.//Options')),
                 'genau ein ausdrückliches Options-Element', id='missing_options'),
])
def test_invalid_or_unbound_project_context_rejected(tmp_path, mutate, message):
    _, app, snapshot, source = case(tmp_path)
    project = E.fromstring(source)
    mutate(project)
    with pytest.raises(ValueError, match=message): build(app, snapshot, E.tostring(project))


def rehash(image):
    image['sha256'] = digest({k: v for k, v in image.items() if k != 'sha256'})


@pytest.mark.parametrize('mutate', [
    pytest.param(lambda corrected, source: corrected.update(
        project_application_xml_base64=base64.b64encode(source.replace(b'Background', b'DefaultValue')).decode()), id='context'),
    pytest.param(lambda corrected, source: corrected['segments'][0].update(data_hex='00fffe00aa'), id='bytes'),
    pytest.param(lambda corrected, source: corrected['project_download_policy'].update(applied_to_candidate=False), id='policy_flag'),
])
def test_verification_rederives_project_policy_even_after_rehash(tmp_path, mutate):
    _, app, snapshot, source = case(tmp_path)
    corrected = build(app, snapshot, source)
    mutate(corrected, source)
    rehash(corrected)
    with pytest.raises(ValueError, match='Offline'):
        verify_image(app, corrected, address='1.1.1', product_sha256=snapshot['source_sha256'])


def test_regular_draft_and_portable_archive_carry_project_context_and_detect_source_change(tmp_path):
    path, app, snapshot, source = case(tmp_path)
    readings = tmp_path / 'readings'
    save_reading(readings, snapshot, app, device=reading_device(snapshot))
    state = {'xml': source}
    draft = ConfigurationDraft(lambda: ProjectModel(project_raw()), [path.parent], profiles_directory=readings,
                               project_application_source=lambda _: state['xml'])
    fingerprint = draft.describe('2917dbd20f7b5633ba519ca8077600e1')['fingerprint']
    corrected = draft.offline_image('2917dbd20f7b5633ba519ca8077600e1', {}, fingerprint)
    assert corrected['segments'][0]['data_hex'] == '00123400aa'
    archive = draft.offline_archive('2917dbd20f7b5633ba519ca8077600e1', {}, fingerprint)
    assert not verify_archive(archive)['download_ready']
    with zipfile.ZipFile(io.BytesIO(archive)) as packaged:
        assert packaged.read('product.knxprod') == path.read_bytes()
        assert json.loads(packaged.read('offline-image.json'))['project_application_xml_base64'] == base64.b64encode(source).decode()
    state['xml'] = source.replace(b'Background', b'DefaultValue')
    with pytest.raises(ConfigurationError): draft.offline_image('2917dbd20f7b5633ba519ca8077600e1', {}, fingerprint)


@pytest.mark.e2e
def test_real_archived_source_is_honored_but_unresolved_native_preparation_stays_blocked(tmp_path):
    original = current_archive_path('1.1.7')
    before = hashlib.sha256(original.read_bytes()).hexdigest()
    output = tmp_path / 'corrected.zip'
    command = [sys.executable, 'scripts/offline/prepare_project_policy_image.py', str(original),
               str(fixture_path('samples/home.knxproj')), '--output', str(output)]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report['project_download_policy']['options']['DownloadInvisibleParameters'] == 'Background'
    assert report['project_download_policy']['source_application'].endswith('2560')
    assert report['project_download_policy']['target_application'].endswith('47E1')
    assert report['project_download_policy']['applied_to_candidate'] is False
    assert report['policy_blocker_counts']
    assert not verify_archive(output.read_bytes())['download_ready']
    assert hashlib.sha256(original.read_bytes()).hexdigest() == before
    preserved = output.read_bytes()
    assert subprocess.run(command, capture_output=True).returncode != 0
    assert output.read_bytes() == preserved


def test_regular_api_passes_explicit_project_context_into_preparation(tmp_path):
    from fastapi.testclient import TestClient
    from knxplain.web.app import create_app
    path, app, snapshot, source = case(tmp_path)
    readings = tmp_path / 'readings'
    save_reading(readings, snapshot, app, device=reading_device(snapshot))
    web = create_app(model=ProjectModel(project_raw()), products=[path.parent], profiles_directory=readings,
                     project_application_source=lambda _: source)
    with TestClient(web) as client:
        current = client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()
        response = client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/offline-image',
            json={'fingerprint': current['fingerprint'], 'parameters': {}})
    assert response.status_code == 200, response.text
    assert response.json()['segments'][0]['data_hex'] == '00123400aa'


def test_draft_rejects_policy_from_another_project_application_even_in_same_family(tmp_path):
    path, app, snapshot, source = case(tmp_path)
    readings = tmp_path / 'readings'
    save_reading(readings, snapshot, app, device=reading_device(snapshot))
    changed = E.fromstring(source)
    changed.set('Id', A[:-4] + 'BBBB')
    draft = ConfigurationDraft(lambda: ProjectModel(project_raw()), [path.parent], profiles_directory=readings,
        project_application_source=lambda _: E.tostring(changed))
    with pytest.raises(ConfigurationError, match='gewählten Projektgerät'):
        draft.offline_image('2917dbd20f7b5633ba519ca8077600e1', {}, draft.describe('2917dbd20f7b5633ba519ca8077600e1')['fingerprint'])
