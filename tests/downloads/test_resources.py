"""Typed image resources of a candidate, their binding to an offline load program and the memory transfer plans."""
import copy
import hashlib

import pytest

from configuration.conftest import refused
from downloads.resource_images import (BIG, SMALL, add_config, attrs, duplicate_resource, edit_resource, load_plan,
                                       mark_legacy, memory_app, op, property_app, property_record, relative_app,
                                       relative_segment, rename_resource, request, resources_of, router_app,
                                       table_record)
from knxplain.downloads.resources import (bind_load_plan, build_resources, filter_resource, filter_segment,
                                          masked_memory_requests, memory_control_requests, merge_masked_data,
                                          plan_relative_transfer, resolve_relative_transfer, write_mask)
from knxplain.transport.apdu import APDUCapacity, APDUError

MAX = 65536
ADDRESS_RESOURCE, ASSOCIATION_RESOURCE = 'GroupAddressTable', 'GroupAssociationTable'
OBJECT_RESOURCE = 'GroupObjectTable'
ADDRESS_HEX, ASSOCIATION_HEX, OBJECT_HEX = '1105', '00010001', '0040'
# The checks of a transfer are chained, so a refusal alone does not name the check that answered. These are the
# English sources of the user texts, which a test at a bound compares.
BASE_REFUSED = 'Failed allocation or reserved address bits.'
ALLOCATION_REFUSED = 'Invalid allocated memory range.'
OUTSIDE_ALLOCATION = 'The transfer is outside the new allocation.'
BINDING_OUTSIDE = 'The image binding is outside the transfer.'
REFERENCE_REFUSED = 'Invalid relative reference.'
EMPTY_TRANSFER = 'Empty memory transfer.'
VALUE_RANGE = 'Load attribute {name} is outside the value range.'


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class TestWriteMask:
    def test_without_a_mask_every_byte_is_replaced(self):
        assert write_mask({}, 3) == b'\xff\xff\xff'

    def test_the_mask_of_the_record_is_used(self):
        assert write_mask({'write_mask_hex': '0ff0'}, 2) == b'\x0f\xf0'

    def test_a_mask_of_another_width_is_refused(self):
        with refused():
            write_mask({'write_mask_hex': '0f'}, 2)

    def test_an_empty_mask_fits_empty_data(self):
        assert write_mask({}, 0) == b''


class TestMergeMaskedData:
    def test_a_full_mask_returns_the_data_without_a_baseline(self):
        assert merge_masked_data(b'\x12\x34', b'\xff\xff') == b'\x12\x34'

    def test_a_full_mask_ignores_a_baseline_of_another_width(self):
        assert merge_masked_data(b'\x12', b'\xff', b'\x00\x00') == b'\x12'

    def test_the_bits_outside_the_mask_come_from_the_baseline(self):
        assert merge_masked_data(b'\xff\x00', b'\x0f\xf0', b'\xa5\xa5') == b'\xaf\x05'

    def test_a_zero_mask_keeps_the_baseline(self):
        assert merge_masked_data(b'\xff', b'\x00', b'\x12') == b'\x12'

    def test_the_mask_is_checked_against_each_byte_and_not_against_a_sum(self):
        assert merge_masked_data(b'\x00\x00', b'\xff\xfe', b'\x01\x01') == b'\x00\x01'

    @pytest.mark.parametrize('baseline', [lambda: None, lambda: b'\x00', lambda: bytearray(2), lambda: '00'])
    def test_a_partial_mask_needs_a_complete_baseline(self, baseline):
        with refused():
            merge_masked_data(b'\x01\x02', b'\x0f\xff', baseline())

    @pytest.mark.parametrize('case', [
        lambda: (bytearray(2), b'\xff\xff'),
        lambda: (b'\x01\x02', bytearray(2)),
        lambda: (b'\x01\x02', b'\xff'),
        lambda: (b'\x01', b'\xff\xff'),
        lambda: ('ab', 'ab'),
    ])
    def test_data_and_mask_must_be_bytes_of_the_same_width(self, case):
        data, mask = case()

        with refused():
            merge_masked_data(data, mask, b'\x00\x00')

    def test_empty_data_needs_no_baseline(self):
        assert merge_masked_data(b'', b'') == b''


class TestMaskedMemoryRequests:
    def block(self, raw, mask=None, address=0x200, **extra):
        record = {'address': address, 'count': len(raw), 'data_hex': raw.hex(), **extra}
        if mask is not None:
            record['write_mask_hex'] = mask.hex()
        return record

    def test_a_block_without_a_mask_is_one_request(self):
        block = self.block(b'\x01\x02\x03')

        assert list(masked_memory_requests(block)) == [block | {'write_mask_hex': 'ffffff'}]

    def test_the_runs_of_nonzero_mask_bytes_become_requests(self):
        block = self.block(b'\x01\x02\x03\x04\x05\x06', b'\xff\x0f\x00\x00\xf0\xff', service='MemoryWrite')

        result = list(masked_memory_requests(block))

        assert result == [
            {'address': 0x200, 'count': 2, 'data_hex': '0102', 'write_mask_hex': 'ff0f', 'service': 'MemoryWrite'},
            {'address': 0x204, 'count': 2, 'data_hex': '0506', 'write_mask_hex': 'f0ff', 'service': 'MemoryWrite'}]

    def test_zero_runs_at_the_start_and_end_are_skipped(self):
        block = self.block(b'\x01\x02\x03\x04', b'\x00\xff\xff\x00')

        assert [(r['address'], r['count']) for r in masked_memory_requests(block)] == [(0x201, 2)]

    def test_a_block_without_any_mask_bit_gives_no_request(self):
        assert list(masked_memory_requests(self.block(b'\x01\x02', b'\x00\x00'))) == []

    def test_single_bytes_between_zero_runs_are_requests_of_their_own(self):
        block = self.block(b'\x01\x02\x03\x04\x05', b'\xff\x00\xff\x00\xff')

        assert [(r['address'], r['count']) for r in masked_memory_requests(block)] == [
            (0x200, 1), (0x202, 1), (0x204, 1)]

    @pytest.mark.parametrize('record', [
        lambda: {'address': 0, 'count': 3, 'data_hex': '0102'},
        lambda: {'address': 0, 'count': 1, 'data_hex': '0102'},
        lambda: {'address': 0, 'count': 0, 'data_hex': ''},
    ])
    def test_a_block_with_a_wrong_count_or_without_data_is_refused(self, record):
        with refused():
            list(masked_memory_requests(record()))

    def test_a_mask_of_another_width_is_refused(self):
        with refused():
            list(masked_memory_requests(self.block(b'\x01\x02', b'\xff')))


class TestFilterResource:
    def test_the_filter_table_of_a_router_is_described_by_its_mask_file(self):
        assert filter_resource(router_app()) == ('LcFilter', 512, 8192)

    @pytest.mark.parametrize('change', [
        lambda a: rename_resource(a, 'GroupFilterTable', 'Other'),
        lambda a: duplicate_resource(a, 'GroupFilterTable'),
        lambda a: edit_resource(a, 'GroupFilterTable', access='local2'),
        lambda a: edit_resource(a, 'GroupFilterTable', access='remoteX'),
        lambda a: edit_resource(a, 'GroupFilterTable', access=''),
        lambda a: mark_legacy(a),
    ])
    def test_the_resource_must_be_one_remote_filter_table_of_the_current_configuration(self, change):
        with refused():
            filter_resource(change(router_app()))

    def test_a_legacy_configuration_next_to_the_current_one_does_not_count(self):
        assert filter_resource(add_config(router_app(), LegacyVersion='1')) == ('LcFilter', 512, 8192)

    @pytest.mark.parametrize('change', [
        lambda a: edit_resource(a, 'GroupFilterTable', location={'AddressSpace': 'StandardMemory'}),
        lambda a: edit_resource(a, 'GroupFilterTable', location={'AddressSpace': None}),
        lambda a: edit_resource(a, 'GroupFilterTable', drop='Location'),
        lambda a: edit_resource(a, 'GroupFilterTable', drop='ResourceType'),
    ])
    def test_a_filter_table_in_another_address_space_is_refused(self, change):
        with refused():
            filter_resource(change(router_app()))

    @pytest.mark.parametrize('change', [
        lambda a: edit_resource(a, 'GroupFilterTable', location={'StartAddress': None}),
        lambda a: edit_resource(a, 'GroupFilterTable', location={'StartAddress': 'x'}),
        lambda a: edit_resource(a, 'GroupFilterTable', location={'StartAddress': '-1'}),
        lambda a: edit_resource(a, 'GroupFilterTable', kind={'Length': None}),
        lambda a: edit_resource(a, 'GroupFilterTable', kind={'Length': 'x'}),
        lambda a: edit_resource(a, 'GroupFilterTable', kind={'Length': '0'}),
    ])
    def test_a_start_or_length_that_is_no_positive_number_is_refused(self, change):
        with refused():
            filter_resource(change(router_app()))

    def test_a_start_of_zero_and_a_length_of_one_are_valid(self):
        app = edit_resource(router_app(), 'GroupFilterTable', location={'StartAddress': '0'}, kind={'Length': '1'})

        assert filter_resource(app) == ('LcFilter', 0, 1)


class TestFilterSegment:
    def test_the_filter_table_becomes_an_absolute_segment_of_the_mask_resource(self):
        data = bytes(range(256)) * 32

        assert filter_segment(router_app(), data) == {
            'id': 'group-filter-table', 'kind': 'absolute', 'address_space': 'LcFilter', 'address': 512,
            'size': 8192, 'data_hex': data.hex(), 'sha256': digest(data)}

    @pytest.mark.parametrize('size', [0, 8191, 8193])
    def test_data_that_does_not_have_the_resource_length_is_refused(self, size):
        with refused():
            filter_segment(router_app(), bytes(size))


def tables_of(*, layout='property', address=ADDRESS_HEX, association=ASSOCIATION_HEX):
    return {'layout': layout, 'address_hex': address, 'association_hex': association}


def group_objects(*, count=1, raw=OBJECT_HEX, object_index=3, property_id=23):
    return {'object_index': object_index, 'property_id': property_id, 'count': count, 'data_hex': raw}


def candidate(**fields):
    return {'tables': tables_of(), 'group_object_table': group_objects()} | fields


def serialized(count, raw):
    return count.to_bytes(2, 'big') + raw


def blockers_of(result):
    return [(b['code'], b.get('object_index')) for b in result['blockers']]


class TestBuildResourcesFromProperties:
    def test_every_table_property_becomes_a_relative_segment_with_its_element_count(self):
        result = build_resources(relative_app(), candidate())

        wanted = {1: serialized(1, bytes.fromhex(ADDRESS_HEX)), 2: serialized(1, bytes.fromhex(ASSOCIATION_HEX)),
                  3: serialized(1, bytes.fromhex(OBJECT_HEX))}
        assert result['relative_segments'] == [
            {'id': f'knxplain-resource-{i}', 'kind': 'relative', 'object_index': i, 'offset': 0, 'size': len(raw),
             'data_hex': raw.hex(), 'sha256': digest(raw)} for i, raw in wanted.items()]
        assert result['tables'] == [
            {'resource': name, 'object_index': i, 'count': 1, 'segment_id': f'knxplain-resource-{i}',
             'size': len(wanted[i]), 'source': 'captured_property_serialization'}
            for i, name in ((1, ADDRESS_RESOURCE), (2, ASSOCIATION_RESOURCE), (3, OBJECT_RESOURCE))]
        assert result['blockers'] == [] and result['properties'] == []

    def test_the_result_is_a_version_1_record_that_was_not_written(self):
        result = build_resources(relative_app(), candidate())

        assert result['version'] == 1 and result['written'] is False
        assert 'table_properties' not in result

    def test_association_entries_have_four_bytes_in_the_property_layout_and_two_in_the_compact_one(self):
        wide = build_resources(relative_app(), candidate(tables=tables_of(association='00010001' '00020002')))
        compact = build_resources(relative_app(), candidate(
            tables=tables_of(layout='property_compact', association='00010001')))

        assert [t['count'] for t in wide['tables']][1] == 2
        assert [t['count'] for t in compact['tables']][1] == 2

    def test_the_address_table_has_two_bytes_per_entry_in_both_layouts(self):
        compact = build_resources(relative_app(), candidate(
            tables=tables_of(layout='property_compact', address='11050802')))

        assert compact['tables'][0]['count'] == 2

    def test_empty_tables_are_a_count_of_zero(self):
        result = build_resources(relative_app(), candidate(
            tables=tables_of(address='', association=''), group_object_table=group_objects(count=0, raw='')))

        assert [(t['count'], t['size']) for t in result['tables']] == [(0, 2)] * 3

    @pytest.mark.parametrize('tables', [
        lambda: tables_of(address='110588'),
        lambda: tables_of(association='000100'),
        lambda: tables_of(layout='property_compact', association='000100'),
    ])
    def test_a_table_that_ends_in_an_incomplete_entry_is_refused(self, tables):
        with refused():
            build_resources(relative_app(), candidate(tables=tables()))

    def test_four_byte_association_entries_are_incomplete_in_two_bytes(self):
        with refused():
            build_resources(relative_app(), candidate(tables=tables_of(association='0001')))

    @pytest.mark.parametrize(('count', 'accepted'), [(4095, True), (4096, False)])
    def test_a_table_has_at_most_4095_entries(self, count, accepted):
        image = candidate(tables=tables_of(address='1105' * count))

        if accepted:
            assert build_resources(relative_app(), image)['tables'][0]['count'] == 4095
        else:
            with refused():
                build_resources(relative_app(), image)

    @pytest.mark.parametrize('layout', [None, 'memory', 'unknown'])
    def test_without_a_property_layout_the_address_and_association_tables_are_missing(self, layout):
        result = build_resources(relative_app(), candidate(tables=tables_of(layout=layout)))

        assert blockers_of(result) == [('table_property_source_missing', 1), ('table_property_source_missing', 2)]
        assert [t['object_index'] for t in result['tables']] == [3]

    def test_without_tables_in_the_candidate_all_three_tables_are_missing(self):
        result = build_resources(relative_app(), {})

        assert blockers_of(result) == [('table_property_source_missing', i) for i in (1, 2, 3)]
        assert result['tables'] == [] and result['relative_segments'] == []

    @pytest.mark.parametrize('layout', ['property', 'property_compact'])
    def test_each_property_layout_is_accepted(self, layout):
        assert build_resources(relative_app(), candidate(tables=tables_of(layout=layout)))['blockers'] == []


class TestGroupObjectTable:
    @pytest.mark.parametrize('record', [
        lambda: group_objects(object_index=2),
        lambda: group_objects(property_id=22),
        lambda: {k: v for k, v in group_objects().items() if k != 'object_index'},
        lambda: {k: v for k, v in group_objects().items() if k != 'property_id'},
        lambda: group_objects(count='1'),
        lambda: group_objects(count=True),
        lambda: group_objects(count=-1, raw=''),
        lambda: group_objects(count=0),
        lambda: group_objects(count=1, raw=''),
        lambda: group_objects(count=2),
        lambda: group_objects(count=1, raw='004000'),
    ])
    def test_an_unsupported_group_object_table_is_refused(self, record):
        with refused():
            build_resources(relative_app(), candidate(group_object_table=record()))

    def test_a_missing_group_object_table_is_a_blocker_of_its_own_resource(self):
        result = build_resources(relative_app(), {'tables': tables_of()})

        assert blockers_of(result) == [('table_property_source_missing', 3)]
        assert [t['object_index'] for t in result['tables']] == [1, 2]

    def test_two_bytes_per_object_are_one_entry_each(self):
        result = build_resources(relative_app(), candidate(group_object_table=group_objects(count=2, raw='00400041')))

        assert result['tables'][2]['count'] == 2 and result['tables'][2]['size'] == 6


class TestTableResourceMapping:
    # The address table resource also decides where the device keeps its tables, so a change of its access or
    # address space ends the relative storage (see `test_a_changed_address_table_resource_...`).
    KEEPING_THE_STORAGE = [
        lambda a, n: edit_resource(a, n, kind={'Flavour': 'Other'}),
        lambda a, n: edit_resource(a, n, kind={'Flavour': None}),
        lambda a, n: edit_resource(a, n, kind={'Length': '3'}),
        lambda a, n: edit_resource(a, n, kind={'Length': None}),
        lambda a, n: edit_resource(a, n, location={'InterfaceObjectRef': '9'}),
        lambda a, n: edit_resource(a, n, location={'InterfaceObjectRef': None}),
        lambda a, n: edit_resource(a, n, location={'PropertyID': '8'}),
        lambda a, n: edit_resource(a, n, location={'PropertyID': None}),
        lambda a, n: edit_resource(a, n, location={'StartAddress': '1'}),
        lambda a, n: edit_resource(a, n, location={'StartAddress': None}),
        lambda a, n: edit_resource(a, n, drop='ResourceType'),
    ]
    OTHER_CHANGES = [
        lambda a, n: edit_resource(a, n, access='local2'),
        lambda a, n: edit_resource(a, n, access='remoteX'),
        lambda a, n: edit_resource(a, n, access=''),
        lambda a, n: edit_resource(a, n, location={'AddressSpace': 'Property'}),
        lambda a, n: edit_resource(a, n, location={'AddressSpace': None}),
        lambda a, n: edit_resource(a, n, drop='Location'),
        lambda a, n: duplicate_resource(a, n),
    ]

    @pytest.mark.parametrize('change', KEEPING_THE_STORAGE)
    @pytest.mark.parametrize(('name', 'index'), [(ADDRESS_RESOURCE, 1), (ASSOCIATION_RESOURCE, 2),
                                                 (OBJECT_RESOURCE, 3)])
    def test_a_table_without_a_verified_resource_mapping_is_a_blocker_for_that_table_only(self, change, name, index):
        result = build_resources(change(relative_app(), name), candidate())

        assert blockers_of(result) == [('table_resource_mapping_unverified', index)]
        assert sorted(t['object_index'] for t in result['tables']) == [i for i in (1, 2, 3) if i != index]

    @pytest.mark.parametrize('change', OTHER_CHANGES)
    @pytest.mark.parametrize(('name', 'index'), [(ASSOCIATION_RESOURCE, 2), (OBJECT_RESOURCE, 3)])
    def test_a_table_resource_that_is_not_a_remote_relative_memory_resource_is_a_blocker(self, change, name, index):
        result = build_resources(change(relative_app(), name), candidate())

        assert blockers_of(result) == [('table_resource_mapping_unverified', index)]

    @pytest.mark.parametrize('change', [
        lambda a, n: edit_resource(a, n, access='local2'),
        lambda a, n: edit_resource(a, n, location={'AddressSpace': None}),
        lambda a, n: edit_resource(a, n, drop='Location'),
        lambda a, n: duplicate_resource(a, n),
    ])
    def test_a_changed_address_table_resource_ends_the_relative_table_storage(self, change):
        result = build_resources(change(relative_app(), ADDRESS_RESOURCE), candidate())

        assert result['tables'] == [] and result['blockers'] == [] and result['relative_segments'] == []

    def test_a_legacy_configuration_next_to_the_current_one_changes_nothing(self):
        result = build_resources(add_config(relative_app(), LegacyVersion='1'), candidate())

        assert result['blockers'] == [] and len(result['tables']) == 3

    def test_a_mask_without_a_current_configuration_has_no_table_storage(self):
        result = build_resources(mark_legacy(relative_app()), candidate())

        assert result['tables'] == [] and result['blockers'] == [] and result['relative_segments'] == []

    def test_a_device_with_memory_tables_has_no_table_resources(self):
        result = build_resources(memory_app(), candidate())

        assert result['tables'] == [] and result['blockers'] == [] and 'table_properties' not in result


class TestCapturedTableMemory:
    PREFIX = serialized(1, bytes.fromhex(ADDRESS_HEX))

    def stored(self, raw=None, **changes):
        segment = relative_segment(1, 0, raw if raw is not None else self.PREFIX + b'\xaa\xbb', id='captured')
        return segment | changes

    def test_a_captured_segment_that_starts_with_the_property_serialization_is_kept(self):
        existing = self.stored()

        result = build_resources(relative_app(), candidate(segments=[existing]))

        assert result['tables'][0] == {'resource': ADDRESS_RESOURCE, 'object_index': 1, 'count': 1,
                                       'segment_id': 'captured', 'size': 6, 'source': 'captured_memory_and_property'}
        assert result['relative_segments'][0] == existing and result['blockers'] == []

    def test_the_serialization_itself_counts_as_a_prefix(self):
        result = build_resources(relative_app(), candidate(segments=[self.stored(self.PREFIX)]))

        assert result['tables'][0]['source'] == 'captured_memory_and_property'

    @pytest.mark.parametrize('segment', [
        lambda self: self.stored(serialized(2, bytes.fromhex(ADDRESS_HEX))),
        lambda self: self.stored(self.PREFIX[:-1]),
        lambda self: self.stored(b'\x00' + self.PREFIX),
        lambda self: self.stored(offset=2),
        lambda self: {k: v for k, v in self.stored().items() if k != 'offset'},
    ])
    def test_a_captured_segment_that_contradicts_the_property_is_a_conflict(self, segment):
        result = build_resources(relative_app(), candidate(segments=[segment(self)]))

        assert blockers_of(result) == [('table_memory_property_conflict', 1)]
        assert [t['object_index'] for t in result['tables']] == [2, 3]

    def test_two_captured_segments_of_one_table_are_a_conflict(self):
        parts = [self.stored(id='a'), self.stored(id='b')]

        assert blockers_of(build_resources(relative_app(), candidate(segments=parts))) == [
            ('table_memory_property_conflict', 1)]

    def test_a_conflict_creates_no_segment_for_that_table(self):
        result = build_resources(relative_app(), candidate(segments=[self.stored(offset=2)]))

        assert [s['object_index'] for s in result['relative_segments']] == [1, 2, 3]
        assert result['relative_segments'][0]['id'] == 'captured'

    def test_the_segments_of_other_objects_and_absolute_segments_are_no_captured_tables(self):
        other = relative_segment(4, 0, b'\x01\x02', id='other')
        absolute = {'id': 'abs', 'kind': 'absolute', 'object_index': 1, 'address': 0, 'size': 1, 'data_hex': '00'}

        result = build_resources(relative_app(), candidate(segments=[other, absolute]))

        assert [t['source'] for t in result['tables']] == ['captured_property_serialization'] * 3
        assert result['relative_segments'][0]['id'] == 'other'

    def test_the_overlay_replaces_the_captured_segment_of_its_table(self):
        overlay = relative_segment(1, 0, self.PREFIX, id='overlay')

        result = build_resources(relative_app(), candidate(segments=[self.stored(offset=2)],
                                                           table_resource_segments=[overlay]))

        assert result['tables'][0]['segment_id'] == 'overlay' and result['blockers'] == []
        assert [s['id'] for s in result['relative_segments']][:1] == ['overlay']

    @pytest.mark.parametrize('overlays', [
        lambda: [relative_segment(1, 0, b'\x00\x00', id='a'), relative_segment(1, 2, b'\x00', id='b')],
        lambda: [relative_segment(4, 0, b'\x00\x00', id='a')],
        lambda: [relative_segment(0, 0, b'\x00\x00', id='a')],
    ])
    def test_overlays_must_be_unique_and_belong_to_a_table(self, overlays):
        with pytest.raises(ValueError):
            build_resources(relative_app(), candidate(table_resource_segments=overlays()))

    def test_an_overlay_for_an_object_without_a_segment_is_added_after_the_others(self):
        other = relative_segment(4, 0, b'\x01\x02', id='other')
        overlay = relative_segment(2, 0, serialized(1, bytes.fromhex(ASSOCIATION_HEX)), id='overlay')

        result = build_resources(relative_app(), candidate(segments=[other], table_resource_segments=[overlay]))

        assert [s['id'] for s in result['relative_segments']][:2] == ['other', 'overlay']


class TestSegmentLimits:
    def test_every_relative_segment_must_have_the_size_it_declares(self):
        segment = relative_segment(4, 0, b'\x01\x02') | {'size': 3}

        with refused():
            build_resources(relative_app(), candidate(segments=[segment]))

    def test_a_segment_of_65536_bytes_is_valid_and_of_65537_is_not(self):
        build_resources(relative_app(), {'segments': [relative_segment(4, 0, bytes(MAX))]})
        with refused():
            build_resources(relative_app(), {'segments': [relative_segment(4, 0, bytes(MAX + 1))]})

    def test_a_segment_with_invalid_hex_is_not_hidden_by_the_other_checks(self):
        with pytest.raises(ValueError):
            build_resources(relative_app(), {'segments': [relative_segment(4, 0, b'') | {'data_hex': 'zz'}]})

    def test_the_relative_resources_together_are_limited_to_65536_bytes(self):
        first, second = relative_segment(4, 0, bytes(MAX - 1)), relative_segment(5, 0, b'\x00')
        build_resources(relative_app(), {'segments': [first, second]})
        with refused():
            build_resources(relative_app(), {'segments': [first, second, relative_segment(6, 0, b'\x00')]})

    def test_absolute_segments_are_not_part_of_the_relative_resources(self):
        absolute = {'id': 'a', 'kind': 'absolute', 'address': 0, 'size': 9, 'data_hex': '00'}

        result = build_resources(relative_app(), {'segments': [absolute]})

        assert result['relative_segments'] == []

    def test_a_segment_without_kind_is_not_relative(self):
        segment = {k: v for k, v in relative_segment(4, 0, b'\x01') .items() if k != 'kind'}

        assert build_resources(relative_app(), {'segments': [segment]})['relative_segments'] == []

    def test_the_addresses_of_a_segment_are_removed_and_the_candidate_stays_unchanged(self):
        segment = relative_segment(4, 0, b'\x01\x02', address=1, base_address=2, reference_hex='00')
        image = {'segments': [segment]}
        before = copy.deepcopy(image)

        result = build_resources(relative_app(), image)

        assert result['relative_segments'] == [relative_segment(4, 0, b'\x01\x02')]
        assert image == before

    def test_the_addresses_of_an_overlay_are_removed_too(self):
        overlay = relative_segment(1, 0, serialized(1, bytes.fromhex(ADDRESS_HEX)), address=7)

        result = build_resources(relative_app(), candidate(table_resource_segments=[overlay]))

        assert all('address' not in s for s in result['relative_segments'])
        assert overlay['address'] == 7

    def test_the_properties_of_the_candidate_are_copied(self):
        image = {'properties': [property_record(4, 9, b'\x01')]}

        result = build_resources(relative_app(), image)
        result['properties'][0]['data_hex'] = 'ff'

        assert image['properties'][0]['data_hex'] == '01'


def snapshot(**program):
    identity = {'manufacturer': 131, 'number': 176, 'version': 11} | program
    return {'program': identity, 'application_object': 4}


IDENTITY_HEX = '0083' '00b0' '0b'


class TestProgramIdentity:
    def test_the_recorded_program_identity_becomes_the_property_of_the_application_object(self):
        result = build_resources(memory_app(), {'source_snapshot': snapshot()})

        assert result['properties'] == [{'object_index': 4, 'property_id': 13, 'start_index': 1, 'count': 1,
                                         'data_hex': IDENTITY_HEX, 'source': 'validated_snapshot_program_identity'}]

    @pytest.mark.parametrize('source', [
        lambda: {},
        lambda: {'program': {}},
        lambda: {'program': None, 'application_object': 4},
        lambda: {'program': {'manufacturer': 1, 'number': 1, 'version': 1}},
        lambda: {'program': {'manufacturer': 1, 'number': 1, 'version': 1}, 'application_object': '4'},
        lambda: {'program': {'manufacturer': 1, 'number': 1, 'version': 1}, 'application_object': True},
        lambda: {'program': {'manufacturer': 1, 'number': 1, 'version': 1}, 'application_object': None},
    ])
    def test_without_a_complete_record_no_identity_is_added(self, source):
        assert build_resources(memory_app(), {'source_snapshot': source()})['properties'] == []

    @pytest.mark.parametrize('captured', [False, True])
    def test_a_product_project_image_without_a_reading_adds_no_identity(self, captured):
        # project_image.build_project_image stores 'source_snapshot': None
        result = build_resources(memory_app(), {'source_snapshot': None}, captured_identities=captured)

        assert result['properties'] == []
        assert result['blockers'] == []

    def test_an_application_object_with_index_zero_counts(self):
        result = build_resources(memory_app(), {'source_snapshot': snapshot() | {'application_object': 0}})

        assert result['properties'][0]['object_index'] == 0

    @pytest.mark.parametrize(('field', 'limit'), [('manufacturer', 65535), ('number', 65535), ('version', 255)])
    def test_every_part_of_the_identity_has_its_limit(self, field, limit):
        ok = build_resources(memory_app(), {'source_snapshot': snapshot(**{field: limit})})
        assert len(ok['properties']) == 1
        for bad in (limit + 1, -1, '1', True, None):
            with refused():
                build_resources(memory_app(), {'source_snapshot': snapshot(**{field: bad})})

    def test_the_lowest_values_are_valid(self):
        result = build_resources(memory_app(), {'source_snapshot': snapshot(manufacturer=0, number=0, version=0)})

        assert result['properties'][0]['data_hex'] == '0000000000'

    @pytest.mark.parametrize('missing', ['manufacturer', 'number', 'version'])
    def test_a_part_that_is_missing_is_refused(self, missing):
        source = snapshot()
        del source['program'][missing]

        with refused():
            build_resources(memory_app(), {'source_snapshot': source})

    def test_an_equal_property_of_the_candidate_is_kept_without_a_second_record(self):
        existing = property_record(4, 13, bytes.fromhex(IDENTITY_HEX))

        result = build_resources(memory_app(), {'source_snapshot': snapshot(), 'properties': [existing]})

        assert result['properties'] == [existing] and result['blockers'] == []

    def test_another_property_of_the_candidate_is_a_conflict(self):
        existing = property_record(4, 13, bytes.fromhex('0083' '00b0' '0c'))

        result = build_resources(memory_app(), {'source_snapshot': snapshot(), 'properties': [existing]})

        assert blockers_of(result) == [('identity_property_source_conflict', 4)]
        assert result['properties'] == [existing]

    def test_two_properties_for_the_identity_are_a_conflict_even_when_equal(self):
        same = property_record(4, 13, bytes.fromhex(IDENTITY_HEX))

        result = build_resources(memory_app(), {'source_snapshot': snapshot(), 'properties': [same, dict(same)]})

        assert blockers_of(result) == [('identity_property_source_conflict', 4)]

    def test_other_properties_do_not_block_the_identity(self):
        others = [property_record(4, 14, b'\x01'), property_record(5, 13, b'\x02')]

        result = build_resources(memory_app(), {'source_snapshot': snapshot(), 'properties': others})

        assert len(result['properties']) == 3 and result['blockers'] == []


class TestCapturedIdentities:
    def provide(self, monkeypatch, records):
        calls = []

        def validated(app, source):
            calls.append(source)
            return records

        monkeypatch.setattr('knxplain.downloads.evidence.validated_identity_properties', validated)
        return calls

    def test_the_identity_properties_of_the_capture_are_added_when_the_caller_asks_for_them(self, monkeypatch):
        record = property_record(3, 13, b'\x01\x02\x03\x04\x05')
        calls = self.provide(monkeypatch, [record])
        source = {'marker': 1}

        result = build_resources(memory_app(), {'source_snapshot': source}, captured_identities=True)

        assert result['properties'] == [record] and calls == [source]

    def test_without_the_request_the_evidence_is_not_consulted(self, monkeypatch):
        calls = self.provide(monkeypatch, [property_record(3, 13, b'\x01')])

        result = build_resources(memory_app(), {})

        assert result['properties'] == [] and calls == []

    def test_a_candidate_without_a_snapshot_gives_an_empty_one(self, monkeypatch):
        calls = self.provide(monkeypatch, [])

        build_resources(memory_app(), {}, captured_identities=True)

        assert calls == [{}]

    def test_an_equal_property_of_the_candidate_is_not_added_again(self, monkeypatch):
        record = property_record(3, 13, b'\x01')
        self.provide(monkeypatch, [record])
        existing = property_record(3, 13, b'\x01', source='candidate')

        result = build_resources(memory_app(), {'properties': [existing]}, captured_identities=True)

        assert result['properties'] == [existing] and result['blockers'] == []

    @pytest.mark.parametrize('existing', [
        lambda: [property_record(3, 13, b'\x02')],
        lambda: [property_record(3, 13, b'\x01'), property_record(3, 13, b'\x01')],
    ])
    def test_another_property_or_two_properties_are_a_conflict_that_names_the_object(self, monkeypatch, existing):
        self.provide(monkeypatch, [property_record(3, 13, b'\x01')])

        result = build_resources(memory_app(), {'properties': existing()}, captured_identities=True)

        assert blockers_of(result) == [('identity_property_source_conflict', 3)]
        assert len(result['properties']) == len(existing())

    def test_the_property_of_another_object_or_id_does_not_conflict(self, monkeypatch):
        self.provide(monkeypatch, [property_record(3, 13, b'\x01')])
        existing = [property_record(4, 13, b'\x09'), property_record(3, 14, b'\x09')]

        result = build_resources(memory_app(), {'properties': existing}, captured_identities=True)

        assert result['blockers'] == [] and len(result['properties']) == 3


class TestPropertyTables:
    def image(self, **tables):
        return {'tables': tables_of(address='11050802', association='0001000100020002') | tables,
                'group_object_table': group_objects(count=1, raw='004000400040'[:12])}

    def test_a_property_table_device_gets_the_table_properties_with_their_element_counts(self):
        result = build_resources(property_app(), self.image())

        assert result['table_properties'] == [
            {'resource': 'GroupAddressTable', 'object_type': 1, 'property_id': 23, 'start_index': 1, 'count': 2,
             'data_hex': '11050802', 'source': 'captured_table_property'},
            {'resource': 'GroupAssociationTable', 'object_type': 2, 'property_id': 23, 'start_index': 1,
             'count': 2, 'data_hex': '0001000100020002', 'source': 'captured_table_property'},
            {'resource': 'GroupObjectTable', 'object_type': 9, 'property_id': 51, 'start_index': 1, 'count': 1,
             'data_hex': '004000400040', 'source': 'captured_table_property'}]
        assert result['tables'] == [] and result['blockers'] == []

    def test_the_compact_layout_counts_association_entries_of_two_bytes(self):
        result = build_resources(property_app(), self.image(layout='property_compact', association_hex='00010001'))

        assert result['table_properties'][1]['count'] == 2

    @pytest.mark.parametrize('image', [
        lambda self: self.image(layout=None),
        lambda self: self.image(layout='memory'),
        lambda self: {'tables': self.image()['tables']},
        lambda self: {},
    ])
    def test_without_the_property_layout_or_the_group_object_table_the_source_is_missing(self, image):
        result = build_resources(property_app(), image(self))

        assert result['table_properties'] == [] and result['blockers'] == [{'code': 'table_property_source_missing'}]

    @pytest.mark.parametrize(('name', 'change'), [
        ('GroupAssociationTable', lambda a, n: edit_resource(a, n, location={'AddressSpace': 'RelativeMemory'})),
        ('GroupObjectTable', lambda a, n: edit_resource(a, n, access='local')),
        ('GroupObjectTable', lambda a, n: duplicate_resource(a, n)),
    ])
    def test_a_table_resource_outside_the_property_space_is_an_unverified_mapping(self, name, change):
        # the address table resource itself decides that the storage is a property storage, so it cannot fail here
        result = build_resources(change(property_app(), name), self.image())

        assert result['table_properties'] == []
        assert result['blockers'] == [{'code': 'table_resource_mapping_unverified', 'resource': name}]

    def test_a_table_that_ends_in_an_incomplete_element_is_refused(self):
        with refused():
            build_resources(property_app(), self.image(address_hex='110508'))

    def test_a_device_with_relative_tables_has_no_table_properties(self):
        assert 'table_properties' not in build_resources(relative_app(), candidate())


def bind(plan, resources=None, *, app=None, **fields):
    image = {'load_plan': plan} | fields
    return bind_load_plan(app or relative_app(), image, resources or resources_of())


def rel_segment_op(size, *, index=0, source='profile', lsm=1, mode=0, fill=0):
    return op('LdCtrlRelSegment', {'LsmIdx': str(lsm), 'Size': str(size), 'Mode': str(mode), 'Fill': str(fill)},
              index=index, source=source)


class TestBindLoadPlan:
    def test_the_bound_plan_is_marked_as_not_executable_and_not_written(self):
        plan = load_plan() | {'executable': True, 'written': True, 'format': 'x', 'version': 9}

        result = bind(plan)

        assert (result['format'], result['version']) == ('knxplain-offline-bound-load-program', 1)
        assert result['executable'] is False and result['written'] is False

    def test_the_blockers_of_the_plan_and_of_the_resources_are_joined(self):
        plan = load_plan(blockers=[{'code': 'a', 'index': 1}])
        resources = resources_of(blockers=[{'code': 'b', 'object_index': 9}])

        result = bind(plan, resources)

        assert result['blockers'] == [{'code': 'a', 'index': 1}, {'code': 'b', 'object_index': 9}]
        assert result['resource_binding_complete'] is False

    def test_without_blockers_the_binding_is_complete(self):
        assert bind(load_plan())['resource_binding_complete'] is True

    def test_the_plan_and_the_resources_of_the_caller_stay_unchanged(self):
        plan = load_plan(rel_segment_op(2), blockers=[{'code': 'a'}])
        resources = resources_of(tables=[table_record(1, 10)], blockers=[{'code': 'b'}])
        before = copy.deepcopy((plan, resources))

        bind(plan, resources)

        assert (plan, resources) == before

    def test_the_blockers_of_the_result_do_not_share_records_with_the_resources(self):
        resources = resources_of(blockers=[{'code': 'b'}])

        result = bind(load_plan(), resources)
        result['blockers'][0]['code'] = 'changed'

        assert resources['blockers'] == [{'code': 'b'}]

    def test_earlier_bindings_of_the_plan_are_dropped(self):
        plan = load_plan() | {'bindings': [{'rule': 'old'}]}

        assert bind(plan)['bindings'] == []


class TestTableExtent:
    def bound(self, operation, tables=None, blockers=()):
        tables = [table_record(1, 10, resource='GroupAddressTable')] if tables is None else tables
        return bind(load_plan(operation), resources_of(tables=tables, blockers=blockers))

    def test_a_profile_allocation_of_two_bytes_gets_the_extent_of_the_table(self):
        result = self.bound(rel_segment_op(2, index=3))

        operation = result['operations'][0]
        assert operation['prepared_attributes'] == {'LsmIdx': '1', 'Size': '10', 'Mode': '0', 'Fill': '0'}
        assert operation['attributes']['Size'] == '2'
        assert operation['load_event']['data_hex'] == '030b0000000a00000000'
        assert result['bindings'] == [{'index': 3, 'rule': 'system_b_table_extent',
                                       'resource': 'GroupAddressTable', 'declared_size': 2, 'prepared_size': 10}]

    def test_the_binding_names_the_position_of_the_operation(self):
        plan = load_plan(op('LdCtrlDelay', {}), rel_segment_op(2, index=5))

        result = bind(plan, resources_of(tables=[table_record(1, 10)]))

        assert result['bindings'][0]['index'] == 5

    @pytest.mark.parametrize('case', [
        lambda self: self.bound(rel_segment_op(2, source='product')),
        lambda self: self.bound(rel_segment_op(3)),
        lambda self: self.bound(rel_segment_op(20)),
        lambda self: self.bound(rel_segment_op(2, lsm=2)),
        lambda self: self.bound(rel_segment_op(2), tables=[]),
        lambda self: self.bound(rel_segment_op(2), blockers=[{'code': 'x', 'object_index': 1}]),
        lambda self: self.bound(op('LdCtrlAbsSegment', {'LsmIdx': '1', 'Size': '2'})),
    ])
    def test_every_other_allocation_stays_as_it_is(self, case):
        result = case(self)

        assert 'prepared_attributes' not in result['operations'][0] and result['bindings'] == []

    def test_a_blocker_of_another_table_does_not_stop_the_extent(self):
        result = self.bound(rel_segment_op(2), blockers=[{'code': 'x', 'object_index': 2}])

        assert result['operations'][0]['prepared_attributes']['Size'] == '10'

    def test_a_blocker_without_object_does_not_stop_the_extent(self):
        result = self.bound(rel_segment_op(2), blockers=[{'code': 'x'}])

        assert result['operations'][0]['prepared_attributes']['Size'] == '10'


def write_rel(size, *, offset=None, obj=1, source='profile', index=0, **extra):
    attributes = {'Size': str(size)} | ({'ObjIdx': str(obj)} if obj is not None else {})
    if offset is not None:
        attributes['Offset'] = str(offset)
    return op('LdCtrlWriteRelMem', attributes, index=index, source=source, **extra)


class TestRelativeTransfer:
    def bound(self, operation, segments, *, blockers=(), plan_blockers=(), app=None):
        plan = load_plan(operation, blockers=plan_blockers)
        return bind(plan, resources_of(segments=segments, blockers=blockers), app=app)

    def test_the_segments_of_the_object_become_the_image_of_the_write(self):
        segment = relative_segment(1, 0, b'\x01\x02\x03\x04', id='seg')

        result = self.bound(write_rel(4), [segment])

        operation = result['operations'][0]
        assert operation['image_bindings'] == [{'source_segment': 'seg', 'offset': 0, 'size': 4,
                                                'data_hex': '01020304'}]
        assert operation['prepared_attributes'] == {'Size': '4', 'ObjIdx': '1'}
        assert operation['target'] == {'kind': 'runtime_table_reference', 'object_index': 1, 'property_id': 7,
                                       'require_nonzero': True, 'address_bits': 20}
        assert result['bindings'] == [{'index': 0, 'rule': 'explicit_transfer_extent', 'declared_size': 4,
                                       'prepared_size': 4}]

    def test_contiguous_segments_are_joined_in_the_order_of_their_offset(self):
        late = relative_segment(1, 2, b'\x03\x04', id='late')
        early = relative_segment(1, 0, b'\x01\x02', id='early')

        result = self.bound(write_rel(4), [late, early])

        assert [b['source_segment'] for b in result['operations'][0]['image_bindings']] == ['early', 'late']

    def test_the_write_starts_at_its_offset(self):
        result = self.bound(write_rel(2, offset=2), [relative_segment(1, 2, b'\x03\x04', id='in')])

        assert result['operations'][0]['image_bindings'][0]['source_segment'] == 'in'
        assert result['operations'][0]['image_bindings'][0]['offset'] == 2
        assert result['operations'][0]['prepared_attributes']['Offset'] == '2'

    @pytest.mark.parametrize('segments', [
        lambda: [relative_segment(1, 0, b'\x01\x02\x03')],
        lambda: [relative_segment(1, 1, b'\x01\x02\x03\x04')],
        lambda: [relative_segment(1, 0, b'\x01\x02\x03\x04\x05')],
        lambda: [relative_segment(1, 0, b'\x01\x02'), relative_segment(1, 3, b'\x03')],
        lambda: [relative_segment(1, 0, b'\x01\x02\x03\x04'), relative_segment(1, 4, b'\x05')],
        lambda: [relative_segment(1, 0, b'\x01\x02'), relative_segment(1, 0, b'\x03\x04', id='twin')],
        lambda: [relative_segment(2, 0, b'\x01\x02\x03\x04')],
        lambda: [],
    ])
    def test_segments_that_do_not_cover_exactly_the_written_range_leave_the_write_unbound(self, segments):
        result = self.bound(write_rel(4), segments())

        assert 'image_bindings' not in result['operations'][0] and result['bindings'] == []

    @pytest.mark.parametrize('segments', [lambda: [relative_segment(1, 1, b'\x01\x02')],
                                          lambda: [relative_segment(1, 0, b'\x01\x02'),
                                                   relative_segment(1, 2, b'\x03\x04')]])
    def test_a_segment_below_the_start_of_the_write_leaves_it_unbound(self, segments):
        result = self.bound(write_rel(2, offset=2), segments())

        assert 'image_bindings' not in result['operations'][0]

    def test_an_empty_segment_behind_the_data_is_ordered_by_its_offset(self):
        data, empty = relative_segment(1, 0, b'\x01\x02', id='data'), relative_segment(1, 2, b'', id='empty')

        result = self.bound(write_rel(2), [empty, data])

        assert [b['source_segment'] for b in result['operations'][0]['image_bindings']] == ['data', 'empty']

    def test_a_segment_that_ends_exactly_with_the_write_is_part_of_it(self):
        result = self.bound(write_rel(4), [relative_segment(1, 0, b'\x01\x02\x03\x04')])

        assert len(result['operations'][0]['image_bindings']) == 1

    def test_a_segment_without_offset_starts_at_zero(self):
        segment = {k: v for k, v in relative_segment(1, 0, b'\x01\x02').items() if k != 'offset'}

        result = self.bound(write_rel(2), [segment])

        assert result['operations'][0]['image_bindings'][0]['offset'] == 0

    def test_a_write_without_object_index_has_no_segments(self):
        result = self.bound(write_rel(2, obj=None), [relative_segment(1, 0, b'\x01\x02')])

        assert 'image_bindings' not in result['operations'][0]

    def test_an_object_with_an_unresolved_table_stays_unbound(self):
        result = self.bound(write_rel(2), [relative_segment(1, 0, b'\x01\x02')],
                            blockers=[{'code': 'x', 'object_index': 1}])

        assert 'image_bindings' not in result['operations'][0]

    def test_a_write_with_inline_data_is_not_bound(self):
        operation = write_rel(2, inline_data_hex='0102')

        result = self.bound(operation, [relative_segment(1, 0, b'\x01\x02')])

        assert 'image_bindings' not in result['operations'][0]

    def test_another_operation_is_not_a_relative_transfer(self):
        operation = op('LdCtrlCompareRelMem', {'Size': '2', 'ObjIdx': '1'})

        result = self.bound(operation, [relative_segment(1, 0, b'\x01\x02')])

        assert 'image_bindings' not in result['operations'][0]

    def test_the_write_mask_of_a_segment_is_kept_and_a_missing_one_is_not_invented(self):
        masked = relative_segment(1, 0, b'\x01\x02', mask=b'\x0f\xff', id='masked')
        plain = relative_segment(1, 2, b'\x03', id='plain')

        result = self.bound(write_rel(3), [masked, plain])

        first, second = result['operations'][0]['image_bindings']
        assert first['write_mask_hex'] == '0fff' and 'write_mask_hex' not in second

    def test_a_write_mask_of_another_width_is_refused(self):
        segment = relative_segment(1, 0, b'\x01\x02') | {'write_mask_hex': 'ff'}

        with refused():
            self.bound(write_rel(2), [segment])

    def test_the_blocker_of_an_incomplete_image_is_resolved_for_this_operation_only(self):
        blockers = [{'code': 'incomplete_transfer_image', 'index': 3}, {'code': 'incomplete_transfer_image',
                                                                       'index': 4},
                    {'code': 'other', 'index': 3}]

        result = self.bound(write_rel(2, index=3), [relative_segment(1, 0, b'\x01\x02')], plan_blockers=blockers)

        assert result['blockers'] == [{'code': 'incomplete_transfer_image', 'index': 4},
                                      {'code': 'other', 'index': 3}]


class TestRelativeTransferWindow:
    BIG_WINDOW = 1048576

    def test_a_profile_window_over_a_relative_table_is_bound_to_the_image_extent(self):
        segment = relative_segment(1, 0, b'\x01\x02\x03', id='seg')

        result = TestRelativeTransfer().bound(write_rel(self.BIG_WINDOW), [segment])

        operation = result['operations'][0]
        assert operation['prepared_attributes']['Size'] == '3'
        assert result['bindings'] == [{'index': 0, 'rule': 'relative_image_extent', 'declared_size': self.BIG_WINDOW,
                                       'prepared_size': 3}]

    @pytest.mark.parametrize('case', [
        lambda: (write_rel(1048576, source='product'), relative_app),
        lambda: (write_rel(1048576), memory_app),
        lambda: (write_rel(1048575), relative_app),
        lambda: (write_rel(1048577), relative_app),
    ])
    def test_without_a_window_the_image_has_to_cover_the_declared_size(self, case):
        operation, app = case()

        result = TestRelativeTransfer().bound(operation, [relative_segment(1, 0, b'\x01\x02\x03')], app=app())

        assert 'image_bindings' not in result['operations'][0]

    def test_the_window_still_needs_the_image_to_start_at_the_write_offset(self):
        result = TestRelativeTransfer().bound(write_rel(self.BIG_WINDOW), [relative_segment(1, 2, b'\x01')])

        assert 'image_bindings' not in result['operations'][0]

    def test_a_segment_over_the_end_of_the_window_leaves_the_write_unbound(self):
        too_long = relative_segment(1, 0, bytes(self.BIG_WINDOW + 1))

        result = TestRelativeTransfer().bound(write_rel(self.BIG_WINDOW), [too_long])

        assert 'image_bindings' not in result['operations'][0]

    def test_a_window_without_an_image_stays_unbound(self):
        result = TestRelativeTransfer().bound(write_rel(self.BIG_WINDOW), [])

        assert 'image_bindings' not in result['operations'][0]

    def test_the_window_accepts_an_image_that_covers_it_completely(self):
        result = TestRelativeTransfer().bound(write_rel(4), [relative_segment(1, 0, b'\x01\x02\x03\x04')])

        assert result['bindings'][0]['rule'] == 'explicit_transfer_extent'


def identity_op(*, index=2, source='profile', pid='13', inline='0000000000', **extra):
    return op('LdCtrlWriteProp', {'PropId': pid}, index=index, source=source, inline_data_hex=inline,
              property_request=request(4, 13, start_index=1, count=1), **extra)


class TestProgramIdentityBinding:
    IDENTITY = bytes.fromhex(IDENTITY_HEX)

    def bound(self, operation, properties=None, blockers=(), plan_blockers=()):
        properties = [property_record(4, 13, self.IDENTITY)] if properties is None else properties
        plan = load_plan(operation, blockers=plan_blockers)
        return bind(plan, resources_of(properties=properties, blockers=blockers))

    def test_the_zero_identity_write_of_the_profile_takes_the_recorded_identity(self):
        blockers = [{'code': 'profile_image_property_unbound', 'index': 2},
                    {'code': 'profile_image_property_unbound', 'index': 3}]

        result = self.bound(identity_op(), plan_blockers=blockers)

        assert result['operations'][0]['prepared_data_hex'] == IDENTITY_HEX
        assert result['blockers'] == [{'code': 'profile_image_property_unbound', 'index': 3}]
        assert result['bindings'] == [{'index': 2, 'rule': 'snapshot_program_identity', 'object_index': 4}]

    @pytest.mark.parametrize('operation', [
        lambda: identity_op(source='product'),
        lambda: identity_op(pid='14'),
        lambda: identity_op(inline='0000000001'),
        lambda: identity_op(prepared_data_hex='aa'),
        lambda: op('LdCtrlCompareProp', {'PropId': '13'}, inline_data_hex='0000000000',
                   property_request=request(4, 13)),
    ])
    def test_only_the_zero_identity_write_of_the_profile_is_replaced(self, operation):
        result = self.bound(operation())

        assert result['operations'][0].get('prepared_data_hex') != IDENTITY_HEX
        assert result['bindings'] == []

    @pytest.mark.parametrize('properties', [
        lambda: [],
        lambda: [property_record(4, 13, b'\x01\x02\x03\x04')],
        lambda: [property_record(4, 13, bytes(5), start_index=2)],
        lambda: [property_record(4, 13, bytes(5), count=2)],
        lambda: [property_record(5, 13, bytes(5))],
        lambda: [property_record(4, 14, bytes(5))],
        lambda: [property_record(4, 13, bytes(5)), property_record(4, 13, bytes(5))],
    ])
    def test_the_identity_must_be_one_record_with_the_same_range_and_five_bytes(self, properties):
        result = self.bound(identity_op(), properties())

        assert 'prepared_data_hex' not in result['operations'][0]

    def test_a_record_without_start_index_starts_at_one(self):
        record = {k: v for k, v in property_record(4, 13, self.IDENTITY).items() if k != 'start_index'}

        assert self.bound(identity_op(), [record])['operations'][0]['prepared_data_hex'] == IDENTITY_HEX

    def test_an_unresolved_table_of_the_object_blocks_the_identity(self):
        result = self.bound(identity_op(), blockers=[{'code': 'x', 'object_index': 4}])

        assert 'prepared_data_hex' not in result['operations'][0]


def prop_op(name='LdCtrlWriteProp', *, index=1, obj=4, pid=9, start=1, count=1, **extra):
    return op(name, {'PropId': str(pid)}, index=index,
              property_request=request(obj, pid, start_index=start, count=count), **extra)


class TestCapturedPropertyBinding:
    def bound(self, operation, properties, plan_blockers=()):
        plan = load_plan(operation, blockers=plan_blockers)
        return bind(plan, resources_of(properties=properties))

    def test_a_write_takes_the_elements_of_the_record_that_covers_it(self):
        record = property_record(4, 9, b'\x01\x02\x03\x04\x05\x06', count=3)
        blockers = [{'code': 'profile_image_property_unbound', 'index': 1},
                    {'code': 'profile_image_property_unbound', 'index': 2}, {'code': 'x', 'index': 1}]

        result = self.bound(prop_op(start=2, count=2), [record], blockers)

        assert result['operations'][0]['prepared_data_hex'] == '03040506'
        assert result['blockers'] == [{'code': 'profile_image_property_unbound', 'index': 2},
                                      {'code': 'x', 'index': 1}]

    def test_the_slice_of_a_wide_element_starts_at_the_element(self):
        record = property_record(4, 9, b'\x01\x02\x03\x04\x05\x06', count=3)

        assert self.bound(prop_op(start=2, count=1), [record])['operations'][0]['prepared_data_hex'] == '0304'
        assert self.bound(prop_op(start=1, count=3), [record])['operations'][0]['prepared_data_hex'] == '010203040506'

    def test_the_start_of_the_record_shifts_the_slice(self):
        record = property_record(4, 9, b'\x01\x02\x03', start_index=5, count=3)

        assert self.bound(prop_op(start=6, count=1), [record])['operations'][0]['prepared_data_hex'] == '02'

    @pytest.mark.parametrize(('start', 'count', 'data'), [(1, 1, '01'), (3, 1, '03'), (1, 3, '010203')])
    def test_a_record_without_start_index_starts_at_one(self, start, count, data):
        record = {k: v for k, v in property_record(4, 9, b'\x01\x02\x03', count=3).items() if k != 'start_index'}

        assert self.bound(prop_op(start=start, count=count), [record])['operations'][0]['prepared_data_hex'] == data

    def test_a_request_behind_the_end_of_a_record_without_start_index_stays_unbound(self):
        record = {k: v for k, v in property_record(4, 9, b'\x01\x02\x03', count=3).items() if k != 'start_index'}

        result = self.bound(prop_op(start=2, count=3), [record])

        assert 'prepared_data_hex' not in result['operations'][0]

    def test_a_comparison_takes_the_elements_too(self):
        result = self.bound(prop_op('LdCtrlCompareProp'), [property_record(4, 9, b'\x07')])

        assert result['operations'][0]['prepared_data_hex'] == '07'

    def test_the_write_mask_of_the_record_is_sliced_like_the_data(self):
        record = property_record(4, 9, b'\x01\x02\x03\x04', count=2, write_mask_hex='0ff0ffff')

        result = self.bound(prop_op(start=2), [record])

        assert result['operations'][0]['write_mask_hex'] == 'ffff'

    def test_without_a_mask_in_the_record_no_mask_is_set(self):
        result = self.bound(prop_op(), [property_record(4, 9, b'\x07')])

        assert 'write_mask_hex' not in result['operations'][0]

    def test_a_mask_of_another_width_is_refused(self):
        with refused():
            self.bound(prop_op(), [property_record(4, 9, b'\x07', write_mask_hex='ffff')])

    @pytest.mark.parametrize('case', [
        lambda: (prop_op(start=3), [property_record(4, 9, b'\x01\x02', count=2)]),
        lambda: (prop_op(start=2, count=2), [property_record(4, 9, b'\x01\x02', count=2)]),
        lambda: (prop_op(start=1), [property_record(4, 9, b'\x01', start_index=2)]),
        lambda: (prop_op(obj=5), [property_record(4, 9, b'\x01')]),
        lambda: (prop_op(pid=10), [property_record(4, 9, b'\x01')]),
        lambda: (prop_op(), []),
        lambda: (prop_op(), [property_record(4, 9, b'\x01'), property_record(4, 9, b'\x02')]),
    ])
    def test_a_property_that_no_single_record_covers_stays_unbound(self, case):
        operation, properties = case()

        result = self.bound(operation, properties)

        assert 'prepared_data_hex' not in result['operations'][0]

    @pytest.mark.parametrize('operation', [
        lambda: prop_op(inline_data_hex='aa'),
        lambda: prop_op(prepared_data_hex='aa'),
        lambda: prop_op('LdCtrlWriteMem'),
    ])
    def test_an_operation_with_its_data_or_of_another_kind_is_left_alone(self, operation):
        result = self.bound(operation(), [property_record(4, 9, b'\x01')])

        assert result['operations'][0].get('prepared_data_hex') in (None, 'aa')
        assert result['operations'][0].get('prepared_data_hex') != '01'

    def test_a_record_without_elements_cannot_supply_data(self):
        with pytest.raises(ValueError):
            self.bound(prop_op(count=0), [property_record(4, 9, b'', count=0)])

    def test_a_record_whose_data_does_not_divide_into_elements_is_refused(self):
        with pytest.raises(ValueError):
            self.bound(prop_op(), [property_record(4, 9, b'\x01\x02\x03', count=2)])


def table_prop_op(*, index=1, occurrence=0, start=1, declared=0, **extra):
    attributes = {'PropId': '23'}
    return op('LdCtrlWriteProp', attributes, index=index, property_request=request(
        1, 23, start_index=start, count=declared, object_type=1, occurrence=occurrence), **extra)


class TestTablePropertyBinding:
    RECORDS = [{'resource': 'GroupAddressTable', 'object_type': 1, 'property_id': 23, 'start_index': 1,
                'count': 2, 'data_hex': '11050802', 'source': 'captured_table_property'}]

    def bound(self, operation, records=None, plan_blockers=()):
        plan = load_plan(operation, blockers=plan_blockers)
        return bind(plan, resources_of(table_properties=self.RECORDS if records is None else records))

    def test_the_write_gets_the_element_count_of_the_table(self):
        blockers = [{'code': 'profile_image_property_unbound', 'index': 1},
                    {'code': 'profile_image_property_unbound', 'index': 2}, {'code': 'x', 'index': 1}]

        result = self.bound(table_prop_op(declared=5), plan_blockers=blockers)

        operation = result['operations'][0]
        assert operation['prepared_attributes'] == {'PropId': '23', 'Count': '2'}
        assert operation['property_request']['count'] == 2
        assert operation['prepared_data_hex'] == '11050802'
        assert result['blockers'] == [{'code': 'profile_image_property_unbound', 'index': 2},
                                      {'code': 'x', 'index': 1}]
        assert result['bindings'] == [{'index': 1, 'rule': 'ets_system300_table_count',
                                       'resource': 'GroupAddressTable', 'declared_count': 5, 'prepared_count': 2}]

    def test_the_original_attributes_and_request_of_the_operation_are_kept(self):
        result = self.bound(table_prop_op(declared=5))

        operation = result['operations'][0]
        assert operation['attributes'] == {'PropId': '23'}
        assert operation['property_request']['start_index'] == 1 and operation['property_request']['object_type'] == 1

    @pytest.mark.parametrize('operation', [
        lambda: table_prop_op(occurrence=1),
        lambda: table_prop_op(start=2),
        lambda: op('LdCtrlWriteProp', {'PropId': '23'}, property_request=request(1, 24, object_type=1,
                                                                                 occurrence=0)),
        lambda: op('LdCtrlWriteProp', {'PropId': '23'}, property_request=request(1, 23, object_type=2,
                                                                                 occurrence=0)),
        lambda: op('LdCtrlWriteProp', {'PropId': '23'}, property_request=request(1, 23, object_type=1)),
        lambda: table_prop_op(inline_data_hex='00'),
        lambda: op('LdCtrlCompareProp', {'PropId': '23'}, property_request=request(1, 23, object_type=1,
                                                                                    occurrence=0)),
    ])
    def test_a_write_of_another_property_occurrence_or_start_is_not_a_table_write(self, operation):
        result = self.bound(operation())

        assert 'prepared_attributes' not in result['operations'][0] and result['bindings'] == []

    def test_an_empty_table_is_not_bound(self):
        records = [self.RECORDS[0] | {'count': 0, 'data_hex': ''}]

        result = self.bound(table_prop_op(), records)

        assert 'prepared_attributes' not in result['operations'][0]

    def test_without_table_properties_nothing_is_bound(self):
        result = self.bound(table_prop_op(), [])

        assert 'prepared_attributes' not in result['operations'][0]

    def test_a_table_write_that_was_bound_is_not_bound_again_as_a_captured_property(self):
        captured = property_record(1, 23, b'\xee\xee', count=1)
        plan = load_plan(table_prop_op())

        result = bind(plan, resources_of(properties=[captured], table_properties=self.RECORDS))

        assert result['operations'][0]['prepared_data_hex'] == '11050802'


def filter_write(data, *, name='LdCtrlWriteMem', space='LcFilter', index=0, mask=None, **extra):
    binding = {'source_segment': 'f', 'offset': 0, 'size': len(data), 'data_hex': data.hex()}
    if mask is not None:
        binding['write_mask_hex'] = mask.hex()
    return op(name, {'AddressSpace': space}, index=index, image_bindings=[binding], **extra)


CLEAR = op('LdCtrlClearLCFilterTable', {})


class TestClearedFilterTable:
    def run(self, *operations):
        return bind(load_plan(*operations), resources_of())

    def test_after_the_clear_only_the_nonzero_bytes_of_the_filter_table_are_written(self):
        result = self.run(CLEAR, filter_write(b'\x00\x05\x00\x00\x07\x00', index=3))

        binding = result['operations'][1]['image_bindings'][0]
        assert binding['write_mask_hex'] == '00ff0000ff00'
        assert result['bindings'] == [{'index': 3, 'rule': 'clear_lc_filter_zero_runs', 'written_bytes': 2}]

    def test_the_write_mask_of_the_binding_limits_the_mask_further(self):
        result = self.run(CLEAR, filter_write(b'\x01\x02\x03', mask=b'\x0f\x00\xff'))

        assert result['operations'][1]['image_bindings'][0]['write_mask_hex'] == '0f00ff'
        assert result['bindings'][0]['written_bytes'] == 2

    def test_the_clear_holds_for_every_later_write(self):
        result = self.run(CLEAR, op('LdCtrlDelay', {}), filter_write(b'\x00\x01', index=2),
                          filter_write(b'\x01\x00', index=3))

        assert [b['index'] for b in result['bindings']] == [2, 3]

    def test_a_write_before_the_clear_is_a_full_write(self):
        result = self.run(filter_write(b'\x00\x01'), CLEAR)

        assert 'write_mask_hex' not in result['operations'][0]['image_bindings'][0] and result['bindings'] == []

    @pytest.mark.parametrize('operation', [
        lambda: filter_write(b'\x00\x01', space='Standard'),
        lambda: filter_write(b'\x00\x01', name='LdCtrlLoadImageMem'),
        lambda: op('LdCtrlWriteMem', {}, image_bindings=[]),
    ])
    def test_only_a_write_to_the_filter_address_space_is_changed(self, operation):
        result = self.run(CLEAR, operation())

        assert result['bindings'] == []

    def test_a_write_without_image_bindings_still_records_the_rule(self):
        result = self.run(CLEAR, op('LdCtrlWriteMem', {'AddressSpace': 'LcFilter'}, index=4))

        assert result['bindings'] == [{'index': 4, 'rule': 'clear_lc_filter_zero_runs', 'written_bytes': 0}]

    def test_the_bytes_of_all_bindings_of_the_write_are_counted(self):
        write = filter_write(b'\x01\x00')
        write['image_bindings'].append({'source_segment': 'g', 'offset': 2, 'size': 2, 'data_hex': '0101'})

        result = self.run(CLEAR, write)

        assert result['bindings'][0]['written_bytes'] == 3

    def test_a_clear_alone_changes_nothing(self):
        assert self.run(CLEAR)['bindings'] == []


def relative_write(raw, *, start=0, mask=None, name='LdCtrlWriteRelMem', attributes=None, **extra):
    """An operation that `bind_load_plan` made: a relative write bound to one image binding at `start`."""
    binding = {'source_segment': 's', 'offset': start, 'size': len(raw), 'data_hex': raw.hex()}
    if mask is not None:
        binding['write_mask_hex'] = mask.hex()
    attrs_ = {'Size': str(len(raw)), 'Offset': str(start)} | (attributes or {})
    return op(name, attrs_, target={'kind': 'runtime_table_reference'}, image_bindings=[binding], **extra)


REFERENCE = (0x1000).to_bytes(4, 'big')


class TestResolveRelativeTransfer:
    def test_the_binding_becomes_memory_writes_at_the_new_base(self):
        raw = bytes(range(30))

        result = resolve_relative_transfer(relative_write(raw), REFERENCE, allocated_size=30)

        assert [(r['address'], r['count']) for r in result] == [(0x1000, 12), (0x100c, 12), (0x1018, 6)]
        assert result[0] == {'service': 'MemoryWrite', 'address': 0x1000, 'count': 12, 'data_hex': raw[:12].hex(),
                             'readback_required': True, 'expected_readback_hex': raw[:12].hex()}
        assert b''.join(bytes.fromhex(r['data_hex']) for r in result) == raw

    def test_the_prepared_attributes_replace_the_original_ones(self):
        operation = relative_write(b'\x01\x02', attributes={'Size': '9'}, prepared_attributes={'Size': '2'})

        assert len(resolve_relative_transfer(operation, REFERENCE, allocated_size=2)) == 1

    def test_the_offset_of_the_write_moves_the_addresses(self):
        operation = relative_write(b'\x01\x02', start=4)

        result = resolve_relative_transfer(operation, REFERENCE, allocated_size=6)

        assert result[0]['address'] == 0x1004

    def test_an_operation_without_offset_starts_at_zero(self):
        operation = relative_write(b'\x01\x02')
        del operation['attributes']['Offset']

        assert resolve_relative_transfer(operation, REFERENCE, allocated_size=2)[0]['address'] == 0x1000

    def test_the_bindings_are_written_in_the_order_of_their_offset(self):
        operation = relative_write(b'\xf1\xf2')
        operation['image_bindings'].insert(0, {'source_segment': 't', 'offset': 2, 'size': 1, 'data_hex': '03'})
        operation['attributes']['Size'] = '3'

        result = resolve_relative_transfer(operation, REFERENCE, allocated_size=3)

        assert [(r['address'], r['data_hex']) for r in result] == [(0x1000, 'f1f2'), (0x1002, '03')]

    def test_the_chunk_size_limits_every_write(self):
        result = resolve_relative_transfer(relative_write(bytes(10)), REFERENCE, allocated_size=10, chunk_size=4)

        assert [r['count'] for r in result] == [4, 4, 2]

    def test_a_chunk_never_crosses_64_kib(self):
        operation = relative_write(bytes(20))
        reference = (0xFFF8).to_bytes(4, 'big')

        result = resolve_relative_transfer(operation, reference, allocated_size=20)

        assert [(r['service'], r['address'], r['count']) for r in result] == [
            ('MemoryWrite', 0xFFF8, 8), ('UserMemoryWrite', 0x10000, 12)]

    def test_the_last_byte_below_64_kib_is_a_memory_write_and_the_next_a_user_memory_write(self):
        reference = (0xFFFF).to_bytes(4, 'big')

        result = resolve_relative_transfer(relative_write(bytes(3)), reference, allocated_size=3)

        assert [(r['service'], r['address'], r['count']) for r in result] == [
            ('MemoryWrite', 0xFFFF, 1), ('UserMemoryWrite', 0x10000, 2)]

    def test_a_binding_with_a_mask_adds_the_mask_and_the_need_to_read_first(self):
        raw, mask = bytes(4), b'\xff\xff\x0f\x00'

        result = resolve_relative_transfer(relative_write(raw, mask=mask), REFERENCE, allocated_size=4, chunk_size=2)

        assert [(r['write_mask_hex'], r['preservation_read_required'], r['expected_readback_hex']) for r in result] == [
            ('ffff', False, '0000'), ('0f00', True, None)]

    def test_a_mask_with_only_zero_and_full_bytes_needs_no_read_but_no_readback_of_zero_bytes(self):
        result = resolve_relative_transfer(relative_write(b'\x01\x02', mask=b'\xff\x00'), REFERENCE,
                                           allocated_size=2)

        assert result[0]['preservation_read_required'] is False and result[0]['expected_readback_hex'] is None

    def test_a_binding_without_a_mask_has_no_mask_fields(self):
        result = resolve_relative_transfer(relative_write(b'\x01'), REFERENCE, allocated_size=1)

        assert not {'write_mask_hex', 'preservation_read_required'} & set(result[0])

    def test_only_the_bindings_with_a_mask_get_mask_fields(self):
        operation = relative_write(b'\x01\x02', mask=b'\xff\xff')
        operation['image_bindings'].append({'source_segment': 't', 'offset': 2, 'size': 1, 'data_hex': '03'})
        operation['attributes']['Size'] = '3'

        result = resolve_relative_transfer(operation, REFERENCE, allocated_size=3)

        assert 'write_mask_hex' in result[0] and 'write_mask_hex' not in result[1]

    @pytest.mark.parametrize('operation', [
        lambda: relative_write(b'\x01', name='LdCtrlWriteMem'),
        lambda: relative_write(b'\x01') | {'target': {'kind': 'other'}},
        lambda: relative_write(b'\x01') | {'target': {}},
        lambda: {k: v for k, v in relative_write(b'\x01').items() if k != 'target'},
        lambda: {k: v for k, v in relative_write(b'\x01').items() if k != 'operation'},
    ])
    def test_only_a_bound_relative_memory_write_is_resolved(self, operation):
        with refused():
            resolve_relative_transfer(operation(), REFERENCE, allocated_size=1)

    @pytest.mark.parametrize('reference', [lambda: b'\x00\x00\x10', lambda: bytearray(4), lambda: '0000',
                                           lambda: b'\x00\x00\x10\x00\x00', lambda: None])
    def test_the_reference_must_be_four_bytes(self, reference):
        with refused():
            resolve_relative_transfer(relative_write(b'\x01'), reference(), allocated_size=1)

    @pytest.mark.parametrize('base', [0, 1 << 20, (1 << 20) + 1, (1 << 21) - 1, 1 << 21])
    def test_a_failed_allocation_or_reserved_address_bits_are_refused(self, base):
        with refused() as caught:
            resolve_relative_transfer(relative_write(b'\x01'), base.to_bytes(4, 'big'), allocated_size=1)

        assert caught.value.args[0].source == BASE_REFUSED

    def test_the_lowest_and_highest_base_are_valid(self):
        low = resolve_relative_transfer(relative_write(b'\x01'), (1).to_bytes(4, 'big'), allocated_size=1)
        high = resolve_relative_transfer(relative_write(b'\x01'), ((1 << 20) - 1).to_bytes(4, 'big'),
                                         allocated_size=1)

        assert low[0]['address'] == 1 and high[0]['address'] == (1 << 20) - 1

    @pytest.mark.parametrize('allocated', [0, -1, MAX + 1, 2.0, '4', True, None])
    def test_the_allocated_size_must_be_a_positive_integer_up_to_64_kib(self, allocated):
        with refused() as caught:
            resolve_relative_transfer(relative_write(b'\x01'), REFERENCE, allocated_size=allocated)

        assert caught.value.args[0].source == ALLOCATION_REFUSED

    def test_the_allocation_may_have_64_kib(self):
        operation = relative_write(b'\x01')

        assert resolve_relative_transfer(operation, REFERENCE, allocated_size=MAX)

    def test_the_allocation_must_end_below_one_mebibyte(self):
        reference = ((1 << 20) - MAX).to_bytes(4, 'big')

        assert resolve_relative_transfer(relative_write(b'\x01'), reference, allocated_size=MAX)
        with refused():
            resolve_relative_transfer(relative_write(b'\x01'), (((1 << 20) - MAX) + 1).to_bytes(4, 'big'),
                                      allocated_size=MAX)

    @pytest.mark.parametrize('chunk', [0, -1, 13, '12', 12.0, True, None])
    def test_the_chunk_size_must_be_an_integer_from_1_to_12(self, chunk):
        with refused():
            resolve_relative_transfer(relative_write(b'\x01'), REFERENCE, allocated_size=1, chunk_size=chunk)

    @pytest.mark.parametrize('chunk', [1, 12])
    def test_the_limits_of_the_chunk_size_are_valid(self, chunk):
        assert resolve_relative_transfer(relative_write(b'\x01'), REFERENCE, allocated_size=1, chunk_size=chunk)

    @pytest.mark.parametrize('attributes', ['Size=0', 'Size=3', 'Size=3 Offset=1', 'Size=2 Offset=-1'])
    def test_a_write_outside_the_new_allocation_is_refused(self, attributes):
        operation = relative_write(b'\x01\x02') | {'attributes': attrs(attributes)}

        with refused() as caught:
            resolve_relative_transfer(operation, REFERENCE, allocated_size=2)

        assert caught.value.args[0].source == OUTSIDE_ALLOCATION

    def test_a_write_that_ends_exactly_at_the_allocation_is_valid(self):
        operation = relative_write(b'\x01\x02', start=2)

        assert resolve_relative_transfer(operation, REFERENCE, allocated_size=4)

    @pytest.mark.parametrize('binding', [
        lambda: {'offset': 0, 'size': 3, 'data_hex': '0102'},
        lambda: {'offset': 0, 'size': 1, 'data_hex': '0102'},
        lambda: {'offset': '0', 'size': 2, 'data_hex': '0102'},
        lambda: {'offset': 0.0, 'size': 2, 'data_hex': '0102'},
        lambda: {'offset': 1, 'size': 2, 'data_hex': '0102'},
        lambda: {'offset': 3, 'size': 2, 'data_hex': '0102'},
        lambda: {'offset': 0, 'size': 3, 'data_hex': '010203'},
    ])
    def test_a_binding_outside_the_transfer_or_with_a_wrong_size_is_refused(self, binding):
        operation = relative_write(b'\x01\x02', start=0) | {'image_bindings': [binding()]}
        operation['attributes']['Size'] = '2'

        with refused() as caught:
            resolve_relative_transfer(operation, REFERENCE, allocated_size=8)

        assert caught.value.args[0].source == BINDING_OUTSIDE

    def test_a_binding_below_the_start_of_the_transfer_is_refused(self):
        operation = relative_write(b'\x01\x02', start=2) | {'image_bindings': [
            {'offset': 1, 'size': 2, 'data_hex': '0102'}]}

        with refused():
            resolve_relative_transfer(operation, REFERENCE, allocated_size=8)

    @pytest.mark.parametrize('second', [
        lambda: {'offset': 1, 'size': 2, 'data_hex': '0304'},
        lambda: {'offset': 3, 'size': 1, 'data_hex': '05'},
        lambda: {'offset': 2, 'size': 0, 'data_hex': ''},
    ])
    def test_overlaps_gaps_and_empty_bindings_are_refused(self, second):
        operation = relative_write(b'\x01\x02')
        operation['image_bindings'].append(second())
        operation['attributes']['Size'] = '4'

        with refused():
            resolve_relative_transfer(operation, REFERENCE, allocated_size=8)

    def test_an_empty_first_binding_is_refused(self):
        operation = relative_write(b'\x01') | {'image_bindings': [{'offset': 0, 'size': 0, 'data_hex': ''}]}

        with refused():
            resolve_relative_transfer(operation, REFERENCE, allocated_size=8)

    @pytest.mark.parametrize('size', [3, 1])
    def test_bindings_that_do_not_fill_the_transfer_are_refused(self, size):
        operation = relative_write(b'\x01\x02')
        operation['attributes']['Size'] = str(size)

        with refused():
            resolve_relative_transfer(operation, REFERENCE, allocated_size=8)

    def test_a_transfer_without_the_binding_list_is_refused(self):
        operation = {k: v for k, v in relative_write(b'\x01\x02').items() if k != 'image_bindings'}

        with refused():
            resolve_relative_transfer(operation, REFERENCE, allocated_size=8)

    def test_a_transfer_without_bindings_is_refused(self):
        operation = relative_write(b'\x01\x02') | {'image_bindings': []}

        with refused():
            resolve_relative_transfer(operation, REFERENCE, allocated_size=8)

    def test_a_binding_mask_of_another_width_is_refused(self):
        operation = relative_write(b'\x01\x02')
        operation['image_bindings'][0]['write_mask_hex'] = 'ff'

        with refused():
            resolve_relative_transfer(operation, REFERENCE, allocated_size=8)


class TestPlanRelativeTransfer:
    def plan(self, operation, reference=REFERENCE, allocated=64, capacity=BIG):
        return plan_relative_transfer(operation, reference, allocated_size=allocated, capacity=capacity)

    def test_the_budget_of_the_path_sets_the_size_of_a_write(self):
        raw = bytes(range(100))

        result = self.plan(relative_write(raw), allocated=100)

        assert [(r['service'], r['address'], r['count']) for r in result] == [
            ('MemoryWrite', 0x1000, 63), ('MemoryWrite', 0x103F, 37)]
        assert result[0]['readback_required'] is True and result[0]['expected_readback_hex'] == raw[:63].hex()
        assert b''.join(bytes.fromhex(r['data_hex']) for r in result) == raw

    def test_a_short_path_gives_shorter_writes(self):
        result = self.plan(relative_write(bytes(30)), capacity=SMALL)

        assert [r['count'] for r in result] == [12, 12, 6]

    def test_a_write_over_64_kib_switches_to_user_memory_with_its_own_budget(self):
        reference = (0xFFE0).to_bytes(4, 'big')

        result = self.plan(relative_write(bytes(70)), reference, allocated=70)

        assert [(r['service'], r['address'], r['count']) for r in result] == [
            ('MemoryWrite', 0xFFE0, 32), ('UserMemoryWrite', 0x10000, 15), ('UserMemoryWrite', 0x1000F, 15),
            ('UserMemoryWrite', 0x1001E, 8)]

    def test_the_first_chunk_below_64_kib_ends_at_the_boundary(self):
        reference = (0xFFFF).to_bytes(4, 'big')

        result = self.plan(relative_write(bytes(2)), reference, allocated=2)

        assert [(r['service'], r['address'], r['count']) for r in result] == [
            ('MemoryWrite', 0xFFFF, 1), ('UserMemoryWrite', 0x10000, 1)]

    def test_the_masks_follow_the_chunks_of_the_new_budget(self):
        raw = bytes(range(1, 21))
        mask = b'\xff' * 12 + b'\x0f' * 4 + b'\x00' * 4

        result = self.plan(relative_write(raw, mask=mask), capacity=SMALL, allocated=20)

        assert [(r['count'], r['write_mask_hex'], r['preservation_read_required'], r['expected_readback_hex'])
                for r in result] == [(12, 'ff' * 12, False, raw[:12].hex()), (8, '0f' * 4 + '00' * 4, True, None)]

    def test_a_mask_with_only_zero_and_full_bytes_needs_no_read_first(self):
        result = self.plan(relative_write(b'\x01\x02', mask=b'\xff\x00'))

        assert result[0]['preservation_read_required'] is False and result[0]['expected_readback_hex'] is None

    def test_only_when_a_binding_has_a_mask_the_requests_carry_masks(self):
        plain = self.plan(relative_write(b'\x01\x02'))
        masked = self.plan(relative_write(b'\x01\x02', mask=b'\xff\xff'))

        assert 'write_mask_hex' not in plain[0] and masked[0]['write_mask_hex'] == 'ffff'

    def test_the_masks_of_all_bindings_are_joined_in_the_order_of_their_offset(self):
        operation = relative_write(b'\x01\x02', mask=b'\x0f\xf0')
        operation['image_bindings'].insert(0, {'source_segment': 't', 'offset': 2, 'size': 1, 'data_hex': '03'})
        operation['attributes']['Size'] = '3'

        result = self.plan(operation)

        assert result[0]['data_hex'] == '010203' and result[0]['write_mask_hex'] == '0ff0ff'

    def test_the_capacity_must_be_an_explicit_apdu_capacity(self):
        with pytest.raises(ValueError):
            self.plan(relative_write(b'\x01'), capacity=None)
        with pytest.raises(ValueError):
            self.plan(relative_write(b'\x01'), capacity=(255, 255))

    def test_the_image_is_checked_before_the_budget_is_used(self):
        with refused():
            self.plan(relative_write(b'\x01') | {'target': {}})

    def test_a_capacity_that_cannot_hold_a_byte_is_refused(self):
        with pytest.raises(APDUError):
            self.plan(relative_write(b'\x01'), capacity=APDUCapacity(4, 255))


def memory_op(name='LdCtrlWriteMem', *, size=4, address=0x100, inline=None, bindings=(), **attributes):
    operation = op(name, {'Size': str(size)} | ({'Address': str(address)} if address is not None else {})
                   | {k: str(v) for k, v in attributes.items()})
    if inline is not None:
        operation['inline_data_hex'] = inline
    if bindings:
        operation['image_bindings'] = [dict(b) for b in bindings]
    return operation


def binding(offset, raw, mask=None):
    result = {'offset': offset, 'size': len(raw), 'data_hex': raw.hex()}
    if mask is not None:
        result['write_mask_hex'] = mask.hex()
    return result


def control(operation, **options):
    options.setdefault('capacity', BIG)
    return memory_control_requests(operation, **options)


class TestMemoryControlRequests:
    def test_an_inline_write_is_split_by_the_budget_of_the_service(self):
        raw = bytes(range(70))

        result = control(memory_op(size=70, inline=raw.hex()))

        assert [(r['service'], r['address'], r['count']) for r in result] == [
            ('MemoryWrite', 0x100, 63), ('MemoryWrite', 0x13F, 7)]
        assert result[0] == {'service': 'MemoryWrite', 'address': 0x100, 'count': 63, 'data_hex': raw[:63].hex(),
                             'write_mask_hex': 'ff' * 63}

    def test_a_short_path_gives_shorter_requests(self):
        result = control(memory_op(size=30, inline='00' * 30), capacity=SMALL)

        assert [r['count'] for r in result] == [12, 12, 6]

    def test_a_write_from_the_image_takes_the_bytes_and_masks_of_its_bindings(self):
        parts = (binding(0x100, b'\x01\x02', b'\x0f\xff'), binding(0x102, b'\x03\x04'))

        result = control(memory_op(bindings=parts))

        assert result == [{'service': 'MemoryWrite', 'address': 0x100, 'count': 4, 'data_hex': '01020304',
                           'write_mask_hex': '0fffffff'}]

    def test_the_bindings_are_used_in_the_order_of_their_offset(self):
        parts = (binding(0x102, b'\x03\x04'), binding(0x100, b'\x01\x02'))

        assert control(memory_op(bindings=parts))[0]['data_hex'] == '01020304'

    def test_the_prepared_attributes_replace_the_original_ones(self):
        operation = memory_op(size=8, address=0x100, inline='00' * 2)
        operation['prepared_attributes'] = {'Size': '2', 'Address': '512'}

        assert control(operation)[0]['address'] == 512

    @pytest.mark.parametrize('operation', [
        lambda: memory_op(size=4, inline='0102'),
        lambda: memory_op(size=2, inline='010203'),
    ])
    def test_inline_data_must_have_the_size_of_the_transfer(self, operation):
        with refused():
            control(operation())

    @pytest.mark.parametrize('parts', [
        lambda: (binding(0x100, b'\x01\x02\x03'),),
        lambda: (binding(0x100, b'\x01\x02\x03\x04\x05'),),
        lambda: (binding(0x100, b'\x01\x02'), binding(0x103, b'\x03\x04')),
        lambda: (binding(0x100, b'\x01\x02\x03'), binding(0x102, b'\x03\x04')),
        lambda: (binding(0x101, b'\x01\x02\x03\x04'),),
        lambda: (binding(0x100, b''), binding(0x100, b'\x01\x02\x03\x04')),
        lambda: ({'offset': 0x100, 'size': 3, 'data_hex': '0102'},),
        lambda: (),
    ])
    def test_bindings_with_gaps_overlaps_or_the_wrong_total_are_refused(self, parts):
        with refused():
            control(memory_op(bindings=parts()))

    def test_a_binding_mask_of_another_width_is_refused(self):
        part = binding(0x100, b'\x01\x02\x03\x04') | {'write_mask_hex': 'ff'}

        with refused():
            control(memory_op(bindings=(part,)))

    def test_a_comparison_reads_and_keeps_the_expected_bytes(self):
        result = control(memory_op('LdCtrlCompareMem', size=3, inline='010203'))

        assert result == [{'service': 'MemoryRead', 'address': 0x100, 'count': 3, 'data_hex': '010203',
                           'write_mask_hex': 'ffffff'}]

    def test_the_mask_of_a_comparison_combines_the_compare_mask_with_the_image_mask(self):
        part = binding(0x100, b'\x01\x02', b'\x3c\xff')

        result = control(memory_op('LdCtrlCompareMem', size=2, bindings=(part,), Mask='f0ff'))

        assert result[0]['write_mask_hex'] == '30ff'

    def test_the_compare_mask_of_another_width_is_refused(self):
        with refused():
            control(memory_op('LdCtrlCompareMem', size=2, inline='0102', Mask='ff'))

    def test_a_write_ignores_a_mask_attribute(self):
        result = control(memory_op(size=2, inline='0102', Mask='00ff'))

        assert result[0]['write_mask_hex'] == 'ffff'

    def test_a_compare_without_mask_attribute_uses_the_image_mask(self):
        part = binding(0x100, b'\x01\x02', b'\x0f\xff')

        assert control(memory_op('LdCtrlCompareMem', size=2, bindings=(part,)))[0]['write_mask_hex'] == '0fff'

    @pytest.mark.parametrize('name', ['LdCtrlWriteRelMem', 'LdCtrlLoadImageMem', 'LdCtrlWriteProp', ''])
    def test_another_operation_is_refused(self, name):
        with refused():
            control(memory_op(name, size=1, inline='00'))

    def test_an_empty_transfer_is_refused_even_with_empty_data(self):
        with refused() as caught:
            control(memory_op(size=0, inline=''))

        assert caught.value.args[0].source == EMPTY_TRANSFER

    def test_a_size_over_64_kib_is_refused_before_the_address_space_is_checked(self):
        operation = memory_op(size=MAX + 1, address=0, inline='00' * (MAX + 1), AddressSpace='User')

        with refused() as caught:
            control(operation)

        assert caught.value.args[0].source == VALUE_RANGE

    @pytest.mark.parametrize('attributes', ['Size=0', 'Size=65537', 'Size=x', 'Size=-1'])
    def test_the_size_must_be_between_one_and_64_kib(self, attributes):
        operation = memory_op(inline='00') | {'attributes': attrs(attributes) | {'Address': '0'}}

        with refused():
            control(operation)

    def test_a_size_of_64_kib_is_valid_in_the_user_address_space(self):
        operation = memory_op(size=MAX, address=0, inline='00' * MAX, AddressSpace='User')

        assert sum(r['count'] for r in control(operation, capacity=BIG)) == MAX

    def test_the_address_is_required_and_a_number(self):
        with refused():
            control(memory_op(size=1, address=None, inline='00'))
        with refused():
            control(memory_op(size=1, address='x', inline='00'))

    def test_a_missing_size_is_refused(self):
        with refused():
            control({'operation': 'LdCtrlWriteMem', 'attributes': {'Address': '1'}, 'inline_data_hex': '00'})

    @pytest.mark.parametrize('capacity', [None, (255, 255), 16])
    def test_the_capacity_must_be_an_explicit_apdu_capacity(self, capacity):
        with pytest.raises(ValueError):
            control(memory_op(size=1, inline='00'), capacity=capacity)


class TestMemoryAddressSpaces:
    def test_standard_memory_is_the_default_and_ends_at_64_kib(self):
        last = control(memory_op(size=1, address=0xFFFF, inline='00'))

        assert last[0]['service'] == 'MemoryWrite'
        with refused():
            control(memory_op(size=2, address=0xFFFF, inline='0000'))

    def test_standard_memory_accepts_a_block_that_ends_exactly_at_64_kib(self):
        assert control(memory_op(size=16, address=0xFFF0, inline='00' * 16))

    def test_the_standard_space_can_be_named(self):
        assert control(memory_op(size=1, inline='00', AddressSpace='Standard'))[0]['service'] == 'MemoryWrite'

    def test_the_user_space_uses_user_memory_services_with_their_budget(self):
        result = control(memory_op(size=40, address=0x10000, inline='00' * 40, AddressSpace='User'))

        assert [(r['service'], r['count']) for r in result] == [
            ('UserMemoryWrite', 15), ('UserMemoryWrite', 15), ('UserMemoryWrite', 10)]

    def test_the_user_space_ends_at_one_mebibyte(self):
        ok = control(memory_op(size=16, address=(1 << 20) - 16, inline='00' * 16, AddressSpace='User'))

        assert ok[-1]['address'] + ok[-1]['count'] == 1 << 20
        with refused():
            control(memory_op(size=17, address=(1 << 20) - 16, inline='00' * 17, AddressSpace='User'))

    def test_a_user_comparison_reads_user_memory(self):
        result = control(memory_op('LdCtrlCompareMem', size=1, inline='00', AddressSpace='User'))

        assert result[0]['service'] == 'UserMemoryRead'

    @pytest.mark.parametrize('space', ['LcFilter', 'SystemProperty', 'standard', ''])
    def test_every_other_address_space_is_refused(self, space):
        with refused():
            control(memory_op(size=1, inline='00', AddressSpace=space))


class TestRelativeMemoryControls:
    """Only a comparison can be relative: a relative write is no memory control."""

    def relative(self, name='LdCtrlCompareRelMem', *, size=4, offset=0, inline=None, **attributes):
        operation = op(name, {'Size': str(size), 'Offset': str(offset)} | {k: str(v) for k, v in attributes.items()})
        operation['inline_data_hex'] = inline if inline is not None else '00' * size
        return operation

    def test_a_relative_comparison_is_addressed_from_the_reference_and_its_offset(self):
        result = control(self.relative(size=2, offset=0x10, inline='0102'), reference=REFERENCE, allocated_size=0x20)

        assert result == [{'service': 'MemoryRead', 'address': 0x1010, 'count': 2, 'data_hex': '0102',
                           'write_mask_hex': 'ffff'}]

    def test_a_relative_operation_without_offset_starts_at_the_reference(self):
        operation = self.relative(size=2)
        del operation['attributes']['Offset']

        result = control(operation, reference=REFERENCE, allocated_size=2)

        assert result[0]['address'] == 0x1000

    def test_a_relative_block_switches_to_user_memory_above_64_kib(self):
        reference = (0xFFF0).to_bytes(4, 'big')

        result = control(self.relative(size=40), reference=reference, allocated_size=40)

        assert [(r['service'], r['address'], r['count']) for r in result] == [
            ('MemoryRead', 0xFFF0, 16), ('UserMemoryRead', 0x10000, 15), ('UserMemoryRead', 0x1000F, 9)]

    def test_the_last_byte_below_64_kib_is_still_standard_memory(self):
        reference = (0xFFFF).to_bytes(4, 'big')

        result = control(self.relative(size=2), reference=reference, allocated_size=2)

        assert [(r['service'], r['address']) for r in result] == [('MemoryRead', 0xFFFF), ('UserMemoryRead', 0x10000)]

    def test_a_block_that_starts_above_64_kib_is_user_memory_from_its_first_request(self):
        reference = (0x10000).to_bytes(4, 'big')

        result = control(self.relative(size=2), reference=reference, allocated_size=2)

        assert [r['service'] for r in result] == ['UserMemoryRead']

    @pytest.mark.parametrize('reference', [lambda: None, lambda: bytearray(4), lambda: b'\x00\x00\x10',
                                           lambda: (0).to_bytes(4, 'big'), lambda: (1 << 20).to_bytes(4, 'big'),
                                           lambda: '0000'])
    def test_a_relative_operation_needs_a_valid_reference(self, reference):
        with refused() as caught:
            control(self.relative(size=2), reference=reference(), allocated_size=2)

        assert caught.value.args[0].source == REFERENCE_REFUSED

    def test_a_reference_at_or_above_one_mebibyte_is_refused_as_a_reference(self):
        with refused() as caught:
            control(self.relative(size=1), reference=((1 << 21) - 1).to_bytes(4, 'big'), allocated_size=1)

        assert caught.value.args[0].source == REFERENCE_REFUSED

    def test_the_allocation_may_have_64_kib(self):
        assert control(self.relative(size=4), reference=REFERENCE, allocated_size=MAX)

    def test_the_lowest_and_highest_reference_are_valid(self):
        assert control(self.relative(size=1), reference=(1).to_bytes(4, 'big'), allocated_size=1)
        assert control(self.relative(size=1), reference=((1 << 20) - 1).to_bytes(4, 'big'), allocated_size=1)

    @pytest.mark.parametrize('allocated', [None, 0, -1, MAX + 1, '4', 4.0, True, 3])
    def test_the_allocation_must_be_an_integer_that_holds_the_transfer(self, allocated):
        with refused():
            control(self.relative(size=4), reference=REFERENCE, allocated_size=allocated)

    def test_the_transfer_may_fill_the_allocation_exactly(self):
        assert control(self.relative(size=4, offset=4), reference=REFERENCE, allocated_size=8)
        with refused():
            control(self.relative(size=4, offset=5), reference=REFERENCE, allocated_size=8)

    def test_the_allocation_must_end_below_one_mebibyte(self):
        reference = ((1 << 20) - 8).to_bytes(4, 'big')

        assert control(self.relative(size=8), reference=reference, allocated_size=8)
        with refused():
            control(self.relative(size=8), reference=(((1 << 20) - 8) + 1).to_bytes(4, 'big'), allocated_size=8)

    def test_a_relative_operation_ignores_the_address_space_attribute(self):
        result = control(self.relative(size=1, AddressSpace='LcFilter'), reference=REFERENCE, allocated_size=1)

        assert result[0]['service'] == 'MemoryRead'

    def test_an_absolute_operation_does_not_need_a_reference(self):
        assert control(memory_op(size=1, inline='00'), reference=None, allocated_size=None)

    def test_the_allocation_of_an_absolute_operation_is_not_checked(self):
        assert control(memory_op(size=1, inline='00'), reference=b'x', allocated_size=0)
