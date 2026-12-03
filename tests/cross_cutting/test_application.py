import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest

from knxplain.configuration.group_objects import FLAGS
from knxplain.products.application import Application, ProductInfo, application_entry, closest_application, find_application, index_applications, list_applications, pick_product, read_manufacturer_name, read_mask_version, read_product, read_products, when_matches

from application_fixtures import (A, HARDWARE, MASTER, app_from as _app, app_xml as _app_xml,  # noqa: E402
                                  choose_xml as _choose, object_ref as _ref, product_database as _database)


def test_entry_path() -> None:
    assert application_entry("M-0008_A-20CD-11-67E4") == "M-0008/M-0008_A-20CD-11-67E4.xml"


@pytest.mark.parametrize(
    ("test", "value", "expected"),
    [("1", "1", True), ("1", "2", False), ("1 2 3", "3", True), (">0", "5", True), (">0", "0", False),
     (">=5", "5", True), ("<5", "5", False), ("!=5", "4", True), ("!=5", "5", False), ("=1", "1", True),
     ("1", None, False), ("1", "01", True), ("abc", "abc", True), ("<5", "abc", False)],
)
def test_test_expressions(test: str, value: str | None, expected: bool) -> None:
    assert when_matches(test, value) is expected


def test_reads_names_defaults_and_object_refs() -> None:
    app = _app("")
    assert (app.id, app.name, app.mask_version) == (A, "Test", 0x07B0)
    assert app.defaults[f"{A}_P-1_R-1"] == "0"
    assert app.defaults[f"{A}_P-1_R-3"] == "5"
    assert app.defaults[f"{A}_UP-2_R-2"] == "1"
    switch = app.object_ref(f"{A}_O-1_R-1")
    assert (switch.number, switch.text, switch.function_text) == (1, "Switch", "On/Off")
    assert (switch.datapoint_types, switch.sends, switch.receives) == (("1.001",), False, True)
    status = app.object_ref(f"{A}_O-2_R-2")
    assert (status.text, status.datapoint_types, status.sends) == ("Override", ("1.011", "9"), True)
    assert app.object_ref(f"{A}_O-1_R-3").function_text == "Inverted"
    assert app.object_ref("missing") is None


def test_reads_object_size_priority_and_default_flags_with_ref_over_base() -> None:
    xml = _app_xml("").replace(
        '<ComObject Id="{A}_O-1" Number="1"'.replace("{A}", A),
        f'<ComObject Id="{A}_O-1" Number="1" ObjectSize="1 Bit" Priority="Low" CommunicationFlag="Enabled"'
        ' ReadFlag="Enabled" UpdateFlag="Enabled" ReadOnInitFlag="Disabled"',
    ).replace(
        f'<ComObjectRef Id="{A}_O-1_R-3" RefId="{A}_O-1"',
        f'<ComObjectRef Id="{A}_O-1_R-3" RefId="{A}_O-1" ObjectSize="2 Bytes" Priority="Alert"'
        ' CommunicationFlag="Disabled" ReadOnInitFlag="Enabled"',
    )
    app = Application(ElementTree.fromstring(xml))
    base = app.object_ref(f"{A}_O-1_R-1")
    assert (base.object_size, base.priority) == ("1 Bit", "Low")
    assert base.default_flags == {"communication": True, "read": True, "write": True, "transmit": False,
                                  "update": True, "read_on_init": False}
    override = app.object_ref(f"{A}_O-1_R-3")
    assert (override.object_size, override.priority) == ("2 Bytes", "Alert")
    assert override.default_flags == {"communication": False, "read": True, "write": True, "transmit": False,
                                      "update": True, "read_on_init": True}
    assert (override.sends, override.receives) == (False, True)


def test_object_without_size_and_flags_has_no_size_and_all_flags_off() -> None:
    xml = _app_xml("").replace(' WriteFlag="Disabled" TransmitFlag="Enabled"', "")
    status = Application(ElementTree.fromstring(xml)).object_ref(f"{A}_O-2_R-2")
    assert status.object_size is None
    assert status.default_flags == {name: False for name in FLAGS}


def test_priority_defaults_to_low_when_neither_ref_nor_base_declares_it() -> None:
    app = _app("")
    assert app.object_ref(f"{A}_O-1_R-1").priority == "Low"
    assert app.object_ref(f"{A}_O-2_R-2").priority == "Low"


def test_choose_picks_matching_when_and_falls_back_to_default() -> None:
    dynamic = _choose(
        "P-1_R-1",
        f'<when test="0">{_ref("O-1_R-1")}</when>',
        f'<when test="1 2">{_ref("O-2_R-2")}</when>',
        f'<when default="true">{_ref("O-1_R-3")}</when>',
    )
    app = _app(dynamic)
    key = f"{A}_P-1_R-1"
    assert app.visible_object_refs() == {f"{A}_O-1_R-1"}
    assert app.visible_object_refs({key: "2"}) == {f"{A}_O-2_R-2"}
    assert app.visible_object_refs({key: "9"}) == {f"{A}_O-1_R-3"}


def test_choose_without_match_and_without_default_shows_nothing() -> None:
    app = _app(_choose("P-1_R-1", f'<when test="7">{_ref("O-1_R-1")}</when>'))
    assert app.visible_object_refs() == set()


def test_nested_choose_and_union_default() -> None:
    inner = _choose("UP-2_R-2", f'<when test="1">{_ref("O-2_R-2")}</when>')
    app = _app(_choose("P-1_R-1", f'<when test="0">{_ref("O-1_R-1")}{inner}</when>'))
    assert app.visible_object_refs() == {f"{A}_O-1_R-1", f"{A}_O-2_R-2"}
    assert app.visible_object_refs({f"{A}_UP-2_R-2": "0"}) == {f"{A}_O-1_R-1"}


def test_ref_level_default_overrides_parameter_default() -> None:
    app = _app(_choose("P-1_R-3", f'<when test="5">{_ref("O-1_R-1")}</when>'))
    assert app.visible_object_refs() == {f"{A}_O-1_R-1"}


def test_assign_copies_values_for_later_choices() -> None:
    assign = f'<Assign TargetParamRefRef="{A}_P-1_R-1" Value="2"/>'
    dynamic = assign + _choose("P-1_R-1", f'<when test="2">{_ref("O-2_R-2")}</when>')
    assert _app(dynamic).visible_object_refs() == {f"{A}_O-2_R-2"}
    copy = f'<Assign TargetParamRefRef="{A}_P-1_R-1" SourceParamRefRef="{A}_P-1_R-3"/>'
    dynamic = copy + _choose("P-1_R-1", f'<when test="5">{_ref("O-1_R-1")}</when>')
    assert _app(dynamic).visible_object_refs() == {f"{A}_O-1_R-1"}


MODULE_DEFS = f"""<ModuleDefs><ModuleDef Id="{A}_MD-1" Name="Channel">
  <Arguments>
    <Argument Id="{A}_MD-1_A-1" Name="ObjNumberBase" Allocates="12"/>
    <Argument Id="{A}_MD-1_A-2" Name="ChNo" Type="Text"/>
  </Arguments>
  <Static>
    <Parameters><Parameter Id="{A}_MD-1_P-1" Name="func" Value="1"/></Parameters>
    <ParameterRefs><ParameterRef Id="{A}_MD-1_P-1_R-1" RefId="{A}_MD-1_P-1"/></ParameterRefs>
    <ComObjects><ComObject Id="{A}_MD-1_O-1" Number="0" Text="Channel {{{{ChNo}}}}" FunctionText="Switch" WriteFlag="Enabled"/></ComObjects>
    <ComObjectRefs><ComObjectRef Id="{A}_MD-1_O-1_R-1" RefId="{A}_MD-1_O-1"/></ComObjectRefs>
  </Static>
  <Dynamic><choose ParamRefId="{A}_MD-1_P-1_R-1"><when test="1"><ComObjectRefRef RefId="{A}_MD-1_O-1_R-1"/></when></choose></Dynamic>
</ModuleDef></ModuleDefs>"""


def _modular_app() -> Application:
    modules = "".join(
        f'<Module Id="{A}_MD-1_M-{n}" RefId="{A}_MD-1" Name="Ch"><NumericArg RefId="{A}_MD-1_A-1" Value="{base}"/>'
        f'<TextArg RefId="{A}_MD-1_A-2" Value="{name}"/></Module>'
        for n, base, name in ((1, 12, "B"), (4, 24, "C"))
    )
    return _app(modules, module_defs=MODULE_DEFS)


def test_modules_get_numbers_and_names_from_their_arguments() -> None:
    app = _modular_app()
    assert app.has_modules
    first = app.object_ref(f"{A}_MD-1_M-1_MI-1_O-1_R-1")
    second = app.object_ref(f"{A}_MD-1_M-4_MI-1_O-1_R-1")
    assert (first.number, first.text) == (12, "Channel B")
    assert (second.number, second.text) == (24, "Channel C")


def test_module_visibility_uses_module_scoped_parameter_values() -> None:
    app = _modular_app()
    b, c = f"{A}_MD-1_M-1_MI-1_O-1_R-1", f"{A}_MD-1_M-4_MI-1_O-1_R-1"
    assert app.visible_object_refs() == {b, c}
    assert app.visible_object_refs({f"{A}_MD-1_M-4_MI-1_P-1_R-1": "0"}) == {b}


def test_application_without_modules() -> None:
    assert not _app("").has_modules


def _archive(tmp_path: Path, xml: str) -> Path:
    path = tmp_path / "p.knxproj"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"M-0001/{A}.xml", xml)
    return path




def test_product_is_found_through_the_hardware_to_program_link(tmp_path: Path) -> None:
    path = _database(tmp_path)
    assert read_product(path, A) == ProductInfo("Hw One", "Product One", "ORD1")
    assert read_product(path, "M-0001_A-9-9") == ProductInfo("", "Product Two", "ORD2")
    assert read_product(path, "M-0001_A-7") is None


def test_explicit_application_reference_wins_over_hardware_link_id(tmp_path: Path) -> None:
    path = _database(tmp_path)
    hardware = HARDWARE.replace('Id="M-0001_H-1-1_HP-1"/>',
                                'Id="M-0001_H-1-1_HP-1"><ApplicationProgramRef RefId="M-0001_A-other"/></Hardware2Program>')
    # An unrelated Hardware2Program ID must still resolve through RefId.
    hardware = hardware.replace('Id="M-0001_H-2-1_HP-9-9"/>',
                                f'Id="unrelated"><ApplicationProgramRef RefId="{A}"/></Hardware2Program>')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("M-0001/Hardware.xml", hardware)
    assert read_products(path, A) == [ProductInfo("", "Product Two", "ORD2")]
    assert read_products(path, "M-0001_A-other") == [ProductInfo("Hw One", "Product One", "ORD1")]


def test_read_products_returns_all_products_sharing_an_application(tmp_path: Path) -> None:
    path = tmp_path / "shared.knxprod"
    shared = HARDWARE.replace('HP-9-9', 'HP-1').replace('Name=""', 'Name="Hw Two"')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"M-0001/{A}.xml", _app_xml(""))
        archive.writestr("M-0001/Hardware.xml", shared)
    assert read_products(path, A) == [ProductInfo("Hw One", "Product One", "ORD1"), ProductInfo("Hw Two", "Product Two", "ORD2")]
    assert read_product(path, A) is None  # not unique, so no single product is claimed


def test_order_info_picks_the_clearly_best_matching_product() -> None:
    sixteen = ProductInfo("H", "AKS-0816.03 16A", "AKS-0816.03")
    ten = ProductInfo("H", "AKS-0810.03 10A", "AKS-0810.03")
    assert pick_product([sixteen, ten], "0816S") == sixteen
    assert pick_product([sixteen, ten], "0810T") == ten
    router, interface = ProductInfo("H", "Router", "SCN-IP100.03"), ProductInfo("H", "Interface", "SCN-IP000.03")
    assert pick_product([interface, router], "PIP100") == router


def test_order_info_refuses_to_guess() -> None:
    sixteen = ProductInfo("H", "a", "AKS-0816.03")
    ten = ProductInfo("H", "b", "AKS-0810.03")
    assert pick_product([sixteen, ten], "") is None  # nothing to go on
    assert pick_product([sixteen, ten], "AKS") is None  # too short to mean anything
    assert pick_product([sixteen, ten], "0813") is None  # equally far from both
    assert pick_product([], "0816") is None
    assert pick_product([sixteen], "") == sixteen  # a single candidate needs no help


def test_manufacturer_name_comes_from_the_master_data(tmp_path: Path) -> None:
    path = _database(tmp_path)
    assert read_manufacturer_name(path, "M-0001") == "Acme" and read_manufacturer_name(path, "M-0002") == "Other"
    assert read_manufacturer_name(path, "M-0099") is None


def test_find_application_matches_manufacturer_number_and_version(tmp_path: Path) -> None:
    right, other = _database(tmp_path, "right.knxprod"), _database(tmp_path, "other.knxprod", number="5", version="1")
    assert find_application([other, right], 0x0001, 311, 32) == (right, A)
    assert find_application([other, right], 0x0002, 311, 32) is None
    assert find_application([other, right], 0x0001, 311, 33) is None


def test_index_maps_what_a_device_reports_to_the_product_database(tmp_path: Path) -> None:
    first, second = _database(tmp_path, "a.knxprod"), _database(tmp_path, "b.knxprod", number="5", version="1")
    broken = tmp_path / "broken.knxprod"
    broken.write_bytes(b"not a zip")
    index = index_applications([first, second, broken, tmp_path / "missing.knxprod"])
    assert set(index) == {(1, 311, 32), (1, 5, 1)}
    assert index[(1, 311, 32)] == {"file": first, "id": A, "name": "Test"}


def test_the_closest_version_is_used_when_the_exact_one_is_missing() -> None:
    def entry(name: str) -> dict:
        return {"file": Path(name), "id": name, "name": name}

    index = {(1, 5, 50): entry("v50"), (1, 5, 67): entry("v67"), (1, 5, 68): entry("v68"), (1, 6, 67): entry("other"), (2, 5, 67): entry("maker")}
    assert closest_application(index, 1, 5, 67) == (index[(1, 5, 67)], 67)  # exact wins
    assert closest_application(index, 1, 5, 66) == (index[(1, 5, 67)], 67)  # nearest
    assert closest_application(index, 1, 5, 40) == (index[(1, 5, 50)], 50)
    assert closest_application({(1, 5, 66): entry("v66"), (1, 5, 68): entry("v68")}, 1, 5, 67)[1] == 68  # tie: the higher version
    assert closest_application(index, 1, 7, 1) is None and closest_application(index, 3, 5, 1) is None


def test_index_keeps_the_first_file_for_the_same_application(tmp_path: Path) -> None:
    first, second = _database(tmp_path, "a.knxprod"), _database(tmp_path, "b.knxprod")
    assert index_applications([first, second])[(1, 311, 32)]["file"] == first


def test_object_refs_returns_a_copy() -> None:
    app = _app("")
    refs = app.object_refs()
    refs.clear()
    assert app.object_ref(f"{A}_O-1_R-1") is not None


def test_list_applications_reads_the_headers_of_a_file(tmp_path: Path) -> None:
    xml = _app_xml("").replace('Name="Test"', 'Name="Test" ApplicationNumber="311" ApplicationVersion="32" Hash="abc"')
    (header,) = list_applications(_archive(tmp_path, xml))
    assert (header["Id"], header["ApplicationNumber"], header["ApplicationVersion"], header["Hash"]) == (A, "311", "32", "abc")
    assert header["Name"] == "Test" and header["MaskVersion"] == "MV-07B0"


def test_load_and_mask_from_archive(tmp_path: Path) -> None:
    path = _archive(tmp_path, _app_xml(""))
    assert read_mask_version(path, A) == 0x07B0
    assert Application.load(path, A).name == "Test"
    assert read_mask_version(path, "M-0001_A-9") is None
    assert Application.load(path, "M-0001_A-9") is None


def test_malformed_or_missing_mask_returns_none(tmp_path: Path) -> None:
    assert read_mask_version(_archive(tmp_path, _app_xml("").replace("MV-07B0", "oops")), A) is None
    assert read_mask_version(_archive(tmp_path, _app_xml("").replace(' MaskVersion="MV-07B0"', "")), A) is None
