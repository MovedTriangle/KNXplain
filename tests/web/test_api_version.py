"""The project app announces its API version on every answer, and the contract names the same version."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from projects.test_app import NEW_FUNCTION, client  # noqa: F401  (fixture)

from knxplain.web.app import API_VERSION

CONTRACT = Path(__file__).resolve().parents[2] / "src/knxplain/web/static/api-contract.json"
HEADER = "X-Knxplain-Api"


def test_the_contract_names_the_version_of_the_server() -> None:
    assert json.loads(CONTRACT.read_text(encoding="utf-8"))["version"] == API_VERSION


@pytest.mark.parametrize(("method", "path", "body", "status"), [
    ("get", "/api/status", None, 200),
    ("get", "/api/does-not-exist", None, 404),
    ("post", "/api/links/preview", {}, 422),
    ("post", "/api/draft/functions", {**NEW_FUNCTION, "preview_token": "0" * 64}, 409),
    ("get", "/style.css", None, 200),
], ids=["success", "unknown_path", "validation_error", "conflict", "static_file"])
def test_every_kind_of_answer_carries_the_version(client: TestClient, method, path, body, status) -> None:
    response = client.post(path, json=body) if method == "post" else client.get(path)
    assert response.status_code == status and response.headers[HEADER] == str(API_VERSION)
