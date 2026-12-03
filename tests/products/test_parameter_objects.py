"""The communication objects of a channel of a device, read from the Dynamic section of the product file under the parameter values.
Read only: nothing is saved, nothing reaches the bus."""
from xml.etree import ElementTree

import pytest

from knxplain.products.application import Application
from knxplain.products.parameters import describe_parameters
from knxplain.projects.parameter_objects import channel_objects

A = "M-0001_A-1"
MODE = f"{A}_P-1_R-1"
XML = f"""<KNX><ApplicationProgram Id="{A}" Name="Test" MaskVersion="MV-07B0">
<Static>
  <ParameterTypes><ParameterType Id="{A}_PT-Mode"><TypeRestriction Base="Value" SizeInBit="8">
    <Enumeration Value="0" Text="Schalten"/><Enumeration Value="1" Text="Dimmen"/></TypeRestriction></ParameterType></ParameterTypes>
  <Parameters><Parameter Id="{A}_P-1" Name="mode" ParameterType="{A}_PT-Mode" Value="0" Text="Funktion"/></Parameters>
  <ParameterRefs><ParameterRef Id="{MODE}" RefId="{A}_P-1"/></ParameterRefs>
  <ComObjectTable>
    <ComObject Id="{A}_O-1" Number="1" Text="Schalten {{{{kanal}}}}" FunctionText="Ein/Aus"/>
    <ComObject Id="{A}_O-2" Number="2" Text="Dimmen relativ" FunctionText="Dimmen"/>
    <ComObject Id="{A}_O-3" Number="3" Text="Status Helligkeit" FunctionText="Status"/>
  </ComObjectTable>
  <ComObjectRefs>
    <ComObjectRef Id="{A}_O-1_R-1" RefId="{A}_O-1"/><ComObjectRef Id="{A}_O-2_R-2" RefId="{A}_O-2"/><ComObjectRef Id="{A}_O-3_R-3" RefId="{A}_O-3"/>
  </ComObjectRefs>
</Static>
<Dynamic>
  <Channel Id="CH-1" Name="Wippe 1" Text="Wippe 1">
    <ParameterRefRef RefId="{MODE}"/>
    <ComObjectRefRef RefId="{A}_O-1_R-1"/>
    <choose ParamRefId="{MODE}"><when test="1"><ComObjectRefRef RefId="{A}_O-2_R-2"/></when></choose>
  </Channel>
  <Channel Id="CH-2" Name="Wippe 2" Text="Wippe 2"><ParameterBlock Id="PB-ST" Text="Status"><ComObjectRefRef RefId="{A}_O-3_R-3"/></ParameterBlock></Channel>
</Dynamic></ApplicationProgram></KNX>"""
KNOWN = {1: {"text": "Wippe 1 schalten", "addresses": [{"address": "1/1/12", "name": "Licht Küche"}]},
         2: {"text": "Wippe 1 dimmen", "addresses": []}}


@pytest.fixture(scope="module")
def application() -> Application:
    return Application(ElementTree.fromstring(XML))


def lookup(number: int):
    return KNOWN.get(number)


def objects(application, channel, **overrides) -> list[dict]:
    return channel_objects(application, describe_parameters(application, overrides), channel, lookup)


def test_the_objects_of_a_channel_are_the_ones_its_dynamic_shows_under_the_values(application) -> None:
    assert [o["number"] for o in objects(application, ["CH-1"])] == [1]
    assert [o["number"] for o in objects(application, ["CH-1"], **{MODE: "1"})] == [1, 2]


def test_the_objects_of_a_channel_by_the_ids_of_the_parameter_tree(application) -> None:
    [mode] = [row for row in describe_parameters(application) if row["id"] == MODE]
    assert [o["number"] for o in objects(application, mode["group_ids"])] == [1]


def test_a_text_path_names_no_channel(application) -> None:
    assert objects(application, ["Wippe 1"]) == [] and objects(application, ["Wippe 2", "Status"]) == []


def test_a_nested_group_belongs_to_its_channel_and_to_itself(application) -> None:
    assert [o["number"] for o in objects(application, ["CH-2"])] == [3]
    assert [o["number"] for o in objects(application, ["CH-2", "PB-ST"])] == [3]
    assert objects(application, ["CH-1", "PB-ST"]) == []


def test_an_unknown_or_empty_channel_has_no_objects(application) -> None:
    assert objects(application, ["Gibt es nicht"]) == []
    assert objects(application, []) == []
    assert objects(application, "x") == []


def test_an_object_carries_its_names_its_addresses_and_whether_the_project_has_it(application) -> None:
    first, second = objects(application, ["CH-1"], **{MODE: "1"})
    assert first == {"number": 1, "label": "Wippe 1 schalten", "function": "Ein/Aus", "present": True, "addresses": [{"address": "1/1/12", "name": "Licht Küche"}]}
    assert second["present"] is True and second["addresses"] == []
    gone = objects(application, ["CH-2"])[0]
    assert gone == {"number": 3, "label": "Status Helligkeit", "function": "Status", "present": False, "addresses": []}


def test_the_product_text_is_the_fallback_without_a_project_object_and_placeholders_are_removed(application) -> None:
    unknown = channel_objects(application, describe_parameters(application, {}), ["CH-1"], lambda number: None)
    assert unknown[0]["label"] == "Schalten" and unknown[0]["present"] is False


def test_the_result_never_depends_on_the_order_of_the_dynamic() -> None:
    first = f'<ComObjectRefRef RefId="{A}_O-1_R-1"/>'
    second = f'<choose ParamRefId="{MODE}"><when test="1"><ComObjectRefRef RefId="{A}_O-2_R-2"/></when></choose>'
    swapped = XML.replace(first + "\n    " + second, second + "\n    " + first)
    assert swapped != XML
    assert [o["number"] for o in objects(Application(ElementTree.fromstring(swapped)), ["CH-1"], **{MODE: "1"})] == [1, 2]
