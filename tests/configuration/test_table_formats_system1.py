"""System 1 (BCU1) formatter on synthetic mask definitions, applications and bytes (docs/developer/configuration/communication-tables.md).

There are no captured System 1 devices. Every expected byte string below is derived by hand from §System1,
§PackObjectFlags and §MoveSendingAssociationsToReservedSlots. The object table flavour comes from the synthetic
mask resource `GroupObjectTable`. Its flavour Bcu1PL also selects the PL address bit, `GroupAddressTable` does not.
"""
import pytest
from xml.etree import ElementTree

from knxplain.configuration.communication_tables import CommunicationTables, GroupObject
from knxplain.configuration.group_objects import FLAGS
from knxplain.configuration.table_formats import TableCapacityError, formatter_for, formatter_name
from knxplain.configuration.table_formats.base import TableBytes
from knxplain.configuration.table_formats.system1 import System1
from knxplain.products.application import Application, bundled_mask_definition

A = 'M-0001_A-1'
NS = 'http://knx.org/xml/project/23'
ALL_OFF = dict.fromkeys(FLAGS, False)
BCU10, BCU11, BCU1PL = 'GroupObjectTable_Bcu10', 'GroupObjectTable_Bcu11', 'GroupObjectTable_Bcu1PL'
TP, PL = 'AddressTable_Bcu1', 'AddressTable_Bcu1PL'
# Nominal tables: addresses at 0x116 with MaxGA 2, associations at 0x11D = 0x116 + 3 + 2 * 2, objects at 0x200
LOCATIONS = {'address': 0x116, 'association': 0x11D, 'objects': 0x200}
EASY = '<Options EasyCtrlModeModeStyleEmptyGroupComTables="true"/>'
PROCEDURE = '<LdCtrlAbsSegment LsmIdx="1" SegType="0" Address="278" Size="7" Access="0" MemType="3" SegFlags="0"/>'


def _mask(objects=BCU11, addresses=TP):
    resources = ''.join(f'<Resource Name="{name}"><ResourceType Length="1" Flavour="{flavour}"/></Resource>'
                        for name, flavour in (('GroupObjectTable', objects), ('GroupAddressTable', addresses))
                        if flavour)
    return ElementTree.fromstring(f'<MaskVersion xmlns="{NS}" Id="MV-0011" ManagementModel="Bcu1">'
                                  f'<HawkConfigurationData><Resources>{resources}</Resources>'
                                  f'</HawkConfigurationData></MaskVersion>')


def _app(objects=BCU11, addresses=TP, *, max_addresses=2, max_associations=4, static='', dynamic=False):
    xml = f"""<KNX xmlns="{NS}"><ManufacturerData><Manufacturer RefId="M-0001">
<ApplicationPrograms><ApplicationProgram Id="{A}" Name="Test" MaskVersion="MV-0011"
  DynamicTableManagement="{'true' if dynamic else 'false'}"><Static>
  <Code>
    <AbsoluteSegment Id="{A}_AS-0116" Address="278" Size="7"/>
    <AbsoluteSegment Id="{A}_AS-011D" Address="285" Size="9"/>
    <AbsoluteSegment Id="{A}_AS-0200" Address="512" Size="11"/>
  </Code>
  <AddressTable CodeSegment="{A}_AS-0116" Offset="0" MaxEntries="{max_addresses}"/>
  <AssociationTable CodeSegment="{A}_AS-011D" Offset="0" MaxEntries="{max_associations}"/>
  <ComObjectTable CodeSegment="{A}_AS-0200" Offset="0"/>
  {static}
  <LoadProcedures><LoadProcedure>{PROCEDURE if dynamic else ''}</LoadProcedure></LoadProcedures>
</Static></ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    app = Application(ElementTree.fromstring(xml))
    app.mask_definition = _mask(objects, addresses)
    return app


def _object(number, active=False, flags=None, priority=0, size=0):
    return GroupObject(number, active, {**ALL_OFF, **(flags or {})}, priority, size)


def _tables(objects, addresses=(), associations=(), responders=()):
    return CommunicationTables(tuple(objects), tuple(addresses), tuple(associations), frozenset(responders))


def _base(address='03110109000901', association='00' + 'ff' * 8, objects='03ab' + '000000' * 3):
    return TableBytes(bytes.fromhex(address), bytes.fromhex(association), bytes.fromhex(objects), dict(LOCATIONS))


THREE = [_object(0), _object(1, True, {'communication': True, 'transmit': True}), _object(2, True)]


def test_registry_returns_system1_for_the_bcu1_management_model():
    assert formatter_name(_app()) == 'System1'
    assert formatter_for(_app()) == System1()


# Object 0 is active with old configuration byte 0xFF, object 1 inactive with 0x00 and the update flag.
FLAG_OBJECTS = [_object(0, True, {'communication': True, 'write': True}, 3, 7),
                _object(1, False, {'update': True, 'communication': True, 'write': True}, 3, 9)]
FLAG_BASE = '02ab' + '12' + 'ff' + 'c0' + '34' + '00' + '5a'


@pytest.mark.parametrize('flavour,expected', [
    # b = 0xC0, b3 = 0x20: 0xFF -> 0x20 | 0x17 | 0xC0, 0x00 -> 0x97 & ~0x20 | 0xC0
    (BCU10, '02ab' + '12f7c7' + '34d75a'),
    # b = 0x80, b3 = 0x20
    (BCU11, '02ab' + '12b7c7' + '34975a'),
    # b = 0x00, b3 = 0xA0: bit 7 stays as the device holds it, the update flag of object 1 is lost
    (BCU1PL, '02ab' + '12b7c7' + '34175a'),
    # other flavours: b = 0x00 for Bcu2, b = 0x80 without a GroupObjectTable resource
    ('GroupObjectTable_Bcu2', '02ab' + '1237c7' + '34975a'),
    (None, '02ab' + '12b7c7' + '34975a'),
])
def test_configuration_byte_sets_b_and_keeps_b3_of_the_mask_object_table_flavour(flavour, expected):
    result = System1().format(_app(flavour), _tables(FLAG_OBJECTS), _base(objects=FLAG_BASE))
    assert result.objects == bytes.fromhex(expected)
    assert result.locations == LOCATIONS


@pytest.mark.parametrize('objects,addresses,expected', [(BCU10, TP, '0900'), (BCU11, PL, '0900'),
                                                        (BCU1PL, TP, '8900'), (BCU1PL, PL, '8900')])
def test_object_table_flavour_bcu1pl_sets_bit_15_for_group_responders(objects, addresses, expected):
    tables = _tables(THREE, addresses=[0x0900, 0x0A01], responders={0x0900})
    result = System1().format(_app(objects, addresses), tables, _base(address='03110109000901ffff'))
    assert result.address == bytes.fromhex('031101' + expected + '0a01' + 'ffff')


def test_pl_group_address_with_bit_15_is_rejected():
    """knxplain-only deviation: ETS masks bit 15 on Bcu1PL (S1:1548) and would write another address."""
    tables = _tables(THREE, addresses=[0x0900, 0x8A01])
    with pytest.raises(ValueError, match='Hauptgruppe.*17/2/1'):
        System1().format(_app(BCU1PL), tables, _base())


@pytest.mark.parametrize('objects', [BCU10, BCU11, 'GroupObjectTable_Bcu2', None])
def test_non_pl_flavours_write_all_16_address_bits(objects):
    """ETS S1:1650-1655 and S1:1223: without Bcu1PL SetWord writes the address unmasked."""
    tables = _tables(THREE, addresses=[0x0900, 0x8A01])
    result = System1().format(_app(objects), tables, _base())
    assert result.address == bytes.fromhex('031101' + '0900' + '8a01')


def test_parse_keeps_bit_15_without_pl():
    raw = TableBytes(bytes.fromhex('03110189000901'), b'\x00', b'\x00\xab', dict(LOCATIONS))
    assert System1().parse(_app(BCU11), raw).addresses == (0x8900, 0x0901)


def test_pl_parse_rejects_addresses_that_are_equal_without_bit_15():
    raw = TableBytes(bytes.fromhex('03110189000900'), b'\x00', b'\x00', dict(LOCATIONS))
    with pytest.raises(ValueError, match='doppelt'):
        System1().parse(_app(BCU1PL), raw)


def test_sending_association_takes_the_reserved_slot_of_its_object_and_free_slots_hold_0xfe():
    tables = _tables(THREE, addresses=[0x0900], associations=[(0, 1, True), (0, 2, False)])
    result = System1().format(_app(), tables, _base())
    assert result.association == bytes.fromhex('04' + 'fe00' + '0101' + 'fe02' + '0102')


def test_eib_easy_style_still_writes_reserved_slots():
    objects = [_object(n, False, {'communication': True}) for n in range(3)]
    result = System1().format(_app(static=EASY), _tables(objects), _base(association='00eeeeee'))
    assert result.association == bytes.fromhex('03' + 'fe00' + 'fe01' + 'fe02')


RAW_ADDRESS = '03110109000901'
# ETS-consistent: objects 0 and 1 send from their reserved slots, object 2 has no link (FE), 0901 → object 1 appended
RAW_ASSOCIATION = '04' + '0200' + '0101' + 'fe02' + '0201'
# Priority codes are not 0: ETS reads code 0 as Alert and would write 2 back
RAW_OBJECTS = '03ab' + '11c300' + '22dfc7' + '33d700'


@pytest.mark.parametrize('flavour,addresses,raw_address,responders', [
    (BCU10, TP, RAW_ADDRESS, set()), (BCU11, TP, RAW_ADDRESS, set()),
    (BCU1PL, PL, '03110189000901', {0x0900})])
def test_format_of_parsed_bytes_reproduces_them(flavour, addresses, raw_address, responders):
    app = _app(flavour, addresses)
    raw = TableBytes(bytes.fromhex(raw_address), bytes.fromhex(RAW_ASSOCIATION), bytes.fromhex(RAW_OBJECTS),
                     dict(LOCATIONS))
    tables = System1().parse(app, raw)
    assert tables.addresses == (0x0900, 0x0901)
    assert tables.responders == frozenset(responders)
    assert tables.associations == ((1, 0, True), (0, 1, True), (1, 1, False))
    assert System1().format(app, tables, raw) == raw


@pytest.mark.parametrize('addresses,associations,objects', [
    ([0x0900 + n for n in range(3)], [], 1),
    # three associations, but the reserved slots make five entries
    ([0x0900], [(0, 0, False), (0, 1, False), (0, 2, False)], 3),
    ([], [], 256),
])
def test_static_tables_beyond_the_application_capacity_raise_a_capacity_error(addresses, associations, objects):
    tables = _tables([_object(n) for n in range(objects)], addresses, associations)
    with pytest.raises(TableCapacityError):
        System1().format(_app(), tables, _base())


def test_dynamic_management_moves_the_association_table_behind_the_address_table_and_keeps_load_controls():
    app = _app(dynamic=True)
    before = ElementTree.tostring(app.program)
    tables = _tables([_object(0), _object(1)], addresses=[0x0900, 0x0901, 0x0902])
    result = System1().format(app, tables, _base())
    assert result.address == bytes.fromhex('041101' + '0900' + '0901' + '0902')
    assert result.association == bytes.fromhex('02' + 'fe00' + 'fe01' + 'ffff')
    assert result.locations['association'] == 0x116 + 9
    assert ElementTree.tostring(app.program) == before


def test_dynamic_management_limits_both_tables_together_to_the_nominal_capacity():
    # MaxGA 1: 3 + 2 * 3 + 1 + 2 * 3 = 16 bytes exceed 3 + 2 * 1 + 1 + 2 * 4 = 14
    tables = _tables([_object(n) for n in range(3)], addresses=[0x0900, 0x0901, 0x0902])
    with pytest.raises(TableCapacityError):
        System1().format(_app(dynamic=True, max_addresses=1), tables, _base())


@pytest.mark.parametrize('mask,config,address', [('MV-0010', 'd7', '0900'), ('MV-0012', '97', '0900'),
                                                  ('MV-1013', '17', '8900')])
def test_bundled_masks_select_their_object_table_flavour(mask, config, address):
    app = _app()
    app.mask_definition = bundled_mask_definition(mask)
    # update, write, communication, low priority: 0x97
    objects = [_object(0, True, {'update': True, 'communication': True, 'write': True}, 3, 7)]
    tables = _tables(objects, addresses=[0x0900], responders={0x0900})
    result = System1().format(app, tables, _base(objects='01ab' + '1200c0'))
    assert result.objects == bytes.fromhex('01ab' + '12' + config + 'c7')
    assert result.address == bytes.fromhex('021101' + address + '0901')
