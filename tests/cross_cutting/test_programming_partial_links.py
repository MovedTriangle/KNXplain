"""A saved link draft reaches the table rebuild of a simulated group mode job through the Programming service."""
import json

import pytest
from device_fixtures import key as device_key
from fastapi.testclient import TestClient
from programming.test_programming import finished
from programming.test_programming_system_b import setup

pytestmark = pytest.mark.e2e

ADDRESS = '1.1.7'
NEW_GROUP_ADDRESS = '3/7/200'
OBJECT_ID = device_key(ADDRESS) + '/O-15_R-355'


def write_link_draft(path):
    """One plan: create a group address nobody uses and link object 15 (no link in the project or the capture) to it."""
    changes = [{'kind': 'create_group_address', 'address': NEW_GROUP_ADDRESS, 'name': 'Neue freie Adresse', 'dpt': None,
                'reservation_override': None},
               {'kind': 'link_object', 'object_id': OBJECT_ID, 'address': NEW_GROUP_ADDRESS}]
    plan = {'id': 'draft001', 'created': '2026-11-15T00:00:00+00:00', 'sender': OBJECT_ID, 'receiver': OBJECT_ID,
            'address': NEW_GROUP_ADDRESS, 'warnings': [], 'descriptions': [], 'changes': changes}
    path.write_text(json.dumps({'format': 'knxplain-link-draft', 'version': 2, 'plans': [plan]}))


def test_group_mode_job_applies_link_draft(tmp_path):
    write_link_draft(tmp_path / 'draft.json')
    server, store = setup(tmp_path, ADDRESS)
    device_id = device_key(ADDRESS)
    with TestClient(server) as client:
        data = client.get(f'/api/devices/{device_id}/configuration').json()
        response = client.post(f'/api/devices/{device_id}/programming/preview', json={
            'fingerprint': data['fingerprint'], 'parameters': {}, 'mode': 'simulation', 'download_mode': 'grp'})
        assert response.status_code == 200, response.text
        preview = response.json()
        assert preview['download_mode'] == 'grp'
        response = client.post(f'/api/devices/{device_id}/programming/execute', json={
            'review_token': preview['review_token'], 'approval_digest': preview['approval_digest'], 'confirmed': True})
        assert response.status_code == 202, response.text
        report = finished(client, response.json()['job_id'])
        assert report['status'] == 'simulation_completed', report
        assert report['success'] and report['download_mode'] == 'grp'
        folder = server.state.programming.folder(report['job_id'])
        before = json.loads((folder / 'before.json').read_text())
        after = json.loads((folder / 'after.json').read_text())
    assert [15, NEW_GROUP_ADDRESS] not in before['tables']['links']
    assert [15, NEW_GROUP_ADDRESS] in after['tables']['links']
    assert before['segments'] == after['segments']
