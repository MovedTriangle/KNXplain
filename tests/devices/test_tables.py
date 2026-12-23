"""Decoded device tables and their comparison with the project."""
import dataclasses

import pytest

from knxplain.devices.tables import (DeviceTables, TableDiff, _links, _words, compare_tables, expected_tables,
                                     format_group_address, format_individual_address)

OWN = '1.1.5'


def device_raw(*objects, own=OWN):
    """A project with one device; an object is (number, group address links)."""
    ids = [f'dev/O-{n}' for n, _ in objects]
    return {'devices': {'dev': {'individual_address': own, 'communication_object_ids': ids}},
            'communication_objects': {f'dev/O-{n}': {'number': n, 'group_address_links': list(links)}
                                      for n, links in objects}}


class TestAddressFormat:
    @pytest.mark.parametrize('raw, text', [
        (0x0000, '0/0/0'), (0x0801, '1/0/1'), (0x0A05, '1/2/5'), (0x07FF, '0/7/255'), (0xFFFF, '31/7/255'),
        (0x0100, '0/1/0'), (0x8000, '16/0/0'), (0x1234, '2/2/52'),
    ])
    def test_a_group_address_is_main_middle_and_sub(self, raw, text):
        assert format_group_address(raw) == text

    @pytest.mark.parametrize('raw, text', [
        (0x0000, '0.0.0'), (0x1105, '1.1.5'), (0xFFFF, '15.15.255'), (0x0100, '0.1.0'), (0x1000, '1.0.0'),
        (0x0F00, '0.15.0'), (0x12FE, '1.2.254'),
    ])
    def test_an_individual_address_is_area_line_and_device(self, raw, text):
        assert format_individual_address(raw) == text


class TestWords:
    @pytest.mark.parametrize('data, words', [
        (b'', []), (b'\x01', []), (b'\x01\x02', [0x0102]), (b'\x01\x02\x03', [0x0102]),
        (b'\x01\x02\x03\x04', [0x0102, 0x0304]), (b'\x00\x01\xff\xff\x80\x00', [1, 0xFFFF, 0x8000]),
    ], ids=['empty', 'one_byte', 'one_word', 'odd_tail_ignored', 'two_words', 'three_words'])
    def test_words_are_big_endian_and_a_tail_byte_is_dropped(self, data, words):
        assert _words(data) == words


class TestLinks:
    ADDRESSES = ['1/0/1', '1/0/2', '1/0/3']

    def test_the_index_is_one_based(self):
        assert _links(self.ADDRESSES, [(1, 7), (3, 9)]) == frozenset({(7, '1/0/1'), (9, '1/0/3')})

    @pytest.mark.parametrize('index', [0, 4, 255])
    def test_a_pair_outside_the_address_list_is_left_out(self, index):
        assert _links(self.ADDRESSES, [(index, 7)]) == frozenset()

    def test_the_last_address_can_be_linked(self):
        assert _links(self.ADDRESSES, [(3, 1)]) == frozenset({(1, '1/0/3')})

    def test_without_addresses_nothing_is_linked(self):
        assert _links([], [(1, 1)]) == frozenset()

    def test_the_result_is_a_set_of_object_and_address(self):
        assert _links(self.ADDRESSES, [(1, 7), (1, 7)]) == frozenset({(7, '1/0/1')})


class TestExpectedTables:
    def test_the_links_of_all_objects_of_the_device_are_collected(self):
        tables = expected_tables(device_raw((1, ['1/0/2']), (2, ['1/0/1', '1/0/2'])), 'dev')
        assert tables.links == frozenset({(1, '1/0/2'), (2, '1/0/1'), (2, '1/0/2')})

    def test_the_addresses_are_sorted_and_without_duplicates(self):
        tables = expected_tables(device_raw((1, ['2/0/1', '1/0/9']), (2, ['1/0/9'])), 'dev')
        assert tables.group_addresses == ('1/0/9', '2/0/1')

    def test_the_own_address_is_the_individual_address_of_the_device(self):
        assert expected_tables(device_raw((1, ['1/0/1'])), 'dev').own_address == OWN

    def test_a_device_without_links_expects_empty_tables(self):
        tables = expected_tables(device_raw((1, [])), 'dev')
        assert (tables.group_addresses, tables.links) == ((), frozenset())

    def test_a_device_without_objects_expects_empty_tables(self):
        tables = expected_tables(device_raw(), 'dev')
        assert (tables.group_addresses, tables.links) == ((), frozenset())

    def test_only_the_objects_of_the_named_device_count(self):
        raw = device_raw((1, ['1/0/1']))
        raw['devices']['other'] = {'individual_address': '1.1.6', 'communication_object_ids': ['other/O-9']}
        raw['communication_objects']['other/O-9'] = {'number': 9, 'group_address_links': ['3/0/0']}
        assert expected_tables(raw, 'dev').links == frozenset({(1, '1/0/1')})
        assert expected_tables(raw, 'other').own_address == '1.1.6'


class TestCompareTables:
    @staticmethod
    def tables(*links):
        return DeviceTables(OWN, (), frozenset(links))

    def test_equal_tables_match(self):
        diff = compare_tables(self.tables((1, '1/0/1')), self.tables((1, '1/0/1')))
        assert diff == TableDiff((), ()) and diff.matches

    def test_a_link_only_in_the_project_is_missing_in_the_device(self):
        diff = compare_tables(self.tables((1, '1/0/1')), self.tables((1, '1/0/1'), (2, '1/0/2')))
        assert diff.missing_in_device == ((2, '1/0/2'),) and diff.extra_in_device == () and not diff.matches

    def test_a_link_only_in_the_device_is_extra(self):
        diff = compare_tables(self.tables((1, '1/0/1'), (3, '1/0/3')), self.tables((1, '1/0/1')))
        assert diff.extra_in_device == ((3, '1/0/3'),) and diff.missing_in_device == () and not diff.matches

    def test_both_sides_are_listed_sorted(self):
        diff = compare_tables(self.tables((9, '1/0/9'), (3, '1/0/3'), (5, '1/0/5')),
                              self.tables((8, '1/0/8'), (2, '1/0/2'), (5, '1/0/5')))
        assert diff.missing_in_device == ((2, '1/0/2'), (8, '1/0/8'))
        assert diff.extra_in_device == ((3, '1/0/3'), (9, '1/0/9'))

    def test_the_same_object_on_another_address_differs(self):
        diff = compare_tables(self.tables((1, '1/0/2')), self.tables((1, '1/0/1')))
        assert diff.missing_in_device == ((1, '1/0/1'),) and diff.extra_in_device == ((1, '1/0/2'),)

    def test_the_addresses_and_the_own_address_do_not_count(self):
        actual = DeviceTables('9.9.9', ('1/0/1',), frozenset({(1, '1/0/1')}))
        assert compare_tables(actual, self.tables((1, '1/0/1'))).matches


class TestValueObjects:
    def test_the_tables_cannot_be_changed(self):
        tables = DeviceTables(OWN, (), frozenset())
        with pytest.raises(dataclasses.FrozenInstanceError):
            tables.own_address = '2.2.2'

    def test_the_diff_cannot_be_changed(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            TableDiff((), ()).missing_in_device = ((1, 'x'),)

    @pytest.mark.parametrize('missing, extra, matches', [
        ((), (), True), (((1, 'a'),), (), False), ((), ((1, 'a'),), False), (((1, 'a'),), ((2, 'b'),), False),
    ], ids=['none', 'missing', 'extra', 'both'])
    def test_a_diff_matches_only_without_differences(self, missing, extra, matches):
        assert TableDiff(missing, extra).matches is matches
