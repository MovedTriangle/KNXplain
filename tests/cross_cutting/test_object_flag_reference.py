"""Flag projection is read-only and preserves the source project values."""
import copy

from conftest import RAW
from fastapi.testclient import TestClient

from knxplain.web.app import create_app

FLAG_KEYS = {"communication", "read", "write", "transmit", "update", "read_on_init"}


def test_object_and_device_views_expose_all_six_stored_flags(model):
    for entry in model.object_list():
        expected = RAW["communication_objects"][entry["id"]]["flags"]
        assert entry["flags"] == expected
        assert set(entry["flags"]) == FLAG_KEYS
        detail = model.device_detail(entry["device"])
        assert next(obj for obj in detail["objects"] if obj["id"] == entry["id"])["flags"] == expected


def test_returned_flags_cannot_change_source_or_another_response(model):
    original = copy.deepcopy(RAW)
    first = model.object_list()[0]
    first["flags"]["communication"] = not first["flags"]["communication"]
    assert RAW == original
    assert model.object_list()[0]["flags"] == original["communication_objects"][first["id"]]["flags"]


def test_flag_reference_requests_do_not_write_project_or_start_bus(model, tmp_path):
    original = copy.deepcopy(RAW)
    with TestClient(create_app(model, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        objects = client.get("/api/objects").json()
        assert objects and all(set(obj["flags"]) == FLAG_KEYS for obj in objects)
        for device in client.get("/api/devices").json():
            detail = client.get(f"/api/devices/{device['id']}").json()
            assert all(set(obj["flags"]) == FLAG_KEYS for obj in detail["objects"])
        assert client.get("/api/status").json() == {"gateway": None, "available": False, "connected": False}
    assert RAW == original
    assert not (tmp_path / "draft.json").exists()
