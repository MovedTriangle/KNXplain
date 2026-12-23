"""The product EEPROM extents that bound a legacy System 7 table read."""
import pytest

from devices.mask_master import isolated_masks  # noqa: F401
from devices.system7_data import (FIRST, SECOND, absolute_segment, load_segment, procedure, program_app, table_nodes)
from downloads.ids import safe_id
from knxplain.devices.masks.system7.table_capture import product_table_extents

A_AT, B_AT = 256, 512
TABLES = {'layout': 'memory', 'address_location': A_AT, 'association_location': B_AT}


def tables(**changes):
    return {**TABLES, **changes}


def app(*, a=(A_AT, 16), b=(B_AT, 16), a_alloc=None, b_alloc=None, nodes=None, mask='MV-0705', extra=(),
        segments=None):
    """A product with the table segments FIRST and SECOND; the allocation of each is a LdCtrlAbsSegment."""
    a_alloc, b_alloc = a_alloc or a, b_alloc or b
    declared = segments if segments is not None else [absolute_segment(FIRST, *a), absolute_segment(SECOND, *b)]
    allocations = [load_segment(1, *a_alloc, flags=0), load_segment(2, *b_alloc, flags=0), *extra]
    return program_app(declared, [procedure(*allocations)], table_nodes() if nodes is None else nodes, mask=mask)


def extents(application, record_tables=TABLES, parameter_segments=()):
    return product_table_extents(application, record_tables, list(parameter_segments))


def expected(a=(A_AT, 16), b=(B_AT, 16)):
    return [{'object_index': 1, 'code_segment': FIRST, 'address': a[0], 'size': a[1]},
            {'object_index': 2, 'code_segment': SECOND, 'address': b[0], 'size': b[1]}]


class TestAcceptedProducts:
    def test_both_table_segments_are_returned_in_the_order_of_the_objects(self):
        assert extents(app()) == expected()

    def test_the_segment_of_the_association_table_may_lie_before_the_one_of_the_address_table(self):
        assert extents(app(a=(512, 16), b=(256, 16)), tables(address_location=512, association_location=256)) \
            == expected((512, 16), (256, 16))

    def test_segments_that_touch_each_other_do_not_overlap(self):
        found = extents(app(a=(256, 16), b=(272, 16)), tables(association_location=272))

        assert found == expected((256, 16), (272, 16))
        assert extents(app(a=(272, 16), b=(256, 16)), tables(address_location=272, association_location=256)) \
            == expected((272, 16), (256, 16))

    def test_a_segment_may_end_at_the_end_of_the_16_bit_memory(self):
        found = extents(app(b=(65520, 16)), tables(association_location=65520))

        assert found[1]['address'] == 65520

    def test_a_segment_may_start_at_address_zero(self):
        found = extents(app(a=(0, 16)), tables(address_location=0))

        assert found[0]['address'] == 0

    def test_a_parameter_region_without_an_address_is_no_conflict(self):
        assert extents(app(), parameter_segments=[{'id': 'P', 'address': None, 'size': 99}]) == expected()


class TestMemoryAndLayout:
    @pytest.mark.parametrize('mask', ['MV-0700', 'MV-0701', 'MV-2705', 'MV-5705', 'MV-1900', 'MV-07B0'])
    def test_only_mask_0705_has_product_extents(self, mask):
        assert extents(app(mask=mask)) == []

    @pytest.mark.parametrize('layout', ['property', 'property_compact', None])
    def test_only_the_memory_layout_has_product_extents(self, layout):
        assert extents(app(), tables(layout=layout)) == []

    def test_a_reading_without_a_layout_has_no_extents(self):
        assert extents(app(), {'address_location': A_AT, 'association_location': B_AT}) == []

    @pytest.mark.parametrize('field', ['address_location', 'association_location'])
    @pytest.mark.parametrize('value', [0, 255, 257, None])
    def test_the_location_that_the_device_reports_must_be_the_start_of_the_segment(self, field, value):
        assert extents(app(), tables(**{field: value})) == []


class TestTableDeclarations:
    @pytest.mark.parametrize('kept', ['none', 'address', 'association'])
    def test_a_product_that_lacks_a_table_declaration_has_no_extents(self, kept):
        nodes = {'none': '', 'address': f'<AddressTable CodeSegment="{FIRST}"/>',
                 'association': f'<AssociationTable CodeSegment="{SECOND}"/>'}[kept]

        assert extents(app(nodes=nodes)) == []

    @pytest.mark.parametrize(('address_offset', 'association_offset'), [(2, None), (None, 1), ('0', 8)])
    def test_a_table_that_does_not_start_at_the_beginning_of_its_segment_has_no_extents(self, address_offset,
                                                                                         association_offset):
        nodes = table_nodes((FIRST, address_offset), (SECOND, association_offset))

        assert extents(app(nodes=nodes)) == []

    def test_an_explicit_offset_zero_is_the_start_of_the_segment(self):
        assert extents(app(nodes=table_nodes((FIRST, 0), (SECOND, 0)))) == expected()

    def test_a_table_that_names_an_undeclared_segment_has_no_extents(self):
        assert extents(app(nodes=table_nodes((FIRST, None), ('M-0083_A-0001-01-0000_AS-X', None)))) == []

    def test_a_table_without_a_code_segment_has_no_extents(self):
        assert extents(app(nodes=table_nodes((FIRST, None), (None, None)))) == []

    def test_a_segment_that_is_declared_twice_has_no_extents(self):
        declared = [absolute_segment(FIRST, A_AT, 16), absolute_segment(FIRST, A_AT, 16),
                    absolute_segment(SECOND, B_AT, 16)]

        assert extents(app(segments=declared)) == []

    def test_a_segment_that_is_declared_twice_elsewhere_does_not_hurt(self):
        declared = [absolute_segment(FIRST, A_AT, 16), absolute_segment(SECOND, B_AT, 16),
                    absolute_segment('M-0083_A-0001-01-0000_AS-X', 4096, 16)]

        assert extents(app(segments=declared)) == expected()

    def test_a_segment_without_an_address_has_no_extents(self):
        declared = [absolute_segment(FIRST, None, 16), absolute_segment(SECOND, B_AT, 16)]

        assert extents(app(segments=declared), tables(address_location=-1)) == []

    def test_a_segment_without_a_size_has_no_extents(self):
        declared = [absolute_segment(FIRST, A_AT, None), absolute_segment(SECOND, B_AT, 16)]

        assert extents(app(segments=declared)) == []


class TestAllocations:
    @pytest.mark.parametrize(('index', 'allocation'), [(1, (A_AT, 8)), (1, (A_AT + 1, 16)), (2, (B_AT, 17)),
                                                       (2, (B_AT - 1, 16))])
    def test_the_allocation_of_the_object_must_equal_the_segment(self, index, allocation):
        found = extents(app(**{('a_alloc' if index == 1 else 'b_alloc'): allocation}))

        assert found == []

    def test_a_product_without_an_allocation_for_a_table_has_no_extents(self):
        application = program_app([absolute_segment(FIRST, A_AT, 16), absolute_segment(SECOND, B_AT, 16)],
                                  [procedure(load_segment(1, A_AT, 16, flags=0))], table_nodes())

        assert extents(application) == []

    def test_a_second_allocation_of_an_object_makes_the_extent_ambiguous(self):
        assert extents(app(extra=[load_segment(1, 4096, 16, flags=0)])) == []

    def test_the_same_allocation_twice_stays_one_allocation(self):
        assert extents(app(extra=[load_segment(1, A_AT, 16, flags=0)])) == expected()

    def test_an_allocation_of_another_object_is_not_counted(self):
        assert extents(app(extra=[load_segment(3, 4096, 16, flags=0)])) == expected()

    def test_an_allocation_in_another_memory_type_is_not_counted(self):
        assert extents(app(extra=[load_segment(1, 4096, 16, flags=0, memory_type=2)])) == expected()

    def test_an_allocation_without_a_memory_type_is_not_counted(self):
        application = app()
        node = application.program.find('.//{*}LdCtrlAbsSegment')
        node.attrib.pop('MemType')

        assert extents(application) == []

    def test_an_allocation_of_the_application_that_is_no_load_segment_is_not_counted(self):
        application = app()
        node = application.program.find('.//{*}LdCtrlAbsSegment')
        node.tag = '{http://knx.org/xml/project/20}Other'

        assert extents(application) == []

    @pytest.mark.parametrize('missing', ['Address', 'Size'])
    def test_an_allocation_without_an_address_or_a_size_makes_the_extent_unproven_without_an_error(self, missing):
        application = app()
        node = application.program.find('.//{*}LdCtrlAbsSegment')
        del node.attrib[missing]

        assert extents(application) == []

    def test_the_allocations_may_lie_in_any_load_procedure(self):
        application = program_app(
            [absolute_segment(FIRST, A_AT, 16), absolute_segment(SECOND, B_AT, 16)],
            [procedure(load_segment(1, A_AT, 16, flags=0)), procedure(load_segment(2, B_AT, 16, flags=128))],
            table_nodes())

        assert extents(application) == expected()

    @pytest.mark.parametrize('size', [0, -1])
    def test_a_segment_without_a_positive_size_has_no_extents(self, size):
        assert extents(app(a=(A_AT, size))) == []

    @pytest.mark.parametrize('segment', [(65521, 16), (65536, 1), (-1, 16)], ids=safe_id)
    def test_a_segment_beyond_the_16_bit_memory_has_no_extents(self, segment):
        assert extents(app(b=segment), tables(association_location=segment[0])) == []


class TestParameterSegments:
    @pytest.mark.parametrize('segment', [(A_AT + 15, 1), (A_AT - 1, 2), (A_AT, 16), (A_AT - 8, 100), (B_AT + 8, 4)],
                             ids=safe_id)
    def test_a_parameter_region_that_overlaps_a_table_segment_leaves_no_extents(self, segment):
        found = extents(app(), parameter_segments=[{'id': 'P', 'address': segment[0], 'size': segment[1]}])

        assert found == []

    @pytest.mark.parametrize('segment', [(A_AT + 16, 16), (A_AT - 16, 16), (B_AT + 16, 8), (0, 8), (4096, 16)],
                             ids=safe_id)
    def test_a_parameter_region_next_to_the_table_segments_does_not_matter(self, segment):
        found = extents(app(), parameter_segments=[{'id': 'P', 'address': segment[0], 'size': segment[1]}])

        assert found == expected()

    def test_the_parameter_region_of_the_table_segment_itself_is_no_conflict(self):
        found = extents(app(), parameter_segments=[{'id': FIRST, 'address': A_AT, 'size': 16}])

        assert found == expected()

    def test_a_region_of_another_segment_with_the_same_range_is_a_conflict(self):
        found = extents(app(), parameter_segments=[{'id': 'other', 'address': A_AT, 'size': 16}])

        assert found == []

    def test_a_parameter_region_without_an_id_is_compared_by_its_range(self):
        assert extents(app(), parameter_segments=[{'address': A_AT, 'size': 16}]) == []

    def test_a_region_that_ends_where_the_table_begins_does_not_overlap(self):
        assert extents(app(), parameter_segments=[{'id': 'P', 'address': A_AT - 4, 'size': 4}]) == expected()

    def test_one_conflicting_region_among_others_is_enough(self):
        regions = [{'id': 'P', 'address': 4096, 'size': 4}, {'id': 'Q', 'address': B_AT, 'size': 1}]

        assert extents(app(), parameter_segments=regions) == []

    def test_a_conflict_with_the_table_segment_of_the_second_table_is_found_when_the_first_is_clear(self):
        assert extents(app(), parameter_segments=[{'id': 'P', 'address': B_AT + 15, 'size': 4}]) == []


class TestOverlappingTables:
    @pytest.mark.parametrize(('a', 'b'), [((256, 16), (264, 16)), ((264, 16), (256, 16)), ((256, 16), (256, 16)),
                                          ((256, 32), (260, 4)), ((260, 4), (256, 32))], ids=safe_id)
    def test_two_table_segments_that_overlap_leave_no_extents(self, a, b):
        found = extents(app(a=a, b=b), tables(address_location=a[0], association_location=b[0]))

        assert found == []


class TestTotalSize:
    def test_the_regions_of_tables_and_parameters_may_fill_the_16_bit_memory_exactly(self):
        found = extents(app(), parameter_segments=[{'id': 'P', 'address': None, 'size': 65536 - 32}])

        assert found == expected()

    def test_more_than_the_16_bit_memory_leaves_no_extents(self):
        assert extents(app(), parameter_segments=[{'id': 'P', 'address': None, 'size': 65536 - 31}]) == []

    def test_the_sizes_of_all_parameter_regions_count(self):
        regions = [{'id': 'P', 'address': None, 'size': 30000}, {'id': 'Q', 'address': None, 'size': 35505}]

        assert extents(app(), parameter_segments=regions) == []
