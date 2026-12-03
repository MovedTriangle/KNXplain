"""System 300 property tables (docs/developer/configuration/communication-tables.md §System300). No real System 300 bytes exist: all
expectations are hand-computed hex literals. TableBytes hold the element data of OT 1/2 PID 23 and OT 9 PID 51
without the count, as `devices/masks/system300/reader.py` captures property tables.
"""
from types import SimpleNamespace

import pytest

from knxplain.configuration.communication_tables import CommunicationTables, GroupObject
from knxplain.configuration.group_objects import FLAGS
from knxplain.configuration.table_formats import TableCapacityError, formatter_for
from knxplain.configuration.table_formats.base import TableBytes
from knxplain.configuration.table_formats.system300 import System300
from knxplain.products.application import bundled_mask_definition

ALL_OFF = dict.fromkeys(FLAGS, False)
EMPTY = TableBytes(b'', b'', b'', {})
ONE_OBJECT = TableBytes(b'', b'', bytes(6), {})


def _app(*, addresses=None, associations=None, mask=None):
    definition = bundled_mask_definition(mask) if mask else None
    return SimpleNamespace(mask_version=0x0300, mask_definition=definition,
                           address_table_max=addresses, association_table_max=associations)


def _tables(objects, addresses=(), associations=()):
    return CommunicationTables(tuple(objects), tuple(addresses), tuple(associations), frozenset())


def _object(number, active=False, flags=None, priority=0):
    return GroupObject(number, active, {**ALL_OFF, **(flags or {})}, priority, 0)


FILLER = _object(0)
# Associations as ETS sorts them: sending (one per object) first, then (object, address index)
RAW = TableBytes(bytes.fromhex('09000901'), bytes.fromhex('010101020201'),
                 bytes.fromhex('a157b2c3d4e5' 'a20bb3c4d5e6' 'a303b4c5d6e7'), {'address': None})


def test_registry_selects_system300_by_object_table_flavour():
    app = _app(mask='MV-0300-01000001000000000000')
    assert formatter_for(app) == System300()
    assert formatter_for(app, four_byte_associations=True) == System300(four_byte_associations=True)


def test_parse_reads_address_and_association_elements_without_count():
    tables = System300().parse(_app(), RAW)
    assert tables.addresses == (0x0900, 0x0901)
    assert tables.associations == ((0, 1, True), (0, 2, True), (1, 1, False))


def test_parse_skips_list_index_zero_and_reads_flags_from_byte_one():
    objects = System300().parse(_app(), RAW).objects
    assert objects[0] == FILLER and len(objects) == 4
    assert objects[1] == _object(1, True, {'transmit': True, 'write': True, 'communication': True}, 3)
    assert objects[2] == _object(2, True, {'read': True}, 3)
    assert objects[3] == _object(3, False, priority=3)


def test_parse_reads_priority_code_0_as_system_priority_without_warning():
    raw = TableBytes(b'', b'', bytes.fromhex('a108b2c3d4e5' 'a203b3c4d5e6'), {})
    tables = System300().parse(_app(), raw)
    assert [o.priority for o in tables.objects] == [0, 0, 3]
    assert tables.warnings == ()


def test_format_of_parsed_bytes_reproduces_them():
    formatter = System300()
    assert formatter.format(_app(), formatter.parse(_app(), RAW), RAW) == RAW


def test_object_byte_one_keeps_the_device_memory_segment_bit_and_other_bytes_come_from_the_base():
    """KNX Resources §4.18.5.2.4: bit 5 is the device's memory segment selector (decision K3: kept, unlike ETS)."""
    base = TableBytes(b'', b'', bytes.fromhex('a1ffb2c3d4e5' 'a2dfb3c4d5e6'), {})
    flags = {'update': True, 'read_on_init': True, 'write': True, 'communication': True}
    tables = _tables([FILLER, _object(1, True, flags, 1), _object(2, False, {'read_on_init': True}, 3)])
    assert System300().format(_app(), tables, base).objects == bytes.fromhex('a1b5b2c3d4e5' 'a203b3c4d5e6')


def test_object_zero_is_not_written():
    tables = _tables([_object(0, True, dict.fromkeys(FLAGS, True), 3), _object(1)])
    base = TableBytes(b'', b'', bytes.fromhex('a1ffb2c3d4e5'), {})
    assert System300().format(_app(), tables, base).objects == bytes.fromhex('a120b2c3d4e5')


def test_object_without_base_entry_raises_since_its_other_bytes_are_unknown():
    tables = _tables([FILLER, _object(1, False, {'write': True}, 3), _object(2, False, {}, 1)])
    base = TableBytes(b'', b'', bytes.fromhex('a1ffb2c3d4e5'), {})
    with pytest.raises(ValueError, match='erfasste'):
        System300().format(_app(), tables, base)


def test_surplus_base_entries_are_dropped():
    tables = _tables([FILLER, _object(1, False, {'write': True}, 3)])
    base = TableBytes(b'', b'', bytes.fromhex('a1ffb2c3d4e5' 'a2ffb3c4d5e6'), {})
    assert System300().format(_app(), tables, base).objects == bytes.fromhex('a133b2c3d4e5')
    assert System300().format(_app(), _tables([FILLER]), base).objects == b''


def test_address_and_association_tables_are_exactly_the_new_elements():
    base = TableBytes(bytes.fromhex('090009011234'), bytes.fromhex('01010201'), bytes(6), {})
    tables = _tables([FILLER, _object(1, True)], addresses=[0x0A00], associations=[(0, 1, False)])
    result = System300().format(_app(), tables, base)
    assert (result.address, result.association) == (bytes.fromhex('0a00'), bytes.fromhex('0101'))


def test_association_entries_have_two_or_four_bytes():
    tables = _tables([FILLER, _object(1, True)], addresses=[0x0900, 0x0901], associations=[(1, 1, False)])
    assert System300().format(_app(), tables, ONE_OBJECT).association == bytes.fromhex('0201')
    big = System300(four_byte_associations=True).format(_app(), tables, ONE_OBJECT)
    assert big.association == bytes.fromhex('00020001')
    assert System300(four_byte_associations=True).parse(_app(), big).associations == ((1, 1, True),)


def test_two_byte_association_rejects_an_object_number_above_255():
    objects = [FILLER] + [_object(n) for n in range(1, 257)]
    tables = _tables(objects, addresses=[0x0900], associations=[(0, 256, False)])
    with pytest.raises(TableCapacityError):
        System300().format(_app(), tables, TableBytes(b'', b'', bytes(6 * 256), {}))


@pytest.mark.parametrize('limits', [{'addresses': 1}, {'associations': 1}])
def test_more_entries_than_the_application_allows_raise_a_capacity_error(limits):
    tables = _tables([FILLER, _object(1, True)], addresses=[0x0900, 0x0901],
                     associations=[(0, 1, False), (1, 1, False)])
    with pytest.raises(TableCapacityError):
        System300().format(_app(**limits), tables, ONE_OBJECT)
    assert System300().format(_app(addresses=2, associations=2), tables, ONE_OBJECT).address == bytes.fromhex('09000901')


def test_object_numbers_must_follow_the_list_index():
    with pytest.raises(ValueError, match='lückenhaft'):
        System300().format(_app(), _tables([FILLER, _object(2)]), ONE_OBJECT)


@pytest.mark.parametrize('raw', [TableBytes(b'\x09', b'', b'', {}), TableBytes(b'', b'\x01\x01\x02', b'', {}),
                                 TableBytes(b'', b'', bytes(7), {})])
def test_parse_rejects_a_partial_element(raw):
    with pytest.raises(ValueError):
        System300().parse(_app(), raw)


def test_format_keeps_the_base_locations():
    assert System300().format(_app(), _tables([FILLER]), RAW).locations == {'address': None}


def test_element_counts_for_the_write_prop_load_controls():
    assert System300().element_counts(RAW) == {'address': 2, 'association': 3, 'objects': 3}
    assert System300(four_byte_associations=True).element_counts(
        TableBytes(b'', bytes(8), b'', {})) == {'address': 0, 'association': 2, 'objects': 0}
