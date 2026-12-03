import pytest
from types import SimpleNamespace
from device_fixtures import key

@pytest.fixture(autouse=True)
def fixed_new_device_id(monkeypatch):
    monkeypatch.setattr('knxplain.devices.adoption.uuid', SimpleNamespace(uuid4=lambda: SimpleNamespace(hex=key('1.1.7'))))

import copy

from conftest import RAW
from application_fixtures import app_from

from knxplain.devices.adoption import adopt_device
from knxplain.products.application import ProductInfo
from knxplain.devices.reader import ProgramVersion
from knxplain.devices.tables import DeviceTables
from knxplain.projects.model import ProjectModel

PROGRAM = ProgramVersion(0x0001, 1, 1)
PRODUCT = ProductInfo("Hw", "Switch Actuator", "ORD-1")


def adopt(raw, address, links, groups=("1/1/9", "9/9/9"), product=PRODUCT):
    tables = DeviceTables(None, groups, frozenset(links))
    return adopt_device(raw, address, mask=0x07B0, program=PROGRAM, tables=tables, app=app_from(""), product=product, manufacturer_name="Acme", device_id=key(address) if key(address) in raw["devices"] else None)


def test_a_new_device_is_described_by_the_application_and_its_links() -> None:
    new, messages = adopt(RAW, "1.1.7", {(1, "1/1/9"), (2, "9/9/9")})
    device = new["devices"]["929a318b0985597bb2521292262c1dee"]
    assert (device["name"], device["manufacturer_name"], device["order_number"], device["hardware_name"]) == ("Switch Actuator", "Acme", "ORD-1", "Hw")
    assert device["application"] == "M-0001_A-1" and device["adopted_from_device"]["application_number"] == 1
    assert sorted(device["communication_object_ids"]) == ["929a318b0985597bb2521292262c1dee/O-1_R-1", "929a318b0985597bb2521292262c1dee/O-2_R-2"]
    first = new["communication_objects"]["929a318b0985597bb2521292262c1dee/O-1_R-1"]
    assert first["number"] == 1 and first["group_address_links"] == ["1/1/9"] and "free" not in first
    assert any("1/1/9" in m and "angelegt" in m for m in messages)


def test_unknown_group_addresses_are_created_with_a_placeholder_and_the_datapoint_of_the_object() -> None:
    new, _ = adopt(RAW, "1.1.7", {(1, "1/1/9")})
    group = new["group_addresses"]["1/1/9"]
    assert group["name"] == "Unbenannt 1/1/9" and group["dpt"] == {"main": 1, "sub": 1}
    assert group["communication_object_ids"] == ["929a318b0985597bb2521292262c1dee/O-1_R-1"]
    assert set(group) == {"name", "dpt", "data_secure", "communication_object_ids"}


def test_known_group_addresses_keep_their_name() -> None:
    new, messages = adopt(RAW, "1.1.7", {(2, "1/1/1")}, groups=("1/1/1",))
    assert new["group_addresses"]["1/1/1"]["name"] == "Küche-Licht"
    assert "929a318b0985597bb2521292262c1dee/O-2_R-2" in new["group_addresses"]["1/1/1"]["communication_object_ids"]
    assert not any("angelegt" in m for m in messages)


def test_objects_the_application_does_not_know_are_skipped_and_reported() -> None:
    new, messages = adopt(RAW, "1.1.7", {(99, "1/1/9")})
    assert new["devices"]["929a318b0985597bb2521292262c1dee"]["communication_object_ids"] == []
    assert any("Objekt 99" in m and "unbekannt" in m for m in messages)


def test_replacing_a_device_removes_its_old_objects_but_keeps_a_name_the_user_chose() -> None:
    new, messages = adopt(RAW, "1.1.2", {(1, "1/1/9")})
    assert new["devices"]["d956304dff2b56398d1da7d0929d43d1"]["name"] == "Taster"
    assert "d956304dff2b56398d1da7d0929d43d1/O-1" not in new["communication_objects"]
    assert "d956304dff2b56398d1da7d0929d43d1/O-1" not in new["group_addresses"]["1/1/1"]["communication_object_ids"]
    assert any("ersetzt" in m for m in messages)


def test_a_placeholder_name_is_replaced_by_the_product_name() -> None:
    raw = copy.deepcopy(RAW)
    raw["devices"]["d956304dff2b56398d1da7d0929d43d1"]["name"] = raw["devices"]["d956304dff2b56398d1da7d0929d43d1"]["hardware_name"]
    new, _ = adopt(raw, "1.1.2", {(1, "1/1/9")})
    assert new["devices"]["d956304dff2b56398d1da7d0929d43d1"]["name"] == "Switch Actuator"


def test_without_a_clear_product_the_project_keeps_hardware_and_order_number_of_the_same_application() -> None:
    raw = copy.deepcopy(RAW)
    raw["devices"]["d956304dff2b56398d1da7d0929d43d1"].update(application="M-0001_A-1", hardware_name="AKS-1210.03 Switch Actuator", order_number="AKS-1210.03")
    new, _ = adopt(raw, "1.1.2", {(1, "1/1/9")}, product=None)
    assert (new["devices"]["d956304dff2b56398d1da7d0929d43d1"]["hardware_name"], new["devices"]["d956304dff2b56398d1da7d0929d43d1"]["order_number"]) == ("AKS-1210.03 Switch Actuator", "AKS-1210.03")
    other, _ = adopt(RAW, "1.1.2", {(1, "1/1/9")}, product=None)  # a different application: nothing to keep
    assert other["devices"]["d956304dff2b56398d1da7d0929d43d1"]["order_number"] == ""


def test_the_order_info_is_recorded_with_the_adoption() -> None:
    tables = DeviceTables(None, ("1/1/9",), frozenset({(1, "1/1/9")}))
    new, _ = adopt_device(RAW, "1.1.7", mask=0x07B0, program=PROGRAM, tables=tables, app=app_from(""), order_info="0816S")
    assert new["devices"]["929a318b0985597bb2521292262c1dee"]["adopted_from_device"]["order_info"] == "0816S"


def test_the_hardware_name_falls_back_to_the_product_text() -> None:
    new, _ = adopt(RAW, "1.1.7", {(1, "1/1/9")}, product=ProductInfo("", "Time Switch", "ORD-2"))
    assert new["devices"]["929a318b0985597bb2521292262c1dee"]["hardware_name"] == "Time Switch"


def test_the_original_is_untouched_and_the_result_is_a_valid_project() -> None:
    before = copy.deepcopy(RAW)
    new, _ = adopt(RAW, "1.1.2", {(1, "1/1/9"), (2, "9/9/9")})
    assert RAW == before
    model = ProjectModel(new)
    assert {o.number for o in model.objects.values() if o.device == "d956304dff2b56398d1da7d0929d43d1"} == {1, 2}
    assert model.group_addresses["1/1/9"].participants[0].device == "d956304dff2b56398d1da7d0929d43d1"


def test_adopting_twice_gives_the_same_result() -> None:
    once, _ = adopt(RAW, "1.1.7", {(1, "1/1/9"), (2, "9/9/9")})
    twice, _ = adopt(once, "1.1.7", {(1, "1/1/9"), (2, "9/9/9")})
    assert once["devices"] == twice["devices"] and once["group_addresses"] == twice["group_addresses"]
    assert once["communication_objects"] == twice["communication_objects"]
