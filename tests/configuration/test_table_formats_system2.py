"""System 2 and System 300 Legacy formatters on synthetic applications and bytes (docs/developer/configuration/communication-tables.md).

There are no captured System 2 or System 300 devices. Every expected byte string below is derived by hand from
§System2, §System300Legacy, §PackObjectFlags and §MoveSendingAssociationsToReservedSlots.
"""
import pytest
from xml.etree import ElementTree

from knxplain.configuration.communication_tables import CommunicationTables, GroupObject
from knxplain.configuration.group_objects import FLAGS
from knxplain.configuration.table_formats import TableCapacityError, formatter_for
from knxplain.configuration.table_formats.base import TableBytes
from knxplain.configuration.table_formats.system2 import System2, System300Legacy
from knxplain.products.application import Application

A = 'M-0001_A-1'
ALL_OFF = dict.fromkeys(FLAGS, False)
BCU2, LEGACY = 'MV-0020', 'MV-0300-01000000000000000000'
# Nominal tables: addresses at 0x116, associations at 0x11D (behind two addresses), objects at 0x200
LOCATIONS = {'address': 0x116, 'association': 0x11D, 'objects': 0x200}


def _app(mask=BCU2, *, addresses=4, associations=4, static='', procedures='', dynamic=False, objects_data=''):
    """`objects_data` is the product content (`Data`, `Mask`) of the object table segment."""
    xml = f"""<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData><Manufacturer RefId="M-0001">
<ApplicationPrograms><ApplicationProgram Id="{A}" Name="Test" MaskVersion="{mask}"
  DynamicTableManagement="{'true' if dynamic else 'false'}"><Static>
  <Code>
    <AbsoluteSegment Id="{A}_AS-0116" Address="278" Size="11"/>
    <AbsoluteSegment Id="{A}_AS-011D" Address="285" Size="9"/>
    <AbsoluteSegment Id="{A}_AS-0200" Address="512" Size="11">{objects_data}</AbsoluteSegment>
  </Code>
  <AddressTable CodeSegment="{A}_AS-0116" Offset="0" MaxEntries="{addresses}"/>
  <AssociationTable CodeSegment="{A}_AS-011D" Offset="0" MaxEntries="{associations}"/>
  <ComObjectTable CodeSegment="{A}_AS-0200" Offset="0"/>
  {static}
  <LoadProcedures><LoadProcedure>{procedures}</LoadProcedure></LoadProcedures>
</Static></ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return Application(ElementTree.fromstring(xml))


def _object(number, active=False, flags=None, priority=0, size=0):
    return GroupObject(number, active, {**ALL_OFF, **(flags or {})}, priority, size)


def _tables(objects, addresses=(), associations=()):
    return CommunicationTables(tuple(objects), tuple(addresses), tuple(associations), frozenset())


def _base(address='03110109000901', association='00', objects='03ab' + '000000' * 3, locations=None):
    return TableBytes(bytes.fromhex(address), bytes.fromhex(association), bytes.fromhex(objects),
                      dict(LOCATIONS if locations is None else locations))


THREE = [_object(0), _object(1, True, {'communication': True, 'transmit': True}), _object(2, True)]
EASY = '<Options EasyCtrlModeModeStyleEmptyGroupComTables="true"/>'


def test_registry_returns_system2_for_bcu2_and_the_legacy_formatter_for_memory_format_system300():
    assert formatter_for(_app()) == System2()
    assert formatter_for(_app(LEGACY)) == System300Legacy()


def test_address_table_at_0x116_counts_own_address_plus_group_addresses_and_keeps_the_own_address():
    tables = _tables(THREE, addresses=[0x0900, 0x0901, 0x0A00])
    result = System2().format(_app(), tables, _base(address='03110109000901ffff'))
    assert result.address == bytes.fromhex('04110109000901' + '0a00')
    assert result.locations == LOCATIONS


def test_sending_association_takes_the_reserved_slot_of_its_object_and_free_slots_hold_0xfe():
    tables = _tables(THREE, addresses=[0x0900], associations=[(0, 1, True), (0, 2, False)])
    result = System2().format(_app(), tables, _base(association='00' + 'ee' * 8))
    assert result.association == bytes.fromhex('04' + 'fe00' + '0101' + 'fe02' + '0102')


def test_free_slot_takes_an_appended_association_whose_address_is_in_no_reserved_slot():
    tables = _tables(THREE, addresses=[0x0900, 0x0901], associations=[(0, 1, True), (1, 0, False), (1, 2, False)])
    result = System2().format(_app(), tables, _base(association='00' + 'ee' * 8))
    assert result.association == bytes.fromhex('04' + '0200' + '0101' + 'fe02' + '0202')


def test_reserved_slots_take_non_sending_associations_in_project_order_without_a_sort():
    """S2:1755 then S2:1437: SortGroupAddressTable and MoveSendingAssociationsToReservedSlots, no SortAssociationTable."""
    tables = _tables(THREE, addresses=[0x0900, 0x0901], associations=[(1, 2, False), (0, 2, False)])
    result = System2().format(_app(), tables, _base(association='00' + 'ee' * 8))
    assert result.association == bytes.fromhex('03' + '0202' + '0102' + 'fe02' + 'eeee')


def test_eib_easy_style_writes_no_reserved_slots():
    objects = [_object(n, False, {'communication': True}) for n in range(3)]
    plain = System2().format(_app(), _tables(objects), _base(association='00eeeeee'))
    easy = System2().format(_app(static=EASY), _tables(objects), _base(association='00eeeeee'))
    assert plain.association == bytes.fromhex('03' + 'fe00' + 'fe01' + 'fe02')
    assert easy.association == bytes.fromhex('00eeeeee')


def test_object_entries_have_three_bytes_and_active_objects_keep_bit_0x20_and_the_upper_type_bits():
    base = _base(objects='02ab' + '12' + '20' + 'c0' + '56' + '00' + '40')
    objects = [_object(0, True, {'transmit': True, 'communication': True}, 3, 7),
               _object(1, True, {'read_on_init': True, 'write': True}, 1, 8)]
    result = System2().format(_app(), _tables(objects), base)
    assert result.objects == bytes.fromhex('02ab' + '12' + '67' + 'c7' + '56' + '11' + '48')


def test_inactive_object_writes_its_configuration_byte_and_keeps_its_type_byte():
    base = _base(objects='02ab' + '12' + 'fb' + 'ab' + '56' + '04' + 'cd')
    objects = [_object(0, False, {'transmit': True}, 3, 7), _object(1, False, {}, 1, 9)]
    result = System2().format(_app(), _tables(objects), base)
    assert result.objects == bytes.fromhex('02ab' + '12' + '63' + 'ab' + '56' + '01' + 'cd')


def test_object_count_is_the_list_length_and_the_ram_flag_pointer_stays():
    result = System2().format(_app(), _tables([_object(0), _object(1)]), _base(objects='03ab' + '000000' * 2 + 'eeeeee'))
    assert result.objects == bytes.fromhex('02ab' + '000000' * 2 + 'eeeeee')


@pytest.mark.parametrize('formatter', [System2(), System300Legacy()])
def test_object_numbering_with_gaps_or_wrong_order_is_rejected(formatter):
    with pytest.raises(ValueError, match='Gruppenobjekt'):
        formatter.format(_app(), _tables([_object(0), _object(2)]), _base())


# ETS-consistent: objects 0 and 1 send from their reserved slots, object 2 has no link (FE), 0901 → object 1 appended
RAW = TableBytes(bytes.fromhex('03110109000901'), bytes.fromhex('04' + '0200' + '0101' + 'fe02' + '0201'),
                 bytes.fromhex('03ab' + '11' + '23' + '00' + '22' + '5f' + 'c7' + '33' + '17' + '00'),
                 dict(LOCATIONS))


def test_parse_refuses_a_linked_object_whose_reserved_slot_does_not_send():
    """ETS gives every linked object one sending link in its reserved slot. Object 1 is linked at position 0 but its
    slot 1 holds FE: the capture breaks the invariant and the rebuild is refused."""
    raw = TableBytes(RAW.address, bytes.fromhex('03' + '0101' + 'fe01' + 'fe02'), RAW.objects, dict(LOCATIONS))
    with pytest.raises(ValueError, match='keine sendende Zuordnung für die Gruppenobjekte 1'):
        System2().parse(_app(), raw)


def test_parse_marks_reserved_slot_entries_as_sending_and_drops_free_slots():
    tables = System2().parse(_app(), RAW)
    assert tables.addresses == (0x0900, 0x0901)
    assert tables.associations == ((1, 0, True), (0, 1, True), (1, 1, False))
    assert [o.active for o in tables.objects] == [True, True, True]
    assert tables.objects[1] == _object(1, True, {'transmit': True, 'write': True, 'read': True,
                                                  'communication': True}, 3, 7)


def test_parse_reads_priority_code_0_as_system_priority_without_warning():
    """KNX Resources §4.18.3.1.2.1: 00 is system priority (decision K2); ETS UnpackObjectFlags would read Alert."""
    raw = TableBytes(RAW.address, RAW.association, bytes.fromhex('03ab' + '1120' + '00' + '2253c7' + '331400'),
                     dict(LOCATIONS))
    tables = System2().parse(_app(), raw)
    assert [o.priority for o in tables.objects] == [0, 3, 0]
    assert tables.warnings == ()
    assert System2().parse(_app(), TableBytes(RAW.address, RAW.association, bytes.fromhex(
        '03ab' + '112300' + '2253c7' + '331700'), dict(LOCATIONS))).warnings == ()


def test_parse_ignores_an_entry_with_an_invalid_address_index_for_activity():
    raw = TableBytes(RAW.address, bytes.fromhex('03' + 'fe00' + 'fe01' + 'fe02'), RAW.objects, dict(LOCATIONS))
    tables = System2().parse(_app(), raw)
    assert tables.associations == ()
    assert [o.active for o in tables.objects] == [False, True, True]


def test_format_of_parsed_bytes_reproduces_them():
    app = _app()
    assert System2().format(app, System2().parse(app, RAW), RAW) == RAW


@pytest.mark.parametrize('addresses,associations,objects', [
    ([0x0900 + n for n in range(5)], [], 1),
    # three associations, but the reserved slots make five entries
    ([0x0900], [(0, 0, False), (0, 1, False), (0, 2, False)], 3),
    ([], [], 256),
])
def test_static_tables_beyond_the_application_capacity_raise_a_capacity_error(addresses, associations, objects):
    tables = _tables([_object(n) for n in range(objects)], addresses, associations)
    with pytest.raises(TableCapacityError):
        System2().format(_app(addresses=4, associations=4), tables, _base())


@pytest.mark.parametrize('mask', [BCU2, LEGACY])
def test_objects_beyond_the_captured_count_are_refused_instead_of_overwriting_following_bytes(mask):
    tables = _tables([_object(n) for n in range(4)])
    with pytest.raises(ValueError, match='nicht alle Objekte'):
        formatter_for(_app(mask)).format(_app(mask), tables, _base(objects='03ab' + '000000' * 3 + 'eeeeee'))


# 11 product bytes of the object table segment: count 03, RAM flag pointer ab, three entries
PRESET_THREE = '<Data>A6sAAAAAAAAAAAA=</Data>'  # 03ab + 9 x 00
PRESET_TWO = '<Data>AqsAAAAAAAAAAAA=</Data>'  # 02ab + 9 x 00
UNMASKED_COUNT = PRESET_THREE + '<Mask>AP////////////8=</Mask>'  # 00 + 10 x ff


@pytest.mark.parametrize('mask', [BCU2, LEGACY])
def test_a_preset_count_byte_that_differs_stays_and_raises_a_warning(mask):
    """ETS S2:1740/2034 and SL:476: the image mask of the count byte is set, so ETS warns and keeps the byte."""
    app = _app(mask, objects_data=PRESET_THREE)
    result = formatter_for(app).format(app, _tables([_object(0), _object(1)]), _base(objects='03ab' + 'ee' * 9))
    assert result.objects == bytes.fromhex('03ab' + 'ee20ee' * 2 + 'eeeeee')
    assert result.warnings == ('Die Gruppenobjekttabelle behält die vorbelegte Anzahl 3 des Produkts, '
                               'die Applikation hat 2 Objekte.',)


@pytest.mark.parametrize('objects_data', ['', PRESET_TWO, UNMASKED_COUNT])
def test_count_byte_is_written_without_preset_or_with_an_equal_preset(objects_data):
    app = _app(objects_data=objects_data)
    result = System2().format(app, _tables([_object(0), _object(1)]), _base(objects='03ab' + 'ee' * 9))
    assert result.objects == bytes.fromhex('02ab' + 'ee20ee' * 2 + 'eeeeee')
    assert result.warnings == ()


def test_more_than_254_addresses_raise_a_capacity_error_even_without_application_limit():
    tables = _tables([_object(0)], [0x0800 + n for n in range(255)])
    with pytest.raises(TableCapacityError):
        System2().format(_app(addresses=1000, associations=1000), tables, _base())


def _dynamic_app(seg_flags='0'):
    procedure = f'<LdCtrlAbsSegment LsmIdx="1" SegType="0" Address="278" Size="7" Access="0" MemType="3" ' \
                f'SegFlags="{seg_flags}"/>'
    return _app(dynamic=True, procedures=procedure)


def test_dynamic_management_moves_the_association_table_directly_behind_the_address_table():
    base = _base(association='010101' + 'ff' * 6)
    tables = _tables([_object(0), _object(1, True)], addresses=[0x0900], associations=[(0, 1, True)])
    result = System2().format(_dynamic_app(), tables, base)
    assert result.address == bytes.fromhex('0211010900')
    assert result.association == bytes.fromhex('02fe000101' + 'ff' * 6)
    assert result.locations['association'] == 0x116 + 5


def test_dynamic_management_with_an_inline_crc_segment_is_rejected():
    tables = _tables([_object(0)], addresses=[0x0900])
    with pytest.raises(ValueError, match='CRC'):
        System2().format(_dynamic_app('128'), tables, _base(association='00' + 'ff' * 8))


LEGACY_PROCEDURES = ('<LdCtrlAbsSegment LsmIdx="1" SegType="0" Address="16384" Size="9" Access="0" MemType="3" '
                     'SegFlags="0"/><LdCtrlAbsSegment LsmIdx="2" SegType="0" Address="16640" Size="9" Access="0" '
                     'MemType="3" SegFlags="0"/>')


def test_legacy_takes_table_locations_from_the_absolute_segments_of_lsm_1_and_2():
    result = System300Legacy().format(_app(LEGACY, procedures=LEGACY_PROCEDURES), _tables(THREE), _base())
    assert result.locations == {'address': 0x4000, 'association': 0x4100, 'objects': 0x200}


def test_legacy_without_absolute_segments_uses_0x116_and_the_nominal_association_table():
    result = System300Legacy().format(_app(LEGACY), _tables(THREE), _base())
    assert result.locations == LOCATIONS


def test_legacy_sorts_associations_sending_first_without_reserved_slots_and_0xfe_for_invalid_indices():
    """SL:439/295: SortAssociationTable (sending first, object, address index)."""
    tables = _tables(THREE, addresses=[0x0900], associations=[(0, 2, False), (253, 0, False), (0, 1, True)])
    result = System300Legacy().format(_app(LEGACY), tables, _base(association='00' + 'ee' * 8))
    assert result.association == bytes.fromhex('03' + '0101' + 'fe00' + '0102' + 'eeee')


def test_legacy_object_entries_match_system2():
    base = _base(objects='02ab' + '12' + '20' + 'c0' + '56' + '00' + '40')
    objects = [_object(0, True, {'transmit': True, 'communication': True}, 3, 7), _object(1, False, {}, 1, 9)]
    result = System300Legacy().format(_app(LEGACY), _tables(objects), base)
    assert result.objects == bytes.fromhex('02ab' + '12' + '67' + 'c7' + '56' + '01' + '40')


def test_legacy_parse_reads_the_sending_block_from_the_sort_order_and_round_trips():
    """The sorted table holds one sending association per object in front, then the others."""
    app = _app(LEGACY)
    raw = TableBytes(RAW.address, bytes.fromhex('03' + '0201' + '0102' + '0101'), RAW.objects, dict(LOCATIONS))
    tables = System300Legacy().parse(app, raw)
    assert tables.associations == ((1, 1, True), (0, 2, True), (0, 1, False))
    assert System300Legacy().format(app, tables, raw) == raw


@pytest.mark.parametrize('addresses,associations', [([0x0900 + n for n in range(5)], []),
                                                    ([0x0900], [(0, 0, False)] * 5)])
def test_legacy_beyond_the_application_capacity_raises_a_capacity_error(addresses, associations):
    with pytest.raises(TableCapacityError):
        System300Legacy().format(_app(LEGACY), _tables(THREE, addresses, associations), _base())


def test_the_device_reader_skips_a_reserved_association_slot_without_address():
    """ETS writes 0xFE for a reserved slot whose object has no address (base.memory_tsap); reading must accept it."""
    from knxplain.devices.masks.memory_tables import ByteTables
    from knxplain.devices.masks.errors import UnsupportedLayout
    address = bytes.fromhex('03110108010802')
    tables = ByteTables(address, bytes.fromhex('0301010202fe02')).decode()
    assert sorted(tables.links) == [(1, '1/0/1'), (2, '1/0/2')]
    with pytest.raises(UnsupportedLayout, match='fehlende Gruppenadresse'):
        ByteTables(address, bytes.fromhex('01fd02')).decode()
