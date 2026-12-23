"""Memory formats: System 1, System 2, System 300 Legacy and System 7 read and write absolute table memory."""
import base64
from dataclasses import replace

import pytest

from configuration.conftest import SEGMENT, flags, make_app, refused
from knxplain.configuration.communication_tables import GroupObject
from knxplain.configuration.table_formats import TableBytes, TableCapacityError, formatter_for
from knxplain.devices.masks.errors import UnsupportedLayout

OWN = '1104'
PAD = 'ffffffff'
OBJECTS = (0, 1, 2)
LEGACY = 'MV-0300-01000000000000000000'
EASY = '<Options EasyCtrlModeModeStyleEmptyGroupComTables="true"/>'


def hexed(*parts):
    return bytes.fromhex(''.join(parts))


def segments(lsm1=None, lsm2=None, flags1=0):
    rows = [f'<LdCtrlAbsSegment LsmIdx="{lsm}" Address="{address}" SegFlags="{seg}"/>'
            for lsm, address, seg in ((1, lsm1, flags1), (2, lsm2, 0)) if address is not None]
    return f'<Extension>{"".join(rows)}</Extension>'


# Two group addresses 0/0/... 1/0/1 and 1/0/2; object 0 sends on 1/0/1, object 2 on 1/0/2, object 1 is free.
ADDRESS = hexed('03', OWN, '0801', '0802', PAD)
RESERVED = hexed('03', '0100', 'fe01', '0202', PAD)
# Count, RAM pointer, then (value pointer, configuration, type) per object.
MEMORY_OBJECTS = hexed('03', 'aa', '10' '9c' '00', '11' '00' '00', '12' 'dc' '08')
LOCATIONS = {'address': 0x116, 'association': 0x150, 'objects': 0x180}


def base(address=ADDRESS, association=RESERVED, objects=MEMORY_OBJECTS, **locations):
    return TableBytes(address, association, objects, {**LOCATIONS, **locations})


def link_object_one(tables, size_code=0):
    """The parsed tables with object 1 active and sending on the new address 1/0/3."""
    objects = list(tables.objects)
    objects[1] = GroupObject(1, True, flags('communication', 'write'), 0, size_code)
    return replace(tables, objects=tuple(objects), addresses=tables.addresses + (0x0803,),
                   associations=tables.associations + ((2, 1, True),))


class TestSystem2:
    def test_parsing_reads_addresses_reserved_slots_and_objects(self):
        app = make_app('MV-0020', OBJECTS)

        tables = formatter_for(app).parse(app, base())

        assert tables.addresses == (0x0801, 0x0802)
        assert tables.associations == ((0, 0, True), (1, 2, True))
        assert [o.active for o in tables.objects] == [True, False, True]
        assert tables.objects[0].flags == flags('update', 'write', 'read', 'communication')
        assert (tables.objects[2].priority, tables.objects[2].size_code) == (0, 8)

    def test_bit_five_is_never_read_as_read_on_init(self):
        app = make_app('MV-0020', OBJECTS)
        objects = hexed('03', 'aa', '10' 'bc' '00', '11' '20' '00', '12' 'dc' '08')

        tables = formatter_for(app).parse(app, base(objects=objects))

        assert [o.flags['read_on_init'] for o in tables.objects] == [False, False, False]

    def test_a_link_through_address_index_zero_makes_an_object_active(self):
        app = make_app('MV-0020', OBJECTS)

        tables = formatter_for(app).parse(app, base(association=hexed('03', '0100', '0101', '0202')))

        assert tables.objects[1].active is True

    def test_a_reserved_slot_beyond_the_address_table_links_nothing(self):
        app = make_app('MV-0020', OBJECTS)

        tables = formatter_for(app).parse(app, base(association=hexed('03', '0100', '0301', '0202')))

        assert tables.objects[1].active is False
        assert tables.associations == ((0, 0, True), (2, 1, False), (1, 2, True))

    def test_an_entry_in_the_slot_of_another_object_is_not_sending(self):
        app = make_app('MV-0020', OBJECTS)

        tables = formatter_for(app).parse(app, base(association=hexed('03', '0100', '0200', '0202')))

        assert tables.associations == ((0, 0, True), (1, 0, False), (1, 2, True))

    def test_only_slots_below_the_object_count_are_reserved(self):
        app = make_app('MV-0020', OBJECTS)

        tables = formatter_for(app).parse(app, base(association=hexed('04', '0100', 'fe01', '0202', 'fe03')))

        assert tables.associations == ((0, 0, True), (1, 2, True), (0xFD, 3, False))

    def test_a_capture_without_object_table_is_refused(self):
        app = make_app('MV-0020', OBJECTS)

        with refused():
            formatter_for(app).parse(app, base(objects=b''))

    def test_unchanged_tables_are_written_byte_for_byte(self):
        app = make_app('MV-0020', OBJECTS)
        formatter = formatter_for(app)

        written = formatter.format(app, formatter.parse(app, base()), base())

        assert (written.address, written.association, written.objects) == (ADDRESS, RESERVED, MEMORY_OBJECTS)
        assert (written.locations, written.warnings) == (LOCATIONS, ())

    def test_the_product_count_byte_wins_with_a_warning(self):
        data = base64.b64encode(bytes((5,))).decode()
        app = make_app('MV-0020', OBJECTS, code=f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"/>'
                                                f'<AbsoluteSegment Id="X" Address="384" Size="1"><Data>{data}</Data>'
                                                f'</AbsoluteSegment>')
        formatter = formatter_for(app)

        written = formatter.format(app, formatter.parse(app, base()), base())

        assert written.objects[0] == 5 and len(written.warnings) == 1

    def test_size_code_fourteen_is_the_largest_code_written(self):
        app = make_app('MV-0020', OBJECTS)
        formatter = formatter_for(app)

        written = formatter.format(app, link_object_one(formatter.parse(app, base()), 14), base())

        assert written.objects[2 + 5] == 14

    def test_an_inactive_object_keeps_its_type_byte_whatever_the_model_size(self):
        app = make_app('MV-0020', OBJECTS)
        formatter = formatter_for(app)
        old = hexed('03', 'aa', '10' '9c' '00', '11' '00' '3f', '12' 'dc' '08')
        tables = formatter.parse(app, base(objects=old))
        objects = list(tables.objects)
        objects[1] = GroupObject(1, False, flags(), 0, 0)

        written = formatter.format(app, replace(tables, objects=tuple(objects)), base(objects=old))

        assert written.objects[2 + 5] == 0x3F

    @pytest.mark.parametrize('extension', [segments(lsm1=0x116, flags1=0x40), '<Extension><LdCtrlAbsSegment '
                                                                             'LsmIdx="1" Address="278"/></Extension>',
                                           segments(lsm2=0x150, flags1=0x80)])
    def test_dynamic_management_accepts_segments_without_inline_crc(self, extension):
        app = make_app('MV-0020', OBJECTS, program='DynamicTableManagement="true"', static=extension)
        start = TableBytes(ADDRESS[:7], RESERVED, MEMORY_OBJECTS, {**LOCATIONS, 'association': 0x116 + 7})
        formatter = formatter_for(app)

        assert formatter.format(app, formatter.parse(app, start), start).locations['association'] == 0x116 + 7

    def test_a_new_sending_link_takes_the_reserved_slot_of_its_object(self):
        app = make_app('MV-0020', OBJECTS)
        formatter = formatter_for(app)

        written = formatter.format(app, link_object_one(formatter.parse(app, base())), base())

        assert written.address == hexed('04', OWN, '0801', '0802', '0803', PAD[4:])
        assert written.association == hexed('03', '0100', '0301', '0202', PAD)
        assert written.objects == hexed('03', 'aa', '10' '9c' '00', '11' '14' '00', '12' 'dc' '08')

    def test_bit_five_and_the_high_type_bits_stay_as_the_device_holds_them(self):
        app = make_app('MV-0020', OBJECTS)
        formatter = formatter_for(app)
        old = hexed('03', 'aa', '10' '9c' '00', '11' '20' 'c0', '12' 'dc' '08')

        written = formatter.format(app, link_object_one(formatter.parse(app, base(objects=old)), 3), base(objects=old))

        assert written.objects[2 + 3:2 + 6] == hexed('11', '34', 'c3')

    def test_an_inactive_object_keeps_its_type_byte(self):
        app = make_app('MV-0020', OBJECTS)
        formatter = formatter_for(app)
        old = hexed('03', 'aa', '10' '9c' '00', '11' '00' '3f', '12' 'dc' '08')

        written = formatter.format(app, formatter.parse(app, base(objects=old)), base(objects=old))

        assert written.objects == old

    def test_a_size_code_beyond_fourteen_is_refused_for_an_active_object(self):
        app = make_app('MV-0020', OBJECTS)
        formatter = formatter_for(app)

        with refused():
            formatter.format(app, link_object_one(formatter.parse(app, base()), 15), base())

    def test_the_eib_easy_style_writes_associations_without_reserved_slots(self):
        app = make_app('MV-0020', OBJECTS, static=EASY)
        formatter = formatter_for(app)
        tables = formatter.parse(app, base())
        idle = replace(tables, objects=tuple(replace(o, active=False) for o in tables.objects),
                       associations=((1, 2, False),))

        written = formatter.format(app, idle, base())

        assert written.association[:3] == hexed('01', '0202')

    def test_too_many_written_associations_are_refused(self):
        app = make_app('MV-0020', OBJECTS, tables=f'<AddressTable CodeSegment="{SEGMENT}" Offset="22"/>'
                                                  f'<AssociationTable CodeSegment="{SEGMENT}" Offset="80" '
                                                  f'MaxEntries="2"/>')
        formatter = formatter_for(app)

        with refused(TableCapacityError):
            formatter.format(app, formatter.parse(app, base()), base())

    def test_dynamic_management_moves_the_association_table_behind_the_addresses(self):
        app = make_app('MV-0020', OBJECTS, program='DynamicTableManagement="true"')
        formatter = formatter_for(app)
        start = TableBytes(ADDRESS[:7], RESERVED, MEMORY_OBJECTS, {**LOCATIONS, 'association': 0x116 + 7})

        written = formatter.format(app, link_object_one(formatter.parse(app, start)), start)

        assert written.locations['association'] == 0x116 + 9
        assert written.association[:7] == hexed('03', '0100', '0301', '0202')

    def test_dynamic_management_refuses_an_inline_crc_of_the_address_table(self):
        app = make_app('MV-0020', OBJECTS, program='DynamicTableManagement="true"',
                       static=segments(lsm1=0x116, flags1=0x80))
        start = TableBytes(ADDRESS[:7], RESERVED, MEMORY_OBJECTS, {**LOCATIONS, 'association': 0x116 + 7})
        formatter = formatter_for(app)

        with refused():
            formatter.format(app, formatter.parse(app, start), start)

    def test_a_linked_object_without_its_reserved_sending_slot_is_refused(self):
        app = make_app('MV-0020', OBJECTS)

        with refused():
            formatter_for(app).parse(app, base(association=hexed('04', 'fe00', 'fe01', 'fe02', '0100')))


class TestSystem1:
    def test_the_bcu10_flavour_sets_update_and_transmit_and_keeps_bit_five(self):
        app = make_app('MV-0010', OBJECTS)
        formatter = formatter_for(app)
        old = hexed('03', 'aa', '10' '9c' '00', '11' '20' '00', '12' 'dc' '08')

        written = formatter.format(app, link_object_one(formatter.parse(app, base(objects=old))), base(objects=old))

        assert written.objects[2 + 3:2 + 6] == hexed('11', 'f4', '00')

    def test_the_default_flavour_sets_update_only(self):
        app = make_app('MV-0011', OBJECTS)
        formatter = formatter_for(app)

        written = formatter.format(app, link_object_one(formatter.parse(app, base())), base())

        assert written.objects[2 + 3:2 + 6] == hexed('11', '94', '00')

    def test_reserved_slots_apply_and_the_pointer_location_is_reported(self):
        app = make_app('MV-0010', OBJECTS)
        formatter = formatter_for(app)

        written = formatter.format(app, link_object_one(formatter.parse(app, base())), base())

        assert written.association[:7] == hexed('03', '0100', '0301', '0202')
        assert written.locations == LOCATIONS

    def test_the_capacity_counts_the_free_reserved_slots(self):
        app = make_app('MV-0010', OBJECTS, tables=f'<AddressTable CodeSegment="{SEGMENT}" Offset="22"/>'
                                                  f'<AssociationTable CodeSegment="{SEGMENT}" Offset="80" '
                                                  f'MaxEntries="2"/>')
        formatter = formatter_for(app)

        with refused(TableCapacityError):
            formatter.format(app, formatter.parse(app, base()), base())

    def test_dynamic_management_needs_both_capacities(self):
        app = make_app('MV-0010', OBJECTS, program='DynamicTableManagement="true"',
                       tables=f'<AddressTable CodeSegment="{SEGMENT}" Offset="22"/>'
                              f'<AssociationTable CodeSegment="{SEGMENT}" Offset="80" MaxEntries="8"/>')
        start = TableBytes(ADDRESS[:7], RESERVED, MEMORY_OBJECTS, {**LOCATIONS, 'association': 0x116 + 7})
        formatter = formatter_for(app)

        with refused():
            formatter.format(app, formatter.parse(app, start), start)

    def test_dynamic_management_refuses_tables_beyond_both_nominal_tables(self):
        app = make_app('MV-0010', OBJECTS, program='DynamicTableManagement="true"',
                       tables=f'<AddressTable CodeSegment="{SEGMENT}" Offset="22" MaxEntries="2"/>'
                              f'<AssociationTable CodeSegment="{SEGMENT}" Offset="80" MaxEntries="3"/>')
        start = TableBytes(ADDRESS[:7], RESERVED, MEMORY_OBJECTS, {**LOCATIONS, 'association': 0x116 + 7})
        formatter = formatter_for(app)
        tables = formatter.parse(app, start)

        formatter.format(app, tables, start)
        with refused(TableCapacityError):
            formatter.format(app, link_object_one(tables), start)

    def test_dynamic_management_moves_the_association_table(self):
        app = make_app('MV-0010', OBJECTS, program='DynamicTableManagement="true"')
        start = TableBytes(ADDRESS[:7], RESERVED, MEMORY_OBJECTS, {**LOCATIONS, 'association': 0x116 + 7})
        formatter = formatter_for(app)

        written = formatter.format(app, link_object_one(formatter.parse(app, start)), start)

        assert written.locations['association'] == 0x116 + 9


class TestSystem1PowerLine:
    def test_bit_15_of_an_address_marks_a_group_responder(self):
        app = make_app('MV-1011', OBJECTS)

        tables = formatter_for(app).parse(app, base(address=hexed('03', OWN, '0801', '8802', PAD)))

        assert tables.addresses == (0x0801, 0x0802)
        assert tables.responders == frozenset({0x0802})

    def test_an_address_held_twice_after_masking_is_refused(self):
        app = make_app('MV-1011', OBJECTS)

        with refused():
            formatter_for(app).parse(app, base(address=hexed('03', OWN, '0801', '8801', PAD)))

    def test_responders_are_written_with_bit_15(self):
        app = make_app('MV-1011', OBJECTS)
        formatter = formatter_for(app)
        tables = replace(formatter.parse(app, base()), responders=frozenset({0x0802}))

        written = formatter.format(app, tables, base())

        assert written.address[:7] == hexed('03', OWN, '0801', '8802')

    def test_main_groups_above_15_are_refused(self):
        app = make_app('MV-1011', OBJECTS)
        formatter = formatter_for(app)
        tables = replace(formatter.parse(app, base()), addresses=(0x0801, 0x8802))

        with refused():
            formatter.format(app, tables, base())

    def test_other_system_1_flavours_write_all_16_address_bits(self):
        app = make_app('MV-0010', OBJECTS)
        formatter = formatter_for(app)
        tables = replace(formatter.parse(app, base()), addresses=(0x0801, 0x8802), responders=frozenset({0x0801}))

        written = formatter.format(app, tables, base())

        assert formatter.parse(app, base(address=hexed('03', OWN, '0801', '8802'))).responders == frozenset()
        assert written.address[:7] == hexed('03', OWN, '0801', '8802')


class TestSystem300Legacy:
    def test_parsing_reads_the_sending_block_instead_of_reserved_slots(self):
        app = make_app(LEGACY, OBJECTS)

        tables = formatter_for(app).parse(app, base(association=hexed('03', '0100', '0202', '0100', PAD)))

        assert tables.associations == ((0, 0, True), (1, 2, True), (0, 0, False))

    def test_writing_sorts_sending_associations_first(self):
        app = make_app(LEGACY, OBJECTS)
        formatter = formatter_for(app)
        tables = replace(formatter.parse(app, base()), associations=((0, 2, False), (1, 2, True), (0, 0, True)))

        written = formatter.format(app, tables, base())

        assert written.association[:7] == hexed('03', '0100', '0202', '0102')

    def test_load_control_addresses_locate_the_tables(self):
        app = make_app(LEGACY, OBJECTS, static=segments(lsm1=0x4000, lsm2=0x4100))
        formatter = formatter_for(app)

        written = formatter.format(app, formatter.parse(app, base()), base())

        assert (written.locations['address'], written.locations['association']) == (0x4000, 0x4100)

    def test_without_load_controls_the_product_locations_apply(self):
        app = make_app(LEGACY, OBJECTS)
        formatter = formatter_for(app)

        written = formatter.format(app, formatter.parse(app, base()), base())

        assert written.locations == LOCATIONS

    def test_two_addresses_for_one_segment_are_refused(self):
        app = make_app(LEGACY, OBJECTS, static=segments(lsm1=0x4000) + segments(lsm1=0x4200))
        formatter = formatter_for(app)

        with refused():
            formatter.format(app, formatter.parse(app, base()), base())


# System 7: count, two RAM pointer bytes, then (value pointer x2, configuration, type) per object.
SYSTEM7_OBJECTS = hexed('03', 'aaaa', '1000' '9c' '00', '1100' '00' '00', '1200' 'dc' '08')
SYSTEM7_ASSOCIATIONS = hexed('02', '0100', '0202', PAD)


class TestSystem7:
    def test_parsing_reads_the_sending_block_and_objects(self):
        app = make_app('MV-0701', OBJECTS)
        objects = hexed('03', 'aaaa', '1000' 'bc' '00', '1100' '20' '00', '1200' 'dc' '08')

        tables = formatter_for(app).parse(app, base(association=SYSTEM7_ASSOCIATIONS, objects=objects))

        assert tables.associations == ((0, 0, True), (1, 2, True))
        assert [o.active for o in tables.objects] == [True, False, True]
        assert [o.flags['read_on_init'] for o in tables.objects] == [False, False, False]
        assert (tables.objects[2].size_code, tables.responders) == (8, frozenset())

    def test_a_link_through_address_index_zero_makes_an_object_active(self):
        app = make_app('MV-0701', OBJECTS)

        tables = formatter_for(app).parse(app, base(association=hexed('03', '0100', '0101', '0202'),
                                                    objects=SYSTEM7_OBJECTS))

        assert tables.objects[1].active is True

    def test_an_association_beyond_the_address_table_links_nothing(self):
        app = make_app('MV-0701', OBJECTS)

        tables = formatter_for(app).parse(app, base(association=hexed('03', '0100', '0301', '0202'),
                                                    objects=SYSTEM7_OBJECTS))

        assert tables.objects[1].active is False

    def test_unchanged_tables_are_written_byte_for_byte(self):
        app = make_app('MV-0701', OBJECTS)
        formatter = formatter_for(app)
        start = base(association=SYSTEM7_ASSOCIATIONS, objects=SYSTEM7_OBJECTS)

        written = formatter.format(app, formatter.parse(app, start), start)

        assert (written.address, written.association, written.objects) == (ADDRESS, SYSTEM7_ASSOCIATIONS,
                                                                           SYSTEM7_OBJECTS)
        assert written.locations == {'address': 0x4000, 'association': 0x150, 'objects': 0x180}

    def test_an_active_object_keeps_bit_five_and_the_high_type_bits(self):
        app = make_app('MV-0701', OBJECTS)
        formatter = formatter_for(app)
        old = hexed('03', 'aaaa', '1000' '9c' '00', '1100' '20' 'c0', '1200' 'dc' '08')
        start = base(association=SYSTEM7_ASSOCIATIONS, objects=old)

        written = formatter.format(app, link_object_one(formatter.parse(app, start), 3), start)

        assert written.objects[3 + 4:3 + 8] == hexed('1100', '34', 'c3')
        assert written.association[:7] == hexed('03', '0100', '0301', '0202')

    def test_an_inactive_object_changes_only_its_communication_bit(self):
        app = make_app('MV-0701', OBJECTS)
        formatter = formatter_for(app)
        old = hexed('03', 'aaaa', '1000' '9c' '00', '1100' 'fb' '3f', '1200' 'dc' '08')
        start = base(association=SYSTEM7_ASSOCIATIONS, objects=old)
        tables = formatter.parse(app, start)
        objects = list(tables.objects)
        objects[1] = GroupObject(1, False, flags('communication'), 0, 0)

        written = formatter.format(app, replace(tables, objects=tuple(objects)), start)

        assert written.objects[3 + 4:3 + 8] == hexed('1100', 'ff', '3f')

    def test_the_product_count_byte_wins_with_a_warning(self):
        data = base64.b64encode(bytes((5,))).decode()
        app = make_app('MV-0701', OBJECTS, code=f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"/>'
                                                f'<AbsoluteSegment Id="X" Address="384" Size="1"><Data>{data}</Data>'
                                                f'</AbsoluteSegment>')
        formatter = formatter_for(app)
        start = base(association=SYSTEM7_ASSOCIATIONS, objects=SYSTEM7_OBJECTS)

        written = formatter.format(app, formatter.parse(app, start), start)

        assert written.objects[0] == 5 and len(written.warnings) == 1

    def test_dynamic_management_moves_the_association_table(self):
        app = make_app('MV-0701', OBJECTS, program='DynamicTableManagement="true"',
                       code=f'<AbsoluteSegment Id="{SEGMENT}" Address="16384" Size="256"/>',
                       tables=f'<AddressTable CodeSegment="{SEGMENT}" MaxEntries="8"/>'
                              f'<AssociationTable CodeSegment="{SEGMENT}" Offset="7" MaxEntries="8"/>')
        formatter = formatter_for(app)
        start = TableBytes(ADDRESS[:7], SYSTEM7_ASSOCIATIONS, SYSTEM7_OBJECTS, {'association': 0x4000 + 7})

        written = formatter.format(app, link_object_one(formatter.parse(app, start)), start)

        assert written.locations['association'] == 0x4000 + 9

    def test_too_many_group_addresses_are_refused(self):
        app = make_app('MV-0701', OBJECTS, tables=f'<AddressTable CodeSegment="{SEGMENT}" Offset="22" '
                                                  f'MaxEntries="2"/>'
                                                  f'<AssociationTable CodeSegment="{SEGMENT}" Offset="80"/>')
        formatter = formatter_for(app)
        start = base(association=SYSTEM7_ASSOCIATIONS, objects=SYSTEM7_OBJECTS)

        with refused(TableCapacityError):
            formatter.format(app, link_object_one(formatter.parse(app, start)), start)

    def test_a_linked_object_outside_the_sending_block_is_refused(self):
        app = make_app('MV-0701', OBJECTS)

        with refused():
            formatter_for(app).parse(app, base(association=hexed('02', '0202', '0100'), objects=SYSTEM7_OBJECTS))


@pytest.mark.parametrize('mask', ['MV-0300', 'MV-091A'])
def test_masks_without_memory_formatter_are_refused(mask):
    with refused(UnsupportedLayout):
        formatter_for(make_app(mask))
