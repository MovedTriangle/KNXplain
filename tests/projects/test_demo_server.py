"""The demo server: a synthetic project without bus, for browser checks of the web interface."""
import importlib.util
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/verification/serve_demo.py"
ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture(scope="module")
def demo():
    spec = importlib.util.spec_from_file_location("serve_demo", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_demo_project_is_accepted_by_the_project_store(demo, tmp_path: Path) -> None:
    store = ProjectStore.create(tmp_path / "project.json", demo.build_demo_project(40), "Demo")
    assert len(ProjectModel(store.data).object_list()) >= 40


def test_the_demo_project_scales_to_five_hundred_objects(demo) -> None:
    assert len(demo.build_demo_project(500)["communication_objects"]) >= 500


def test_the_demo_project_has_rooms_senders_receivers_and_group_addresses(demo) -> None:
    data = demo.build_demo_project(40)
    flags = [o["flags"] for o in data["communication_objects"].values()]
    assert any(f["transmit"] for f in flags) and any(f["write"] and not f["transmit"] for f in flags)
    assert data["group_addresses"] and data["group_ranges"]
    rooms = [s for building in data["locations"].values() for s in _spaces(building) if s["type"] == "Room"]
    assert rooms and any(room["devices"] for room in rooms)


def _spaces(space: dict):
    for child in space["spaces"].values():
        yield child
        yield from _spaces(child)


def test_the_demo_app_has_no_gateway_and_lists_the_objects(demo, tmp_path: Path) -> None:
    app = demo.build_demo_app(40, tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/status").json() == {"gateway": None, "available": False, "connected": False}
        assert len(client.get("/api/objects").json()) >= 40
        assert 'data-app="knxplain"' in client.get("/").text


def test_the_demo_app_still_offers_the_project_list(demo, tmp_path: Path) -> None:
    with TestClient(demo.build_demo_app(40, tmp_path)) as client:
        assert 'data-app="landing"' in client.get("/projects").text
        assert client.get("/api/projects").json()["active"] == "demo"


def test_the_demo_clears_every_knxplain_variable(demo, monkeypatch) -> None:
    monkeypatch.setenv("KNXPLAIN_CATALOG", "/somewhere/catalog")
    monkeypatch.setenv("KNXPLAIN_PROJECTS", "/somewhere/projects")
    monkeypatch.setenv("KNXPLAIN_PROJECT", "/somewhere/project.json")
    monkeypatch.setenv("UNRELATED_VARIABLE", "kept")
    demo.clear_knxplain_environment()
    assert not [name for name in os.environ if name.startswith("KNXPLAIN_")]
    assert os.environ["UNRELATED_VARIABLE"] == "kept"


PRODUCT_DEVICE_NAME = "MDT Bewegungsmelder (Produktdaten)"


def _product_device(client: TestClient) -> dict:
    return next(device for device in client.get("/api/devices").json() if device["name"] == PRODUCT_DEVICE_NAME)


def test_the_demo_with_products_lists_a_device_with_a_real_product_and_reading(demo, tmp_path: Path) -> None:
    with TestClient(demo.build_demo_app(40, tmp_path, with_products=True)) as client:
        device = _product_device(client)
        assert device["id"] == demo.PRODUCT_DEVICE_ID and device["address"] == "1.1.10"
        assert client.get("/api/status").json() == {"gateway": None, "available": False, "connected": False}
        answer = client.get(f"/api/devices/{device['id']}/parameters/search").json()
        assert answer["total"] > 0 and {hit["source"] for hit in answer["hits"]} & {"gerät"}
        assert ["Channel selection", "Light channel 1"] in [group["path"] for group in answer["groups"]]


def test_the_demo_with_products_keeps_its_copies_in_the_temporary_project(demo, tmp_path: Path) -> None:
    with TestClient(demo.build_demo_app(40, tmp_path, with_products=True)):
        pass
    folder = tmp_path / "projects" / demo.SLUG
    assert [path.name for path in (folder / "product-data").iterdir()] == ["device.knxprod"]
    assert any((folder / "device-profiles").glob(f"*_{demo.PRODUCT_DEVICE_ID}.json"))


def test_the_plain_demo_has_no_product_device(demo, tmp_path: Path) -> None:
    with TestClient(demo.build_demo_app(40, tmp_path)) as client:
        devices = client.get("/api/devices").json()
    assert PRODUCT_DEVICE_NAME not in {device["name"] for device in devices} and len(devices) == 12
    assert not any((tmp_path / "projects" / demo.SLUG / "product-data").glob("*"))


def test_the_product_device_refuses_an_address_the_demo_already_uses(demo) -> None:
    project = demo.build_demo_project(40)
    taken = next(iter(project["devices"].values()))["individual_address"]
    with pytest.raises(ValueError, match="already taken"):
        demo.add_product_device(project, taken, "M-0083_A-006E-43-AEDC")


@pytest.mark.parametrize("extra_args", [
    pytest.param(["--with-products"], id="with-products"),
    pytest.param(["--objects", "40"], id="without-products"),
])
def test_a_busy_port_stops_the_script_without_starting(tmp_path: Path, extra_args: list[str]) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        result = subprocess.run([sys.executable, str(SCRIPT), "--port", str(port), *extra_args],
                                capture_output=True, text=True, timeout=60, env=env, cwd=tmp_path)
    assert result.returncode != 0
    assert "in use" in result.stderr and "unrecognized" not in result.stderr and "http://" not in result.stdout


def test_the_telegram_demo_plans_two_functions_with_a_button_and_an_address(demo) -> None:
    project = demo.build_demo_project(40)
    pairs = demo.add_demo_functions(project)
    names = sorted(unit["name"] for unit in project["function_units"].values())
    assert names == ["Deckenlicht Raum 1", "Deckenlicht Raum 2"] and len(pairs) == 2
    model = ProjectModel(project)
    for source, address in pairs:
        assert model.device_id_at_address(source) and address in model.group_addresses


def test_the_demo_feeder_publishes_telegrams_with_plain_text_into_the_stream(demo, tmp_path: Path) -> None:
    feed = demo.Feed()
    launcher = demo.build_demo_app(40, tmp_path, feed=feed)
    with TestClient(launcher) as client:
        assert feed.apps and feed.scenarios
        with client.websocket_connect("/ws/bus", headers=ORIGIN) as stream:
            client.portal.call(lambda: feed.apps[-1].state.publish_bus_event(demo._event(*feed.scenarios[0], True)))
            message = stream.receive_json()
    assert message["function"] == "Deckenlicht Raum 1" and message["plain"].endswith("schaltet Deckenlicht Raum 1: Ein")
