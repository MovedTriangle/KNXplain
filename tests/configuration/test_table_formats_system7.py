import copy
import dataclasses
import json

import pytest
from fixture_data import fixture_path

from knxplain.configuration.communication_tables import CommunicationTables, GroupObject
from knxplain.configuration.group_objects import FLAGS
from knxplain.configuration.table_formats import TableCapacityError, formatter_for
from knxplain.configuration.table_formats.base import TableBytes
from knxplain.configuration.table_formats.system7 import System7
from knxplain.products.application import Application, _child

ALL_OFF = dict.fromkeys(FLAGS, False)
HAUS = 'projects/haus'
PRODUCTS = {'1.1.1': 'MDT_KP_AKI_AKS_03_Switch_Actuator_V32d', '1.1.4': 'Gira_ETS6_product_data'}
_APPS = {}


def _snapshot(name):
    return json.loads(fixture_path(f'{HAUS}/device-readings/{name}.json').read_text())['snapshot']


def _app(name):
    if name not in _APPS:
        product = fixture_path(f'{HAUS}/products/{PRODUCTS[name]}.knxprod')
        _APPS[name] = Application.load(product, _snapshot(name)['application'])
    return _APPS[name]


def _object_segment_id(app):
    return _child(_child(app.program, 'Static'), 'ComObjectTable').get('CodeSegment')


def _captured(name):
    """Address and association tables from table_segments, objects from the ComObjectTable segment."""
    snapshot = _snapshot(name)
    tables = {t['object_index']: t for t in snapshot['table_segments']}
    objects = next(s for s in snapshot['segments'] if s['id'] == _object_segment_id(_app(name)))
    return TableBytes(bytes.fromhex(tables[1]['data_hex']), bytes.fromhex(tables[2]['data_hex']),
                      bytes.fromhex(objects['data_hex']),
                      {'address': tables[1]['address'], 'association': tables[2]['address'],
                       'objects': objects['address']})


def _object(number, active=False, flags=None, priority=0, size=0):
    return GroupObject(number, active, {**ALL_OFF, **(flags or {})}, priority, size)


def _tables(objects, addresses=(), associations=()):
    return CommunicationTables(tuple(objects), tuple(addresses), tuple(associations), frozenset())


def _replace(tables, number, **flags):
    entry = tables.objects[number]
    changed = dataclasses.replace(entry, flags={**entry.flags, **flags})
    return dataclasses.replace(tables, objects=tables.objects[:number] + (changed,) + tables.objects[number + 1:])


def _objects_base(*entries, header='000700'):
    data = bytes.fromhex(header + ''.join(entries))
    return TableBytes(bytes.fromhex('0111010000'), bytes.fromhex('00'), data,
                      {'address': 0x4000, 'association': 0x4201, 'objects': 0x4400})


@pytest.mark.parametrize('name', ['1.1.1', '1.1.4'])
def test_format_of_parsed_capture_reproduces_the_captured_bytes(name):
    app, raw = _app(name), _captured(name)
    formatter = System7()
    assert formatter.format(app, formatter.parse(app, raw), raw) == raw


def test_registry_returns_the_system7_formatter_for_bim_m112():
    assert isinstance(formatter_for(_app('1.1.1')), System7)


def test_parse_reads_header_count_entries_addresses_and_associations():
    tables = System7().parse(_app('1.1.1'), _captured('1.1.1'))
    assert len(tables.objects) == 0x6A
    assert tables.objects[0] == _object(0, True, {'write': True, 'communication': True}, 3, 0)
    assert tables.objects[2].size_code == 8 and tables.objects[3].size_code == 0
    assert tables.addresses[0] == 0x1800 and len(tables.addresses) == 12
    assert tables.associations[0] == (2, 0, True)  # one link per object: every entry sends
    assert tables.responders == frozenset()


def test_association_to_a_valid_address_activates_an_object_without_communication_flag():
    raw = TableBytes(bytes.fromhex('0211011800'), bytes.fromhex('020101' + '0002'),
                     bytes.fromhex('030700' + '07001000' + '07011000' + '07021000'), {})
    tables = System7().parse(_app('1.1.1'), raw)
    assert [o.active for o in tables.objects] == [False, True, False]
    assert tables.associations == ((0, 1, True), (-1, 2, True))


@pytest.mark.parametrize('name', ['1.1.1', '1.1.4'])
def test_flag_change_of_one_active_object_changes_exactly_its_configuration_byte(name):
    app, raw = _app(name), _captured(name)
    formatter = System7()
    tables = formatter.parse(app, raw)
    number = next(o.number for o in tables.objects if o.active and not o.flags['transmit'])
    changed = formatter.format(app, _replace(tables, number, transmit=True), raw)
    differing = [i for i, (a, b) in enumerate(zip(raw.objects, changed.objects)) if a != b]
    assert differing == [3 + 4 * number + 2]
    assert (changed.address, changed.association) == (raw.address, raw.association)


def _unpreset_app(name):
    """The application without product data in its code segments, so no count byte is preset."""
    app = copy.deepcopy(_app(name))
    for segment in _child(_child(app.program, 'Static'), 'Code'):
        for content in [c for c in segment if c.tag.endswith(('}Data', '}Mask'))]:
            segment.remove(content)
    return app


def test_active_object_keeps_bit_0x20_and_the_upper_two_type_bits_of_the_old_bytes():
    base = _objects_base('1234' + '20' + 'c0', '5678' + '00' + '40', header='020700')
    objects = [_object(0, True, {'transmit': True, 'communication': True}, 3, 7),
               _object(1, True, {'read_on_init': True, 'write': True}, 1, 8)]
    result = System7().format(_unpreset_app('1.1.1'), _tables(objects), base)
    assert result.objects == bytes.fromhex('020700' + '1234' + '67' + 'c7' + '5678' + '11' + '48')


def test_inactive_object_changes_only_the_communication_bit_and_keeps_its_type_byte():
    base = _objects_base('1234' + 'fb' + 'ab', '5678' + '04' + 'cd', header='020700')
    objects = [_object(0, False, dict.fromkeys(FLAGS, True), 3, 7), _object(1, False, {}, 1, 9)]
    result = System7().format(_unpreset_app('1.1.1'), _tables(objects), base)
    assert result.objects == bytes.fromhex('020700' + '1234' + 'ff' + 'ab' + '5678' + '00' + 'cd')


def test_header_count_is_the_list_length_and_ram_pointer_bytes_stay():
    base = _objects_base('00000000', '00000000', 'eeeeeeee', header='03abcd')
    result = System7().format(_unpreset_app('1.1.1'), _tables([_object(0), _object(1)]), base)
    assert result.objects == bytes.fromhex('02abcd' + '00000000' + '00000000' + 'eeeeeeee')
    assert result.warnings == ()


def test_preset_count_byte_of_the_product_stays_with_a_warning():
    """ETS S7:1639/1958: the product data of 1.1.1 presets count 0x6A, so ETS keeps it and warns."""
    base = _objects_base('00000000', '00000000', 'eeeeeeee', header='03abcd')
    result = System7().format(_app('1.1.1'), _tables([_object(0), _object(1)]), base)
    assert result.objects == bytes.fromhex('6aabcd' + '00000000' + '00000000' + 'eeeeeeee')
    assert result.warnings == ('Die Gruppenobjekttabelle behält die vorbelegte Anzahl 106 des Produkts, '
                               'die Applikation hat 2 Objekte.',)


def test_format_sorts_associations_sending_first_then_object_then_address_index():
    """S7:2106 SortAssociationTable."""
    base = TableBytes(bytes.fromhex('0311010900' + '0901'), bytes.fromhex('00' + 'ee' * 6),
                      bytes.fromhex('020700' + '00000000' * 2), {'address': 0x4000, 'association': 0x4201, 'objects': 0x4400})
    tables = _tables([_object(0, True), _object(1, True)], addresses=[0x0900, 0x0901],
                     associations=[(1, 0, False), (0, 1, False), (1, 1, True)])
    result = System7().format(_unpreset_app('1.1.1'), tables, base)
    assert result.association == bytes.fromhex('03' + '0201' + '0200' + '0101')


def test_parse_reads_priority_code_0_as_system_priority_without_warning():
    raw = TableBytes(bytes.fromhex('0111010000'), b'\x00', bytes.fromhex('020700' + '00000c00' + '00000f00'), {})
    tables = System7().parse(_app('1.1.1'), raw)
    assert [o.priority for o in tables.objects] == [0, 3]
    assert tables.warnings == ()


def test_parse_marks_one_sending_entry_per_object_in_front():
    raw = TableBytes(bytes.fromhex('0311010900' + '0901'), bytes.fromhex('03' + '0100' + '0201' + '0101'),
                     bytes.fromhex('020700' + '00000000' * 2), {})
    assert System7().parse(_app('1.1.1'), raw).associations == ((0, 0, True), (1, 1, True), (0, 1, False))


def test_parse_refuses_a_capture_where_a_linked_object_has_no_sending_entry():
    raw = TableBytes(bytes.fromhex('0311010900' + '0901'), bytes.fromhex('03' + '0201' + '0200' + '0101'),
                     bytes.fromhex('020700' + '00000000' * 2), {})
    with pytest.raises(ValueError, match='Gruppenobjekte 0'):
        System7().parse(_app('1.1.1'), raw)


def test_address_table_keeps_own_address_and_static_association_table_stays_at_its_nominal_address():
    base = TableBytes(bytes.fromhex('0211011800ffff'), bytes.fromhex('010100eeee'),
                      bytes.fromhex('010700' + '00000000'), {'address': 0x4000, 'association': 0x4201, 'objects': 0x4400})
    tables = _tables([_object(0, True)], addresses=[0x0900, 0x0901], associations=[(1, 0, True), (0, 0, False)])
    result = System7().format(_app('1.1.1'), tables, base)
    assert result.address == bytes.fromhex('03110109000901')
    assert result.association == bytes.fromhex('020200' + '0100')
    assert result.locations == {'address': 0x4000, 'association': 0x4201, 'objects': 0x4400}


def test_dynamic_management_moves_the_association_table_behind_the_address_table():
    app, raw = _app('1.1.4'), _captured('1.1.4')
    formatter = System7()
    tables = formatter.parse(app, raw)
    extra = dataclasses.replace(tables, addresses=tables.addresses + (0x7FFF,))
    result = formatter.format(app, extra, raw)
    assert result.locations['association'] == 0x4000 + 3 + 2 * 13
    assert result.address[:1] == bytes([14]) and result.address[-2:] == b'\x7f\xff'
    assert result.association[:25] == raw.association[:25] and result.association[25:] == raw.association[27:]
    assert len(result.address) + len(result.association) == len(raw.address) + len(raw.association)


def test_dynamic_management_rejects_associations_that_exceed_the_remaining_space():
    app, raw = copy.copy(_app('1.1.4')), _captured('1.1.4')
    app.association_table_max = 254
    formatter = System7()
    tables = formatter.parse(app, raw)
    addresses = tuple(range(0x0800, 0x0800 + 254))
    associations = tuple((i % 254, 0, False) for i in range(255))
    with pytest.raises(TableCapacityError):
        formatter.format(app, dataclasses.replace(tables, addresses=addresses, associations=associations), raw)


@pytest.mark.parametrize('addresses,associations', [
    (range(0x0800, 0x0800 + 255), ()),
    ((0x0800,), [(0, 0, False)] * 256),
])
def test_more_than_254_addresses_or_255_associations_raise_a_capacity_error(addresses, associations):
    tables = _tables([_object(0, True)], addresses=addresses, associations=associations)
    with pytest.raises(TableCapacityError):
        System7().format(_app('1.1.1'), tables, _captured('1.1.1'))


def test_more_than_255_objects_raise_a_capacity_error():
    tables = _tables([_object(n) for n in range(256)])
    with pytest.raises(TableCapacityError):
        System7().format(_app('1.1.1'), tables, _captured('1.1.1'))


@pytest.mark.parametrize('numbers', [(0, 2), (1, 0)])
def test_object_numbering_with_gaps_or_wrong_order_is_rejected(numbers):
    with pytest.raises(ValueError, match='Gruppenobjekt'):
        System7().format(_app('1.1.1'), _tables([_object(n) for n in numbers]), _objects_base(header='000700'))
