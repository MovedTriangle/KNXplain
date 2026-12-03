from fixture_data import current_archive
import copy
import json
from types import SimpleNamespace

import pytest
from fixture_data import fixture_path

from knxplain.configuration.communication_tables import CommunicationTables, GroupObject
from knxplain.configuration.group_objects import FLAGS
from knxplain.configuration.table_formats import TableCapacityError, formatter_for, formatter_name
from knxplain.configuration.table_formats.base import TableBytes
from knxplain.configuration.table_formats.system_b import SystemB
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.products.application import bundled_mask_definition

ALL_OFF = dict.fromkeys(FLAGS, False)
READINGS = 'projects/haus/device-readings'


def _app(mask='MV-07B0', *, addresses=None, associations=None):
    number = int(mask[3:7], 16)
    return SimpleNamespace(mask_version=number, mask_definition=bundled_mask_definition(mask),
                           address_table_max=addresses, association_table_max=associations)


def _counted(data: bytes, width: int) -> bytes:
    return (len(data) // width).to_bytes(2, 'big') + data


def _captured(name):
    snapshot = json.loads(fixture_path(f'{READINGS}/{name}.json').read_text())['snapshot']
    tables, group = snapshot['tables'], snapshot['group_object_table']
    assert tables['layout'] == 'property'
    return TableBytes(_counted(bytes.fromhex(tables['address_hex']), 2),
                      _counted(bytes.fromhex(tables['association_hex']), 4),
                      group['count'].to_bytes(2, 'big') + bytes.fromhex(group['data_hex']), {})


def _tables(objects, addresses=(), associations=(), responders=frozenset()):
    return CommunicationTables(tuple(objects), tuple(addresses), tuple(associations), frozenset(responders))


def _object(number, active=False, flags=None, priority=0, size=0):
    return GroupObject(number, active, {**ALL_OFF, **(flags or {})}, priority, size)


FILLER = _object(0)
EMPTY = TableBytes(b'', b'', b'', {})


@pytest.mark.parametrize('name', ['1.1.7', '1.1.11', '1.1.19'])
def test_format_of_parsed_capture_reproduces_the_captured_bytes(name):
    raw = _captured(name)
    formatter = SystemB(four_byte_associations=True)
    assert formatter.format(_app(), formatter.parse(_app(), raw), raw) == raw


def test_parse_takes_descriptors_and_marks_activity_by_communication_flag_or_association():
    tables = SystemB(four_byte_associations=True).parse(_app(), _captured('1.1.7'))
    assert len(tables.objects) == 21 and tables.objects[0] == FILLER
    first = tables.objects[1]
    assert first.flags == {**ALL_OFF, 'transmit': True, 'write': True, 'communication': True}
    assert (first.active, first.priority, first.size_code) == (True, 3, 0)
    assert tables.objects[9] == _object(9, False, {'write': True}, 3, 7)
    assert tables.addresses[0] == 0x0900 and tables.associations[0] == (0, 1, True)


def test_parse_marks_the_sending_block_and_format_sorts_it_first():
    """SB:1476/1488: SortAssociationTable puts sending associations first."""
    raw = TableBytes(bytes.fromhex('0002' + '0900' + '0901'), bytes.fromhex('0003' + '0101' + '0202' + '0201'),
                     bytes.fromhex('0002' + '1300' * 2), {})
    tables = SystemB().parse(_app(), raw)
    assert tables.associations == ((0, 1, True), (1, 2, True), (1, 1, False))
    shuffled = _tables(tables.objects, tables.addresses, tables.associations[::-1])
    assert SystemB().format(_app(), shuffled, raw).association == raw.association


def test_parse_reads_priority_code_0_as_system_priority_without_warning():
    raw = TableBytes(b'\x00\x00', b'\x00\x00', bytes.fromhex('0002' + '1300' + '1000'), {})
    tables = SystemB().parse(_app(), raw)
    assert [o.priority for o in tables.objects[1:]] == [3, 0]
    assert tables.warnings == ()


def test_valid_association_makes_an_object_without_communication_flag_active():
    raw = TableBytes(b'\x00\x01\x08\x01', b'\x00\x01\x00\x01\x00\x01', b'\x00\x02\x13\x00\x13\x00', {})
    tables = SystemB(four_byte_associations=True).parse(_app(), raw)
    assert [o.active for o in tables.objects] == [False, True, False]


def test_association_with_an_invalid_address_index_does_not_activate_its_object():
    raw = TableBytes(b'\x00\x00', b'\x00\x01\x00\x05\x00\x01', b'\x00\x01\x13\x00', {})
    tables = SystemB(four_byte_associations=True).parse(_app(), raw)
    assert tables.objects[1].active is False and tables.associations == ((4, 1, True),)


def test_object_count_word_is_list_length_minus_one():
    tables = _tables([FILLER, _object(1), _object(2), _object(3)])
    assert SystemB().format(_app(), tables, EMPTY).objects == bytes.fromhex('0003' + '0000' * 3)


def test_active_object_writes_packed_flags_with_priority_and_size_code():
    tables = _tables([FILLER, _object(1, True, {'transmit': True, 'communication': True}, 3, 7)])
    assert SystemB().format(_app(), tables, EMPTY).objects == bytes.fromhex('00014707')


def test_inactive_object_changes_only_the_communication_bit_of_the_high_byte():
    base = TableBytes(b'', b'', bytes.fromhex('0002fbab00cd'), {})
    tables = _tables([FILLER, _object(1, False, dict.fromkeys(FLAGS, True), 3, 7), _object(2, False, {}, 1, 9)])
    assert SystemB().format(_app(), tables, base).objects == bytes.fromhex('0002ffab00cd')


def test_bytes_behind_a_shorter_table_stay_unchanged():
    base = TableBytes(bytes.fromhex('0002090009011234'), b'', b'', {})
    tables = _tables([FILLER], addresses=[0x0A00])
    assert SystemB().format(_app(), tables, base).address == bytes.fromhex('00010a0009011234')


def test_association_entries_have_two_or_four_bytes():
    tables = _tables([FILLER, _object(1, True)], addresses=[0x0900, 0x0901], associations=[(1, 1, False)])
    assert SystemB().format(_app(), tables, EMPTY).association == bytes.fromhex('00010201')
    big = SystemB(four_byte_associations=True).format(_app(), tables, EMPTY)
    assert big.association == bytes.fromhex('000100020001')


def test_two_byte_association_entry_rejects_an_object_number_above_255():
    objects = [FILLER] + [_object(n) for n in range(1, 257)]
    tables = _tables(objects, addresses=[0x0900], associations=[(0, 256, False)])
    with pytest.raises(TableCapacityError):
        SystemB().format(_app(), tables, EMPTY)


@pytest.mark.parametrize('limits', [{'addresses': 1}, {'associations': 1}])
def test_more_entries_than_the_application_allows_raise_a_capacity_error(limits):
    tables = _tables([FILLER, _object(1, True)], addresses=[0x0900, 0x0901], associations=[(0, 1, False), (1, 1, False)])
    with pytest.raises(TableCapacityError):
        SystemB().format(_app(**limits), tables, EMPTY)
    assert SystemB().format(_app(addresses=2, associations=2), tables, EMPTY).address == bytes.fromhex('000209000901')


def test_acknowledge_bitfield_exists_only_with_the_mask_resource():
    addresses = [0x0900 + n for n in range(9)]
    tables = _tables([FILLER], addresses=addresses, responders={0x0901, 0x0908})
    assert SystemB().format(_app('MV-17B0'), tables, EMPTY).acknowledge == bytes.fromhex('0201')
    assert SystemB().format(_app('MV-07B0'), tables, EMPTY).acknowledge == b''


def test_parse_reads_responders_from_the_acknowledge_bitfield():
    raw = TableBytes(bytes.fromhex('000209000901'), b'\x00\x00', b'\x00\x00', {}, bytes.fromhex('02'))
    assert SystemB().parse(_app('MV-17B0'), raw).responders == frozenset({0x0901})
    assert SystemB().parse(_app('MV-07B0'), raw).responders == frozenset()


@pytest.mark.parametrize('mask,name', [('MV-07B0', 'SystemB'), ('MV-57B0', 'SystemB'), ('MV-2920', 'Router'),
                                       ('MV-0910', 'Router'), ('MV-0010', 'System1'), ('MV-0020', 'System2'),
                                       ('MV-0705', 'System7'), ('MV-0300-01000001000000000000', 'System300'),
                                       ('MV-0300-01000000000000000000', 'System300Legacy'), ('MV-0300', None)])
def test_formatter_name_follows_router_rule_management_model_and_table_flavour(mask, name):
    assert formatter_name(_app(mask)) == name


def test_formatter_for_returns_the_system_b_formatter_with_the_association_width():
    assert formatter_for(_app()) == SystemB()
    assert formatter_for(_app(), four_byte_associations=True) == SystemB(four_byte_associations=True)


@pytest.mark.parametrize('mask', ['MV-0300', 'MV-2920', 'MV-0310'])
def test_formatter_for_rejects_families_without_a_formatter(mask):
    with pytest.raises(UnsupportedLayout):
        formatter_for(_app(mask))


def _source_1_1_7():
    from knxplain.configuration.decoding import decode_snapshot
    from knxplain.simulation.system_b import SystemBExecution
    app, old = SystemBExecution(current_archive('1.1.7')).source()
    snapshot = copy.deepcopy(old['source_snapshot'])
    values = decode_snapshot(app, snapshot, address=old['address'], product_sha256=old['product_sha256'])['values']
    return app, snapshot, values


def _rebuild(app, snapshot, values, links=None):
    from knxplain.configuration.tables import apply_table_configuration
    links = copy.deepcopy(snapshot['tables']['links']) if links is None else links
    _, _, tables, group, _, _ = apply_table_configuration(app, snapshot, snapshot['segments'],
                                                       {'links': links, 'flags': {}}, values)
    return tables, group


def _with_descriptors(snapshot, descriptors: bytes):
    import hashlib
    group = snapshot['group_object_table']
    group.update(count=len(descriptors) // 2, data_hex=descriptors.hex(), sha256=hashlib.sha256(descriptors).hexdigest())


def test_rebuild_clears_the_communication_flag_of_an_object_whose_link_is_removed():
    app, snapshot, values = _source_1_1_7()
    links = [row for row in snapshot['tables']['links'] if row[0] != 18]
    _, group = _rebuild(app, snapshot, values, links)
    before = bytes.fromhex(snapshot['group_object_table']['data_hex'])
    after = bytes.fromhex(group['data_hex'])
    assert before[34:36] == bytes.fromhex('4f08') and after[34:36] == bytes.fromhex('4b08')
    assert before[:34] + before[36:] == after[:34] + after[36:]


def test_rebuild_ignores_an_active_object_reference_without_number(monkeypatch):
    from dataclasses import replace
    from knxplain.configuration import object_activation as activation
    app, snapshot, values = _source_1_1_7()
    expected = _rebuild(app, snapshot, values)
    some = next(iter(app.object_refs().values()))
    monkeypatch.setitem(app._objects, 'numberless', replace(some, number=None))
    real = activation.object_activation
    monkeypatch.setattr(activation, 'object_activation', lambda app_, known: {**real(app_, known), 'numberless': True})
    assert _rebuild(app, snapshot, values) == expected


def test_active_object_takes_the_size_code_of_its_active_reference():
    app, snapshot, values = _source_1_1_7()
    descriptors = bytearray.fromhex(snapshot['group_object_table']['data_hex'])
    descriptors[35] = 0x00
    _with_descriptors(snapshot, bytes(descriptors))
    _, group = _rebuild(app, snapshot, values)
    assert bytes.fromhex(group['data_hex'])[34:36] == bytes.fromhex('4f08')


def test_object_bound_is_the_application_list_when_the_capture_holds_fewer_descriptors():
    app, snapshot, values = _source_1_1_7()
    _with_descriptors(snapshot, bytes.fromhex(snapshot['group_object_table']['data_hex'])[:34])
    tables, group = _rebuild(app, snapshot, values)
    assert group['count'] == 20 and [18, '6/2/0'] in tables['links']
    assert bytes.fromhex(group['data_hex'])[34:36] == bytes.fromhex('4f08')
