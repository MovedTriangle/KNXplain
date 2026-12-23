"""The System 7 MCB layout of a product and the evidence that a reading holds for it."""
import copy
import hashlib

import pytest

from configuration.conftest import refused
from devices.mask_master import isolated_masks  # noqa: F401
from devices.system7_data import (FIRST, FIRST_AT, FIRST_DATA, GAP, GAP_AT, GAP_DATA, OBJECT, SECOND, SECOND_AT,
                                  SECOND_DATA, absolute_segment, image_property, load_segment, mcb_block, mcb_record,
                                  procedure, program_app, read_requests, standard_app, standard_blocks,
                                  standard_procedure, standard_segments, standard_snapshot, table_nodes)
from downloads.ids import safe_id
from knxplain.configuration.crc import crc16_ccitt_false
from knxplain.devices.masks.system7 import layout

FIRST_CRC, SECOND_CRC = crc16_ccitt_false(FIRST_DATA), crc16_ccitt_false(SECOND_DATA)


def why(caught):
    return caught.value.args[0].source


def single(address, size, *, access=0, count=None, **options):
    """A product with one MCB entry of the object 4 and no declared segments."""
    return program_app([], [procedure(image_property(OBJECT, count), load_segment(OBJECT, address, size,
                                                                                  access=access, **options))])


def only(app, index=OBJECT):
    return layout.mcb_layout(app, index)


class TestTableLayoutConflicts:
    @staticmethod
    def app(address=256, offset=None, table='AddressTable'):
        segments = [absolute_segment(FIRST, address, 64)]
        nodes = f'<{table} CodeSegment="{FIRST}"' + (f' Offset="{offset}"' if offset is not None else '') + '/>'
        return program_app(segments, [], nodes)

    def test_a_table_where_the_product_puts_it_is_no_conflict(self):
        assert layout.table_layout_conflicts(self.app(), {'address_location': 256}) == []

    def test_the_offset_of_the_table_is_added_to_the_address_of_its_segment(self):
        app = self.app(offset=22)

        assert layout.table_layout_conflicts(app, {'address_location': 278}) == []
        assert layout.table_layout_conflicts(app, {'address_location': 256}) == ['AddressTable']

    def test_a_table_that_the_device_keeps_elsewhere_is_a_conflict(self):
        assert layout.table_layout_conflicts(self.app(), {'address_location': 257}) == ['AddressTable']

    def test_the_association_table_is_named_by_its_own_node(self):
        app = self.app(table='AssociationTable')

        assert layout.table_layout_conflicts(app, {'association_location': 300}) == ['AssociationTable']
        assert layout.table_layout_conflicts(app, {'address_location': 300}) == []

    def test_both_tables_can_conflict(self):
        nodes = table_nodes((FIRST, 0), (FIRST, 4))
        app = program_app([absolute_segment(FIRST, 256, 64)], [], nodes)

        found = layout.table_layout_conflicts(app, {'address_location': 1, 'association_location': 2})

        assert found == ['AddressTable', 'AssociationTable']

    def test_a_table_with_an_unknown_location_cannot_conflict(self):
        assert layout.table_layout_conflicts(self.app(), {}) == []
        assert layout.table_layout_conflicts(self.app(), {'address_location': None}) == []

    def test_the_location_zero_is_a_known_location(self):
        assert layout.table_layout_conflicts(self.app(address=64), {'address_location': 0}) == ['AddressTable']

    def test_a_product_without_the_table_node_cannot_conflict(self):
        app = program_app([absolute_segment(FIRST, 256, 64)], [], '')

        assert layout.table_layout_conflicts(app, {'address_location': 1, 'association_location': 1}) == []

    def test_a_table_in_an_undeclared_segment_cannot_conflict(self):
        app = program_app([absolute_segment(SECOND, 256, 64)], [], table_nodes((FIRST, None), None))

        assert layout.table_layout_conflicts(app, {'address_location': 1}) == []

    def test_a_segment_without_an_address_counts_as_address_minus_one(self):
        app = program_app([absolute_segment(FIRST, None, 64)], [], table_nodes((FIRST, 5), None))

        assert layout.table_layout_conflicts(app, {'address_location': 4}) == []
        assert layout.table_layout_conflicts(app, {'address_location': 5}) == ['AddressTable']


class TestMcbLayoutOfTheStandardProduct:
    def test_the_entries_keep_the_order_of_the_mcb_with_their_range_access_and_segment_id(self):
        found = only(standard_app())

        assert found == [{'address': FIRST_AT, 'size': 16, 'access': 0, 'id': FIRST, 'mcb_index': 1},
                         {'address': SECOND_AT, 'size': 16, 'access': 0, 'id': SECOND, 'mcb_index': 2}]

    def test_a_range_that_the_product_does_not_declare_has_no_segment_id_but_keeps_its_place_in_the_mcb(self):
        app = program_app(standard_segments(), [procedure(
            image_property(OBJECT, 3), load_segment(OBJECT, FIRST_AT, 16), load_segment(OBJECT, 4096, 8, access=3),
            load_segment(OBJECT, SECOND_AT, 16))])

        assert [(e['id'], e['mcb_index'], e['access']) for e in only(app)] == [(FIRST, 1, 0), (None, 2, 3),
                                                                              (SECOND, 3, 0)]

    def test_the_mcb_index_follows_the_file_order_not_the_address_order(self):
        app = program_app(standard_segments(), [procedure(
            image_property(OBJECT, 2), load_segment(OBJECT, SECOND_AT, 16), load_segment(OBJECT, FIRST_AT, 16))])

        assert [(e['id'], e['mcb_index']) for e in only(app)] == [(SECOND, 1), (FIRST, 2)]

    def test_plain_segments_of_the_same_object_are_not_part_of_the_mcb(self):
        app = program_app(standard_segments(), [standard_procedure()])

        assert [e['id'] for e in only(app)] == [FIRST, SECOND]

    def test_a_declared_segment_without_an_address_or_a_size_matches_no_mcb_entry(self):
        segments = [absolute_segment(FIRST, None, 16), absolute_segment(SECOND, SECOND_AT, None)]
        app = program_app(segments, [standard_procedure()])

        assert [e['id'] for e in only(app)] == [None, None]

    def test_a_segment_of_another_object_before_the_mcb_segments_does_not_end_the_search(self):
        app = program_app(standard_segments(), [procedure(
            image_property(OBJECT, 2), load_segment(5, 4096, 8), load_segment(OBJECT, FIRST_AT, 16),
            load_segment(OBJECT, SECOND_AT, 16))])

        assert [e['id'] for e in only(app)] == [FIRST, SECOND]

    def test_a_plain_segment_before_the_mcb_segments_does_not_end_the_search(self):
        app = program_app(standard_segments(), [procedure(
            image_property(OBJECT, 2), load_segment(OBJECT, GAP_AT, 8, flags=0), load_segment(OBJECT, FIRST_AT, 16),
            load_segment(OBJECT, SECOND_AT, 16))])

        assert [e['id'] for e in only(app)] == [FIRST, SECOND]

    def test_segments_of_other_objects_are_not_part_of_the_mcb(self):
        app = program_app(standard_segments(), [procedure(
            image_property(OBJECT, 1), load_segment(OBJECT, FIRST_AT, 16), load_segment(5, SECOND_AT, 16))])

        assert [e['id'] for e in only(app)] == [FIRST]

    def test_an_object_has_no_layout_without_a_load_image_property_27(self):
        with refused() as caught:
            only(standard_app(), 5)

        assert 'Different memory layout' in why(caught)

    def test_a_load_image_property_of_another_property_does_not_make_an_mcb(self):
        app = program_app(standard_segments(), [procedure(
            image_property(OBJECT, 1, prop=7), load_segment(OBJECT, FIRST_AT, 16))])

        with refused() as caught:
            only(app)

        assert 'Different memory layout' in why(caught)

    def test_a_procedure_for_another_object_is_skipped_when_another_one_defines_the_mcb(self):
        app = program_app(standard_segments(), [
            procedure(image_property(5, 1), load_segment(5, 4096, 8)), standard_procedure()])

        assert [e['id'] for e in only(app)] == [FIRST, SECOND]

    def test_the_same_mcb_in_two_procedures_is_one_layout(self):
        app = program_app(standard_segments(), [standard_procedure(), standard_procedure()])

        assert [e['id'] for e in only(app)] == [FIRST, SECOND]

    def test_different_mcbs_in_two_procedures_are_refused(self):
        other = procedure(image_property(OBJECT, 1), load_segment(OBJECT, FIRST_AT, 16))
        app = program_app(standard_segments(), [standard_procedure(), other])

        with refused() as caught:
            only(app)

        assert 'Different memory layout' in why(caught)

    def test_the_same_ranges_in_another_order_are_another_layout(self):
        other = procedure(image_property(OBJECT, 2), load_segment(OBJECT, SECOND_AT, 16),
                          load_segment(OBJECT, FIRST_AT, 16))
        app = program_app(standard_segments(), [standard_procedure(), other])

        with refused():
            only(app)


class TestMcbLayoutObject:
    @pytest.mark.parametrize('index', [0, 255])
    def test_the_first_and_the_last_object_index_are_valid(self, index):
        app = program_app([], [procedure(image_property(index, 1), load_segment(index, 100, 4))])

        assert only(app, index) == [{'address': 100, 'size': 4, 'access': 0, 'id': None, 'mcb_index': 1}]

    @pytest.mark.parametrize('index', [-1, 256, '4', 4.0, True, None], ids=safe_id)
    def test_an_object_index_that_is_no_number_between_0_and_255_is_refused(self, index):
        with refused() as caught:
            only(standard_app(), index)

        assert 'not supported yet' in why(caught)

    @pytest.mark.parametrize('mask', ['MV-0700', 'MV-0701', 'MV-2705', 'MV-5705', 'MV-1900', 'MV-07B0'])
    def test_only_mask_0705_has_an_mcb_mapping(self, mask):
        app = program_app(standard_segments(), [standard_procedure()], mask=mask)

        with refused() as caught:
            only(app)

        assert 'not supported yet' in why(caught)

    def test_a_product_without_a_mask_has_no_mcb_mapping(self):
        app = program_app(standard_segments(), [standard_procedure()], mask='')

        with refused() as caught:
            only(app)

        assert 'not supported yet' in why(caught)


class TestMcbLayoutRefusals:
    def test_two_declared_segments_with_the_same_range_are_refused(self):
        segments = [absolute_segment(FIRST, FIRST_AT, 16), absolute_segment(SECOND, FIRST_AT, 16)]
        app = program_app(segments, [standard_procedure()])

        with refused() as caught:
            only(app)

        assert 'duplicate absolute segment' in why(caught)

    def test_declared_segments_with_the_same_address_but_another_size_are_no_duplicates(self):
        segments = [absolute_segment(FIRST, FIRST_AT, 16), absolute_segment(SECOND, FIRST_AT, 8)]
        app = program_app(segments, [standard_procedure()])

        assert only(app)[0]['id'] == FIRST

    def test_declared_segments_with_the_same_size_but_another_address_are_no_duplicates(self):
        segments = [absolute_segment(FIRST, FIRST_AT, 16), absolute_segment(SECOND, SECOND_AT, 16)]

        assert [e['id'] for e in only(program_app(segments, [standard_procedure()]))] == [FIRST, SECOND]

    @pytest.mark.parametrize(('option', 'value'), [('segment_type', 1), ('memory_type', 2), ('memory_type', None),
                                                   ('segment_type', None)])
    def test_an_mcb_segment_of_another_segment_or_memory_type_is_refused(self, option, value):
        app = program_app([], [procedure(image_property(OBJECT, 1), load_segment(OBJECT, 100, 4, **{option: value}))])

        with refused() as caught:
            only(app)

        assert 'Unsupported segment type' in why(caught)

    @pytest.mark.parametrize(('address', 'size', 'access'), [
        (-1, 4, 0), (65536, 1, 0), (100, 0, 0), (100, -1, 0), (65535, 2, 0), (0, 65537, 0), (100, 4, 256),
        (100, 4, -1), (None, 4, 0), (100, None, 0), (100, 4, None)], ids=safe_id)
    def test_an_mcb_segment_with_invalid_bounds_is_refused(self, address, size, access):
        app = program_app([], [procedure(image_property(OBJECT, 1), load_segment(OBJECT, address, size,
                                                                                access=access))])

        with refused() as caught:
            only(app)

        assert 'Invalid MCB segment bounds' in why(caught)

    @pytest.mark.parametrize(('address', 'size', 'access'), [(0, 1, 0), (65535, 1, 255), (0, 65536, 0),
                                                              (65000, 536, 7)])
    def test_the_extreme_valid_bounds_are_accepted(self, address, size, access):
        found = only(single(address, size, access=access))

        assert (found[0]['address'], found[0]['size'], found[0]['access']) == (address, size, access)

    def test_the_count_of_the_load_image_property_must_equal_the_number_of_segments(self):
        for count in (0, 2):
            with refused() as caught:
                only(single(100, 4, count=count))

            assert 'order is not unique' in why(caught)

    def test_a_missing_count_means_one_segment(self):
        assert len(only(single(100, 4, count=None))) == 1

    def test_an_mcb_without_segments_is_refused(self):
        app = program_app([], [procedure(image_property(OBJECT, 0), load_segment(OBJECT, 100, 4, flags=0))])

        with refused() as caught:
            only(app)

        assert 'order is not unique' in why(caught)

    def test_two_load_image_properties_make_the_order_ambiguous(self):
        app = program_app([], [procedure(image_property(OBJECT, 1), image_property(OBJECT, 1),
                                         load_segment(OBJECT, 100, 4))])

        with refused() as caught:
            only(app)

        assert 'order is not unique' in why(caught)

    @pytest.mark.parametrize(('segments', 'accepted'), [(64, True), (65, False)])
    def test_an_mcb_holds_at_most_64_segments(self, segments, accepted):
        parts = [image_property(OBJECT, segments)] + [load_segment(OBJECT, 8 * i, 4) for i in range(segments)]
        app = program_app([], [procedure(*parts)])

        if accepted:
            assert len(only(app)) == 64
        else:
            with refused() as caught:
                only(app)
            assert 'order is not unique' in why(caught)

    def test_two_segments_at_the_same_address_are_refused(self):
        app = program_app([], [procedure(image_property(OBJECT, 2), load_segment(OBJECT, 100, 4),
                                         load_segment(OBJECT, 100, 8))])

        with refused() as caught:
            only(app)

        assert 'Duplicate MCB segment addresses' in why(caught)

    @pytest.mark.parametrize('second', [(103, 4), (100, 1), (101, 1)])
    def test_overlapping_segments_are_refused(self, second):
        app = program_app([], [procedure(image_property(OBJECT, 2), load_segment(OBJECT, 100, 4),
                                         load_segment(OBJECT, *second))])

        with refused() as caught:
            only(app)

        assert why(caught).startswith(('Overlapping', 'Duplicate'))

    def test_a_segment_that_overlaps_a_later_one_in_address_order_is_refused_whatever_the_file_order(self):
        app = program_app([], [procedure(image_property(OBJECT, 3), load_segment(OBJECT, 500, 4),
                                         load_segment(OBJECT, 100, 50), load_segment(OBJECT, 120, 4))])

        with refused() as caught:
            only(app)

        assert 'Overlapping' in why(caught)

    def test_segments_that_touch_each_other_do_not_overlap(self):
        app = program_app([], [procedure(image_property(OBJECT, 2), load_segment(OBJECT, 104, 4),
                                         load_segment(OBJECT, 100, 4))])

        assert [e['address'] for e in only(app)] == [104, 100]

    def test_a_gap_between_the_segments_is_allowed(self):
        app = program_app([], [procedure(image_property(OBJECT, 3), load_segment(OBJECT, 300, 4),
                                         load_segment(OBJECT, 100, 4), load_segment(OBJECT, 200, 4))])

        assert [e['address'] for e in only(app)] == [300, 100, 200]

    def test_every_pair_of_neighbours_is_checked(self):
        app = program_app([], [procedure(image_property(OBJECT, 3), load_segment(OBJECT, 100, 4),
                                         load_segment(OBJECT, 200, 4), load_segment(OBJECT, 202, 4))])

        with refused() as caught:
            only(app)

        assert 'Overlapping' in why(caught)


class TestValidateMcbTable:
    @staticmethod
    def record(**changes):
        return {**mcb_record(standard_blocks()), **changes}

    def test_the_bindings_map_each_declared_segment_to_its_entry_and_crc(self):
        bindings = layout.validate_mcb_table(standard_app(), OBJECT, self.record())

        assert bindings == {
            FIRST: {'address': FIRST_AT, 'size': 16, 'access': 0, 'id': FIRST, 'mcb_index': 1, 'crc16': FIRST_CRC},
            SECOND: {'address': SECOND_AT, 'size': 16, 'access': 0, 'id': SECOND, 'mcb_index': 2,
                     'crc16': SECOND_CRC}}

    def test_an_entry_without_a_declared_segment_has_no_binding(self):
        app = program_app([absolute_segment(FIRST, FIRST_AT, 16)], [procedure(
            image_property(OBJECT, 2), load_segment(OBJECT, FIRST_AT, 16), load_segment(OBJECT, 4096, 8, access=3))])
        blocks = [mcb_block(16, 7), mcb_block(8, 9, access=3)]

        assert list(layout.validate_mcb_table(app, OBJECT, mcb_record(blocks))) == [FIRST]

    def test_the_crc_of_an_entry_is_read_from_the_last_two_bytes_of_its_block(self):
        blocks = [mcb_block(16, 0x1234), mcb_block(16, 0xABCD)]

        bindings = layout.validate_mcb_table(standard_app(), OBJECT, mcb_record(blocks))

        assert (bindings[FIRST]['crc16'], bindings[SECOND]['crc16']) == (0x1234, 0xABCD)

    @pytest.mark.parametrize('kind', ['none', 'list', 'text', 'tuple'])
    def test_a_record_that_is_no_dict_is_refused(self, kind):
        record = {'none': None, 'list': [], 'text': 'record', 'tuple': ()}[kind]

        with refused() as caught:
            layout.validate_mcb_table(standard_app(), OBJECT, record)

        assert 'does not match the product' in why(caught)

    @pytest.mark.parametrize(('key', 'value'), [('object_index', 5), ('property_id', 28), ('data_type', 23),
                                                ('count', 1), ('count', 3), ('object_index', None)])
    def test_a_record_of_another_object_property_type_or_count_is_refused(self, key, value):
        with refused() as caught:
            layout.validate_mcb_table(standard_app(), OBJECT, self.record(**{key: value}))

        assert 'does not match the product' in why(caught)

    @pytest.mark.parametrize('key', ['object_index', 'property_id', 'data_type', 'count'])
    def test_a_record_that_lacks_one_of_the_identifying_fields_is_refused(self, key):
        record = self.record()
        del record[key]

        with refused() as caught:
            layout.validate_mcb_table(standard_app(), OBJECT, record)

        assert 'does not match the product' in why(caught)

    @pytest.mark.parametrize('data', ['zz', '0', None, 5], ids=safe_id)
    def test_data_that_is_no_hex_text_is_refused(self, data):
        with refused() as caught:
            layout.validate_mcb_table(standard_app(), OBJECT, self.record(data_hex=data))

        assert 'Invalid MCB data' in why(caught)

    def test_data_that_is_missing_is_refused(self):
        record = self.record()
        del record['data_hex']

        with refused() as caught:
            layout.validate_mcb_table(standard_app(), OBJECT, record)

        assert 'Invalid MCB data' in why(caught)

    @pytest.mark.parametrize('cut', [1, 8, 16, 17])
    def test_data_of_another_length_than_eight_bytes_per_entry_is_refused(self, cut):
        raw = b''.join(standard_blocks())
        raw = raw[:cut] if cut < 16 else raw + b'\0'
        record = self.record(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())

        with refused() as caught:
            layout.validate_mcb_table(standard_app(), OBJECT, record)

        assert 'incomplete' in why(caught)

    def test_data_with_a_wrong_checksum_is_refused(self):
        with refused() as caught:
            layout.validate_mcb_table(standard_app(), OBJECT, self.record(sha256='0' * 64))

        assert 'incomplete or their checksum' in why(caught)

    def test_data_without_a_checksum_is_refused(self):
        record = self.record()
        del record['sha256']

        with refused():
            layout.validate_mcb_table(standard_app(), OBJECT, record)

    @pytest.mark.parametrize('block', [mcb_block(15, 1), mcb_block(17, 1), mcb_block(16, 1, control=1),
                                       mcb_block(16, 1, access=1)],
                             ids=safe_id)
    def test_a_block_with_another_length_control_byte_or_access_is_refused(self, block):
        with refused() as caught:
            layout.validate_mcb_table(standard_app(), OBJECT, mcb_record([block, standard_blocks()[1]]))

        assert 'another MCB segment length or access' in why(caught)

    def test_the_second_block_is_checked_as_well(self):
        with refused() as caught:
            layout.validate_mcb_table(standard_app(), OBJECT, mcb_record([standard_blocks()[0], mcb_block(17, 1)]))

        assert 'another MCB segment length or access' in why(caught)

    def test_the_size_in_the_block_is_read_big_endian_from_the_first_four_bytes(self):
        app = program_app([], [procedure(image_property(OBJECT, 1), load_segment(OBJECT, 0, 0x01020304 % 65536))])
        size = 0x01020304 % 65536
        block = (0x01020304).to_bytes(4, 'big') + bytes([0, 0, 0, 0])

        with refused():
            layout.validate_mcb_table(app, OBJECT, mcb_record([block]))
        assert size != 0x01020304

    def test_the_access_is_read_from_the_sixth_byte(self):
        app = program_app([], [procedure(image_property(OBJECT, 1), load_segment(OBJECT, 100, 4, access=9))])

        layout.validate_mcb_table(app, OBJECT, mcb_record([mcb_block(4, 0, access=9)]))
        with refused():
            layout.validate_mcb_table(app, OBJECT, mcb_record([mcb_block(4, 9, access=0)]))

    def test_the_layout_errors_of_the_product_reach_the_caller(self):
        with refused() as caught:
            layout.validate_mcb_table(standard_app(), 5, self.record())

        assert 'Different memory layout' in why(caught)


class TestBoundedUncheckedSegments:
    ANCHORS = {FIRST: {'address': FIRST_AT, 'size': 16, 'id': FIRST},
               SECOND: {'address': SECOND_AT, 'size': 16, 'id': SECOND}}

    @staticmethod
    def app(*procedures, segments=None):
        return program_app(standard_segments() if segments is None else segments, procedures)

    def bounded(self, app, bindings=None, index=OBJECT):
        return layout.bounded_unchecked_segments(app, index, self.ANCHORS if bindings is None else bindings)

    def test_a_gap_between_two_mcb_regions_is_returned_with_its_anchors(self):
        found = self.bounded(self.app(standard_procedure()))

        assert found == [{'id': GAP, 'address': GAP_AT, 'size': 8, 'left_anchor': FIRST, 'right_anchor': SECOND}]

    def test_the_gap_is_found_in_a_procedure_without_an_mcb_too(self):
        gap = procedure(load_segment(OBJECT, GAP_AT, 8, flags=0))

        assert [e['id'] for e in self.bounded(self.app(gap))] == [GAP]

    def test_a_product_without_a_load_procedure_has_no_gaps(self):
        assert self.bounded(program_app(standard_segments(), [])) == []

    @pytest.mark.parametrize('options', [('flags', 128), ('flags', None), ('segment_type', 1), ('memory_type', 2),
                                         ('segment_type', None), ('memory_type', None)])
    def test_only_plain_eeprom_segments_without_crc_are_gaps(self, options):
        gap = procedure(load_segment(OBJECT, GAP_AT, 8, **{'flags': 0, options[0]: options[1]}))

        assert self.bounded(self.app(gap)) == []

    @pytest.mark.parametrize('missing', ['Address', 'Size'])
    def test_a_plain_segment_without_an_address_or_a_size_is_no_gap_and_no_error(self, missing):
        broken = procedure(load_segment(OBJECT, GAP_AT, 8, flags=0))
        app = self.app(broken)
        del app.program.find('.//{*}LdCtrlAbsSegment').attrib[missing]

        assert self.bounded(app) == []

    def test_a_segment_of_another_object_is_no_gap_of_this_object(self):
        gap = procedure(load_segment(5, GAP_AT, 8, flags=0))

        assert self.bounded(self.app(gap)) == []
        assert [e['id'] for e in self.bounded(self.app(gap), index=5)] == [GAP]

    @pytest.mark.parametrize(('size', 'accepted'), [(1, True), (64, True), (65, False), (0, False)])
    def test_a_gap_is_at_most_64_bytes_long(self, size, accepted):
        anchors = {FIRST: {'address': FIRST_AT, 'size': 16, 'id': FIRST},
                   SECOND: {'address': GAP_AT + size, 'size': 16, 'id': SECOND}}
        segments = [absolute_segment(FIRST, FIRST_AT, 16), absolute_segment(GAP, GAP_AT, size)]
        gap = procedure(load_segment(OBJECT, GAP_AT, size, flags=0))

        found = self.bounded(self.app(gap, segments=segments), anchors)

        assert [e['size'] for e in found] == ([size] if accepted else [])

    def test_a_gap_needs_an_anchor_on_its_left(self):
        anchors = {SECOND: self.ANCHORS[SECOND]}

        assert self.bounded(self.app(standard_procedure()), anchors) == []

    def test_a_gap_needs_an_anchor_on_its_right(self):
        anchors = {FIRST: self.ANCHORS[FIRST]}

        assert self.bounded(self.app(standard_procedure()), anchors) == []

    def test_two_anchors_on_one_side_make_the_gap_ambiguous(self):
        anchors = {**self.ANCHORS, 'twin': {'address': 264, 'size': 8, 'id': 'twin'}}

        assert self.bounded(self.app(standard_procedure()), anchors) == []

    def test_two_anchors_on_the_right_side_make_the_gap_ambiguous(self):
        anchors = {**self.ANCHORS, 'twin': {'address': SECOND_AT, 'size': 4, 'id': 'twin'}}

        assert self.bounded(self.app(standard_procedure()), anchors) == []

    def test_a_gap_that_the_product_does_not_declare_is_no_gap(self):
        segments = [absolute_segment(FIRST, FIRST_AT, 16), absolute_segment(SECOND, SECOND_AT, 16)]

        assert self.bounded(self.app(standard_procedure(), segments=segments)) == []

    def test_a_gap_that_the_product_declares_twice_is_no_gap(self):
        segments = [*standard_segments(), absolute_segment('twin', GAP_AT, 8)]

        assert self.bounded(self.app(standard_procedure(), segments=segments)) == []

    def test_a_declared_segment_of_another_size_is_no_match(self):
        segments = [absolute_segment(FIRST, FIRST_AT, 16), absolute_segment(GAP, GAP_AT, 9),
                    absolute_segment(SECOND, SECOND_AT, 16)]

        assert self.bounded(self.app(standard_procedure(), segments=segments)) == []

    def test_a_declared_segment_at_another_address_is_no_match(self):
        segments = [absolute_segment(FIRST, FIRST_AT, 16), absolute_segment(GAP, GAP_AT + 1, 8),
                    absolute_segment(SECOND, SECOND_AT, 16)]

        assert self.bounded(self.app(standard_procedure(), segments=segments)) == []

    def test_two_procedures_with_the_same_gap_are_one_variant(self):
        found = self.bounded(self.app(standard_procedure(), standard_procedure()))

        assert [e['id'] for e in found] == [GAP]

    def test_procedures_with_different_gaps_leave_no_gap(self):
        other = procedure(load_segment(OBJECT, 4096, 8, flags=0))

        assert self.bounded(self.app(standard_procedure(), other)) == []

    def test_a_procedure_without_any_gap_is_another_variant(self):
        plain = procedure(image_property(OBJECT, 2))

        assert self.bounded(self.app(standard_procedure(), plain)) == []

    def test_a_gap_in_the_middle_of_several_segments_is_found(self):
        two = procedure(load_segment(OBJECT, GAP_AT, 8, flags=0), load_segment(OBJECT, 4096, 8, flags=0))

        assert [e['id'] for e in self.bounded(self.app(two))] == [GAP]


def with_record(**changes):
    snapshot = standard_snapshot()
    snapshot['supplemental_segments'][0].update(changes)
    return snapshot


def bindings_of(snapshot):
    return layout.validate_mcb_table(standard_app(), OBJECT, snapshot['layout_validation']['mcb_before'])


def check_supplemental(snapshot):
    layout.validate_supplemental_evidence(standard_app(), snapshot, bindings_of(standard_snapshot()))


def drop_gap_reads(snapshot, keep):
    reads = [i for i, r in enumerate(snapshot['audit']) if r.get('address') == GAP_AT]
    for position in sorted(set(reads) - set(reads[:keep]), reverse=True):
        del snapshot['audit'][position]
    return snapshot


class TestValidateSupplementalEvidence:
    def test_a_gap_that_was_read_twice_inside_the_mcb_check_is_accepted(self):
        check_supplemental(standard_snapshot())

    def test_a_reading_without_supplemental_regions_needs_no_evidence(self):
        snapshot = standard_snapshot()
        del snapshot['supplemental_segments']

        check_supplemental(snapshot)

    def test_a_reading_with_an_empty_list_of_regions_needs_no_evidence(self):
        snapshot = standard_snapshot()
        snapshot['supplemental_segments'] = []

        check_supplemental(snapshot)

    @pytest.mark.parametrize('kind', ['none', 'dict', 'text', 'tuple'])
    def test_regions_that_are_no_list_are_refused(self, kind):
        snapshot = standard_snapshot()
        snapshot['supplemental_segments'] = {'none': None, 'dict': {}, 'text': 'x', 'tuple': ()}[kind]

        with refused() as caught:
            check_supplemental(snapshot)

        assert 'Invalid supplemental raw regions' in why(caught)

    @pytest.mark.parametrize('changes', [
        pytest.param({'id': 'unknown'}, id='unknown_id'), pytest.param({'id': None}, id='no_id'),
        pytest.param({'address': GAP_AT + 1}, id='address'), pytest.param({'size': 9}, id='size'),
        pytest.param({'left_anchor': SECOND}, id='left_anchor'),
        pytest.param({'right_anchor': FIRST}, id='right_anchor')])
    def test_a_region_that_differs_from_the_gap_of_the_product_is_refused(self, changes):
        with refused() as caught:
            check_supplemental(with_record(**changes))

        assert 'without unique bounding CRC segments' in why(caught)

    @pytest.mark.parametrize('key', ['id', 'address', 'size', 'left_anchor', 'right_anchor'])
    def test_a_region_that_lacks_a_field_of_the_gap_is_refused(self, key):
        snapshot = standard_snapshot()
        del snapshot['supplemental_segments'][0][key]

        with refused() as caught:
            check_supplemental(snapshot)

        assert 'without unique bounding CRC segments' in why(caught)

    def test_the_same_gap_twice_is_refused(self):
        snapshot = standard_snapshot()
        snapshot['supplemental_segments'].append(copy.deepcopy(snapshot['supplemental_segments'][0]))

        with refused() as caught:
            check_supplemental(snapshot)

        assert 'without unique bounding CRC segments' in why(caught)

    @pytest.mark.parametrize('missing', [FIRST, SECOND])
    def test_both_anchors_must_be_among_the_captured_segments(self, missing):
        snapshot = standard_snapshot()
        snapshot['segments'] = [s for s in snapshot['segments'] if s['id'] != missing]

        with refused() as caught:
            check_supplemental(snapshot)

        assert 'without unique bounding CRC segments' in why(caught)

    def test_extra_captured_segments_do_not_matter(self):
        snapshot = standard_snapshot()
        snapshot['segments'].append({'id': 'more'})

        check_supplemental(snapshot)

    def test_a_region_without_data_is_refused(self):
        snapshot = standard_snapshot()
        del snapshot['supplemental_segments'][0]['data_hex']

        with refused() as caught:
            check_supplemental(snapshot)

        assert 'incomplete or not stable' in why(caught)

    @pytest.mark.parametrize('changes', [
        pytest.param({'data_hex': GAP_DATA[:-1].hex()}, id='short'),
        pytest.param({'data_hex': GAP_DATA.hex() + '00'}, id='long'),
        pytest.param({'sha256': '0' * 64}, id='sha'),
        pytest.param({'repeat_hex': bytes(8).hex()}, id='repeat'),
        pytest.param({'repeat_hex': None}, id='no_repeat'),
        pytest.param({'mapping_verified': True}, id='mapping_true'),
        pytest.param({'mapping_verified': None}, id='mapping_none'),
        pytest.param({'mapping_verified': 0}, id='mapping_zero')])
    def test_a_region_that_is_incomplete_unstable_or_claims_a_verified_mapping_is_refused(self, changes):
        with refused() as caught:
            check_supplemental(with_record(**changes))

        assert 'incomplete or not stable' in why(caught)

    def test_a_region_without_a_mapping_flag_is_refused(self):
        snapshot = standard_snapshot()
        del snapshot['supplemental_segments'][0]['mapping_verified']

        with refused() as caught:
            check_supplemental(snapshot)

        assert 'incomplete or not stable' in why(caught)

    def test_a_region_without_a_checksum_is_refused(self):
        snapshot = standard_snapshot()
        del snapshot['supplemental_segments'][0]['sha256']

        with refused() as caught:
            check_supplemental(snapshot)

        assert 'incomplete or not stable' in why(caught)

    @pytest.mark.parametrize('keep', [0, 1])
    def test_a_region_that_was_not_read_twice_is_refused(self, keep):
        with refused() as caught:
            check_supplemental(drop_gap_reads(standard_snapshot(), keep))

        assert 'not read twice' in why(caught)

    def test_a_third_read_of_the_region_is_refused(self):
        snapshot = standard_snapshot()
        snapshot['audit'].insert(3, {'type': 'MemoryRead', 'address': GAP_AT, 'count': 8})

        with refused() as caught:
            check_supplemental(snapshot)

        assert 'not read twice' in why(caught)

    @pytest.mark.parametrize('field', [('address', GAP_AT + 1), ('count', 9), ('type', 'MemoryExtendedRead')])
    def test_a_read_of_another_range_or_kind_is_no_read_of_the_region(self, field):
        snapshot = standard_snapshot()
        for r in snapshot['audit']:
            if r.get('address') == GAP_AT:
                r[field[0]] = field[1]

        with refused() as caught:
            check_supplemental(snapshot)

        assert 'not read twice' in why(caught)

    @staticmethod
    def audit_of(*kinds):
        """An audit of the given steps: 'd' description, 'g' gap read, 'o' other memory read."""
        steps = {'d': {'type': 'PropertyDescriptionRead', 'object_index': OBJECT, 'property_id': 27},
                 'g': {'type': 'MemoryRead', 'address': GAP_AT, 'count': 8},
                 'o': {'type': 'MemoryRead', 'address': FIRST_AT, 'count': 16}}
        return [dict(steps[k]) for k in kinds]

    @pytest.mark.parametrize('steps', ['gdgd', 'dggg', 'ddgg', 'gddg', 'dgdg', 'dgg', 'gg', 'd', ''])
    def test_the_reads_must_lie_between_the_first_and_the_last_description_of_the_mcb(self, steps):
        snapshot = standard_snapshot()
        snapshot['audit'] = self.audit_of(*steps)

        with refused() as caught:
            check_supplemental(snapshot)

        assert 'not read twice' in why(caught)

    @pytest.mark.parametrize('steps', ['dggd', 'dgogd', 'dgdgd', 'dgdgdd'])
    def test_reads_between_the_first_and_the_last_description_are_accepted(self, steps):
        snapshot = standard_snapshot()
        snapshot['audit'] = self.audit_of(*steps)

        check_supplemental(snapshot)

    @pytest.mark.parametrize('changes', [{'object_index': 5}, {'property_id': 7}, {'type': 'PropertyValueRead'}])
    def test_a_description_of_another_object_property_or_kind_does_not_bracket_the_reads(self, changes):
        snapshot = standard_snapshot()
        for r in snapshot['audit']:
            if r.get('type') == 'PropertyDescriptionRead':
                r.update(changes)

        with refused() as caught:
            check_supplemental(snapshot)

        assert 'not read twice' in why(caught)

    def test_a_single_description_cannot_bracket_the_reads(self):
        snapshot = standard_snapshot()
        snapshot['audit'] = [r for r in snapshot['audit'] if r.get('type') != 'PropertyDescriptionRead'][:0] \
            + self.audit_of('d', 'g', 'g')

        with refused() as caught:
            check_supplemental(snapshot)

        assert 'not read twice' in why(caught)

    def test_a_region_without_gaps_in_the_product_is_refused(self):
        snapshot = standard_snapshot()

        with refused():
            layout.validate_supplemental_evidence(program_app(standard_segments(), [standard_procedure(gap=False)]),
                                                  snapshot, bindings_of(snapshot))

    def test_the_gap_is_looked_up_for_the_application_object_of_the_reading(self):
        snapshot = standard_snapshot()
        snapshot['application_object'] = 5

        with refused():
            check_supplemental(snapshot)


def evidence(snapshot, app=None):
    return layout.validate_mcb_evidence(app or standard_app(), snapshot)


def audit_without(snapshot, predicate):
    snapshot['audit'] = [r for r in snapshot['audit'] if not predicate(r)]
    return snapshot


class TestValidateMcbEvidence:
    def test_a_complete_reading_returns_the_bindings_of_its_segments(self):
        bindings = evidence(standard_snapshot())

        assert bindings == layout.validate_mcb_table(standard_app(), OBJECT, mcb_record(standard_blocks()))
        assert set(bindings) == {FIRST, SECOND}

    @pytest.mark.parametrize('kind', ['none', 'list', 'text', 'empty', 'other_mode', 'no_mode'])
    def test_a_reading_without_a_proven_mcb_mapping_is_refused(self, kind):
        snapshot = standard_snapshot()
        snapshot['layout_validation'] = {'none': None, 'list': [], 'text': 'mcb_crc16', 'empty': {},
                                         'other_mode': {'mode': 'other'}, 'no_mode': {'mode': None}}[kind]

        with refused() as caught:
            evidence(snapshot)

        assert 'without a proven MCB mapping' in why(caught)

    def test_a_reading_without_a_layout_proof_is_refused(self):
        snapshot = standard_snapshot()
        del snapshot['layout_validation']

        with refused() as caught:
            evidence(snapshot)

        assert 'without a proven MCB mapping' in why(caught)

    def test_an_mcb_record_before_the_reading_that_does_not_match_the_product_is_refused(self):
        snapshot = standard_snapshot()
        snapshot['layout_validation']['mcb_before']['count'] = 1

        with refused() as caught:
            evidence(snapshot)

        assert 'does not match the product' in why(caught)

    def test_an_mcb_record_after_the_reading_that_does_not_match_the_product_is_refused(self):
        snapshot = standard_snapshot()
        snapshot['layout_validation']['mcb_after']['count'] = 1

        with refused() as caught:
            evidence(snapshot)

        assert 'does not match the product' in why(caught)

    def test_a_missing_record_after_the_reading_is_refused(self):
        snapshot = standard_snapshot()
        del snapshot['layout_validation']['mcb_after']

        with refused() as caught:
            evidence(snapshot)

        assert 'does not match the product' in why(caught)

    def test_an_mcb_that_changed_during_the_reading_is_refused(self):
        snapshot = standard_snapshot()
        blocks = standard_blocks()
        snapshot['layout_validation']['mcb_after'] = mcb_record([blocks[0], mcb_block(16, SECOND_CRC ^ 1)])

        with refused() as caught:
            evidence(snapshot)

        assert 'changed during the reading' in why(caught)

    def test_a_reading_without_segments_is_refused(self):
        snapshot = standard_snapshot()
        snapshot['segments'] = []

        with refused() as caught:
            evidence(snapshot)

        assert 'No memory regions' in why(caught)

    def test_a_reading_without_a_segment_list_is_refused(self):
        snapshot = standard_snapshot()
        del snapshot['segments']

        with refused() as caught:
            evidence(snapshot)

        assert 'No memory regions' in why(caught)

    def test_a_log_without_memory_reads_of_the_regions_is_refused(self):
        snapshot = audit_without(standard_snapshot(), lambda r: r['type'] == 'MemoryRead' and r['address'] != GAP_AT)

        with refused() as caught:
            evidence(snapshot)

        assert 'no memory reads' in why(caught)

    @pytest.mark.parametrize('address', [FIRST_AT - 1, FIRST_AT + 16, SECOND_AT + 16, '256', None, 256.0, True])
    def test_a_read_outside_of_every_region_is_no_read_of_a_region(self, address):
        snapshot = standard_snapshot()
        snapshot['audit'] = (read_requests() + [{'type': 'MemoryRead', 'address': address, 'count': 1}]
                             + read_requests())

        with refused() as caught:
            evidence(snapshot)

        assert 'no memory reads' in why(caught)

    @pytest.mark.parametrize('address', [FIRST_AT, FIRST_AT + 15, SECOND_AT, SECOND_AT + 15])
    def test_a_read_in_the_first_or_in_the_last_byte_of_a_region_is_a_read_of_the_region(self, address):
        snapshot = standard_snapshot()
        snapshot['audit'] = (read_requests() + [{'type': 'MemoryRead', 'address': address, 'count': 1}]
                             + read_requests())
        snapshot['supplemental_segments'] = []

        assert set(evidence(snapshot)) == {FIRST, SECOND}

    def test_an_extended_memory_read_is_a_read_of_the_region_too(self):
        snapshot = standard_snapshot()
        snapshot['audit'] = (read_requests() + [{'type': 'MemoryExtendedRead', 'address': FIRST_AT, 'count': 1}]
                             + read_requests())
        snapshot['supplemental_segments'] = []

        assert set(evidence(snapshot)) == {FIRST, SECOND}

    def test_another_kind_of_read_is_no_memory_read(self):
        snapshot = standard_snapshot()
        snapshot['audit'] = (read_requests() + [{'type': 'PropertyValueRead', 'address': FIRST_AT}]
                             + read_requests())

        with refused() as caught:
            evidence(snapshot)

        assert 'no memory reads' in why(caught)

    def test_the_description_must_be_requested_before_the_first_memory_read(self):
        snapshot = standard_snapshot()
        snapshot['audit'] = snapshot['audit'][2:] + read_requests()[:0]

        with refused() as caught:
            evidence(snapshot)

        assert 'not requested before and after' in why(caught)

    def test_the_description_must_be_requested_after_the_last_memory_read(self):
        snapshot = standard_snapshot()
        snapshot['audit'] = snapshot['audit'][:-2]

        with refused() as caught:
            evidence(snapshot)

        assert 'not requested before and after' in why(caught)

    def test_a_request_between_two_memory_reads_does_not_bracket_the_reading(self):
        snapshot = standard_snapshot()
        snapshot['audit'] = [{'type': 'MemoryRead', 'address': FIRST_AT, 'count': 16}, *read_requests(),
                             {'type': 'MemoryRead', 'address': SECOND_AT, 'count': 16}]

        with refused() as caught:
            evidence(snapshot)

        assert 'not requested before and after' in why(caught)

    def test_a_description_right_before_the_last_memory_read_does_not_bracket_the_reading(self):
        description, values = read_requests()
        snapshot = standard_snapshot()
        snapshot['supplemental_segments'] = []
        snapshot['audit'] = [description, values, {'type': 'MemoryRead', 'address': FIRST_AT, 'count': 16},
                             dict(description), {'type': 'MemoryRead', 'address': SECOND_AT, 'count': 16},
                             dict(values)]

        with refused() as caught:
            evidence(snapshot)

        assert 'not requested before and after' in why(caught)

    @pytest.mark.parametrize('changes', [{'object_index': 5}, {'property_id': 7}, {'type': 'PropertyValueRead'}])
    def test_a_description_of_another_object_property_or_kind_is_no_request_of_the_mcb(self, changes):
        snapshot = standard_snapshot()
        snapshot['audit'][0] = dict(snapshot['audit'][0], **changes)
        snapshot['audit'][-2] = dict(snapshot['audit'][-2], **changes)

        with refused() as caught:
            evidence(snapshot)

        assert 'not requested before and after' in why(caught)

    @pytest.mark.parametrize('side', ['before', 'after'])
    def test_each_side_needs_its_own_description(self, side):
        snapshot = standard_snapshot()
        position = 0 if side == 'before' else len(snapshot['audit']) - 2
        del snapshot['audit'][position]

        with refused() as caught:
            evidence(snapshot)

        assert 'not requested before and after' in why(caught)

    @staticmethod
    def with_values(*reads, side='both'):
        """The audit with the given (start, count) value reads of the MCB instead of the standard ones."""
        snapshot = standard_snapshot()

        def values():
            return [{'type': 'PropertyValueRead', 'object_index': OBJECT, 'property_id': 27, 'start_index': s,
                     'count': c} for s, c in reads]

        description = read_requests()[0]
        middle = snapshot['audit'][2:-2]
        snapshot['audit'] = [dict(description), *values(), *middle, dict(description), *values()]
        return snapshot

    def test_the_table_may_be_requested_in_several_parts(self):
        assert set(evidence(self.with_values((1, 1), (2, 1)))) == {FIRST, SECOND}

    def test_the_table_may_be_requested_by_overlapping_reads(self):
        assert set(evidence(self.with_values((1, 2), (2, 1)))) == {FIRST, SECOND}

    def test_a_read_of_the_largest_count_covers_the_rest_of_the_table_only(self):
        assert set(evidence(self.with_values((1, 15)))) == {FIRST, SECOND}
        assert set(evidence(self.with_values((2, 15), (1, 1)))) == {FIRST, SECOND}

    @pytest.mark.parametrize('reads', [(), ((1, 1),), ((2, 1),), ((1, 0), (2, 0)), ((0, 2),), ((3, 1), (4, 5)),
                                       ((1, 16),), ((1, 1), (3, 5))], ids=safe_id)
    def test_a_table_that_is_not_fully_requested_is_refused(self, reads):
        with refused() as caught:
            evidence(self.with_values(*reads))

        assert 'not fully requested' in why(caught)

    @pytest.mark.parametrize('start', ['1', None, 1.0, True])
    def test_a_read_with_a_start_that_is_no_integer_requests_nothing(self, start):
        snapshot = standard_snapshot()
        for r in snapshot['audit']:
            if r.get('type') == 'PropertyValueRead':
                r['start_index'] = start

        with refused() as caught:
            evidence(snapshot)

        assert 'not fully requested' in why(caught)

    @pytest.mark.parametrize('count', ['2', None, 2.0, True])
    def test_a_read_with_a_count_that_is_no_integer_requests_nothing(self, count):
        snapshot = standard_snapshot()
        for r in snapshot['audit']:
            if r.get('type') == 'PropertyValueRead':
                r['count'] = count

        with refused() as caught:
            evidence(snapshot)

        assert 'not fully requested' in why(caught)

    @pytest.mark.parametrize('changes', [{'object_index': 5}, {'property_id': 7}, {'type': 'PropertyDescriptionRead'}])
    def test_a_value_read_of_another_object_property_or_kind_requests_nothing(self, changes):
        snapshot = standard_snapshot()
        for r in snapshot['audit']:
            if r.get('type') == 'PropertyValueRead':
                r.update(changes)

        with refused() as caught:
            evidence(snapshot)

        assert why(caught).startswith(('The MCB table was not fully', 'The MCB description was not'))

    @pytest.mark.parametrize('side', ['before', 'after'])
    def test_each_side_needs_the_whole_table(self, side):
        snapshot = standard_snapshot()
        position = 1 if side == 'before' else len(snapshot['audit']) - 1
        snapshot['audit'][position]['count'] = 1

        with refused() as caught:
            evidence(snapshot)

        assert 'not fully requested' in why(caught)

    def test_the_value_reads_must_lie_on_the_same_side_as_their_description(self):
        snapshot = standard_snapshot()
        snapshot['audit'][1], snapshot['audit'][-1] = snapshot['audit'][-1], snapshot['audit'][1]

        evidence(snapshot)

        snapshot = standard_snapshot()
        snapshot['audit'].insert(2, snapshot['audit'].pop(1))
        with refused() as caught:
            evidence(snapshot)

        assert 'not fully requested' in why(caught)

    def test_a_segment_that_the_mcb_does_not_occupy_is_refused(self):
        snapshot = standard_snapshot()
        snapshot['segments'][0]['id'] = 'unknown'

        with refused() as caught:
            evidence(snapshot)

        assert 'not clearly occupied' in why(caught)

    @pytest.mark.parametrize('changes', [{'address': FIRST_AT + 1}, {'size': 17}])
    def test_a_segment_at_another_range_than_its_mcb_entry_is_refused(self, changes):
        snapshot = standard_snapshot()
        snapshot['segments'][0].update(changes)

        with refused() as caught:
            evidence(snapshot)

        assert 'not clearly occupied' in why(caught)

    def test_a_segment_whose_checksum_differs_from_the_mcb_is_refused(self):
        snapshot = standard_snapshot()
        snapshot['segments'][1]['data_hex'] = bytes(16).hex()

        with refused() as caught:
            evidence(snapshot)

        assert 'checksum' in why(caught)

    def test_the_first_segment_is_checked_against_its_own_crc_not_the_one_of_the_other(self):
        snapshot = standard_snapshot()
        snapshot['segments'][0]['data_hex'], snapshot['segments'][1]['data_hex'] = (
            snapshot['segments'][1]['data_hex'], snapshot['segments'][0]['data_hex'])

        with refused() as caught:
            evidence(snapshot)

        assert 'checksum' in why(caught)

    def test_a_segment_with_the_wrong_length_is_refused_by_the_checksum_check(self):
        snapshot = standard_snapshot()
        snapshot['segments'][0]['data_hex'] = FIRST_DATA[:-1].hex()

        with refused() as caught:
            evidence(snapshot)

        assert 'checksum' in why(caught)

    def test_the_supplemental_regions_are_part_of_the_evidence(self):
        snapshot = standard_snapshot()
        snapshot['supplemental_segments'][0]['mapping_verified'] = True

        with refused() as caught:
            evidence(snapshot)

        assert 'incomplete or not stable' in why(caught)

    def test_the_reading_may_hold_no_supplemental_regions(self):
        snapshot = standard_snapshot()
        del snapshot['supplemental_segments']

        assert set(evidence(snapshot)) == {FIRST, SECOND}

    def test_an_evidence_without_the_audit_log_cannot_be_checked(self):
        snapshot = standard_snapshot()
        del snapshot['audit']

        with pytest.raises(KeyError):
            evidence(snapshot)

    def test_the_application_object_selects_the_mcb_of_the_product(self):
        snapshot = standard_snapshot()
        snapshot['application_object'] = 5

        with refused() as caught:
            evidence(snapshot)

        assert 'Different memory layout' in why(caught)

    def test_a_reading_without_an_application_object_is_refused(self):
        snapshot = standard_snapshot()
        del snapshot['application_object']

        with refused() as caught:
            evidence(snapshot)

        assert 'not supported yet' in why(caught)
