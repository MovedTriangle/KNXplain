"""The guarded group value test telegram: network guard, confirmation, value check, one telegram, one log line.

No test here reaches a real bus or a real gateway: the writer is a fake, reachability is injected, the reachability
probe talks only to sockets on 127.0.0.1 that the test opens itself.
"""
import asyncio
import logging
import socket
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from web.test_api_contracts import CONTRACT, ENDPOINTS, validate_shape
from cross_cutting.test_controls import COMMAND_ADDRESS, FakeBus, raw  # noqa: F401  (fixture `raw`: project with one switch actuator)

from knxplain.projects.storage import ProjectStore
from knxplain.transport import test_send
from knxplain.transport.test_send import (
    NETWORK_GUARD, BusTestRefused, BusTestSendFailed, GroupWriter, MonitorGroupWriter, check_test_target, gateway_reachable, send_test_value,
)
from knxplain.web import app as app_module
from knxplain.web.routes import bus as bus_routes

GATEWAY = "10.10.4.2"
GA = "1/1/3"


class FakeWriter:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.error = error

    async def write_group(self, ga: str, value: str) -> None:
        self.calls.append((ga, value))
        if self.error:
            raise self.error


def never_asked(_: str) -> bool:
    raise AssertionError("the gateway must not be probed")


def send(writer, **changes):
    arguments = {"gateway_ip": GATEWAY, "group_address": GA, "value": "Ein", "confirmed_address": GA,
                 "reachable": lambda _: True, "dpt": "1.001", **changes}
    return asyncio.run(send_test_value(writer, **arguments))


def refusal(writer, **changes) -> str:
    with pytest.raises(BusTestRefused) as refused:
        send(writer, **changes)
    assert writer.calls == []
    return refused.value.reason


# --- network guard ---------------------------------------------------------------------------------------------------



def test_a_gateway_outside_the_network_is_refused_before_anything_else() -> None:
    writer = FakeWriter()
    assert refusal(writer, gateway_ip="192.168.1.10", reachable=never_asked) == "outside_allowed_network"


@pytest.mark.parametrize("gateway", ["10.9.255.255", "10.11.0.0", "10.10.4.2.1", " 10.10.4.2", "10.10.4.2 ", "::1", "::ffff:10.10.4.2", "knx.local", "10.10.4"])
def test_boundary_and_odd_gateways_are_refused(gateway: str) -> None:
    with pytest.raises(BusTestRefused) as refused:
        check_test_target(gateway, never_asked)
    assert refused.value.reason == "outside_allowed_network"


@pytest.mark.parametrize("gateway", ["10.10.0.0", "10.10.255.255", GATEWAY])
def test_addresses_inside_the_network_are_accepted(gateway: str) -> None:
    check_test_target(gateway, lambda _: True)


@pytest.mark.parametrize("gateway", ["", "   ", None])
def test_no_gateway_chosen_is_refused(gateway) -> None:
    with pytest.raises(BusTestRefused) as refused:
        check_test_target(gateway, never_asked)
    assert refused.value.reason == "gateway_not_selected"


def test_an_unreachable_gateway_is_refused_and_probed_with_its_address() -> None:
    asked: list[str] = []

    def reachable(address: str) -> bool:
        asked.append(address)
        return False

    writer = FakeWriter()
    assert refusal(writer, reachable=reachable) == "gateway_unreachable"
    assert asked == [GATEWAY]


def test_a_probe_that_raises_counts_as_unreachable() -> None:
    def broken(_: str) -> bool:
        raise OSError("network down")

    assert refusal(FakeWriter(), reachable=broken) == "gateway_unreachable"


# --- confirmation, address and value ------------------------------------------------------------------------------

def test_a_different_confirmation_is_refused_without_sending() -> None:
    assert refusal(FakeWriter(), confirmed_address="1/1/4") == "address_not_confirmed"
    assert refusal(FakeWriter(), confirmed_address="") == "address_not_confirmed"
    assert refusal(FakeWriter(), confirmed_address=" 1/1/3") == "address_not_confirmed"


@pytest.mark.parametrize("address", ["1/1", "32/0/0", "1/8/0", "1/1/256", "a/b/c", "1/1/3/4", "", "1/1/-1"])
def test_a_malformed_group_address_is_refused(address: str) -> None:
    assert refusal(FakeWriter(), group_address=address, confirmed_address=address) == "invalid_group_address"


def test_a_value_that_does_not_fit_the_datapoint_type_is_refused() -> None:
    assert refusal(FakeWriter(), value="abc") == "invalid_value"
    assert refusal(FakeWriter(), value="") == "invalid_value"
    assert refusal(FakeWriter(), value="2") == "invalid_value"


@pytest.mark.parametrize("dpt", [
    None, "", "1", "1.004", "1.005", "1.008", "1.009", "1.010", "1.011", "1.018", "1.999", "1.000", "1.xxx", "01.001", "1.0010", " 1.001", "1.001 ",
    "DPST-1-1", "DPT-1", "5.001", "9.001", "232.600", "1x", 1.001,
])
def test_only_the_plain_switch_types_are_released(dpt) -> None:
    """1.005 Alarm, 1.008 Auf/Ab, 1.009 Öffnen/Schließen, 1.010 Start/Stopp and every other type never get an Ein/Aus bit."""
    assert refusal(FakeWriter(), dpt=dpt) == "dpt_not_supported"


@pytest.mark.parametrize("dpt", ["1.001", "1.002", "1.003"])
def test_schalten_boolesch_and_aktivieren_send_once(dpt: str) -> None:
    writer = FakeWriter()
    assert send(writer, dpt=dpt) == {"sent": True, "ga": GA, "value": "Ein"}
    assert writer.calls == [(GA, "Ein")]


def test_the_refusal_text_names_the_three_released_types() -> None:
    text = str(BusTestRefused("dpt_not_supported"))
    assert all(name in text for name in ("1.001", "1.002", "1.003"))


def test_the_model_writes_the_datapoint_type_as_the_whitelist_reads_it(raw) -> None:  # noqa: F811
    from knxplain.projects.model import ProjectModel
    from knxplain.transport.test_send import resolve_dpt
    assert resolve_dpt(ProjectModel(raw), GA) == "1.001"
    raw["group_addresses"][GA]["dpt"] = {"main": 1}
    assert resolve_dpt(ProjectModel(raw), GA) == "1"  # main type only: refused by the whitelist


@pytest.mark.parametrize(("changes", "reason"), [
    pytest.param({"value": "abc"}, "invalid_value", id="value"),
    pytest.param({"confirmed_address": "1/1/4"}, "address_not_confirmed", id="confirmation"),
    pytest.param({"group_address": "1/1", "confirmed_address": "1/1"}, "invalid_group_address", id="group_address"),
    pytest.param({"dpt": "1.008"}, "dpt_not_supported", id="datapoint_type")])
def test_wrong_input_is_refused_before_the_gateway_is_probed(changes: dict, reason: str) -> None:
    assert refusal(FakeWriter(), reachable=never_asked, **changes) == reason


def test_the_network_is_checked_before_the_input_and_the_probe_last() -> None:
    assert refusal(FakeWriter(), gateway_ip="192.168.1.10", value="abc", reachable=never_asked) == "outside_allowed_network"
    assert refusal(FakeWriter(), reachable=lambda _: False) == "gateway_unreachable"


@pytest.mark.parametrize(("value", "shown"), [("Ein", "Ein"), (" aus ", "Aus"), ("1", "Ein"), ("0", "Aus"), ("TRUE", "Ein"), ("off", "Aus")])
def test_the_one_bit_values_are_understood(value: str, shown: str) -> None:
    writer = FakeWriter()
    assert send(writer, value=value) == {"sent": True, "ga": GA, "value": shown}
    assert writer.calls == [(GA, shown)]


# --- the send ----------------------------------------------------------------------------------------------------------

def test_a_valid_send_writes_exactly_one_telegram_and_one_log_line(caplog: pytest.LogCaptureFixture) -> None:
    writer = FakeWriter()
    with caplog.at_level(logging.INFO, logger="knxplain.bus_test"):
        result = send(writer)
    assert result == {"sent": True, "ga": GA, "value": "Ein"}
    assert writer.calls == [(GA, "Ein")]
    lines = [record for record in caplog.records if record.name == "knxplain.bus_test"]
    assert len(lines) == 1
    message = lines[0].getMessage()
    assert GATEWAY in message and GA in message and "Ein" in message and "20" in message  # gateway, ga, value and the time


def test_a_refusal_writes_no_log_line(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="knxplain.bus_test"):
        refusal(FakeWriter(), value="abc")
    assert [record for record in caplog.records if record.name == "knxplain.bus_test"] == []


def test_a_failing_write_is_not_retried_and_stays_logged(caplog: pytest.LogCaptureFixture) -> None:
    writer = FakeWriter(error=TimeoutError())
    with caplog.at_level(logging.INFO, logger="knxplain.bus_test"), pytest.raises(BusTestSendFailed) as failed:
        send(writer)
    assert isinstance(failed.value.__cause__, TimeoutError)
    assert len(writer.calls) == 1
    assert len([record for record in caplog.records if record.name == "knxplain.bus_test"]) == 1


def test_the_writer_offers_no_memory_or_configuration_write() -> None:
    public = [name for name in dir(GroupWriter) if not name.startswith("_")]
    assert public == ["write_group"]
    assert [name for name in dir(MonitorGroupWriter) if not name.startswith("_")] == ["write_group"]


def test_the_monitor_writer_holds_only_the_bound_write_function() -> None:
    monitor = SimpleNamespace(write_switch=AsyncMock(), write_memory=AsyncMock(), management=object())
    writer = MonitorGroupWriter(monitor)
    assert list(vars(writer).values()) == [monitor.write_switch]  # no reference to the monitor, its management or other writes


def test_the_monitor_writer_sends_one_bit_group_writes_through_the_existing_path_only() -> None:
    monitor = SimpleNamespace(write_switch=AsyncMock())
    writer = MonitorGroupWriter(monitor)
    asyncio.run(writer.write_group(GA, "Ein"))
    asyncio.run(writer.write_group(GA, "Aus"))
    assert [call.args for call in monitor.write_switch.await_args_list] == [(GA, True), (GA, False)]
    with pytest.raises(ValueError):
        asyncio.run(writer.write_group(GA, "abc"))
    assert monitor.write_switch.await_count == 2


# --- the runtime reachability probe (sockets on 127.0.0.1 opened here) ---------------------------------------------------

DESCRIPTION_RESPONSE = bytes.fromhex("06100204") + (8).to_bytes(2, "big")


def udp_gateway(answer: bytes | None) -> tuple[int, threading.Event]:
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 0))
    server.settimeout(5)
    seen = threading.Event()

    def serve() -> None:
        try:
            data, peer = server.recvfrom(512)
            if data[:4] == bytes.fromhex("06100203") and answer is not None:
                seen.set()
                server.sendto(answer, peer)
        except OSError:
            pass
        finally:
            server.close()

    threading.Thread(target=serve, daemon=True).start()
    return server.getsockname()[1], seen


@pytest.mark.integration
def test_a_gateway_that_answers_the_description_request_is_reachable() -> None:
    port, seen = udp_gateway(DESCRIPTION_RESPONSE)
    assert gateway_reachable("127.0.0.1", port=port, timeout=2) is True
    assert seen.is_set()


def test_the_probe_sends_a_description_request_and_no_telegram() -> None:
    sent: list[bytes] = []
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 0))
    server.settimeout(2)
    thread = threading.Thread(target=lambda: sent.append(server.recvfrom(512)[0]), daemon=True)
    thread.start()
    gateway_reachable("127.0.0.1", port=server.getsockname()[1], timeout=.5)
    thread.join(3)
    server.close()
    assert sent and sent[0][:4] == bytes.fromhex("06100203") and len(sent[0]) == 14  # DESCRIPTION_REQUEST, nothing else


def test_a_wrong_answer_is_not_a_gateway() -> None:
    port, _ = udp_gateway(bytes.fromhex("06100420") + (8).to_bytes(2, "big"))
    assert gateway_reachable("127.0.0.1", port=port, timeout=.5) is False


def test_silence_on_both_ways_is_unreachable() -> None:
    port, _ = udp_gateway(None)
    assert gateway_reachable("127.0.0.1", port=port, timeout=.5) is False


def test_an_open_tcp_port_counts_for_a_tunnelling_gateway_over_tcp() -> None:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    try:
        assert gateway_reachable("127.0.0.1", port=listener.getsockname()[1], timeout=.5) is True
    finally:
        listener.close()


def test_the_probe_never_raises_for_an_odd_address() -> None:
    assert gateway_reachable("not an address", timeout=.2) is False


# --- the endpoint ----------------------------------------------------------------------------------------------------------

BODY = {"gateway": GATEWAY, "group_address": GA, "value": "Ein", "confirmed_address": GA}


class GatewayBus(FakeBus):
    """The fake bus of test_controls plus the endpoint the real BusMonitor reports for its connection."""

    def __init__(self, host: str = GATEWAY) -> None:
        super().__init__()
        self.gateway_endpoint = {"host": host, "port": 3671, "transport": "TUNNELING"}


@pytest.fixture
def bus_api(raw, tmp_path, monkeypatch):  # noqa: F811
    bus = GatewayBus()
    monkeypatch.setattr(app_module, "BusMonitor", lambda *args, **kwargs: bus)
    store = ProjectStore.create(tmp_path / "project.json", raw, name="Testhaus")
    before = store.path.read_bytes()
    with TestClient(app_module.create_app(store=store, gateway_ip=GATEWAY)) as client:
        client.app.state.gateway_reachable = lambda _: True  # never probe a real address in a test
        yield client, bus
    assert store.path.read_bytes() == before


def post(client: TestClient, **changes):
    return client.post("/api/bus-test/send", json={**BODY, **changes})


def test_the_endpoint_sends_one_group_write_and_answers_as_contracted(bus_api) -> None:
    client, bus = bus_api
    response = post(client)
    assert response.status_code == 200
    assert response.json() == {"sent": True, "ga": GA, "value": "Ein", "dpt": "1.001"}
    assert bus.writes == [(COMMAND_ADDRESS, True)]
    assert bus.reads == []
    entry = ENDPOINTS["bus-test.send"]
    assert validate_shape(entry["request"], entry["example_request"]) == [] and validate_shape(entry["request"], BODY) == []
    assert validate_shape(entry["response"], response.json()) == []


def test_the_refusals_have_the_contracted_error_forms(bus_api) -> None:
    client, _ = bus_api
    client.app.state.gateway_reachable = lambda _: False
    assert (unreachable := post(client)).status_code == 409
    client.app.state.gateway_reachable = lambda _: True
    assert (unconfirmed := post(client, confirmed_address="1/1/4")).status_code == 422
    assert (malformed := client.post("/api/bus-test/send", json={})).status_code == 422
    assert validate_shape(CONTRACT["errors"]["text"], unreachable.json()) == []
    assert validate_shape(CONTRACT["errors"]["text"], unconfirmed.json()) == []
    assert validate_shape(CONTRACT["errors"]["list"], malformed.json()) == []
    assert set(ENDPOINTS["bus-test.send"]["errors"]) >= {"409", "422", "500", "502"}


def test_the_default_probe_is_the_real_runtime_check(raw, tmp_path) -> None:  # noqa: F811
    store = ProjectStore.create(tmp_path / "project.json", raw, name="Testhaus")
    assert app_module.create_app(store=store, gateway_ip=None).state.gateway_reachable is gateway_reachable


def test_a_gateway_outside_the_network_is_refused_by_the_server(raw, tmp_path, monkeypatch) -> None:  # noqa: F811
    bus = GatewayBus("192.168.1.10")
    monkeypatch.setattr(app_module, "BusMonitor", lambda *args, **kwargs: bus)
    store = ProjectStore.create(tmp_path / "project.json", raw, name="Testhaus")
    with TestClient(app_module.create_app(store=store, gateway_ip="192.168.1.10")) as client:
        client.app.state.gateway_reachable = never_asked
        response = post(client, gateway="192.168.1.10")
    assert response.status_code == 409
    assert "10.10.0.0/16" in response.json()["detail"]
    assert bus.writes == []


def test_a_gateway_other_than_the_connected_one_is_refused(bus_api) -> None:
    client, bus = bus_api
    response = post(client, gateway="10.10.9.9")
    assert response.status_code == 409
    assert "verbundene Gateway" in response.json()["detail"]
    assert bus.writes == []


def test_a_gateway_that_the_bus_itself_does_not_report_is_refused(bus_api) -> None:
    """The name the server was started with is not enough: the open connection has to point at the chosen gateway too."""
    client, bus = bus_api
    bus.gateway_endpoint = {"host": "10.10.9.9", "port": 3671, "transport": "TUNNELING"}
    response = post(client)
    assert response.status_code == 409 and "verbundene Gateway" in response.json()["detail"]
    assert bus.writes == []


def api_with_dpt(raw, tmp_path, monkeypatch, sub):  # noqa: F811
    raw["group_addresses"][GA]["dpt"] = {"main": 1, "sub": sub} if sub is not None else {"main": 1}
    bus = GatewayBus()
    monkeypatch.setattr(app_module, "BusMonitor", lambda *args, **kwargs: bus)
    store = ProjectStore.create(tmp_path / "project.json", raw, name="Testhaus")
    return app_module.create_app(store=store, gateway_ip=GATEWAY), bus


@pytest.mark.parametrize("sub", [None, 4, 5, 8, 9, 10, 11, 18])
def test_the_server_refuses_every_type_but_the_three_plain_switch_types(raw, tmp_path, monkeypatch, sub) -> None:  # noqa: F811
    app, bus = api_with_dpt(raw, tmp_path, monkeypatch, sub)
    with TestClient(app) as client:
        client.app.state.gateway_reachable = lambda _: True
        response = post(client)
    assert response.status_code == 422 and "1.003 (Aktivieren)" in response.json()["detail"]
    assert bus.writes == []


@pytest.mark.parametrize("sub", [1, 2, 3])
def test_the_server_sends_for_the_three_plain_switch_types_and_names_the_type(raw, tmp_path, monkeypatch, sub) -> None:  # noqa: F811
    app, bus = api_with_dpt(raw, tmp_path, monkeypatch, sub)
    with TestClient(app) as client:
        client.app.state.gateway_reachable = lambda _: True
        response = post(client)
    assert response.status_code == 200 and response.json()["dpt"] == f"1.00{sub}"
    assert bus.writes == [(COMMAND_ADDRESS, True)]


def test_an_unexpected_error_before_the_write_is_neutral_and_claims_no_arrival(bus_api, monkeypatch) -> None:
    client, bus = bus_api

    def broken(*_):
        raise KeyError("group address vanished")

    monkeypatch.setattr(bus_routes, "resolve_dpt", broken)
    response = post(client)
    assert response.status_code == 500
    assert response.json()["detail"] == "Der Test wurde nicht gesendet."
    assert "angekommen" not in response.json()["detail"]
    assert bus.writes == []


def test_an_unreachable_gateway_is_refused_by_the_server(bus_api) -> None:
    client, bus = bus_api
    client.app.state.gateway_reachable = lambda _: False
    response = post(client)
    assert response.status_code == 409 and "nicht erreichbar" in response.json()["detail"]
    assert bus.writes == []


@pytest.mark.parametrize("changes", [
    {"confirmed_address": "1/1/4"}, {"group_address": "1/1/99", "confirmed_address": "1/1/99"}, {"value": "abc"},
    {"group_address": "1/1", "confirmed_address": "1/1"}, {"group_address": "1/5/3", "confirmed_address": "1/5/3", "value": "17"},
])
def test_the_server_refuses_what_the_dialog_got_wrong_without_sending(bus_api, changes) -> None:
    client, bus = bus_api
    response = post(client, **changes)
    assert response.status_code == 422 and isinstance(response.json()["detail"], str)
    assert bus.writes == []


@pytest.mark.parametrize("body", [{}, {**BODY, "extra": 1}, {**BODY, "value": True}, {**BODY, "gateway": 5}, {k: v for k, v in BODY.items() if k != "confirmed_address"}])
def test_a_malformed_body_is_a_422_list(bus_api, body) -> None:
    client, bus = bus_api
    response = client.post("/api/bus-test/send", json=body)
    assert response.status_code == 422 and isinstance(response.json()["detail"], list)
    assert bus.writes == []


def test_a_group_address_with_data_secure_is_refused(raw, tmp_path, monkeypatch) -> None:  # noqa: F811
    raw["group_addresses"][GA]["data_secure"] = True
    bus = GatewayBus()
    monkeypatch.setattr(app_module, "BusMonitor", lambda *args, **kwargs: bus)
    store = ProjectStore.create(tmp_path / "project.json", raw, name="Testhaus")
    with TestClient(app_module.create_app(store=store, gateway_ip=GATEWAY)) as client:
        client.app.state.gateway_reachable = lambda _: True
        assert post(client).status_code == 422
    assert bus.writes == []


def test_without_a_connected_bus_nothing_is_sent(bus_api) -> None:
    client, bus = bus_api
    bus.connected = False
    assert post(client).status_code == 409
    assert bus.writes == []


def test_foreign_origins_are_refused(bus_api) -> None:
    client, bus = bus_api
    assert client.post("/api/bus-test/send", json=BODY, headers={"origin": "https://foreign.example"}).status_code == 403
    assert client.post("/api/bus-test/send", json=BODY, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert bus.writes == []


def test_a_failed_write_is_a_502_and_is_never_retried(bus_api) -> None:
    client, bus = bus_api
    bus.error = TimeoutError()
    response = post(client)
    assert response.status_code == 502 and "nicht automatisch erneut" in response.json()["detail"]
    assert bus.writes == [(COMMAND_ADDRESS, True)]


@pytest.mark.parametrize("holder", ["programming", "pending", "commissioning"])
def test_a_programming_job_or_unresolved_job_blocks_the_send(bus_api, monkeypatch, holder) -> None:
    client, bus = bus_api
    state = client.app.state
    if holder == "programming":
        monkeypatch.setattr(state.programming, "busy", True)
    elif holder == "pending":
        monkeypatch.setattr(state.programming, "pending", lambda: ["job"])
    else:
        monkeypatch.setattr(state.address_commissioning, "jobs", lambda: ["job"])
    response = post(client)
    assert response.status_code == 409
    assert bus.writes == []


def test_a_read_or_switch_in_progress_holds_the_shared_lock_against_the_send(bus_api) -> None:
    client, bus = bus_api
    import concurrent.futures
    entered, release = threading.Event(), threading.Event()
    original = bus.write_switch

    async def blocked(address, value):
        entered.set()
        await asyncio.to_thread(release.wait, 3)
        await original(address, value)

    bus.write_switch = blocked
    with concurrent.futures.ThreadPoolExecutor() as pool:
        first = pool.submit(post, client)
        try:
            assert entered.wait(2)
            second = post(client, value="Aus")
            assert second.status_code == 409
        finally:
            release.set()
        assert first.result().status_code == 200
    assert bus.writes == [(COMMAND_ADDRESS, True)]  # the second request never reached the bus


def test_a_send_in_progress_holds_the_lock_against_a_read(bus_api) -> None:
    client, bus = bus_api
    import concurrent.futures
    entered, release = threading.Event(), threading.Event()
    original = bus.write_switch

    async def blocked(address, value):
        entered.set()
        await asyncio.to_thread(release.wait, 3)
        await original(address, value)

    bus.write_switch = blocked
    with concurrent.futures.ThreadPoolExecutor() as pool:
        first = pool.submit(post, client)
        try:
            assert entered.wait(2)
            assert client.post("/api/scan").status_code == 409
            assert client.post("/api/discovery").status_code == 409
            assert bus.reads == []
        finally:
            release.set()
        assert first.result().status_code == 200
