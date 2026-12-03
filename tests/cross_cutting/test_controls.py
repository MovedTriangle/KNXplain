from device_fixtures import key
import asyncio
import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from conftest import _obj
from fastapi.testclient import TestClient
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from knxplain.web import app as app_module
from knxplain.devices import controls as control_module
from knxplain.transport.monitor import BusEvent, BusMonitor
from knxplain.devices.controls import ControlUnavailable, ControlNotFound, SwitchControls, control_id, discover_switches
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore


DEVICE = "d956304dff2b56398d1da7d0929d43d1"
WIRE_DEVICE = "1.1.2"
OBJECT = f"{DEVICE}/MD-1_M-4_MI-1_O-2-0_R-1"
FEEDBACK_OBJECT = f"{DEVICE}/MD-1_M-4_MI-1_O-2-7_R-3"
COMMAND_ADDRESS = "1/1/3"
FEEDBACK_ADDRESS = "1/5/3"
CONTROL_ID = control_id(OBJECT)


@pytest.fixture
def raw():
    command = _obj(DEVICE, 24, "Channel C", "Switch On/Off", {"main": 1, "sub": 1},
                   write=True, transmit=False, gas=[COMMAND_ADDRESS])
    feedback = _obj(DEVICE, 31, "Channel C", "State", {"main": 1, "sub": 11},
                    write=False, transmit=True, gas=[FEEDBACK_ADDRESS])
    return {
        "info": {"name": "Testhaus"},
        "devices": {DEVICE: {"device_id": DEVICE, "profile_name": "mdt_fixture_" + DEVICE, "individual_address": WIRE_DEVICE, "name": "Testaktor", "hardware_name": "AKS-1210.03 Switch Actuator", "manufacturer_name": "MDT",
                              "order_number": "AKS-1210.03", "application": "M-0083_A-0014-32-1A2C",
                              "communication_object_ids": [OBJECT, FEEDBACK_OBJECT]}},
        "communication_objects": {OBJECT: command, FEEDBACK_OBJECT: feedback},
        "group_addresses": {
            COMMAND_ADDRESS: {"name": "Esstischlicht", "dpt": {"main": 1, "sub": 1}, "communication_object_ids": [OBJECT]},
            FEEDBACK_ADDRESS: {"name": "Esstischlicht Status", "dpt": {"main": 1, "sub": 11}, "communication_object_ids": [FEEDBACK_OBJECT]},
        },
        "locations": {}, "group_ranges": {}, "topology": {},
    }


def event(value=0, **kwargs):
    data = dict(timestamp=datetime.now(timezone.utc), source=WIRE_DEVICE, destination=FEEDBACK_ADDRESS,
                service="GroupValueWrite", raw=f"0x{value:02x}", value=str(bool(value)), unit=None)
    return BusEvent(**{**data, **kwargs})


class FakeBus:
    connected = True

    def __init__(self, *args, **kwargs):
        self.connection_epoch = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.writes = []
        self.reads = []
        self.queue = asyncio.Queue()
        self.reply = True
        self.error = None
        self.gate = None
        self.management = object()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    def set_group_address_dpts(self, mapping):
        pass

    async def events(self):
        while True:
            yield await self.queue.get()

    async def write_switch(self, address, value):
        self.writes.append((address, value))
        if self.gate:
            await self.gate.wait()
        if self.error:
            raise self.error
        if self.reply:
            await self.queue.put(event(int(value)))
            await asyncio.sleep(0)

    async def read_group(self, address):
        self.reads.append(address)
        if self.reply:
            await self.queue.put(event(0, service="GroupValueResponse"))
            await asyncio.sleep(0)


@pytest.fixture
def service(raw):
    bus = FakeBus()
    model = ProjectModel(raw)
    control = SwitchControls(lambda: model, lambda: bus)
    return control, bus


def test_state_unknown_until_actual_feedback(service):
    control, _ = service
    assert control.snapshot(CONTROL_ID)["value"] is None
    control.observe(event(0))
    assert control.snapshot(CONTROL_ID)["value"] is False
    control.observe(event(1))
    assert control.snapshot(CONTROL_ID)["value"] is True


@pytest.mark.parametrize("overrides", [
    {"source": "1.1.6"}, {"destination": COMMAND_ADDRESS}, {"service": "GroupValueRead"},
    {"raw": "0x02"}, {"timestamp": datetime.now(timezone.utc) - timedelta(days=1)},
])
def test_commands_echoes_foreign_sources_and_old_events_cannot_confirm_state(service, overrides):
    control, _ = service
    control.observe(event(1, **overrides))
    assert control.snapshot(CONTROL_ID)["value"] is None


def test_write_does_not_optimistically_change_state_or_retry(service):
    control, bus = service
    control.observe(event(0))
    result = asyncio.run(control.switch(CONTROL_ID, True))
    assert result["last_command"]["state"] == "sent"
    assert result["value"] is False
    assert bus.writes == [(COMMAND_ADDRESS, True)]
    control.observe(event(1))
    assert control.snapshot(CONTROL_ID)["last_command"]["state"] == "confirmed"
    assert control.snapshot(CONTROL_ID)["value"] is True


def test_old_feedback_cannot_confirm_a_new_command(service):
    control, _ = service
    old = event(1)
    asyncio.run(control.switch(CONTROL_ID, True))
    control.observe(old)
    assert control.snapshot(CONTROL_ID)["last_command"]["state"] == "sent"


def test_unconfirmed_command_and_stale_state_are_honest(service, monkeypatch):
    control, _ = service
    clock = 1000.0
    monkeypatch.setattr(control_module.time, "monotonic", lambda: clock)
    control.observe(event(0))
    asyncio.run(control.switch(CONTROL_ID, True))
    clock += 4
    assert control.snapshot(CONTROL_ID)["last_command"]["state"] == "unconfirmed"
    assert control.snapshot(CONTROL_ID)["value"] is False
    clock += 300
    assert control.snapshot(CONTROL_ID)["value"] is None


def test_reconnect_discards_previous_feedback(service):
    control, bus = service
    control.observe(event(1))
    bus.connected = False
    assert control.snapshot(CONTROL_ID)["value"] is None
    bus.connected = True
    bus.connection_epoch = datetime.now(timezone.utc)
    assert control.snapshot(CONTROL_ID)["value"] is None


def test_transport_error_is_not_retried(service):
    control, bus = service
    bus.error = TimeoutError()
    with pytest.raises(TimeoutError):
        asyncio.run(control.switch(CONTROL_ID, True))
    assert bus.writes == [(COMMAND_ADDRESS, True)]
    assert control.snapshot(CONTROL_ID)["last_command"]["state"] == "error"


@pytest.mark.parametrize("mutation", [
    lambda raw: raw["communication_objects"][OBJECT].update(group_address_links=["1/1/99"]),
    lambda raw: raw["communication_objects"][OBJECT].update(dpts=[{"main": 1, "sub": 3}]),
    lambda raw: raw["group_addresses"][COMMAND_ADDRESS].update(data_secure=True),
])
def test_changed_bindings_disable_control_and_block_writes(raw, mutation):
    mutation(raw)
    bus = FakeBus()
    control = SwitchControls(lambda: ProjectModel(raw), lambda: bus)
    assert not control.snapshots() or not control.snapshots()[0]["enabled"]
    with pytest.raises(ControlUnavailable):
        asyncio.run(control.switch(CONTROL_ID, True))
    assert bus.writes == []


@pytest.fixture
def api(raw, tmp_path, monkeypatch):
    bus = FakeBus()
    monkeypatch.setattr(app_module, "BusMonitor", lambda *args, **kwargs: bus)
    store = ProjectStore.create(tmp_path / "project.json", raw, name="Testhaus")
    before = store.path.read_bytes()
    with TestClient(app_module.create_app(store=store, gateway_ip="test")) as client:
        yield client, bus
    assert store.path.read_bytes() == before
    assert not (tmp_path / "backups").exists()


def test_api_sends_only_commissioned_address_and_observes_feedback(api):
    client, bus = api
    assert client.get("/api/controls").json()["controls"][0]["value"] is None
    response = client.post(f"/api/controls/{CONTROL_ID}/switch", json={"value": True})
    assert response.status_code == 200
    assert bus.writes == [(COMMAND_ADDRESS, True)]
    result = client.get("/api/controls").json()["controls"][0]
    assert result["value"] is True and result["last_command"]["state"] == "confirmed"
    client.post(f"/api/controls/{CONTROL_ID}/switch", json={"value": False})
    assert bus.writes[-1] == (COMMAND_ADDRESS, False)
    assert client.get("/api/controls").json()["controls"][0]["value"] is False


def test_status_read_never_switches(api):
    client, bus = api
    assert client.post(f"/api/controls/{CONTROL_ID}/read").status_code == 200
    assert bus.reads == [FEEDBACK_ADDRESS] and bus.writes == []
    assert client.get("/api/controls").json()["controls"][0]["value"] is False


@pytest.mark.parametrize("value", ["true", "false", 0, 1, None, [], {}])
def test_api_requires_boolean_values(api, value):
    client, bus = api
    assert client.post(f"/api/controls/{CONTROL_ID}/switch", json={"value": value}).status_code == 422
    assert not bus.writes


def test_api_rejects_arbitrary_targets_and_foreign_origins(api):
    client, bus = api
    assert client.post("/api/controls/other/switch", json={"value": True}).status_code == 404
    assert client.post(f"/api/controls/{CONTROL_ID}/switch", json={"value": True, "address": "1/1/99"}).status_code == 422
    assert client.post(f"/api/controls/{CONTROL_ID}/switch", json={"value": True}, headers={"origin": "https://foreign.example"}).status_code == 403
    assert client.post(f"/api/controls/{CONTROL_ID}/switch", json={"value": True}, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert not bus.writes


def test_api_disconnected_and_errors(api):
    client, bus = api
    bus.connected = False
    assert client.post(f"/api/controls/{CONTROL_ID}/switch", json={"value": True}).status_code == 409
    bus.connected = True
    bus.error = TimeoutError()
    assert client.post(f"/api/controls/{CONTROL_ID}/switch", json={"value": True}).status_code == 502
    assert bus.writes == [(COMMAND_ADDRESS, True)]


def test_bus_adapter_uses_one_bit_payload_and_waits_for_confirmation():
    monitor = BusMonitor("test")
    send = AsyncMock()
    monitor._xknx = SimpleNamespace(cemi_handler=SimpleNamespace(send_telegram=send))
    asyncio.run(monitor.write_switch(COMMAND_ADDRESS, True))
    telegram = send.call_args.args[0]
    assert str(telegram.destination_address) == COMMAND_ADDRESS
    assert isinstance(telegram.payload, GroupValueWrite) and telegram.payload.value.value == 1
    asyncio.run(monitor.read_group(FEEDBACK_ADDRESS))
    assert isinstance(send.call_args.args[0].payload, GroupValueRead)
    assert send.await_count == 2
    with pytest.raises(ValueError):
        asyncio.run(monitor.write_switch(COMMAND_ADDRESS, 1))
    assert send.await_count == 2


@pytest.mark.integration
def test_api_serializes_switching_and_refuses_other_bus_operations(api):
    client, bus = api
    import concurrent.futures
    import threading
    entered = threading.Event()
    release = threading.Event()
    original = bus.write_switch

    async def blocked(address, value):
        entered.set()
        await asyncio.to_thread(release.wait, 3)
        await original(address, value)

    bus.write_switch = blocked
    with concurrent.futures.ThreadPoolExecutor() as pool:
        first = pool.submit(client.post, f"/api/controls/{CONTROL_ID}/switch", json={"value": True})
        try:
            assert entered.wait(2)
            assert client.post(f"/api/controls/{CONTROL_ID}/switch", json={"value": False}).status_code == 409
            assert client.post(f"/api/controls/{CONTROL_ID}/read").status_code == 409
            assert client.post("/api/scan").status_code == 409
            assert client.post("/api/discovery").status_code == 409
        finally:
            release.set()
        assert first.result().status_code == 200
    assert bus.writes == [(COMMAND_ADDRESS, True)]


def test_project_change_invalidates_cached_state(raw):
    bus = FakeBus()
    model = ProjectModel(raw)
    control = SwitchControls(lambda: model, lambda: bus)
    control.observe(event(1))
    assert control.snapshot(CONTROL_ID)["value"] is True
    changed = copy.deepcopy(raw)
    changed["communication_objects"][OBJECT]["function_text"] = "Lock"
    model = ProjectModel(changed)
    assert control.snapshots() == []
    with pytest.raises(ControlUnavailable):
        asyncio.run(control.switch(CONTROL_ID, True))
    assert bus.writes == []


def add_channel(raw, device="1.1.9", channel="X", number=24, command="2/1/1", status="2/5/1", metadata=True):
    wire_address = device
    device = key(device) if '.' in device else device
    template = raw["devices"][DEVICE]
    if device not in raw["devices"]:
        raw["devices"][device] = {**copy.deepcopy(template), "name": f"Aktor {device}", "device_id": device, "individual_address": wire_address, "profile_name": "fixture_" + device,
                                   "application": "Different manufacturer application", "communication_object_ids": []}
    oid, sid = f"{device}/{channel}-switch", f"{device}/{channel}-status"
    raw["communication_objects"][oid] = _obj(device, number, f"Channel {channel}", "Switch On/Off", {"main": 1, "sub": 1},
                                               write=True, transmit=False, gas=[command] if command else [])
    raw["communication_objects"][sid] = _obj(device, number+7, f"Channel {channel}", "State", {"main": 1, "sub": 11},
                                               write=False, transmit=True, gas=[status] if status else [])
    raw["devices"][device]["communication_object_ids"].extend([oid,sid])
    for ga, obj, sub in [(command,oid,1),(status,sid,11)]:
        if ga:
            group=raw["group_addresses"].setdefault(ga,{"name":ga,"dpt":{"main":1,"sub":sub},"communication_object_ids":[]})
            group["communication_object_ids"].append(obj)
    return oid,sid


def test_generic_discovery_works_for_other_devices_applications_and_duplicate_numbers(raw):
    oid,_=add_channel(raw)
    bindings=discover_switches(ProjectModel(raw))
    assert len(bindings)==2
    assert bindings[control_id(oid)].device=="fe53cee684d95bcdba08dc23c286617f"
    assert bindings[control_id(oid)].number==bindings[CONTROL_ID].number==24
    assert bindings[control_id(oid)].command_address=="2/1/1"
    assert bindings[control_id(oid)].feedback_address=="2/5/1"
    assert control_id(oid)!=CONTROL_ID
    assert "/" not in control_id(oid)


def test_unrelated_status_text_still_pairs_through_the_channel_name_of_the_switch(raw):
    oid,sid=add_channel(raw)
    raw["communication_objects"][sid]["text"]="Channel X"
    assert discover_switches(ProjectModel(raw))[control_id(oid)].feedback_address=="2/5/1"


@pytest.mark.parametrize("function",["Reset operation hours","Lock","Operating","Night mode","Acknowledge fault"])
def test_one_bit_datatype_alone_does_not_enable_non_switch_operations(raw,function):
    raw["communication_objects"][OBJECT]["function_text"]=function
    assert discover_switches(ProjectModel(raw))=={}


@pytest.mark.parametrize("hardware",["Push-button Pro","Motion Detector","Dummy","Binary Input"])
def test_sensors_and_dummy_devices_are_not_actuators(raw,hardware):
    raw["devices"][DEVICE]["hardware_name"]=hardware
    assert discover_switches(ProjectModel(raw))=={}


def test_unlinked_channels_are_visible_but_cannot_send(raw):
    oid,_=add_channel(raw,command=None,status=None)
    bus=FakeBus();model=ProjectModel(raw)
    controls=SwitchControls(lambda:model,lambda:bus)
    item=controls.snapshot(control_id(oid))
    assert not item["enabled"] and not item["read_enabled"]
    assert "Keine Gruppenadresse" in item["reason"]
    with pytest.raises(ControlUnavailable):asyncio.run(controls.switch(control_id(oid),True))
    assert bus.writes==[]


def test_switch_without_feedback_is_allowed_but_never_reports_confirmation(raw):
    oid,_=add_channel(raw,status=None)
    bus=FakeBus();model=ProjectModel(raw)
    controls=SwitchControls(lambda:model,lambda:bus)
    result=asyncio.run(controls.switch(control_id(oid),True))
    assert bus.writes==[("2/1/1",True)]
    assert result["value"] is None and result["last_command"]["state"]=="sent_no_feedback"
    assert not result["read_enabled"]
    with pytest.raises(ControlUnavailable):asyncio.run(controls.read(control_id(oid)))
    assert bus.reads==[]


def test_multiple_command_addresses_do_not_choose_the_first(raw):
    raw["communication_objects"][OBJECT]["group_address_links"].append(FEEDBACK_ADDRESS)
    model=ProjectModel(raw);bus=FakeBus();controls=SwitchControls(lambda:model,lambda:bus)
    assert not controls.snapshot(CONTROL_ID)["enabled"]
    with pytest.raises(ControlUnavailable):asyncio.run(controls.switch(CONTROL_ID,True))
    assert bus.writes==[]


def test_multiple_feedback_objects_do_not_choose_by_number_or_position(raw):
    oid,sid=add_channel(raw)
    extra="fe53cee684d95bcdba08dc23c286617f/X-extra-state"
    raw["communication_objects"][extra]=copy.deepcopy(raw["communication_objects"][sid])
    raw["devices"]["fe53cee684d95bcdba08dc23c286617f"]["communication_object_ids"].append(extra)
    binding=discover_switches(ProjectModel(raw))[control_id(oid)]
    assert not binding.reason and binding.feedback_address is None
    assert "eindeutige" in binding.feedback_reason


def test_same_device_shared_feedback_disables_every_ambiguous_feedback_binding(raw):
    first,_=add_channel(raw,device="1.1.9",channel="X")
    second,_=add_channel(raw,device="1.1.9",channel="Y",command="2/1/2",status="2/5/1")
    bindings=discover_switches(ProjectModel(raw))
    assert bindings[control_id(first)].feedback_address is None
    assert bindings[control_id(second)].feedback_address is None


def test_states_and_command_confirmations_are_isolated_by_device_and_status_address(raw):
    oid,_=add_channel(raw,status=FEEDBACK_ADDRESS)
    model=ProjectModel(raw);bus=FakeBus();controls=SwitchControls(lambda:model,lambda:bus)
    asyncio.run(controls.switch(CONTROL_ID,True))
    controls.observe(event(1,source="1.1.9"))
    assert controls.snapshot(control_id(oid))["value"] is True
    assert controls.snapshot(CONTROL_ID)["value"] is None
    assert controls.snapshot(CONTROL_ID)["last_command"]["state"]=="sent"
    controls.observe(event(0))
    assert controls.snapshot(CONTROL_ID)["value"] is False
    assert controls.snapshot(control_id(oid))["value"] is True


def test_commands_and_errors_are_isolated_per_control(raw):
    oid,_=add_channel(raw)
    model=ProjectModel(raw);bus=FakeBus();controls=SwitchControls(lambda:model,lambda:bus)
    bus.error=TimeoutError()
    with pytest.raises(TimeoutError):asyncio.run(controls.switch(CONTROL_ID,True))
    bus.error=None
    asyncio.run(controls.switch(control_id(oid),False))
    assert controls.snapshot(CONTROL_ID)["last_command"]["state"]=="error"
    assert controls.snapshot(control_id(oid))["last_command"]["state"]=="sent"


def test_central_switch_does_not_treat_operating_as_all_outputs_state(raw):
    raw["communication_objects"][OBJECT]["text"]="Central function"
    raw["communication_objects"][FEEDBACK_OBJECT]["text"]="Central function"
    raw["communication_objects"][FEEDBACK_OBJECT]["function_text"]="Operating"
    model=ProjectModel(raw);bus=FakeBus();controls=SwitchControls(lambda:model,lambda:bus)
    result=asyncio.run(controls.switch(CONTROL_ID,True))
    assert result["central"] and result["enabled"]
    assert result["feedback_address"] is None and result["value"] is None
    assert result["last_command"]["state"]=="sent_no_feedback"


def test_shared_command_address_lists_other_receivers(raw):
    oid,_=add_channel(raw,command=COMMAND_ADDRESS)
    bindings=discover_switches(ProjectModel(raw))
    assert len(bindings[CONTROL_ID].shared_receivers)==1
    assert len(bindings[control_id(oid)].shared_receivers)==1


def test_generic_api_can_switch_a_second_actuator(raw,tmp_path,monkeypatch):
    oid,_=add_channel(raw)
    bus=FakeBus();bus.reply=False
    monkeypatch.setattr(app_module,"BusMonitor",lambda *args,**kwargs:bus)
    store=ProjectStore.create(tmp_path/"project.json",raw,name="Testhaus")
    before=store.path.read_bytes()
    with TestClient(app_module.create_app(store=store,gateway_ip="test")) as client:
        listed=client.get("/api/controls").json()["controls"]
        assert len(listed)==2
        response=client.post(f"/api/controls/{control_id(oid)}/switch",json={"value":False})
        assert response.status_code==200
        assert bus.writes==[("2/1/1",False)]
        assert client.post(f"/api/controls/{CONTROL_ID}/read").status_code==200
        assert bus.reads==[FEEDBACK_ADDRESS]
    assert store.path.read_bytes()==before
