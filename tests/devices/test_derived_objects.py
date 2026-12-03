"""The objects of a device follow its product data and its parameter values. The profile holds them, with their flags."""
import copy
from xml.etree import ElementTree

from conftest import RAW
from devices.test_adopt import fixed_new_device_id  # noqa: F401  (autouse fixture)
from application_fixtures import A, app_from, app_xml, choose_xml

from knxplain.devices.adoption import adopt_device
from knxplain.devices.objects import active_refs, reconcile_objects
from knxplain.devices.reader import ProgramVersion
from knxplain.devices.tables import DeviceTables
from knxplain.products.application import Application

MODE = f"{A}_P-1_R-1"
DYNAMIC = f'<ComObjectRefRef RefId="{A}_O-1_R-1"/>' + choose_xml("P-1_R-1", f'<when test="1"><ComObjectRefRef RefId="{A}_O-2_R-2"/></when>')
DEVICE = "929a318b0985597bb2521292262c1dee"
ENUMERATION = (f'<ParameterTypes><ParameterType Id="{A}_PT-E" Name="E"><TypeRestriction Base="Value" SizeInBit="8">'
               f'<Enumeration Text="0" Value="0" Id="{A}_PT-E_EN-0"/><Enumeration Text="1" Value="1" Id="{A}_PT-E_EN-1"/>'
               '</TypeRestriction></ParameterType></ParameterTypes>')


def adopted(links=frozenset()):
    return adopt_device(copy.deepcopy(RAW), "1.1.7", mask=0x07B0, program=ProgramVersion(1, 1, 1), tables=DeviceTables(None, ("1/1/9",), links),
                        app=app_from(DYNAMIC), manufacturer_name="Acme")[0]


def test_the_defaults_of_the_product_decide_without_a_reading() -> None:
    assert list(active_refs(app_from(DYNAMIC))) == [1]
    raw = adopted()
    assert [o.split("/", 1)[1] for o in raw["devices"][DEVICE]["communication_object_ids"]] == ["O-1_R-1"]
    entry = raw["communication_objects"][f"{DEVICE}/O-1_R-1"]
    assert entry["text"] == "Switch" and entry["flags"]["write"] is True and entry["group_address_links"] == []
    assert not {"name", "description", "module_def", "channel", "object_size", "dpas", "free"} & set(entry)


def test_the_parameter_values_of_a_reading_add_and_remove_objects() -> None:
    raw = adopted()
    changed, notes = reconcile_objects(raw, DEVICE, app_from(DYNAMIC), {MODE: "1"})
    assert f"{DEVICE}/O-2_R-2" in changed["devices"][DEVICE]["communication_object_ids"] and "Objekt 2" in notes[0]
    back, notes = reconcile_objects(changed, DEVICE, app_from(DYNAMIC), {MODE: "0"})
    assert f"{DEVICE}/O-2_R-2" not in back["communication_objects"] and "entfernt" in notes[0]
    assert reconcile_objects(raw, DEVICE, app_from(DYNAMIC), {MODE: "0"})[1] == []


def test_an_inactive_object_with_a_link_or_changed_flags_stays() -> None:
    changed, _ = reconcile_objects(adopted(), DEVICE, app_from(DYNAMIC), {MODE: "1"})
    linked = copy.deepcopy(changed)
    linked["communication_objects"][f"{DEVICE}/O-2_R-2"]["group_address_links"] = ["1/1/9"]
    kept, notes = reconcile_objects(linked, DEVICE, app_from(DYNAMIC), {MODE: "0"})
    assert f"{DEVICE}/O-2_R-2" in kept["communication_objects"] and "bleibt" in notes[0]
    flagged = copy.deepcopy(changed)
    flagged["communication_objects"][f"{DEVICE}/O-2_R-2"]["flags"]["read"] = True
    assert f"{DEVICE}/O-2_R-2" in reconcile_objects(flagged, DEVICE, app_from(DYNAMIC), {MODE: "0"})[0]["communication_objects"]


def test_a_link_to_an_inactive_object_creates_the_object_anyway() -> None:
    raw = adopted(frozenset({(2, "1/1/9")}))
    assert raw["communication_objects"][f"{DEVICE}/O-2_R-2"]["group_address_links"] == ["1/1/9"]


SWITCHED = choose_xml("P-1_R-1", f'<when test="0"><ComObjectRefRef RefId="{A}_O-1_R-1"/></when>',
                   f'<when test="1"><ComObjectRefRef RefId="{A}_O-1_R-3"/></when>')


def test_a_reading_never_reports_the_same_object_as_created_and_as_no_longer_active() -> None:
    """testone 1.1.7 (07B0) style: object 1 is linked under the reference an older activation chose (R-3). The
    reading activates object 1 under another reference (R-1, here by the manufacturer default of `mode`)."""
    from knxplain.configuration.reading_reconcile import reconcile_project_with_reading
    app = app_from(SWITCHED)
    raw = adopt_device(copy.deepcopy(RAW), "1.1.7", mask=0x07B0, program=ProgramVersion(1, 1, 1),
                       tables=DeviceTables(None, ("1/1/9",), frozenset({(1, "1/1/9")})), app=app,
                       manufacturer_name="Acme", values={MODE: "1"})[0]
    assert [o.split("/", 1)[1] for o in raw["devices"][DEVICE]["communication_object_ids"]] == ["O-1_R-3"]
    new, notes = reconcile_project_with_reading(raw, DEVICE, app, {"tables": {"links": [[1, "1/1/9"]]}}, {})
    objects = [new["communication_objects"][o] for o in new["devices"][DEVICE]["communication_object_ids"]]
    assert [o["number"] for o in objects] == [1] and objects[0]["group_address_links"] == ["1/1/9"]
    assert not [note for note in notes if note.startswith("Objekt 1")], notes


def test_the_reading_keeps_an_object_that_only_the_device_links_decide_without_a_contradicting_note() -> None:
    """Synthetic: `mode` has no memory location and no default, but is enumerable (0/1). The device links
    object 2, which only mode 1 activates, so the device-first resolution fixes mode = 1 and object 2 is active."""
    from knxplain.configuration.activation_resolution import resolve_activation
    from knxplain.configuration.reading_reconcile import reconcile_project_with_reading
    xml = app_xml(DYNAMIC, extra_static=ENUMERATION).replace(f'<Parameter Id="{A}_P-1" Name="mode" Value="0"/>',
                                                             f'<Parameter Id="{A}_P-1" Name="mode" ParameterType="{A}_PT-E"/>')
    app = Application(ElementTree.fromstring(xml))
    raw = adopt_device(copy.deepcopy(RAW), "1.1.7", mask=0x07B0, program=ProgramVersion(1, 1, 1),
                       tables=DeviceTables(None, ("1/1/9",), frozenset({(2, "1/1/9")})), app=app,
                       manufacturer_name="Acme", values={})[0]
    assert resolve_activation(app, {}, {2}).numbers[2] is True
    new, notes = reconcile_project_with_reading(raw, DEVICE, app, {"tables": {"links": [[2, "1/1/9"]]}}, {})
    assert f"{DEVICE}/O-2_R-2" in new["devices"][DEVICE]["communication_object_ids"]
    assert not [note for note in notes if note.startswith("Objekt 2")], notes
