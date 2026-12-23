"""Every answer of the project app carries the API version, and the contract names the same version."""
import pytest
from fastapi.testclient import TestClient

from knxplain.projects.model import ProjectModel
from knxplain.web.app import API_VERSION, create_app
from projects import storage_data
from web.contract import CONTRACT


@pytest.fixture
def client():
    return TestClient(create_app(ProjectModel(storage_data.house()), bus=False))


def test_the_contract_names_the_version_of_the_server():
    assert CONTRACT['version'] == API_VERSION


@pytest.mark.parametrize('method, path, status', [
    ('GET', '/api/status', 200),
    ('GET', '/api/does-not-exist', 404),
    ('POST', '/api/links/preview', 422),
    ('DELETE', '/api/spaces/R-1', 409),
    ('GET', '/style.css', 200),
], ids=['success', 'unknown path', 'validation error', 'conflict', 'static file'])
def test_every_kind_of_answer_carries_the_version(client, method, path, status):
    response = client.request(method, path)

    assert response.status_code == status
    assert response.headers['X-Knxplain-Api'] == str(API_VERSION)
