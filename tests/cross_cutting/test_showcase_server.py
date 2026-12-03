"""The showcase server: the evidence house with something to see in every view, no bus, nothing written to the fixture."""
import hashlib
import importlib.util
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/verification/serve_showcase.py"
ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture(scope="module")
def showcase():
    with pytest.MonkeyPatch.context() as patch:  # the script's own imports need its folder on sys.path, but only while this module runs
        patch.syspath_prepend(str(SCRIPT.parent))
        spec = importlib.util.spec_from_file_location("serve_showcase", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        yield module


@contextmanager
def serving(showcase, folder: Path):
    feed = showcase.serve_demo.Feed()
    with TestClient(showcase.build_showcase(folder, feed)) as test_client:
        test_client.feed = feed
        yield test_client


@pytest.fixture(scope="module")
def client(showcase, tmp_path_factory):
    """Shared by the read-only tests."""
    with serving(showcase, tmp_path_factory.mktemp("showcase")) as test_client:
        yield test_client


@pytest.fixture
def own_client(showcase, tmp_path):
    """A showcase of its own for a test that sends a request which creates state."""
    with serving(showcase, tmp_path) as test_client:
        yield test_client


def digest(folder: Path) -> str:
    return hashlib.sha256(b"".join(path.read_bytes() for path in sorted(folder.rglob("*")) if path.is_file())).hexdigest()


def test_the_showcase_does_not_touch_the_fixture(showcase, tmp_path) -> None:
    before = digest(showcase.FIXTURE)
    showcase.build_showcase(tmp_path, None)
    assert digest(showcase.FIXTURE) == before


def test_the_house_is_made_up_and_has_the_added_rooms(client) -> None:
    project = client.get("/api/project").json()
    assert project["info"]["name"] == "Demohaus" and project["tree"][0]["name"] == "Demohaus"
    names = []

    def walk(nodes):
        for node in nodes:
            names.append(node["name"])
            walk(node["spaces"])
    walk(project["tree"])
    assert {"Büro", "Terrasse"} <= set(names) and "Wilhelm-Leuschner-Straße 8" not in names
    details = client.get("/api/project/details").json()
    assert details["address"]["city"] == "Musterstadt" and details["communication"] is None


def test_there_are_real_devices_with_product_data_and_a_gewerk_of_its_own(client) -> None:
    assert len(client.get("/api/devices").json()) >= 26
    assert any(group["main_group"] == 20 and group["name"] == "Garten" for group in client.get("/api/function-groups").json())


def test_three_saved_and_two_planned_functions_and_a_room_template(client) -> None:
    functions = client.get("/api/functions").json()
    assert sorted(f["name"] for f in functions if not f["planned"]) == ["Deckenlicht Küche", "Stehlampe Wohnzimmer"]
    assert sorted(f["name"] for f in functions if f["planned"]) == ["Deckenlicht Kinderzimmer Links", "Terrassenlicht"]
    assert next(f for f in functions if f["name"] == "Terrassenlicht")["trade"] == 20
    assert [t["name"] for t in client.get("/api/room-templates").json()] == ["Standardraum"]


def test_the_change_list_and_the_configuration_draft_are_filled(client) -> None:
    assert len(client.get("/api/draft").json()) == 2
    assert len(client.get("/api/configuration-draft").json()) == 2  # one parameter draft, one device with only new links


def test_one_test_case_passes_and_one_deviates(client) -> None:
    states = sorted(case["result"]["status"] for case in client.get("/api/logic-sim/cases").json())
    assert states == ["deviation", "passed"]


def test_the_telegram_feeder_has_pairs_with_known_senders(client) -> None:
    senders = {device["address"] for device in client.get("/api/devices").json()}
    assert client.feed.scenarios and all(source in senders for source, _ in client.feed.scenarios)


def test_the_readings_are_recent_so_that_the_virtual_check_can_run(client) -> None:
    motion = next(d["id"] for d in client.get("/api/devices").json() if d["address"] == "1.1.10")
    age = client.get(f"/api/devices/{motion}/configuration").json()["reading_age"]
    assert age["state"] == "fresh" and age["transfer_allowed"] is True


def test_the_virtual_preview_of_the_configuration_draft_is_possible(own_client) -> None:
    motion = next(d for d in own_client.get("/api/devices").json() if d["address"] == "1.1.10")
    data = own_client.get(f"/api/devices/{motion['id']}/configuration").json()
    body = {"fingerprint": data["fingerprint"], "parameters": {k: str(v) for k, v in data["proposals"].items()}, "mode": "simulation"}
    response = own_client.post(f"/api/devices/{motion['id']}/programming/preview", json=body, headers=ORIGIN)
    assert response.status_code == 200, response.text
    assert response.json()["review_token"]
