"""Captured memory bytes of a snapshot by address and size, for the comparison before and after a job."""
import pytest

from configuration.conftest import refused
from knxplain.configuration.captured_regions import memory_regions

MARKED_APP = 'M-0008_A-20CD-11-777D-O000A'  # downloads.markers: 0x4BAD, 2 bytes, written 0101, read back 0001


def segment(address, data, **extra):
    return {'address': address, 'size': len(data) // 2, 'data_hex': data, **extra}


class TestMemoryRegions:
    def test_segments_of_the_named_kinds_are_sorted_by_address(self):
        source = {'segments': [segment(0x200, 'bb')], 'table_segments': [segment(0x100, 'aa')],
                  'other': [segment(0x50, 'cc')]}

        assert memory_regions(source, ('segments', 'table_segments')) == [(0x100, 1, 'aa'), (0x200, 1, 'bb')]

    def test_the_same_region_twice_with_the_same_bytes_appears_once(self):
        source = {'segments': [segment(0x100, 'aa')], 'table_segments': [segment(0x100, 'aa')]}

        assert memory_regions(source, ('segments', 'table_segments')) == [(0x100, 1, 'aa')]

    def test_contradicting_bytes_for_one_region_are_refused(self):
        source = {'segments': [segment(0x100, 'aa')], 'table_segments': [segment(0x100, 'ab')]}

        with refused():
            memory_regions(source, ('segments', 'table_segments'))

    def test_regions_of_another_size_are_separate(self):
        source = {'segments': [segment(0x100, 'aa'), segment(0x100, 'aabb')]}

        assert memory_regions(source, ('segments',)) == [(0x100, 1, 'aa'), (0x100, 2, 'aabb')]

    def test_skipped_segments_are_left_out(self):
        source = {'segments': [segment(0x100, 'aa', id='checked'), segment(0x200, 'bb', id='open')]}

        result = memory_regions(source, ('segments',), lambda s: s['id'] == 'checked')

        assert result == [(0x200, 1, 'bb')]

    def test_supplemental_segments_only_fill_regions_that_no_kind_holds(self):
        source = {'segments': [segment(0x100, 'aa')],
                  'supplemental_segments': [segment(0x100, 'ff'), segment(0x300, 'cc')]}

        assert memory_regions(source, ('segments',)) == [(0x100, 1, 'aa'), (0x300, 1, 'cc')]

    def test_missing_kinds_give_no_regions(self):
        assert memory_regions({}, ('segments',)) == []


class TestDownloadMarkers:
    @pytest.mark.parametrize('data', ['0101', '0001'])
    def test_a_proven_marker_compares_as_its_reset_value(self, data):
        source = {'application': MARKED_APP, 'segments': [segment(0x4BAD, data)]}

        assert memory_regions(source, ('segments',)) == [(0x4BAD, 2, '0001')]

    def test_any_other_marker_value_stays_and_differs(self):
        source = {'application': MARKED_APP, 'segments': [segment(0x4BAD, '0202')]}

        assert memory_regions(source, ('segments',)) == [(0x4BAD, 2, '0202')]

    @pytest.mark.parametrize(('application', 'address', 'data'), [('M-0083_A-0001-10-0000', 0x4BAD, '0101'),
                                                                  (MARKED_APP, 0x4BAE, '0101'),
                                                                  (MARKED_APP, 0x4BAD, '010100')])
    def test_other_applications_addresses_or_sizes_keep_their_bytes(self, application, address, data):
        source = {'application': application, 'segments': [segment(address, data)]}

        assert memory_regions(source, ('segments',))[0][2] == data
