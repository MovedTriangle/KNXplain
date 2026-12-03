"""Permanent project identity and strict current-format loading."""
import copy
import json
from conftest import RAW
from device_fixtures import key
from fastapi.testclient import TestClient
import pytest
from knxplain.configuration.service import ConfigurationDraft
from knxplain.devices.discovery import DiscoveryService
from knxplain.devices.scan import ScanService
from knxplain.projects.draft import DraftStore
from knxplain.web.app import create_app
from knxplain.projects.format import read_project
from knxplain.projects.storage import ProjectStore


def test_native_identity_references_survive_roundtrip_and_addresses_are_not_api_keys(tmp_path):
    store = ProjectStore.create(tmp_path / 'project.json', copy.deepcopy(RAW), 'Identity contract')
    data = read_project(store.path)
    first,second = key('1.1.1'),key('1.1.2')
    assert set(data['devices']) == {first,second}
    assert data['communication_objects'][first+'/O-1']['device_id'] == first
    assert data['locations']['Haus']['spaces']['EG']['spaces']['Küche']['devices'] == [first,second]
    with TestClient(create_app(store=store)) as client:
        assert client.get('/api/devices/'+first).json()['address'] == '1.1.1'
        assert client.get('/api/devices/1.1.1').status_code == 404
        assert client.get('/api/devices/1.1.1/configuration').status_code == 422


@pytest.mark.parametrize('data, load', [
    pytest.param({'plans':[]}, lambda model, p: DraftStore(model,p), id='draft'),
    pytest.param({'format':'knxplain-configuration-draft','version':1,'devices':{}},
                 lambda model, p: ConfigurationDraft(lambda:model,[],p), id='configuration'),
    pytest.param({'devices':[],'line':'1.1'}, lambda model, p: DiscoveryService(model,path=p), id='discovery'),
    pytest.param({'rows':[],'finished':None}, lambda model, p: ScanService(model,p), id='scan'),
])
def test_unsupported_sidecars_are_rejected_without_rewriting_them(tmp_path, model, data, load):
    path=tmp_path/'sidecar.json';path.write_text(json.dumps(data))
    before=path.read_bytes()
    with pytest.raises(ValueError, match='nicht unterstützt'):
        load(model, path)
    assert path.read_bytes()==before
