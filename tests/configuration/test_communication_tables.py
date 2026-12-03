import zipfile
from xml.etree import ElementTree

import pytest

from knxplain.configuration.communication_tables import (CommunicationTables, GroupObject, build_tables,
                                                          reserved_slot_associations, reset_unlinked_communication,
                                                          sending_block, sort_associations)
from knxplain.configuration.group_objects import FLAGS
from knxplain.devices.table_image import FREE_SLOT, is_free_slot
from knxplain.products.application import Application, application_entry

A = "M-0001_A-1"
ALL_OFF = dict.fromkeys(FLAGS, False)
DEFAULT_FLAGS = {**ALL_OFF, "communication": True, "write": True}


def _app(options: str = "") -> Application:
    defaults = 'ObjectSize="1 Byte" Priority="High" CommunicationFlag="Enabled" WriteFlag="Enabled"'
    xml = f"""<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData><Manufacturer RefId="M-0001">
<ApplicationPrograms><ApplicationProgram Id="{A}" Name="Test" MaskVersion="MV-0010"><Static>
  <ComObjectTable>
    <ComObject Id="{A}_O-1" Number="1" {defaults}/>
    <ComObject Id="{A}_O-3" Number="3" {defaults}/>
  </ComObjectTable>
  <ComObjectRefs>
    <ComObjectRef Id="{A}_O-1_R-1" RefId="{A}_O-1"/>
    <ComObjectRef Id="{A}_O-3_R-3" RefId="{A}_O-3" ObjectSize="1 Bit" Priority="Low"/>
  </ComObjectRefs>
  {options}
</Static></ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return Application(ElementTree.fromstring(xml))


def _build(app=None, *, flags=None, links=(), active=frozenset({1, 3}), reset=True) -> CommunicationTables:
    return build_tables(app or _app(), flags=flags or {}, links=list(links), active=set(active), reset_unlinked=reset)


def _communication(tables: CommunicationTables) -> list[bool]:
    return [o.flags["communication"] for o in tables.objects]


def test_object_list_is_indexed_by_number_and_fills_gaps_with_inactive_one_bit_objects() -> None:
    """Gap fillers keep the enum default priority Low (ProjectData.cs:13436, ComObjectPriority Low=0): code 3."""
    tables = _build(active={3}, reset=False)
    gap = GroupObject(number=2, active=False, flags=ALL_OFF, priority=3, size_code=0)
    assert [o.number for o in tables.objects] == [0, 1, 2, 3]
    assert tables.objects[0] == GroupObject(number=0, active=False, flags=ALL_OFF, priority=3, size_code=0)
    assert tables.objects[2] == gap
    assert tables.objects[1] == GroupObject(number=1, active=False, flags=DEFAULT_FLAGS, priority=1, size_code=7)
    assert tables.objects[3] == GroupObject(number=3, active=True, flags=DEFAULT_FLAGS, priority=3, size_code=0)


def test_project_flags_of_active_objects_replace_the_product_defaults() -> None:
    project = {**ALL_OFF, "communication": True, "transmit": True}
    tables = _build(flags={1: project, 3: project}, active={1}, reset=False)
    assert tables.objects[1].flags == project
    assert tables.objects[3].flags == DEFAULT_FLAGS


def test_addresses_are_deduplicated_and_ascending_with_zero_based_association_indices() -> None:
    tables = _build(links=[(3, "1/0/5", False), (1, "1/0/5", True), (1, "0/0/1", False)])
    assert tables.addresses == (0x0001, 0x0805)
    assert set(tables.associations) == {(1, 3, False), (1, 1, True), (0, 1, False)}


def test_associations_keep_project_order_by_object_then_link() -> None:
    """LoadProjectData (CommunicationTables.cs:1371) walks the objects and their connectors; no sort."""
    links = [(3, "0/0/2", False), (1, "0/0/3", False), (1, "0/0/1", False), (3, "0/0/3", True), (1, "0/0/2", True)]
    tables = _build(links=links)
    assert tables.associations == ((2, 1, False), (0, 1, False), (1, 1, True), (1, 3, False), (2, 3, True))


def test_sort_associations_puts_sending_first_then_object_then_address() -> None:
    links = [(3, "0/0/2", False), (1, "0/0/3", False), (1, "0/0/1", False), (3, "0/0/3", True), (1, "0/0/2", True)]
    assert sort_associations(_build(links=links).associations) == (
        (1, 1, True), (2, 3, True), (0, 1, False), (2, 1, False), (1, 3, False))


def test_the_sending_block_holds_the_first_entry_of_every_linked_object() -> None:
    """ETS: every linked object has exactly one sending link; SortAssociationTable puts them first. A table sorted
    by object alone therefore sends on every entry with a new object."""
    table = [(2, 0, False), (7, 7, False), (3, 12, False)]
    assert sending_block(table) == ((2, 0, True), (7, 7, True), (3, 12, True))


def test_the_sending_block_ends_at_a_repeated_object_or_a_descent() -> None:
    table = [(1, 1, False), (0, 2, False), (0, 1, False), (2, 2, False)]
    assert sending_block(table) == ((1, 1, True), (0, 2, True), (0, 1, False), (2, 2, False))


def test_a_linked_object_without_entry_in_the_sending_block_is_refused() -> None:
    """Object 3 has a link but no sending entry: the capture breaks the ETS invariant, so knxplain does not guess."""
    with pytest.raises(ValueError, match='sendende Zuordnung'):
        sending_block([(0, 1, False), (0, 4, False), (1, 3, False)])


@pytest.mark.parametrize("links,associations", [
    pytest.param([(1, "0/0/2", None), (1, "0/0/1", None), (3, "0/0/3", None)],
                 ((1, 1, True), (0, 1, False), (2, 3, True)), id="no_link_of_the_object_is_sending"),
    pytest.param([(1, "0/0/2", None), (1, "0/0/1", True)],
                 ((1, 1, False), (0, 1, True)), id="the_object_has_a_sending_link"),
    pytest.param([(1, "0/0/2", None), (1, "0/0/1", False)],
                 ((1, 1, True), (0, 1, False)), id="the_kept_links_of_the_object_do_not_send"),
])
def test_a_new_connector_is_sending_only_if_no_link_of_its_object_is_sending(links, associations) -> None:
    """LinkGroupAddressOperation.cs:711/796: Send = no connector of the object sends; the transmit flag plays no
    part. `None` marks a link that the device tables do not hold."""
    assert _build(links=links).associations == associations


def test_a_promoted_kept_link_marked_sending_stops_the_new_link_default() -> None:
    """tables._promoted marks the promoted kept link True; a new link of that object then stays non-sending."""
    links = [(1, "0/0/3", None), (1, "0/0/2", True), (1, "0/0/1", False)]
    tables = build_tables(_app(), flags={}, links=links, active={1, 3}, reset_unlinked=True)
    assert tables.associations == ((2, 1, False), (1, 1, True), (0, 1, False))


def test_links_of_inactive_objects_create_no_association_and_no_address() -> None:
    tables = _build(links=[(3, "0/0/1", True), (1, "0/0/2", False)], active={1})
    assert tables.addresses == (0x0002,)
    assert tables.associations == ((0, 1, False),)


def test_reset_clears_communication_of_unlinked_objects_only() -> None:
    tables = _build(links=[(1, "0/0/1", True)], reset=True)
    assert _communication(tables) == [False, True, False, False]


def test_without_reset_communication_flags_stay_as_configured() -> None:
    tables = _build(links=[(1, "0/0/1", True)], reset=False)
    assert _communication(tables) == [False, True, False, True]


def test_eib_easy_option_enables_communication_of_every_object_when_none_is_active() -> None:
    app = _app('<Options EasyCtrlModeModeStyleEmptyGroupComTables="true"/>')
    assert _communication(_build(app, active=set(), reset=True)) == [True, True, True, True]


def test_eib_easy_option_has_no_effect_while_an_object_is_active() -> None:
    app = _app('<Options EasyCtrlModeModeStyleEmptyGroupComTables="true"/>')
    assert _communication(_build(app, active={1}, reset=True)) == [False, False, False, False]


def test_active_object_unknown_to_the_application_is_rejected() -> None:
    with pytest.raises(ValueError):
        _build(active={2})


def test_responders_stay_empty_without_acknowledge_information() -> None:
    assert _build(links=[(1, "0/0/1", True)]).responders == frozenset()


def test_reset_rule_applies_without_an_ex_factory_image() -> None:
    assert reset_unlinked_communication(_app()) is True


def _archived_app(tmp_path, mapping_attributes: str) -> Application:
    hardware = f"""<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData><Manufacturer RefId="M-0001">
<Hardware><Hardware Id="M-0001_H-1"><Hardware2Programs>
<Hardware2Program Id="M-0001_H-1_HP-1" {mapping_attributes}><ApplicationProgramRef RefId="{A}"/></Hardware2Program>
</Hardware2Programs></Hardware></Hardware></Manufacturer></ManufacturerData></KNX>"""
    path = tmp_path / "product.knxprod"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(application_entry(A), ElementTree.tostring(_app().program))
        archive.writestr("M-0001/Hardware.xml", hardware)
    with zipfile.ZipFile(path) as archive:
        return Application.from_archive(archive, A)


def test_reset_rule_applies_for_a_product_mapping_without_loaded_image(tmp_path) -> None:
    assert reset_unlinked_communication(_archived_app(tmp_path, "")) is True


def test_ex_factory_image_of_the_product_is_rejected(tmp_path) -> None:
    app = _archived_app(tmp_path, 'LoadedImage="AAEC" CheckSums="AAEC"')
    with pytest.raises(ValueError, match="Ex-Factory-Abbild"):
        reset_unlinked_communication(app)


def _tables(objects: int, associations: tuple) -> CommunicationTables:
    group = tuple(GroupObject(n, True, ALL_OFF, 0, 0) for n in range(objects))
    return CommunicationTables(objects=group, addresses=(1, 2, 3), associations=associations, responders=frozenset())


def test_reserved_slots_hold_sending_associations_and_append_the_rest() -> None:
    tables = _tables(3, ((1, 0, True), (0, 1, True), (1, 1, True), (0, 2, False)))
    assert reserved_slot_associations(tables) == [(1, 0), (0, 1), (0xFE, 2), (1, 1), (0, 2)]


def test_free_slots_take_appended_associations_whose_address_is_not_reserved() -> None:
    tables = _tables(3, ((0, 1, True), (0, 2, False), (1, 2, False)))
    assert reserved_slot_associations(tables) == [(1, 2), (0, 1), (FREE_SLOT, 2), (0, 2)]


@pytest.mark.parametrize('tsap,count,free', [(0xFE, 3, True), (0xFE, 254, False), (2, 3, False)])
def test_a_free_slot_is_index_0xfe_beyond_the_address_list(tsap, count, free) -> None:
    assert is_free_slot(tsap, count) is free


def _two_ref_app() -> Application:
    second = f'<ComObjectRef Id="{A}_O-1_R-2" RefId="{A}_O-1" ObjectSize="2 Bytes" Priority="Alert" ReadFlag="Enabled"/>'
    xml = ElementTree.tostring(_app().program, encoding="unicode")
    xml = xml.replace("</ns0:ComObjectRefs>", second.replace("<ComObjectRef", "<ns0:ComObjectRef") + "</ns0:ComObjectRefs>")
    return Application(ElementTree.fromstring(f'<ns0:KNX xmlns:ns0="http://knx.org/xml/project/23">{xml}</ns0:KNX>'))


def test_active_ref_decides_size_priority_and_default_flags_of_its_number() -> None:
    app = _two_ref_app()
    first = build_tables(app, flags={}, links=[], active={1}, reset_unlinked=False, active_refs={1: f"{A}_O-1_R-1"})
    assert (first.objects[1].size_code, first.objects[1].priority, first.objects[1].flags) == (7, 1, DEFAULT_FLAGS)
    second = build_tables(app, flags={}, links=[], active={1}, reset_unlinked=False, active_refs={1: f"{A}_O-1_R-2"})
    assert (second.objects[1].size_code, second.objects[1].priority) == (8, 2)
    assert second.objects[1].flags == {**DEFAULT_FLAGS, "read": True}


def test_without_an_active_ref_the_last_ref_of_the_number_applies() -> None:
    tables = build_tables(_two_ref_app(), flags={}, links=[], active=set(), reset_unlinked=False)
    assert (tables.objects[1].size_code, tables.objects[1].priority) == (8, 2)


def test_active_ref_must_belong_to_its_object_number() -> None:
    with pytest.raises(ValueError):
        build_tables(_app(), flags={}, links=[], active={1}, reset_unlinked=False, active_refs={1: f"{A}_O-3_R-3"})
