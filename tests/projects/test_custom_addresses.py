"""Explicit local address choices: the digest of a project state, address and datapoint checks, reservation warnings."""
import hashlib

import pytest

from configuration.conftest import refused, translated
from downloads.ids import safe_id
from knxplain.devices import datapoint_catalog
from knxplain.projects.custom_addresses import (
    checked_address, checked_dpt, confirmations_complete, digest, reservation_warning)


@pytest.fixture(autouse=True)
def fresh_datapoint_catalog():
    """`checked_dpt` reads the catalog through three `lru_cache` functions. A mutant must not see a filled cache."""
    for function in (datapoint_catalog.datapoint_catalog, datapoint_catalog._by_id,
                     datapoint_catalog._entries_with_codec_support):
        function.cache_clear()


def source_of(call, *args):
    """The English source of the translated text with which `call` refuses its input."""
    with refused() as caught:
        call(*args)
    return caught.value.args[0].source


def unit(identifier='u1', *, scope='area', trade=1, base=10, size=10, area='a1', origin='template', name='Licht'):
    return {'id': identifier, 'name': name, 'origin': origin, 'area_id': area, 'scope': scope, 'trade': trade,
            'base': base, 'size': size}


def planned(*units, middle=2):
    return {'function_units': {u['id']: u for u in units}, 'addressing': {'areas': {'a1': {'middle': middle}}}}


class TestDigest:
    def test_the_digest_is_the_sha256_of_the_compact_sorted_json(self):
        expected = hashlib.sha256('{"a":"ü","b":[1,2]}'.encode()).hexdigest()

        assert digest({'b': [1, 2], 'a': 'ü'}) == expected

    def test_the_order_of_the_keys_does_not_change_the_digest(self):
        assert digest({'x': 1, 'y': {'p': 1, 'q': 2}}) == digest({'y': {'q': 2, 'p': 1}, 'x': 1})

    def test_another_value_gives_another_digest(self):
        assert digest({'x': 1}) != digest({'x': 2})


class TestCheckedAddress:
    @pytest.mark.parametrize('address', ['1/0/20', '0/0/1', '31/7/255', '0/7/0', '0/0/10', '10/1/100'], ids=safe_id)
    def test_a_three_level_address_inside_the_range_is_returned_unchanged(self, address):
        assert checked_address(address) == address

    @pytest.mark.parametrize('address', ['1/20', '1/0/20/1', 'a/b/c', '01/0/1', '1/00/1', '1/0/01', '-1/0/1', '1/0/ 1',
                                         '', 120, None], ids=safe_id)
    def test_a_text_that_is_no_three_level_address_is_refused(self, address):
        with refused():
            checked_address(address)

    @pytest.mark.parametrize('address', ['32/0/0', '0/8/1', '0/0/256', '0/0/0', '99/99/999'], ids=safe_id)
    def test_an_address_outside_the_range_or_the_zero_address_is_refused(self, address):
        with refused():
            checked_address(address)

    def test_the_format_check_and_the_range_check_answer_with_different_texts(self):
        format_text = source_of(checked_address, '1/20')
        assert {source_of(checked_address, a) for a in ('x/y/z', 5, '01/0/1')} == {format_text}
        range_text = source_of(checked_address, '32/0/1')
        assert {source_of(checked_address, a) for a in ('0/8/1', '0/0/256', '0/0/0')} == {range_text}
        assert format_text != range_text


class TestCheckedDpt:
    @pytest.mark.parametrize('value, canonical', [('9.001', '9.001'), ('9.1', '9.001'), (' 1.001 ', '1.001'),
                                                  ('5.010', '5.010'), ('14.056', '14.056')], ids=safe_id)
    def test_a_known_type_is_returned_in_its_canonical_form(self, value, canonical):
        assert checked_dpt(value) == canonical

    @pytest.mark.parametrize('value', ['9', 'abc', '', '1.', '.001', '99999.99999', '70000.1', 9.001, None],
                             ids=safe_id)
    def test_an_unknown_or_incomplete_type_is_refused(self, value):
        with refused():
            checked_dpt(value)


class TestReservationWarning:
    @pytest.mark.parametrize('address, hit', [
        ('1/2/9', False), ('1/2/10', True), ('1/2/11', True), ('1/2/19', True), ('1/2/20', False),
        ('1/3/10', False), ('2/2/10', False)], ids=safe_id)
    def test_an_address_warns_only_inside_the_block_of_a_function(self, address, hit):
        warning = reservation_warning(planned(unit()), address)

        assert (warning is not None and warning['owner_id'] == 'u1') is hit

    def test_the_warning_names_the_owner_the_block_and_the_checked_address(self):
        warning = reservation_warning(planned(unit(base=10, size=10, name='Licht EG')), '1/2/12')

        assert {k: v for k, v in warning.items() if k not in ('id', 'message')} == {
            'address': '1/2/12', 'owner_id': 'u1', 'owner_name': 'Licht EG', 'start': '1/2/10', 'end': '1/2/19'}
        assert translated(warning['message'])
        assert warning['message'].values == {'address': '1/2/12', 'start': '1/2/10', 'end': '1/2/19',
                                             'name': 'Licht EG'}

    def test_the_id_is_the_digest_of_the_record_without_id_and_message(self):
        warning = reservation_warning(planned(unit()), '1/2/12')
        record = {k: v for k, v in warning.items() if k not in ('id', 'message')}

        assert warning['id'] == digest(record)
        assert warning['id'] != reservation_warning(planned(unit()), '1/2/13')['id']

    def test_the_slot_of_an_area_function_is_the_middle_group_of_its_area(self):
        project = planned(unit(), middle=5)

        assert reservation_warning(project, '1/5/10') is not None
        assert reservation_warning(project, '1/2/10') is None

    def test_a_central_function_reserves_the_seventh_middle_group_and_needs_no_area(self):
        project = planned(unit('c1', scope='central', trade=3, base=0, size=5, area=None))

        warning = reservation_warning(project, '3/7/4')

        assert warning['owner_id'] == 'c1' and warning['start'] == '3/7/0' and warning['end'] == '3/7/4'
        assert reservation_warning(project, '3/7/20') is None
        assert reservation_warning(project, '3/2/4')['owner_id'] == 'central:3/2'

    def test_the_first_function_with_a_block_around_the_address_is_the_owner(self):
        project = planned(unit('u1', base=0, size=5), unit('u2', base=10, size=5), unit('u3', base=10, size=5))

        assert reservation_warning(project, '1/2/12')['owner_id'] == 'u2'

    def test_an_adopted_function_reserves_nothing(self):
        project = planned(unit('u1', base=10, size=10, origin='adopted'), unit('u2', base=30, size=5))

        assert reservation_warning(project, '1/2/12') is None
        assert reservation_warning(project, '1/2/31')['owner_id'] == 'u2'

    def test_an_address_outside_every_block_keeps_the_central_block_of_its_middle_group(self):
        warning = reservation_warning(planned(unit()), '4/3/9')

        assert warning['owner_id'] == 'central:4/3' and warning['start'] == '4/3/0' and warning['end'] == '4/3/9'
        assert translated(warning['owner_name'])
        assert reservation_warning(planned(unit()), '4/3/10') is None

    def test_a_project_without_functions_or_addressing_has_only_the_central_block(self):
        assert reservation_warning({}, '1/1/0')['owner_id'] == 'central:1/1'
        assert reservation_warning({}, '1/1/10') is None

    @pytest.mark.parametrize('empty_addressing', [False, True], ids=['without-addressing', 'without-areas'])
    def test_a_central_function_needs_neither_addressing_nor_areas_in_the_project(self, empty_addressing):
        project = planned(unit('c1', scope='central', trade=3, base=0, size=5, area=None))
        project.pop('addressing')
        if empty_addressing:
            project['addressing'] = {}

        assert reservation_warning(project, '3/7/1')['owner_id'] == 'c1'

    def test_a_function_block_wins_over_the_central_block(self):
        warning = reservation_warning(planned(unit(base=0, size=20)), '1/2/5')

        assert warning['owner_id'] == 'u1' and warning['end'] == '1/2/19'

    def test_an_invalid_address_is_refused(self):
        with refused():
            reservation_warning(planned(unit()), '1/2')


class TestConfirmationsComplete:
    def test_no_warning_needs_no_confirmation(self):
        assert confirmations_complete([], []) is True

    def test_every_warning_must_be_confirmed(self):
        warnings = [{'id': 'a'}, {'id': 'b'}]

        assert confirmations_complete(warnings, ['a', 'b']) is True
        assert confirmations_complete(warnings, ['a']) is False
        assert confirmations_complete(warnings, []) is False

    def test_a_confirmation_for_another_warning_does_no_harm(self):
        assert confirmations_complete([{'id': 'a'}], ['x', 'a']) is True
        assert confirmations_complete([{'id': 'a'}], ['x']) is False
