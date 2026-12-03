"""A bus telegram in plain text: who sends, to which function in which room, which value. And the same fields on /ws/bus."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from projects.test_focus import BUTTON, CH1, SWITCH_A, with_function

from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from knxplain.transport.monitor import BusEvent
from knxplain.transport.plain_text import describe_telegram
from knxplain.web.app import create_app, enrich, enrich_plain

TASTER = "1.1.2"
EXTRA_KEYS = {"function", "function_id", "room", "sender_name", "plain"}


@pytest.fixture
def kitchen(model: ProjectModel) -> tuple[ProjectModel, str]:
    """A switch function "Deckenlicht Küche" in room Küche on the button object "Wippe 1" and one actuator channel."""
    planned, function_id = with_function(model, {"switch": [SWITCH_A, CH1]}, "Deckenlicht Küche")
    raw = planned.project_data()
    raw["devices"][BUTTON]["name"] = "Taster Küche"
    raw["communication_objects"][SWITCH_A]["text"] = "Wippe 1"
    changed = ProjectModel(raw)
    return changed, raw["function_units"][function_id]["roles"]["switch"]["address"]


def telegram(destination: str, service: str = "Write", value: str | None = "Switch.ON", **extra) -> dict:
    return {"source": TASTER, "destination": destination, "service": service, "value": value, "unit": None, "raw": "0x01", **extra}


def test_a_write_on_the_function_names_sender_function_and_value(kitchen):
    model, address = kitchen
    result = describe_telegram(model, telegram(address))
    unit = next(iter(model.project_data()["function_units"].values()))
    assert result == {"function": "Deckenlicht Küche", "function_id": unit["id"], "room": "Haus › EG › Küche", "sender_name": "Taster Küche",
                      "plain": "Taster Küche, Wippe 1 schaltet Deckenlicht Küche: Ein"}


@pytest.mark.parametrize("value, shown", [("Switch.OFF", "Aus"), ("Switch.ON", "Ein"), ("True", "Ein"), ("false", "Aus"), ("ON", "Ein")])
def test_a_switch_value_is_shown_as_ein_or_aus(kitchen, value, shown):
    model, address = kitchen
    assert describe_telegram(model, telegram(address, value=value))["plain"].endswith(f": {shown}")


def test_other_values_keep_their_text_and_unit(kitchen):
    model, address = kitchen
    assert describe_telegram(model, telegram(address, value="21.5", unit="°C"))["plain"] == "Taster Küche, Wippe 1 setzt Deckenlicht Küche: 21.5 °C"
    assert describe_telegram(model, telegram(address, value=None, raw="0x40"))["plain"].endswith(": 0x40")
    assert describe_telegram(model, telegram(address, value=None, raw=""))["plain"] == "Taster Küche, Wippe 1 setzt Deckenlicht Küche"


def test_read_and_response_have_their_own_verb(kitchen):
    model, address = kitchen
    assert describe_telegram(model, telegram(address, "Read", None, raw=""))["plain"] == "Taster Küche, Wippe 1 fragt Deckenlicht Küche ab"
    assert describe_telegram(model, telegram(address, "Response"))["plain"] == "Taster Küche, Wippe 1 meldet Deckenlicht Küche: Ein"


def test_the_service_may_carry_the_xknx_prefix(kitchen):
    model, address = kitchen
    assert describe_telegram(model, telegram(address, "GroupValueWrite")) == describe_telegram(model, telegram(address))


def test_an_unknown_group_address_has_no_function_and_no_error(kitchen):
    model, _ = kitchen
    result = describe_telegram(model, telegram("7/7/7"))
    assert result["function"] is None and result["function_id"] is None and result["room"] is None
    assert "7/7/7" in result["plain"] and "unbekannte Gruppenadresse" in result["plain"]


def test_a_known_address_without_a_function_uses_its_name_and_has_no_function(kitchen):
    model, _ = kitchen
    result = describe_telegram(model, telegram("1/1/1"))
    assert result["function"] is None and result["room"] is None and "Küche-Licht" in result["plain"]


def test_an_unknown_sender_is_named_by_its_address(kitchen):
    model, address = kitchen
    result = describe_telegram(model, {**telegram(address), "source": "9.9.9"})
    assert result["sender_name"] is None and result["plain"].startswith("9.9.9 schaltet Deckenlicht Küche")


def test_a_sender_without_a_sending_object_on_the_address_is_named_by_its_device(kitchen):
    model, address = kitchen
    result = describe_telegram(model, {**telegram(address), "source": "1.1.1"})
    assert result["sender_name"] == "Aktor" and result["plain"].startswith("Aktor schaltet")


@pytest.mark.parametrize("event", [{}, {"destination": None}, {"source": 5, "destination": 7, "service": None, "value": 3}])
def test_an_incomplete_event_still_gives_text(kitchen, event):
    model, _ = kitchen
    result = describe_telegram(model, event)
    assert isinstance(result["plain"], str) and result["function"] is None


# --- /ws/bus ---------------------------------------------------------------------------------------------------------

def bus_event(destination: str = "1/1/1") -> BusEvent:
    return BusEvent(datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc), TASTER, destination, "GroupValueWrite", "0x01", "Switch.ON", None)


def test_the_stream_event_keeps_every_earlier_field_and_adds_only_the_plain_text_fields(model: ProjectModel):
    event = bus_event()
    before, after = enrich(model, event), enrich_plain(model, event)
    assert {key: after[key] for key in before} == before
    assert set(after) - set(before) == EXTRA_KEYS


def test_a_failing_description_does_not_stop_the_stream(model: ProjectModel, monkeypatch):
    monkeypatch.setattr("knxplain.web.app.describe_telegram", lambda *_: 1 / 0)
    message = enrich_plain(model, bus_event())
    assert message == {**enrich(model, bus_event()), "function": None, "function_id": None, "room": None, "sender_name": None, "plain": None}


@pytest.fixture
def client(model: ProjectModel, tmp_path: Path) -> TestClient:
    store = ProjectStore.create(tmp_path / "project.json", model.project_data(), "Testhaus")
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as test_client:
        yield test_client


def test_a_telegram_reaches_a_connected_client_with_the_new_fields(client: TestClient, model: ProjectModel):
    with client.websocket_connect("/ws/bus", headers={"origin": "http://testserver"}) as socket:
        client.portal.call(lambda: client.app.state.publish_bus_event(bus_event()))
        message = socket.receive_json()
    assert message["destination"] == "1/1/1" and message["value"] == "Switch.ON" and message["raw"] == "0x01"
    assert message["function"] is None and message["sender_name"] == "Taster"
    assert message["plain"].startswith("Taster, Switch A schaltet Küche-Licht")


def test_the_contract_entry_of_the_event_fits_the_stream(client: TestClient):
    from web.test_api_contracts import validate_shape
    contract = json.loads((Path(__file__).resolve().parents[2] / "src/knxplain/web/static/api-contract.json").read_text(encoding="utf-8"))
    entry = contract["events"]["bus.event"]
    assert entry["path"] == "/ws/bus" and validate_shape(entry["shape"], entry["example"]) == []
    with client.websocket_connect("/ws/bus", headers={"origin": "http://testserver"}) as socket:
        client.portal.call(lambda: client.app.state.publish_bus_event(bus_event()))
        assert validate_shape(entry["shape"], socket.receive_json()) == []
