"""Every other path to a table rebuild or a write keeps the security mode rules of the draft image.

Pinned captures: 1.1.19 (IsSecureEnabled) and 1.1.7 (not secure-capable).
"""
from fixture_data import current_archive
import asyncio
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fixture_data import current_project

from device_fixtures import key as device_key, reading_device
from knxplain.configuration.reader import save_reading
from knxplain.devices.profile import DeviceProfile
from knxplain.downloads.partial import PartialExecution
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

SECURE, PLAIN = '1.1.19', '1.1.7'
ROOT = Path(__file__).resolve().parents[2]


def archive(address):
    return current_archive(address)


async def timeout(self, payload):
    raise asyncio.TimeoutError('no answer')


async def garbage(self, payload):
    return object()


@pytest.mark.parametrize('broken,reason', [(timeout, 'TimeoutError'), (garbage, 'AttributeError')],
                         ids=['no answer', 'garbage answer'])
def test_a_failing_security_query_of_any_kind_is_stored_as_unknown(monkeypatch, broken, reason):
    from knxplain.programming.job import context_for
    from knxplain.programming.offline import OfflineProgrammingBackend
    from knxplain.simulation.system_b_reading import SystemBReading
    monkeypatch.setattr(SystemBReading, 'security_mode', broken)
    context = context_for(archive(SECURE), {}, '', simulated=True)
    snapshot = asyncio.run(OfflineProgrammingBackend(context).acquire(context))
    record = snapshot['security_mode']
    assert snapshot['complete'] and record['state'] == 'unknown' and record['return_code'] is None
    assert record['reason'].startswith(reason)


def secure_project(tmp_path):
    """The 1.1.19 capture in the house project, with the first group address of the project marked data secure."""
    raw = archive(SECURE)
    profile = DeviceProfile.from_archive(raw)
    (tmp_path / 'product-data').mkdir()
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        (tmp_path / 'product-data' / 'device.knxprod').write_bytes(outer.read('product.knxprod'))
    project = current_project()
    group = sorted(project['group_addresses'])[0]
    project['group_addresses'][group]['data_secure'] = True
    store = ProjectStore.create(tmp_path / 'project.json', project, 'Secure test')
    save_reading(tmp_path / 'device-profiles', profile.snapshot, profile.application, device=reading_device(profile.snapshot))
    return store, group


def test_the_programming_path_refuses_a_table_configuration_with_a_data_secure_link(tmp_path, monkeypatch):
    import knxplain.programming.service as service
    store, group = secure_project(tmp_path)
    original = service.context_for

    class WithTables:
        def __init__(self, context):
            self.context = context

        def __getattr__(self, name):
            return getattr(self.context, name)

        def candidate(self):
            return {**self.context.candidate(), 'table_configuration': {'links': [[1, group]], 'flags': {}}}
    monkeypatch.setattr(service, 'context_for', lambda *a, **k: WithTables(original(*a, **k)))
    server = create_app(store=store, products=[tmp_path], draft_path=tmp_path / 'draft.json',
                        configuration_path=tmp_path / 'configuration-draft.json')
    with TestClient(server) as client:
        data = client.get(f'/api/devices/{device_key(SECURE)}/configuration').json()
        response = client.post(f'/api/devices/{device_key(SECURE)}/programming/preview', json={
            'fingerprint': data['fingerprint'], 'parameters': {}, 'mode': 'simulation', 'download_mode': 'full'})
    assert response.status_code == 422 and group in response.text and 'KNX Data Secure' in response.text


def test_the_build_image_cli_refuses_a_data_secure_link_when_a_project_is_given(tmp_path):
    store, group = secure_project(tmp_path)
    image = json.loads(zipfile.ZipFile(io.BytesIO(archive(SECURE))).read('offline-image.json'))
    source = tmp_path / 'reading.json'
    source.write_text(json.dumps(image['source_snapshot']))
    tables = tmp_path / 'tables.json'
    tables.write_text(json.dumps({'links': [[1, group]], 'flags': {}}))
    command = [sys.executable, '-m', 'knxplain.configuration.cli.build_image', str(source), '--product',
               str(tmp_path / 'product-data' / 'device.knxprod'), '--device', SECURE, '--table-configuration', str(tables),
               '--project', str(store.path), '--output', str(tmp_path / 'out.json')]
    result = subprocess.run(command, capture_output=True, text=True, cwd=ROOT, env={'PYTHONPATH': str(ROOT / 'src')})
    assert result.returncode != 0 and group in result.stderr and 'KNX Data Secure' in result.stderr
    assert not (tmp_path / 'out.json').exists()
