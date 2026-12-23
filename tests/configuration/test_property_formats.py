"""Property formats: System B tables with count words and System 300 tables as interface object properties."""
from dataclasses import replace

import pytest

from configuration.conftest import flags, make_app, refused, translated
from knxplain.configuration.communication_tables import GroupObject
from knxplain.configuration.table_formats import TableBytes, TableCapacityError, formatter_for

SYSTEM_B = 'MV-07B0'
SYSTEM_B_PL = 'MV-17B0'
SYSTEM300 = 'MV-0300-01000001000000000000'
OBJECTS = (1, 2, 3)


def hexed(*parts):
    return bytes.fromhex(''.join(parts))


# Two addresses, object 1 sends on 1/0/1 and listens on 1/0/2, object 3 sends on 1/0/2; three descriptors
# (flag byte, value field type), and a free allocation behind every table.
ADDRESS = hexed('0002', '0801', '0802', 'ffff')
ASSOCIATION = hexed('0003', '0101', '0203', '0201', 'ffff')
DESCRIPTORS = hexed('0003', '9c00', '0000', 'dc08', 'ffff')
LOCATIONS = {'address': 0x4000, 'association': 0x4100, 'objects': 0x4200}


def system_b(address=ADDRESS, association=ASSOCIATION, objects=DESCRIPTORS, acknowledge=b''):
    return TableBytes(address, association, objects, dict(LOCATIONS), acknowledge)


def activate(tables, number, size_code=0, *on):
    objects = list(tables.objects)
    objects[number] = GroupObject(number, True, flags(*on), 0, size_code)
    return replace(tables, objects=tuple(objects))


class TestSystemBParse:
    def test_count_words_bound_each_table(self):
        app = make_app(SYSTEM_B, OBJECTS)

        tables = formatter_for(app).parse(app, system_b())

        assert tables.addresses == (0x0801, 0x0802)
        assert tables.associations == ((0, 1, True), (1, 3, True), (1, 1, False))

    def test_object_n_is_descriptor_n_minus_one_and_object_zero_is_empty(self):
        app = make_app(SYSTEM_B, OBJECTS)

        objects = formatter_for(app).parse(app, system_b()).objects

        assert objects[0] == GroupObject(0, False, flags(), 0, 0)
        assert objects[1] == GroupObject(1, True, flags('update', 'write', 'read', 'communication'), 0, 0)
        assert objects[2].active is False
        assert (objects[3].number, objects[3].size_code) == (3, 8)

    def test_read_on_init_is_a_real_flag(self):
        app = make_app(SYSTEM_B, OBJECTS)

        objects = formatter_for(app).parse(app, system_b(objects=hexed('0001', '2000'))).objects

        assert objects[1].flags['read_on_init'] is True

    def test_four_byte_associations_hold_words(self):
        app = make_app(SYSTEM_B, OBJECTS)
        association = hexed('0002', '00010001', '00020003')

        tables = formatter_for(app, four_byte_associations=True).parse(app, system_b(association=association))

        assert tables.associations == ((0, 1, True), (1, 3, True))

    def test_a_table_shorter_than_its_count_word_is_refused(self):
        app = make_app(SYSTEM_B, OBJECTS)

        with refused():
            formatter_for(app).parse(app, system_b(address=hexed('0003', '0801', '0802')))

    def test_a_count_word_without_elements_is_refused(self):
        app = make_app(SYSTEM_B, OBJECTS)

        with refused():
            formatter_for(app).parse(app, system_b(address=hexed('0001')))

    def test_a_link_through_address_index_zero_makes_an_object_active(self):
        app = make_app(SYSTEM_B, OBJECTS)

        tables = formatter_for(app).parse(app, system_b(association=hexed('0003', '0101', '0102', '0203')))

        assert tables.objects[2].active is True

    def test_an_association_beyond_the_address_table_links_nothing(self):
        app = make_app(SYSTEM_B, OBJECTS)

        tables = formatter_for(app).parse(app, system_b(association=hexed('0003', '0101', '0302', '0203')))

        assert tables.objects[2].active is False

    def test_an_empty_table_counts_as_zero_entries(self):
        app = make_app(SYSTEM_B, OBJECTS)

        tables = formatter_for(app).parse(app, system_b(address=b'', association=b'', objects=b''))

        assert (tables.addresses, tables.associations, len(tables.objects)) == ((), (), 1)

    def test_without_an_acknowledge_table_no_address_is_a_responder(self):
        app = make_app(SYSTEM_B, OBJECTS)

        assert formatter_for(app).parse(app, system_b(acknowledge=b'\xff')).responders == frozenset()

    @pytest.mark.parametrize(('bits', 'responders'), [(b'\x01', {0x0801}), (b'\x02', {0x0802}),
                                                      (b'\x03', {0x0801, 0x0802}), (b'', set())])
    def test_bit_j_of_the_acknowledge_table_marks_address_j(self, bits, responders):
        app = make_app(SYSTEM_B_PL, OBJECTS)

        assert formatter_for(app).parse(app, system_b(acknowledge=bits)).responders == responders

    def test_an_address_beyond_the_acknowledge_bytes_is_no_responder(self):
        app = make_app(SYSTEM_B_PL, OBJECTS)
        address = hexed('0009', *(f'08{n:02x}' for n in range(9)))

        tables = formatter_for(app).parse(app, system_b(address=address, association=b'', acknowledge=b'\xff'))

        assert tables.responders == {0x0800 + n for n in range(8)}

    def test_acknowledge_bits_beyond_the_first_byte_reach_later_addresses(self):
        app = make_app(SYSTEM_B_PL, OBJECTS)
        address = hexed('0009', *(f'08{n:02x}' for n in range(9)))

        tables = formatter_for(app).parse(app, system_b(address=address, association=b'', acknowledge=b'\x00\x01'))

        assert tables.responders == {0x0808}


class TestSystemBFormat:
    def test_unchanged_tables_are_written_byte_for_byte(self):
        app = make_app(SYSTEM_B, OBJECTS)
        formatter = formatter_for(app)

        written = formatter.format(app, formatter.parse(app, system_b()), system_b())

        assert (written.address, written.association, written.objects) == (ADDRESS, hexed('0003', '0101', '0203',
                                                                                           '0201', 'ffff'), DESCRIPTORS)
        assert written.locations == LOCATIONS and written.acknowledge == b''

    def test_associations_are_written_sending_first(self):
        app = make_app(SYSTEM_B, OBJECTS)
        formatter = formatter_for(app)
        tables = replace(formatter.parse(app, system_b()), associations=((1, 1, False), (1, 3, True), (0, 1, True)))

        written = formatter.format(app, tables, system_b())

        assert written.association == hexed('0003', '0101', '0203', '0201', 'ffff')

    def test_an_active_object_gets_its_flags_priority_and_size(self):
        app = make_app(SYSTEM_B, OBJECTS)
        formatter = formatter_for(app)
        tables = activate(formatter.parse(app, system_b()), 2, 7, 'transmit', 'communication')

        written = formatter.format(app, tables, system_b())

        assert written.objects == hexed('0003', '9c00', '4407', 'dc08', 'ffff')

    def test_an_inactive_object_keeps_its_descriptor_except_the_communication_bit(self):
        app = make_app(SYSTEM_B, OBJECTS)
        formatter = formatter_for(app)
        old = hexed('0003', '9c00', 'f80a', 'dc08')
        tables = formatter.parse(app, system_b(objects=old))
        objects = list(tables.objects)
        objects[2] = GroupObject(2, False, flags('communication'), 3, 0)

        written = formatter.format(app, replace(tables, objects=tuple(objects)), system_b(objects=old))

        assert written.objects[2 + 2:2 + 4] == hexed('fc0a')

    def test_descriptors_behind_the_count_word_serve_as_old_bytes(self):
        app = make_app(SYSTEM_B, (1, 2, 3, 4))
        formatter = formatter_for(app)
        old = hexed('0003', '9c00', '0000', 'dc08', '0b07')
        tables = formatter.parse(app, system_b(objects=old))
        tables = replace(tables, objects=tables.objects + (GroupObject(4, False, flags(), 0, 0),))

        written = formatter.format(app, tables, system_b(objects=old))

        assert written.objects == hexed('0004', '9c00', '0000', 'dc08', '0b07')

    def test_an_object_beyond_the_old_table_starts_from_zero(self):
        app = make_app(SYSTEM_B, (1, 2, 3, 4))
        formatter = formatter_for(app)
        tables = formatter.parse(app, system_b(objects=hexed('0003', '9c00', '0000', 'dc08')))
        tables = replace(tables, objects=tables.objects + (GroupObject(4, False, flags('communication'), 0, 0),))

        written = formatter.format(app, tables, system_b(objects=hexed('0003', '9c00', '0000', 'dc08')))

        assert written.objects[-2:] == hexed('0400')

    @pytest.mark.parametrize(('code', 'held', 'warned'), [(21, '00', True), (55, '00', True), (20, '00', False),
                                                         (56, '00', False), (21, '15', False)])
    def test_an_object_of_15_to_49_bytes_warns_when_the_device_holds_code_zero(self, code, held, warned):
        app = make_app(SYSTEM_B, OBJECTS)
        formatter = formatter_for(app)
        old = hexed('0003', '9c00', f'00{held}', 'dc08')
        tables = activate(formatter.parse(app, system_b(objects=old)), 2, code, 'communication')

        warnings = formatter.format(app, tables, system_b(objects=old)).warnings

        assert len(warnings) == int(warned) and all(translated(w) for w in warnings)

    @pytest.mark.parametrize('number', [1, 3])
    def test_the_size_warning_covers_the_first_and_the_last_object(self, number):
        app = make_app(SYSTEM_B, OBJECTS)
        formatter = formatter_for(app)
        old = system_b(objects=hexed('0003', '9c00', '0000', 'dc00'))
        tables = activate(formatter.parse(app, old), number, 21, 'communication')

        assert len(formatter.format(app, tables, old).warnings) == 1

    def test_a_captured_object_table_shorter_than_its_count_is_refused(self):
        app = make_app(SYSTEM_B, OBJECTS)
        formatter = formatter_for(app)
        tables = formatter.parse(app, system_b())

        with refused():
            formatter.format(app, tables, system_b(objects=hexed('0003')))

    def test_an_inactive_object_never_warns_about_its_size(self):
        app = make_app(SYSTEM_B, OBJECTS)
        formatter = formatter_for(app)
        tables = formatter.parse(app, system_b())
        objects = list(tables.objects)
        objects[2] = GroupObject(2, False, flags(), 0, 21)

        assert formatter.format(app, replace(tables, objects=tuple(objects)), system_b()).warnings == ()

    def test_an_object_beyond_the_held_descriptors_does_not_warn(self):
        app = make_app(SYSTEM_B, (1, 2, 3, 4))
        formatter = formatter_for(app)
        tables = formatter.parse(app, system_b())
        tables = replace(tables, objects=tables.objects + (GroupObject(4, True, flags(), 0, 21),))

        assert formatter.format(app, tables, system_b()).warnings == ()

    def test_responders_are_written_as_a_bit_field(self):
        app = make_app(SYSTEM_B_PL, OBJECTS, tables='')
        formatter = formatter_for(app)
        address = hexed('0009', *(f'08{n:02x}' for n in range(9)))
        tables = replace(formatter.parse(app, system_b(address=address, association=b'')),
                         responders=frozenset({0x0801, 0x0808}))

        written = formatter.format(app, tables, system_b(address=address, association=b''))

        assert written.acknowledge == b'\x02\x01'

    def test_responders_in_one_byte_are_all_kept(self):
        app = make_app(SYSTEM_B_PL, OBJECTS)
        formatter = formatter_for(app)
        tables = replace(formatter.parse(app, system_b()), responders=frozenset({0x0801, 0x0802}))

        assert formatter.format(app, tables, system_b()).acknowledge == b'\x03'

    @pytest.mark.parametrize(('count', 'length'), [(0, 0), (1, 1), (8, 1), (9, 2)])
    def test_the_acknowledge_field_has_one_bit_per_address(self, count, length):
        app = make_app(SYSTEM_B_PL, OBJECTS, tables='')
        formatter = formatter_for(app)
        tables = replace(formatter.parse(app, system_b(association=b'')), addresses=tuple(range(1, count + 1)))

        assert len(formatter.format(app, tables, system_b(association=b'')).acknowledge) == length

    def test_the_largest_association_index_of_one_byte_fits(self):
        app = make_app(SYSTEM_B, OBJECTS, tables='')
        formatter = formatter_for(app)
        tables = replace(formatter.parse(app, system_b(association=b'')), associations=((254, 255, True),))

        assert formatter.format(app, tables, system_b(association=b'')).association == hexed('0001', 'ffff')

    def test_an_association_index_beyond_one_byte_is_refused(self):
        app = make_app(SYSTEM_B, OBJECTS, tables='')
        formatter = formatter_for(app)
        tables = replace(formatter.parse(app, system_b()), associations=((255, 1, True),))

        with refused(TableCapacityError):
            formatter.format(app, tables, system_b())

    def test_an_object_number_beyond_one_byte_is_refused(self):
        app = make_app(SYSTEM_B, OBJECTS, tables='')
        formatter = formatter_for(app)
        tables = replace(formatter.parse(app, system_b()), associations=((0, 256, True),))

        with refused(TableCapacityError):
            formatter.format(app, tables, system_b())

    def test_four_byte_associations_hold_large_numbers(self):
        app = make_app(SYSTEM_B, OBJECTS, tables='')
        formatter = formatter_for(app, four_byte_associations=True)
        tables = replace(formatter.parse(app, system_b(association=b'')), associations=((255, 256, True),))

        written = formatter.format(app, tables, system_b(association=b''))

        assert written.association == hexed('0001', '0100', '0100')

    def test_too_many_group_addresses_are_refused(self):
        app = make_app(SYSTEM_B, OBJECTS)
        formatter = formatter_for(app)
        tables = replace(formatter.parse(app, system_b()), addresses=tuple(range(1, 10)))

        with refused(TableCapacityError):
            formatter.format(app, tables, system_b())


# System 300: element data without count; 6-byte object entries (reserved byte, flag byte, DPT main, DPT sub).
S300_ADDRESS = hexed('0801', '0802')
S300_ASSOCIATION = hexed('0101', '0203', '0201')
S300_OBJECTS = hexed('aa' '9c' '0001' '0001', 'bb' '20' '0005' '0001', 'cc' 'dc' '0009' '0001')


def system300(address=S300_ADDRESS, association=S300_ASSOCIATION, objects=S300_OBJECTS):
    return TableBytes(address, association, objects, dict(LOCATIONS))


class TestSystem300:
    def test_parsing_reads_elements_without_count(self):
        app = make_app(SYSTEM300, OBJECTS)

        tables = formatter_for(app).parse(app, system300())

        assert tables.addresses == (0x0801, 0x0802)
        assert tables.associations == ((0, 1, True), (1, 3, True), (1, 1, False))
        assert [o.number for o in tables.objects] == [0, 1, 2, 3]

    def test_the_size_code_is_zero_and_bit_five_is_no_read_on_init(self):
        app = make_app(SYSTEM300, OBJECTS)

        objects = formatter_for(app).parse(app, system300()).objects

        assert {o.size_code for o in objects} == {0}
        assert objects[2].flags['read_on_init'] is False

    def test_object_zero_is_empty_and_activity_follows_flag_or_link(self):
        app = make_app(SYSTEM300, OBJECTS)

        tables = formatter_for(app).parse(app, system300())

        assert tables.objects[0] == GroupObject(0, False, flags(), 0, 0)
        assert [o.active for o in tables.objects[1:]] == [True, False, True]
        assert tables.responders == frozenset()

    def test_a_link_through_address_index_zero_makes_an_object_active(self):
        app = make_app(SYSTEM300, OBJECTS)

        tables = formatter_for(app).parse(app, system300(association=hexed('0101', '0102', '0203')))

        assert tables.objects[2].active is True

    def test_an_association_beyond_the_address_table_links_nothing(self):
        app = make_app(SYSTEM300, OBJECTS)

        tables = formatter_for(app).parse(app, system300(association=hexed('0101', '0302', '0203')))

        assert tables.objects[2].active is False

    def test_unchanged_tables_are_written_byte_for_byte(self):
        app = make_app(SYSTEM300, OBJECTS)
        formatter = formatter_for(app)

        written = formatter.format(app, formatter.parse(app, system300()), system300())

        assert (written.address, written.association, written.objects) == (S300_ADDRESS, S300_ASSOCIATION,
                                                                           S300_OBJECTS)
        assert written.locations == LOCATIONS

    def test_a_flag_change_keeps_the_reserved_byte_the_dpt_and_bit_five(self):
        app = make_app(SYSTEM300, OBJECTS)
        formatter = formatter_for(app)
        tables = activate(formatter.parse(app, system300()), 2, 0, 'transmit', 'read_on_init', 'communication')

        written = formatter.format(app, tables, system300())

        assert written.objects[6:12] == hexed('bb', '64', '0005', '0001')

    def test_bit_five_stays_cleared_when_the_device_holds_it_cleared(self):
        app = make_app(SYSTEM300, OBJECTS)
        formatter = formatter_for(app)
        tables = activate(formatter.parse(app, system300()), 1, 0, 'read_on_init', 'write')

        assert formatter.format(app, tables, system300()).objects[:6] == hexed('aa', '10', '0001', '0001')

    def test_element_counts_name_each_table(self):
        formatter = formatter_for(make_app(SYSTEM300, OBJECTS))

        assert formatter.element_counts(system300()) == {'address': 2, 'association': 3, 'objects': 3}

    def test_four_byte_associations_count_words(self):
        formatter = formatter_for(make_app(SYSTEM300, OBJECTS), four_byte_associations=True)

        assert formatter.element_counts(system300(association=hexed('00010001')))['association'] == 1

    def test_an_object_beyond_the_captured_table_is_refused(self):
        app = make_app(SYSTEM300, (1, 2, 3, 4))
        formatter = formatter_for(app)
        tables = formatter.parse(app, system300())
        tables = replace(tables, objects=tables.objects + (GroupObject(4, False, flags(), 0, 0),))

        with refused():
            formatter.format(app, tables, system300())

    def test_object_numbers_with_gaps_are_refused(self):
        app = make_app(SYSTEM300, OBJECTS)
        formatter = formatter_for(app)
        tables = formatter.parse(app, system300())
        tables = replace(tables, objects=tables.objects[:2] + tables.objects[3:])

        with refused():
            formatter.format(app, tables, system300())

    def test_an_incomplete_object_entry_is_refused(self):
        app = make_app(SYSTEM300, OBJECTS)

        with refused():
            formatter_for(app).parse(app, system300(objects=S300_OBJECTS[:-1]))

    def test_too_many_associations_are_refused(self):
        app = make_app(SYSTEM300, OBJECTS)
        formatter = formatter_for(app)
        tables = replace(formatter.parse(app, system300()), associations=((0, 1, True),) * 9)

        with refused(TableCapacityError):
            formatter.format(app, tables, system300())
