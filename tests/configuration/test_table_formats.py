"""Selection of the table formatter per mask and the shared building blocks of the formatters."""
import base64

import pytest

from configuration.conftest import APP, SEGMENT, flags, make_app, mask_with, refused, translated
from knxplain.configuration.communication_tables import CommunicationTables, GroupObject
from knxplain.configuration.table_formats import fixed_flags, formatter_for, formatter_name, has_association_pointer
from knxplain.configuration.table_formats.base import (MEMORY_OBJECTS, ObjectLayout, TableBytes, TableCapacityError,
                                                       address_words, check_capacity, dynamic_management,
                                                       has_resource, memory_tsap, object_entries, object_table,
                                                       overlay, parse_object, preset_byte,
                                                       relocate_association_table, resource_flavour,
                                                       serialize_memory_tables, split_elements, table_address)
from knxplain.configuration.table_formats.system1 import System1
from knxplain.configuration.table_formats.system2 import System2, System300Legacy
from knxplain.configuration.table_formats.system7 import System7
from knxplain.configuration.table_formats.system300 import System300
from knxplain.configuration.table_formats.system_b import SystemB
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.table_image import FREE_SLOT

LEGACY = 'MV-0300-01000000000000000000'
SYSTEM300 = 'MV-0300-01000001000000000000'
OWN = b'\x11\x04'


def model(objects=1, addresses=(), associations=()):
    entries = tuple(GroupObject(n, True, flags(), 0, 0) for n in range(objects))
    return CommunicationTables(entries, tuple(addresses), tuple(associations), frozenset())


class TestFormatterSelection:
    @pytest.mark.parametrize(('mask', 'name'), [
        ('MV-0010', 'System1'), ('MV-1011', 'System1'), ('MV-0020', 'System2'), (LEGACY, 'System300Legacy'),
        ('MV-0701', 'System7'), ('MV-07B0', 'SystemB'), ('MV-17B0', 'SystemB'), (SYSTEM300, 'System300'),
        ('MV-0900', 'Router'), ('MV-091A', 'Router'), ('MV-0300', None), ('MV-0001', None), ('MV-FFFF', None),
    ])
    def test_the_mask_selects_the_formatter(self, mask, name):
        assert formatter_name(make_app(mask)) == name

    @pytest.mark.parametrize(('mask', 'kind'), [('MV-0010', System1), ('MV-0020', System2),
                                                (LEGACY, System300Legacy), ('MV-0701', System7),
                                                ('MV-07B0', SystemB), (SYSTEM300, System300)])
    def test_the_formatter_instance_belongs_to_the_mask(self, mask, kind):
        assert type(formatter_for(make_app(mask))) is kind

    def test_the_association_width_reaches_the_formatter(self):
        assert formatter_for(make_app('MV-07B0'), four_byte_associations=True).four_byte_associations is True
        assert formatter_for(make_app('MV-07B0')).four_byte_associations is False

    @pytest.mark.parametrize('mask', ['MV-0300', 'MV-091A'])
    def test_a_mask_without_formatter_is_refused(self, mask):
        with refused(UnsupportedLayout):
            formatter_for(make_app(mask))


class TestFixedFlags:
    @pytest.mark.parametrize(('mask', 'fixed'), [
        ('MV-0010', {'update', 'transmit', 'read_on_init'}),
        ('MV-0011', {'update', 'read_on_init'}),
        ('MV-1011', {'update', 'read_on_init'}),
        ('MV-0020', {'read_on_init'}), (LEGACY, {'read_on_init'}), ('MV-0701', {'read_on_init'}),
        (SYSTEM300, {'read_on_init'}), ('MV-07B0', set()), ('MV-091A', set()), ('MV-0300', set()),
    ])
    def test_the_formatter_decides_which_flags_a_project_cannot_change(self, mask, fixed):
        assert fixed_flags(make_app(mask)) == fixed


class TestAssociationPointer:
    def test_system_1_always_writes_the_pointer(self):
        assert has_association_pointer(make_app('MV-0010'))

    def test_system_2_writes_it_for_an_association_table_in_page_one(self):
        assert has_association_pointer(make_app('MV-0020'))

    def test_system_2_writes_no_pointer_for_a_table_outside_page_one(self):
        app = make_app('MV-0020', code=f'<AbsoluteSegment Id="{SEGMENT}" Address="512" Size="256"/>')

        assert not has_association_pointer(app)

    @pytest.mark.parametrize('mask', ['MV-0701', 'MV-07B0', SYSTEM300, 'MV-091A'])
    def test_other_formatters_write_no_pointer(self, mask):
        assert not has_association_pointer(make_app(mask))


class TestMaskResources:
    def test_a_named_resource_is_found(self):
        app = make_app()
        app.mask_definition = mask_with(('GroupAcknowledgeTable', None))

        assert has_resource(app, 'GroupAcknowledgeTable')
        assert not has_resource(app, 'GroupObjectTable')

    def test_the_flavour_of_the_first_resource_type_is_returned(self):
        app = make_app()
        app.mask_definition = mask_with(('GroupObjectTable', 'GroupObjectTable_Bcu2'), ('Other', 'X'))

        assert resource_flavour(app, 'GroupObjectTable') == 'GroupObjectTable_Bcu2'

    def test_a_resource_without_type_has_no_flavour(self):
        app = make_app()
        app.mask_definition = mask_with(('GroupObjectTable', None))

        assert resource_flavour(app, 'GroupObjectTable') is None

    def test_without_a_mask_nothing_is_found(self):
        app = make_app('MV-FFFF')

        assert (has_resource(app, 'GroupObjectTable'), resource_flavour(app, 'GroupObjectTable')) == (False, None)


class TestProductTables:
    def test_a_table_address_is_its_segment_address_plus_the_offset(self):
        app = make_app()

        assert (table_address(app, 'AddressTable'), table_address(app, 'AssociationTable'),
                table_address(app, 'ComObjectTable')) == (0x116, 0x150, 0x180)

    def test_a_missing_offset_counts_as_zero(self):
        app = make_app(tables=f'<AddressTable CodeSegment="{SEGMENT}"/>')

        assert table_address(app, 'AddressTable') == 0x100

    @pytest.mark.parametrize('tables', ['', f'<AddressTable CodeSegment="{APP}_AS-9999"/>'])
    def test_a_table_without_a_unique_segment_is_refused(self, tables):
        with refused():
            table_address(make_app(tables=tables), 'AddressTable')

    def test_two_segments_with_the_table_id_are_refused(self):
        code = f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="8"/>' * 2

        with refused():
            table_address(make_app(code=code), 'AddressTable')

    @pytest.mark.parametrize(('attribute', 'dynamic'), [('DynamicTableManagement="true"', True),
                                                        ('DynamicTableManagement="false"', False), ('', False)])
    def test_dynamic_table_management_is_an_application_attribute(self, attribute, dynamic):
        assert dynamic_management(make_app(program=attribute)) is dynamic


class TestPresetByte:
    @staticmethod
    def app(data=b'\x05\x06\x07\x08', mask=None):
        body = f'<Data>{base64.b64encode(data).decode()}</Data>' if data is not None else ''
        body += f'<Mask>{base64.b64encode(mask).decode()}</Mask>' if mask is not None else ''
        return make_app(code=f'<AbsoluteSegment Id="{SEGMENT}" Address="384" Size="4">{body}</AbsoluteSegment>')

    def test_the_byte_comes_from_the_segment_data_at_the_address(self):
        assert preset_byte(self.app(), 0x182) == 7

    def test_a_zero_mask_byte_means_no_preset(self):
        assert preset_byte(self.app(mask=b'\xff\xff\x00\xff'), 0x182) is None
        assert preset_byte(self.app(mask=b'\xff\xff\x00\xff'), 0x181) == 6

    @pytest.mark.parametrize('address', [0x17F, 0x184])
    def test_an_address_outside_the_segment_has_no_preset(self, address):
        assert preset_byte(self.app(), address) is None

    def test_a_segment_without_data_has_no_preset(self):
        assert preset_byte(self.app(data=None), 0x180) is None

    def test_base64_data_may_span_several_lines(self):
        text = base64.b64encode(b'\x05\x06\x07\x08').decode()
        app = make_app(code=f'<AbsoluteSegment Id="{SEGMENT}" Address="384" Size="4"><Data>{text[:4]}\n  '
                            f'{text[4:]}</Data></AbsoluteSegment>')

        assert preset_byte(app, 0x183) == 8

    @pytest.mark.parametrize('text', ['BQYH*CA==', 'BQY', ''])
    def test_data_that_is_no_base64_or_empty_is_refused(self, text):
        app = make_app(code=f'<AbsoluteSegment Id="{SEGMENT}" Address="384" Size="4"><Data>{text}</Data>'
                            '</AbsoluteSegment>')

        with refused():
            preset_byte(app, 0x180)

    def test_empty_data_of_a_one_byte_segment_is_refused(self):
        app = make_app(code=f'<AbsoluteSegment Id="{SEGMENT}" Address="384" Size="1"><Data/></AbsoluteSegment>')

        with refused():
            preset_byte(app, 0x180)

    def test_data_shorter_than_the_segment_size_is_refused(self):
        with refused():
            preset_byte(self.app(data=b'\x05\x06'), 0x183)

    @pytest.mark.parametrize('attributes', ['Size="4"', 'Address="384"'])
    def test_a_segment_without_address_or_size_is_skipped(self, attributes):
        data = base64.b64encode(b'\x05').decode()
        app = make_app(code=f'<AbsoluteSegment Id="{SEGMENT}" {attributes}><Data>{data}</Data></AbsoluteSegment>')

        assert preset_byte(app, 0x180) is None


class TestCapacity:
    def test_tables_within_the_capacity_pass(self):
        check_capacity(make_app(), model(addresses=range(8), associations=[(0, 0, True)] * 8))

    def test_too_many_group_addresses_are_refused(self):
        with refused(TableCapacityError):
            check_capacity(make_app(), model(addresses=range(9)))

    def test_too_many_associations_are_refused(self):
        with refused(TableCapacityError):
            check_capacity(make_app(), model(associations=[(0, 0, True)] * 9))

    def test_the_written_association_count_can_replace_the_model_count(self):
        with refused(TableCapacityError):
            check_capacity(make_app(), model(), associations=9)
        check_capacity(make_app(), model(associations=[(0, 0, True)] * 9), associations=8)

    def test_without_declared_capacity_there_is_no_limit(self):
        check_capacity(make_app(tables=''), model(addresses=range(300), associations=[(0, 0, True)] * 300))


class TestElements:
    def test_overlay_keeps_the_old_bytes_behind_a_shorter_table(self):
        assert overlay(b'\x01\x02\x03\x04', b'\xaa') == b'\xaa\x02\x03\x04'
        assert overlay(b'\x01', b'\xaa\xbb') == b'\xaa\xbb'

    def test_elements_split_by_width(self):
        assert split_elements(b'\x01\x02\x03\x04', 2) == [b'\x01\x02', b'\x03\x04']

    def test_an_incomplete_element_is_refused(self):
        with refused():
            split_elements(b'\x01\x02\x03', 2)

    def test_addresses_become_big_endian_words(self):
        assert address_words((0x0801, 0x1234)) == b'\x08\x01\x12\x34'

    @pytest.mark.parametrize(('index', 'tsap'), [(0, 1), (1, 2), (2, FREE_SLOT), (-1, FREE_SLOT)])
    def test_a_memory_tsap_is_the_index_plus_one_or_a_free_slot(self, index, tsap):
        assert memory_tsap(index, (0x0801, 0x0802)) == tsap


class TestParseObject:
    def test_the_configuration_byte_gives_flags_and_priority(self):
        entry = parse_object(4, 0x9E, 8, False)  # update, write, read, communication; priority 2

        assert entry == GroupObject(4, True, flags('update', 'write', 'read', 'communication'), 2, 8)

    def test_a_valid_association_makes_an_object_without_communication_flag_active(self):
        assert parse_object(1, 0x00, 0, True).active is True
        assert parse_object(1, 0x00, 0, False).active is False

    def test_bit_five_is_no_read_on_init_flag_for_segment_selector_masks(self):
        assert parse_object(1, 0x20, 0, False).flags['read_on_init'] is True
        assert parse_object(1, 0x20, 0, False, read_on_init=False).flags['read_on_init'] is False


class TestMemoryTables:
    def test_the_own_address_stays_in_front_of_the_group_addresses(self):
        address, association = serialize_memory_tables(b'\x01' + OWN, (0x0801, 0x0802), [(1, 0), (2, 3)])

        assert address == b'\x03' + OWN + b'\x08\x01\x08\x02'
        assert association == b'\x02\x01\x00\x02\x03'

    def test_an_address_table_without_own_address_is_refused(self):
        with refused():
            serialize_memory_tables(b'\x01\x11', (), [])

    def test_more_entries_than_one_count_byte_holds_are_refused(self):
        with refused(TableCapacityError):
            serialize_memory_tables(b'\x01' + OWN, tuple(range(1, 256)), [])

    def test_object_entries_follow_the_header(self):
        data = b'\x02\xaa' + b'\x01\x02\x03' + b'\x04\x05\x06' + b'\xff'

        assert object_entries(data, MEMORY_OBJECTS) == [b'\x01\x02\x03', b'\x04\x05\x06']

    def test_a_count_of_zero_has_no_entries(self):
        assert object_entries(b'\x00\xaa', MEMORY_OBJECTS) == []

    def test_a_table_without_its_header_is_refused(self):
        with refused():
            object_entries(b'', MEMORY_OBJECTS)

    def test_an_object_table_shorter_than_its_count_is_refused(self):
        with refused():
            object_entries(b'\x02\xaa\x01\x02\x03\x04', MEMORY_OBJECTS)


class TestObjectTable:
    LAYOUT = ObjectLayout(header=2, entry=1)

    @staticmethod
    def write(entry, old):
        return bytes(((entry.number + 0x10) & 0xFF,))

    def test_the_count_byte_and_pointer_stay_in_front_of_the_entries(self):
        data, warnings = object_table(model(2).objects, b'\x02\xaa\x00\x00\xee', self.LAYOUT, self.write)

        assert (data, warnings) == (b'\x02\xaa\x10\x11\xee', ())

    def test_without_old_bytes_the_table_starts_from_zeros(self):
        data, _ = object_table(model(2).objects, b'', self.LAYOUT, self.write)

        assert data == b'\x02\x00\x10\x11'

    def test_a_short_old_table_is_padded_behind_its_header(self):
        data, _ = object_table(model(2).objects, b'\x02\xaa', self.LAYOUT, self.write)

        assert data == b'\x02\xaa\x10\x11'

    def test_255_objects_fit_the_count_byte(self):
        data, _ = object_table(model(255).objects, b'', self.LAYOUT, self.write)

        assert data[0] == 255

    def test_a_preset_count_byte_that_differs_is_kept_with_a_warning(self):
        data, warnings = object_table(model(2).objects, b'\x05\xaa\x00\x00', self.LAYOUT, self.write, preset=5)

        assert data[0] == 5
        assert len(warnings) == 1 and translated(warnings[0])

    def test_a_preset_count_byte_that_matches_gives_no_warning(self):
        assert object_table(model(2).objects, b'', self.LAYOUT, self.write, preset=2)[1] == ()

    def test_object_numbers_with_gaps_are_refused(self):
        objects = (GroupObject(0, True, flags(), 0, 0), GroupObject(2, True, flags(), 0, 0))

        with refused():
            object_table(objects, b'', self.LAYOUT, self.write)

    def test_more_than_255_objects_are_refused(self):
        with refused(TableCapacityError):
            object_table(model(256).objects, b'', self.LAYOUT, self.write)

    def test_a_captured_table_with_fewer_objects_is_refused(self):
        with refused():
            object_table(model(3).objects, b'\x02\xaa\x00\x00', self.LAYOUT, self.write)


class TestRelocateAssociationTable:
    BASE = TableBytes(b'\x02' + OWN + b'\x08\x01', b'\x01\x01\x00' + b'\xcc' * 4,
                      b'', {'association': 0x116 + 5})

    def test_the_association_table_moves_directly_behind_a_longer_address_table(self):
        address = b'\x03' + OWN + b'\x08\x01\x08\x02'

        result = relocate_association_table(make_app(), self.BASE, address, b'\x01\x02\x00', 0x116)

        assert result == (address, b'\x01\x02\x00' + b'\xcc' * 2, 0x116 + 7)

    def test_the_association_table_must_lie_behind_the_address_table(self):
        base = TableBytes(self.BASE.address, self.BASE.association, b'', {'association': 0x150})

        with refused():
            relocate_association_table(make_app(), base, self.BASE.address, b'\x00', 0x116)

    def test_the_application_must_name_the_association_capacity(self):
        app = make_app(tables=f'<AssociationTable CodeSegment="{SEGMENT}" Offset="80"/>')

        with refused():
            relocate_association_table(app, self.BASE, self.BASE.address, b'\x00', 0x116)

    def test_an_association_table_beyond_the_reservation_is_refused(self):
        with refused(TableCapacityError):
            relocate_association_table(make_app(), self.BASE, self.BASE.address, bytes(0x161 - 0x11B + 1), 0x116)

    def test_an_association_table_that_ends_at_the_reservation_fits(self):
        association = bytes(0x161 - 0x11B)

        assert relocate_association_table(make_app(), self.BASE, self.BASE.address, association, 0x116)[1] == \
            association
