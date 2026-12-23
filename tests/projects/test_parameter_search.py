"""Parameter search of the board "Geräteparameter": hits, filters, the groups of the tree and the rows of a device."""
import hashlib
from xml.etree import ElementTree

import pytest

from configuration.conftest import refused
from configuration.service_fixtures import product_xml
from downloads.ids import safe_id
from knxplain.i18n import t
from knxplain.products.application import Application
from knxplain.products.parameters import describe_parameters
from knxplain.projects.parameter_search import (
    MAX_GROUP_PARTS, MAX_HITS, MAX_PART, MAX_QUERY, DeviceRows, changed, checked_group, checked_query,
    device_parameter_search, device_rows, row_label, row_labels, row_path, search_parameters, shown_value)
from projects.parameter_data import FakeConfiguration, FakeStore, make_row, product_file

MODE, DELAY, OPTION = 'M-0083_A-00B0-32-0B5E_R-1', 'M-0083_A-00B0-32-0B5E_R-2', 'M-0083_A-00B0-32-0B5E_R-3'
SHA = hashlib.sha256(b'synthetic product file').hexdigest()


def hit_ids(answer):
    return [hit['id'] for hit in answer['hits']]


def search(rows, query='', only_changed=False, only_relevant=False, group=()):
    return search_parameters(rows, query, only_changed, only_relevant, group)


class TestRowPath:
    @pytest.mark.parametrize('ids', [('c1',), ('c1', 'b2'), ('x', 'y', 'z')], ids=safe_id)
    def test_the_path_is_the_list_of_group_ids(self, ids):
        assert row_path({'group_ids': list(ids)}) == list(ids)

    @pytest.mark.parametrize('make', [
        lambda: None, lambda: [], lambda: [''], lambda: ['c1', ''], lambda: ['c1', 5], lambda: ('c1',),
        lambda: 'c1', lambda: 5],
        ids=['none', 'empty', 'blank', 'blank-step', 'number-step', 'tuple', 'text', 'number'])
    def test_a_row_without_usable_group_ids_is_in_the_general_group(self, make):
        assert row_path({'group_ids': make()}) == ['general']

    def test_a_row_without_group_ids_is_in_the_general_group(self):
        assert row_path({}) == ['general']

    def test_the_path_is_a_copy(self):
        ids = ['c1']

        row_path({'group_ids': ids}).append('x')

        assert ids == ['c1']


class TestRowLabels:
    def test_the_labels_are_the_texts_of_the_steps(self):
        assert row_labels({'group_ids': ['c1', 'b1'], 'group_labels': ['Channel', 'Block']}) == ['Channel', 'Block']

    @pytest.mark.parametrize('make', [
        lambda: ['A'], lambda: ['A', 'B', 'C'], lambda: None, lambda: [], lambda: ['A', ''], lambda: 'AB',
        lambda: ('A', 'B')], ids=['short', 'long', 'none', 'empty', 'blank-step', 'text', 'tuple'])
    def test_labels_that_do_not_fit_the_ids_are_replaced_by_the_general_text(self, make):
        assert row_labels({'group_ids': ['c1', 'b1'], 'group_labels': make()}) == [t('General')] * 2

    def test_a_row_without_a_group_has_one_general_label(self):
        assert row_labels({}) == [t('General')]
        assert row_labels({'group_labels': ['Anything']}) == ['Anything']

    def test_the_general_label_is_translated(self):
        with refused_language():
            assert row_labels({})[0].source == 'General'


def refused_language():
    from knxplain.i18n import using_language
    return using_language('de')


class TestRowLabel:
    @pytest.mark.parametrize('row, label', [
        ((('text', 'Delay'),), 'Delay'),
        ((('text', 'Delay: {{0}}'),), 'Delay'),
        ((('text', ' {{ChNo}}: Delay  time :'),), 'Delay time'),
        ((('text', '  Dimming   speed '),), 'Dimming speed'),
        ((('text', ''), ('name', 'DelayName')), 'DelayName'),
        ((('text', '{{0}}'), ('name', 'DelayName'), ('id', 'r1')), 'DelayName'),
        ((('name', ': Delay {{x}}:'),), 'Delay'),
        ((('text', None), ('name', None), ('id', 'r1')), 'r1'),
        ((('text', 5), ('name', 7), ('id', 'r2')), 'r2'),
        ((('text', '{{0}}'), ('name', ''), ('id', 'r3')), 'r3'),
        ((('text', 'Relais X'),), 'Relais X'),
        ((('text', ' : Max: '),), 'Max'),
    ], ids=safe_id)
    def test_the_label_is_the_text_else_the_name_else_the_id(self, row, label):
        assert row_label(dict(row)) == label

    def test_a_row_without_anything_has_the_unnamed_text(self):
        assert row_label({}) == t('Unnamed parameter') and row_label({'id': ''}) == t('Unnamed parameter')

    def test_a_row_with_a_text_that_is_no_string_falls_back_to_the_name(self):
        assert row_label({'text': ['x'], 'name': 'N'}) == 'N'

    def test_the_text_between_two_placeholders_stays(self):
        assert row_label({'text': '{{a}}Mid{{b}}'}) == 'Mid'

    def test_a_placeholder_does_not_swallow_a_following_one(self):
        assert row_label({'text': '{{a}} and {{b}} end'}) == 'and  end'.replace('  ', ' ')


class TestShownValue:
    def enum(self):
        return {'kind': 'enum', 'options': [{'value': '0', 'text': 'off'}, {'value': '1', 'text': 'on'}]}

    def test_no_value_is_shown_as_an_empty_text(self):
        assert shown_value(self.enum(), None) == ''

    def test_an_enumeration_shows_the_text_of_the_matching_option(self):
        assert shown_value(self.enum(), '1') == 'on' and shown_value(self.enum(), '0') == 'off'

    def test_a_value_without_an_option_is_shown_as_it_is(self):
        assert shown_value(self.enum(), '7') == '7'

    def test_other_kinds_show_the_raw_value_even_with_options(self):
        row = {**self.enum(), 'kind': 'integer'}

        assert shown_value(row, '1') == '1'

    def test_the_value_is_converted_to_text(self):
        assert shown_value({'kind': 'integer'}, 5) == '5' and shown_value({}, 0) == '0'

    @pytest.mark.parametrize('options', [None, 'on', 5, 'value'], ids=safe_id)
    def test_options_that_are_no_list_are_ignored(self, options):
        assert shown_value({'kind': 'enum', 'options': options}, '1') == '1'

    def test_a_single_option_that_is_no_list_is_ignored(self):
        assert shown_value({'kind': 'enum', 'options': {'value': '1', 'text': 'on'}}, '1') == '1'

    def test_an_option_that_is_no_dictionary_or_has_no_text_is_skipped(self):
        row = {'kind': 'enum', 'options': ['x', {'value': '1'}, {'value': '1', 'text': 5},
                                           {'value': '1', 'text': 'on'}]}

        assert shown_value(row, '1') == 'on'
        assert shown_value({'kind': 'enum', 'options': [{'value': '1', 'text': 5}]}, '1') == '1'

    def test_the_value_must_equal_the_option_value_exactly(self):
        assert shown_value(self.enum(), 1) == '1'

    def test_an_empty_option_text_is_shown(self):
        assert shown_value({'kind': 'enum', 'options': [{'value': '1', 'text': ''}]}, '1') == ''


class TestChanged:
    @pytest.mark.parametrize('default, value, expected', [
        ('0', '1', True), ('0', '0', False), (0, '0', False), ('5', 5, False), ('5', 6, True), (None, '1', False),
        ('1', None, False), (None, None, False), ('', 'x', True), ('x', '', True)], ids=safe_id)
    def test_a_value_is_changed_when_default_and_value_are_known_and_differ_as_text(self, default, value, expected):
        assert changed({'default': default, 'value': value}) is expected

    def test_a_row_without_the_fields_is_not_changed(self):
        assert changed({}) is False


class TestHitValues:
    def hit(self, **more):
        fields = {'kind': 'enum', 'default': '0', 'value': '1', 'text': 'Mode', **more}
        return search([make_row('p1', **fields)])['hits'][0]

    def test_a_hit_has_the_fields_of_the_view(self):
        hit = self.hit()

        assert hit == {'id': 'p1', 'path': ['Channel A'], 'path_ids': ['c1'], 'label': 'Mode', 'std': 'off',
                       'value': 'on', 'changed': True, 'source': 'standard', 'visible': True, 'local': False,
                       'edit': {'kind': 'enum', 'raw': '1', 'options': [{'value': '0', 'text': 'off'},
                                                                       {'value': '1', 'text': 'on'}]},
                       'default_raw': '0'}

    def test_the_id_of_a_row_without_one_is_empty(self):
        row = make_row('p1')
        del row['id']

        assert search([row])['hits'][0]['id'] == ''

    def test_the_default_is_given_raw_only_when_it_is_a_text(self):
        assert self.hit(default=None)['default_raw'] is None and self.hit(default=5)['default_raw'] is None
        assert self.hit(default='')['default_raw'] == ''

    @pytest.mark.parametrize('field, value', [('visible', 'yes'), ('visible', 1), ('visible', None)], ids=safe_id)
    def test_visible_and_local_are_true_only_for_the_value_true(self, field, value):
        assert self.hit(**{field: value})[field] is False
        assert self.hit(local=1)['local'] is False and self.hit(local=True)['local'] is True

    def test_a_row_without_visible_and_local_is_neither(self):
        row = make_row('p1')
        del row['visible'], row['local']

        hit = search([row])['hits'][0]

        assert hit['visible'] is False and hit['local'] is False

    @pytest.mark.parametrize('more, source', [
        ((('proposed', True), ('value_source', 'device')), 'entwurf'),
        ((('value_source', 'device'),), 'gerät'),
        ((('value_source', 'derived'),), 'abgeleitet'),
        ((('value_source', 'manufacturer_default'),), 'standard'),
        ((('value_source', 'no_device_effect'),), 'ohne_wirkung'),
        ((('value_source', 'inactive'),), 'inaktiv'),
        ((('value_source', 'unknown'), ('device_value', '1')), 'gerät'),
        ((('value_source', 'unknown'), ('device_value', None)), 'standard'),
        ((('device_value', '1'),), 'gerät'),
        ((('device_value', None),), 'standard'),
        ((('device_value', ''),), 'gerät'),
        ((('proposed', 1),), 'entwurf'), ((('proposed', 0), ('device_value', '1')), 'gerät')], ids=safe_id)
    def test_the_source_of_a_value(self, more, source):
        assert self.hit(**dict(more))['source'] == source

    def test_the_standard_of_an_enumeration_is_its_option_text(self):
        hit = self.hit(default='1')

        assert hit['std'] == 'on' and hit['changed'] is False

    def test_the_label_is_cleaned_of_placeholders(self):
        assert search([make_row('p1', text='Time {{0}}:')])['hits'][0]['label'] == 'Time'


class TestEditField:
    def edit(self, **more):
        return search([make_row('p1', **more)])['hits'][0]['edit']

    def test_an_integer_row_shows_kind_raw_value_and_range(self):
        assert self.edit(kind='integer', value='7', min='0', max='9') == {'kind': 'integer', 'raw': '7', 'min': '0',
                                                                          'max': '9'}

    def test_a_row_that_cannot_be_edited_has_no_field(self):
        assert self.edit(editable=False) is None
        assert self.edit(editable='yes') is None
        assert self.edit(editable=1) is None

    def test_a_row_without_a_type_has_no_field(self):
        assert self.edit(kind=None) is None and self.edit(kind=5) is None

    def test_a_row_without_a_value_has_no_field(self):
        row = make_row('p1', default=None)
        row['value'] = None

        assert search([row])['hits'][0]['edit'] is None

    def test_the_raw_value_is_text(self):
        assert self.edit(kind='integer', value=7)['raw'] == '7'

    def test_the_range_is_taken_only_when_it_is_text(self):
        field = self.edit(kind='integer', min=0, max='9')

        assert 'min' not in field and field['max'] == '9'
        assert 'max' not in self.edit(kind='integer', min='0', max=9)

    def test_a_row_without_a_range_has_none(self):
        row = make_row('p1', kind='text')

        assert search([row])['hits'][0]['edit'] == {'kind': 'text', 'raw': '0'}

    def test_an_enumeration_lists_its_options_with_the_value_as_a_fallback_text(self):
        field = self.edit(kind='enum', options=[{'value': '0', 'text': 'off'}, {'value': '1'},
                                                {'value': '2', 'text': ''},
                                                'junk', {'text': 'no value'}, {'value': 3, 'text': 4}])

        assert field['options'] == [{'value': '0', 'text': 'off'}, {'value': '1', 'text': '1'},
                                    {'value': '2', 'text': '2'}, {'value': '', 'text': 'no value'},
                                    {'value': '', 'text': ''}]

    def test_the_options_are_only_read_for_an_enumeration(self):
        assert 'options' not in self.edit(kind='integer', options=[{'value': '0', 'text': 'off'}])

    def test_an_enumeration_without_a_list_of_options_has_none(self):
        assert 'options' not in self.edit(kind='enum', options=None)
        assert 'options' not in self.edit(kind='enum', options='x')


class TestSearchTerms:
    def rows(self):
        return [make_row('r1', text='Delay on', path=(('c1', 'Küche'), ('b1', 'Licht'))),
                make_row('r2', text='Delay off', path=(('c1', 'Küche'), ('b2', 'Strasse'))),
                make_row('r3', text='Dimming', path=(('c2', 'Hall'),))]

    @pytest.mark.parametrize('query, ids', [
        ('', ('r3', 'r1', 'r2')), ('   ', ('r3', 'r1', 'r2')), ('delay', ('r1', 'r2')), ('DELAY', ('r1', 'r2')),
        ('delay on', ('r1',)), ('on delay', ('r1',)), ('kuche', ('r1', 'r2')), ('KÜCHE', ('r1', 'r2')),
        ('licht delay', ('r1',)), ('strasse', ('r2',)), ('Straße', ('r2',)), ('hall dimming', ('r3',)),
        ('nothing', ()), ('delay nothing', ()), ('el', ('r1', 'r2')), ('  delay   on  ', ('r1',))], ids=safe_id)
    def test_every_term_must_occur_in_the_path_or_the_label(self, query, ids):
        assert hit_ids(search(self.rows(), query)) == list(ids)

    @pytest.mark.parametrize('query', [None, 5, ('delay',), b'delay'], ids=safe_id)
    def test_a_query_that_is_no_text_means_no_filter(self, query):
        assert len(search(self.rows(), query)['hits']) == 3

    def test_the_path_and_the_label_are_searched_together_with_a_separator(self):
        assert hit_ids(search(self.rows(), '›')) == ['r1', 'r2']
        assert hit_ids(search(self.rows(), 'licht › delay')) == ['r1']

    def test_the_whole_text_is_searched_as_one_string_with_blanks_between_path_and_label(self):
        assert hit_ids(search(self.rows(), 'licht delay')) == ['r1']

    def test_a_query_is_plain_text_and_never_a_pattern(self):
        assert hit_ids(search(self.rows(), '.*')) == [] and hit_ids(search(self.rows(), '(')) == []

    def test_the_haystack_holds_the_label_without_placeholders(self):
        rows = [make_row('r1', text='Delay {{ChNo}}')]

        assert hit_ids(search(rows, 'chno')) == []

    def test_rows_that_are_no_dictionaries_are_skipped_and_other_input_gives_an_empty_answer(self):
        assert hit_ids(search([make_row('r1'), 'junk', None, 5])) == ['r1']
        for rows in (None, 'rows', 5, {'a': 1}):
            assert search(rows)['hits'] == [] and search(rows)['groups'] == []

    def test_the_rows_may_be_a_tuple(self):
        assert hit_ids(search((make_row('r1'),))) == ['r1']


class TestOnlyChangedAndRelevant:
    def rows(self):
        return [make_row('r1', default='0', value='1'), make_row('r2', default='0', value='0'),
                make_row('r3', default='0', value='1', visible=False),
                make_row('r4', default='0', value='0', visible=False)]

    def test_without_filters_every_row_is_a_hit_and_nothing_is_hidden(self):
        answer = search(self.rows())

        assert hit_ids(answer) == ['r1', 'r2', 'r3', 'r4'] and answer['hidden'] == 0

    def test_only_changed_keeps_the_rows_whose_value_differs_from_the_default(self):
        assert hit_ids(search(self.rows(), only_changed=True)) == ['r1', 'r3']

    def test_only_relevant_keeps_the_visible_rows_and_counts_the_hidden_ones(self):
        answer = search(self.rows(), only_relevant=True)

        assert hit_ids(answer) == ['r1', 'r2'] and answer['hidden'] == 2

    def test_both_filters_together(self):
        answer = search(self.rows(), only_changed=True, only_relevant=True)

        assert hit_ids(answer) == ['r1'] and answer['hidden'] == 1 and answer['total'] == 1

    def test_the_hidden_count_respects_the_query_the_changes_and_the_group(self):
        rows = [make_row('r1', text='Delay', visible=False), make_row('r2', text='Other', visible=False),
                make_row('r3', text='Delay', visible=False, path=(('c2', 'B'),)),
                make_row('r4', text='Delay', default='0', value='0', visible=False)]

        assert search(rows, 'delay', only_relevant=True)['hidden'] == 3
        assert search(rows, 'delay', only_relevant=True, group=['c1'])['hidden'] == 2
        assert search(rows, 'delay', only_changed=True, only_relevant=True)['hidden'] == 0

    def test_a_hidden_row_that_the_filter_changed_does_not_count(self):
        rows = [make_row('r1', default='0', value='0', visible=False)]

        assert search(rows, only_changed=True, only_relevant=True)['hidden'] == 0

    def test_the_hidden_count_is_zero_without_only_relevant(self):
        assert search([make_row('r1', visible=False)])['hidden'] == 0

    def test_a_row_with_the_flag_visible_not_true_is_hidden(self):
        rows = [make_row('r1', visible='yes'), make_row('r2', visible=1)]

        assert hit_ids(search(rows, only_relevant=True)) == [] and search(rows, only_relevant=True)['hidden'] == 2


class TestGroupFilter:
    def rows(self):
        return [make_row('r1', path=(('c1', 'Channel A'), ('b1', 'Block'))),
                make_row('r2', path=(('c1', 'Channel A'),)),
                make_row('r3', path=(('c10', 'Channel J'),)),
                make_row('r4', path=(('c2', 'Channel B'), ('c1', 'Block')))]

    @pytest.mark.parametrize('group, ids', [
        ((), ('r2', 'r1', 'r4', 'r3')), (('c1',), ('r2', 'r1')), (('c1', 'b1'), ('r1',)), (('c2',), ('r4',)),
        (('c2', 'c1'), ('r4',)), (('c10',), ('r3',)), (('c',), ()), (('b1',), ()), (('c1', 'b1', 'x'), ()),
        (('unknown',), ()), ((' c1 ',), ('r2', 'r1')), (('c1', ' '), ('r2', 'r1')), (('', 'c1'), ('r2', 'r1'))],
        ids=safe_id)
    def test_a_group_keeps_the_rows_whose_path_ids_start_with_its_ids(self, group, ids):
        assert hit_ids(search(self.rows(), group=list(group))) == list(ids)

    def test_the_group_may_be_a_tuple(self):
        assert hit_ids(search(self.rows(), group=('c1',))) == ['r2', 'r1']

    @pytest.mark.parametrize('group', ['c1', 5, None, b'c1'], ids=safe_id)
    def test_a_group_that_is_no_list_means_no_group(self, group):
        assert len(search(self.rows(), group=group)['hits']) == 4

    def test_the_group_does_not_change_the_groups_of_the_tree(self):
        assert search(self.rows(), group=['c2'])['groups'] == search(self.rows())['groups']

    def test_an_unknown_group_gives_an_empty_answer_without_an_error(self):
        answer = search(self.rows(), group=['nothing'])

        assert (answer['hits'], answer['total'], answer['truncated'], answer['levels'], answer['hidden']) == (
            [], 0, False, 0, 0)

    def test_the_group_and_the_query_work_together(self):
        assert hit_ids(search(self.rows(), 'block', group=['c1'])) == ['r1']


class TestHitsTotalsAndLevels:
    def test_the_hits_are_capped_and_the_total_and_truncation_say_so(self):
        rows = [make_row(f'r{n:03d}') for n in range(MAX_HITS + 1)]

        answer = search(rows)

        assert len(answer['hits']) == MAX_HITS and answer['total'] == MAX_HITS + 1 and answer['truncated'] is True
        assert answer['hits'][-1]['id'] == f'r{MAX_HITS - 1:03d}'

    def test_exactly_the_maximum_number_of_hits_is_not_truncated(self):
        answer = search([make_row(f'r{n:03d}') for n in range(MAX_HITS)])

        assert len(answer['hits']) == MAX_HITS and answer['total'] == MAX_HITS and answer['truncated'] is False

    def test_the_cap_is_applied_after_the_sorting(self):
        rows = [make_row(f'r{n:03d}', text=f'T{MAX_HITS + 1 - n:03d}') for n in range(MAX_HITS + 1)]

        answer = search(rows)

        assert answer['hits'][0]['id'] == f'r{MAX_HITS:03d}' and answer['hits'][0]['label'] == 'T001'

    def test_the_levels_are_the_distinct_path_depths_of_the_matches(self):
        rows = [make_row('r1', path=(('c1', 'A'),)), make_row('r2', path=(('c1', 'A'), ('b1', 'B'))),
                make_row('r3', path=(('c2', 'C'), ('b1', 'B'))),
                make_row('r4', path=(('c3', 'D'), ('b', 'B'), ('x', 'X')))]

        assert search(rows)['levels'] == 3
        assert search(rows, group=['c1'])['levels'] == 2
        assert search(rows, 'nothing')['levels'] == 0
        assert search(rows[:1])['levels'] == 1

    def test_a_row_without_a_group_has_the_depth_one(self):
        row = make_row('r1')
        del row['group_ids'], row['group_labels']

        answer = search([row])

        assert answer['levels'] == 1 and answer['hits'][0]['path_ids'] == ['general']

    def test_the_answer_has_exactly_these_fields_and_no_notes(self):
        answer = search([make_row('r1')])

        assert set(answer) == {'hits', 'hidden', 'total', 'truncated', 'levels', 'groups', 'notes'}
        assert answer['notes'] == []

    def test_the_total_counts_the_matches_before_the_cap_and_after_the_filters(self):
        rows = [make_row(f'r{n}', visible=n % 2 == 0) for n in range(10)]

        assert search(rows, only_relevant=True)['total'] == 5


class TestOrderOfHits:
    def test_the_hits_are_sorted_by_path_then_path_ids_then_label_then_id(self):
        rows = [make_row('z', text='B', path=(('c2', 'Beta'),)), make_row('y', text='B', path=(('c1', 'Beta'),)),
                make_row('x', text='A', path=(('c3', 'Beta'),)), make_row('w', text='A', path=(('c1', 'Beta'),)),
                make_row('v', text='A', path=(('c0', 'alpha'),)), make_row('u', text='A', path=(('c1', 'Beta'),))]

        assert hit_ids(search(rows)) == ['v', 'u', 'w', 'y', 'z', 'x']

    def test_the_path_is_compared_without_case_and_accents(self):
        rows = [make_row('a', path=(('c1', 'Zeta'),)), make_row('b', path=(('c2', 'äpfel'),)),
                make_row('c', path=(('c3', 'Apple'),))]

        assert hit_ids(search(rows)) == ['b', 'c', 'a']

    def test_a_label_is_compared_without_case(self):
        rows = [make_row('a', text='b label'), make_row('b', text='A label'), make_row('c', text='C label')]

        assert hit_ids(search(rows)) == ['b', 'a', 'c']

    def test_rows_with_the_same_path_and_label_are_ordered_by_id(self):
        rows = [make_row(i) for i in ('b', 'c', 'a')]

        assert hit_ids(search(rows)) == ['a', 'b', 'c']

    def test_paths_with_the_same_texts_are_ordered_by_their_ids(self):
        rows = [make_row('a', path=(('c2', 'Same'),)), make_row('b', path=(('c1', 'Same'),))]

        assert hit_ids(search(rows)) == ['b', 'a']

    def test_the_path_is_compared_step_by_step(self):
        rows = [make_row('a', path=(('c1', 'A'), ('b1', 'Z'))), make_row('b', path=(('c1', 'A'), ('b1', 'B'))),
                make_row('c', path=(('c1', 'A'),))]

        assert hit_ids(search(rows)) == ['c', 'b', 'a']


class TestGroupsOfTheTree:
    def rows(self):
        return [make_row('r1', default='0', value='1', path=(('c1', 'Channel A'), ('b1', 'Block X'), ('d', 'Deep'))),
                make_row('r2', path=(('c1', 'Channel A'), ('b1', 'Block X'))),
                make_row('r3', default='0', value='1', path=(('c1', 'Channel A'), ('b2', 'Block Y'))),
                make_row('r4', visible=False, path=(('c1', 'Channel A'),)),
                make_row('r5', path=(('c0', 'Alpha'),))]

    def test_the_groups_are_the_first_two_path_levels_with_counts_and_changes(self):
        groups = search(self.rows())['groups']

        assert groups == [
            {'path': ['Alpha'], 'path_ids': ['c0'], 'count': 1, 'changed': 0},
            {'path': ['Channel A'], 'path_ids': ['c1'], 'count': 1, 'changed': 0},
            {'path': ['Channel A', 'Block X'], 'path_ids': ['c1', 'b1'], 'count': 2, 'changed': 1},
            {'path': ['Channel A', 'Block Y'], 'path_ids': ['c1', 'b2'], 'count': 1, 'changed': 1}]

    def test_the_groups_ignore_the_query_and_the_group_but_follow_the_other_filters(self):
        every = search(self.rows())['groups']

        assert search(self.rows(), 'nothing', group=['c0'])['groups'] == every
        assert sum(group['count'] for group in search(self.rows(), only_relevant=True)['groups']) == 4
        assert sum(group['count'] for group in search(self.rows(), only_changed=True)['groups']) == 2

    def test_the_sum_of_the_counts_is_what_the_root_shows(self):
        answer = search(self.rows())

        assert sum(group['count'] for group in answer['groups']) == 5

    def test_the_groups_are_sorted_by_their_texts_without_case_and_then_by_ids(self):
        rows = [make_row('a', path=(('c2', 'same'),)), make_row('b', path=(('c1', 'Same'),)),
                make_row('c', path=(('c3', 'Äbc'),))]

        assert [group['path_ids'] for group in search(rows)['groups']] == [['c3'], ['c1'], ['c2']]

    def test_a_group_does_not_share_its_path_with_the_hits(self):
        answer = search(self.rows()[:1])
        answer['groups'][0]['path'].append('x')

        assert answer['hits'][0]['path'] == ['Channel A', 'Block X', 'Deep']

    def test_the_group_of_a_row_without_a_group_is_the_general_one(self):
        row = make_row('r1')
        del row['group_ids'], row['group_labels']

        assert search([row])['groups'] == [{'path': [t('General')], 'path_ids': ['general'], 'count': 1, 'changed': 0}]


class TestCheckedQuery:
    @pytest.mark.parametrize('query, checked', [('  a   b ', 'a b'), ('a\tb\nc', 'a b c'), ('', ''), ('   ', ''),
                                                (None, ''), (5, ''), (('a',), '')], ids=safe_id)
    def test_the_query_is_collapsed_to_single_blanks_and_a_non_text_is_empty(self, query, checked):
        assert checked_query(query) == checked

    def test_a_query_of_the_maximum_length_is_valid_and_a_longer_one_is_refused(self):
        assert checked_query('x' * MAX_QUERY) == 'x' * MAX_QUERY
        with refused() as caught:
            checked_query('x' * (MAX_QUERY + 1))

        assert caught.value.args[0].values == {'count': MAX_QUERY}

    def test_the_length_is_checked_after_the_blanks_are_collapsed(self):
        assert checked_query(('x ' * 40).strip() + '      ') == ('x ' * 40).strip()


class TestCheckedGroup:
    def test_the_parts_are_trimmed_and_blank_parts_dropped(self):
        assert checked_group([' a ', '', '  ', 'b']) == ['a', 'b']

    @pytest.mark.parametrize('group', ['a', None, 5, b'a'], ids=safe_id)
    def test_a_value_that_is_no_list_is_no_group(self, group):
        assert checked_group(group) == []

    def test_the_maximum_number_of_parts_is_valid_and_one_more_is_refused(self):
        assert len(checked_group(['p'] * MAX_GROUP_PARTS)) == MAX_GROUP_PARTS
        with refused() as caught:
            checked_group(['p'] * (MAX_GROUP_PARTS + 1))

        assert caught.value.args[0].values == {'parts': MAX_GROUP_PARTS, 'length': MAX_PART}

    def test_blank_parts_do_not_count_toward_the_maximum(self):
        assert len(checked_group(['p'] * MAX_GROUP_PARTS + [' ', ''])) == MAX_GROUP_PARTS

    def test_a_part_of_the_maximum_length_is_valid_and_a_longer_one_is_refused(self):
        assert checked_group(['x' * MAX_PART]) == ['x' * MAX_PART]
        with refused():
            checked_group(['x' * (MAX_PART + 1)])

    def test_the_length_of_a_part_is_measured_after_trimming(self):
        assert checked_group([' ' + 'x' * MAX_PART + ' ']) == ['x' * MAX_PART]


# ---- the rows of one device ---------------------------------------------------------------------------------------

@pytest.fixture
def product(tmp_path):
    return product_file(tmp_path)


def app_with_selector():
    return Application(ElementTree.fromstring(product_xml(selector=True)))


def configuration(product, *, entries=None, described=None, store=None, app=None, device=None):
    return FakeConfiguration(app or app_with_selector(), product, device=device, entries=entries, described=described,
                             store=store)


DEVICE_ID = 'a' * 32


class TestDraftOfADevice:
    def test_a_device_without_an_entry_has_no_draft_and_describe_is_not_asked(self, product):
        config = configuration(product, entries={})

        rows = device_rows(config, DEVICE_ID)

        assert rows.notes == [] and ('describe', DEVICE_ID) not in config.calls
        assert not any(row['proposed'] for row in rows.rows)

    @pytest.mark.parametrize('entry', ['text', None, 5, ('x',)], ids=safe_id)
    def test_an_entry_that_is_no_dictionary_has_no_draft(self, product, entry):
        config = configuration(product, entries={DEVICE_ID: entry}, described={'proposals': {MODE: '1'}})

        assert device_rows(config, DEVICE_ID).notes == [] and ('describe', DEVICE_ID) not in config.calls

    @pytest.mark.parametrize('key', ['readdress_pending', 'review_required'], ids=safe_id)
    def test_an_entry_that_only_retains_old_intentions_is_no_draft(self, product, key):
        config = configuration(product, entries={DEVICE_ID: {key: True}}, described={'proposals': {MODE: '1'}})

        rows = device_rows(config, DEVICE_ID)

        assert ('describe', DEVICE_ID) not in config.calls and not any(r['proposed'] for r in rows.rows)

    def test_an_entry_with_false_retention_flags_is_a_draft(self, product):
        config = configuration(product, entries={DEVICE_ID: {'readdress_pending': False, 'review_required': None}},
                               described={'proposals': {MODE: '1'}})

        rows = device_rows(config, DEVICE_ID)

        assert ('describe', DEVICE_ID) in config.calls and {r['id']: r['proposed'] for r in rows.rows}[MODE]

    def test_the_proposals_of_the_draft_are_the_values_of_the_rows(self, product):
        config = configuration(product, entries={DEVICE_ID: {}}, described={'proposals': {MODE: '1'}})

        rows = {row['id']: row for row in device_rows(config, DEVICE_ID).rows}

        assert rows[MODE]['value'] == '1' and rows[MODE]['proposed'] is True and rows[DELAY]['proposed'] is False

    def test_a_draft_that_describe_refuses_is_ignored_with_a_note(self, product):
        config = configuration(product, entries={DEVICE_ID: {}}, described=ValueError('stale'))

        rows = device_rows(config, DEVICE_ID)

        assert len(rows.notes) == 1 and not any(r['proposed'] for r in rows.rows)
        assert rows.rows and rows.baseline == {}

    def test_a_note_for_an_ignored_draft_is_a_translated_text(self, product):
        from configuration.conftest import translated
        config = configuration(product, entries={DEVICE_ID: {}}, described=ValueError('stale'))

        assert translated(device_rows(config, DEVICE_ID).notes[0])

    def test_a_description_without_proposals_and_options_gives_empty_values(self, product):
        config = configuration(product, entries={DEVICE_ID: {}}, described={})

        rows = device_rows(config, DEVICE_ID)

        assert rows.baseline == {} and not any(r['proposed'] for r in rows.rows)

    def test_other_errors_of_describe_are_not_hidden(self, product):
        config = configuration(product, entries={DEVICE_ID: {}}, described=RuntimeError('broken'))

        with pytest.raises(RuntimeError):
            device_rows(config, DEVICE_ID)

    def test_the_download_options_of_the_draft_join_the_baseline_and_win_over_the_reading(self, product):
        store = FakeStore({'values': {MODE: '0', OPTION: '0'}})
        config = configuration(product, entries={DEVICE_ID: {}}, store=store,
                               described={'proposals': {}, 'download_options': {OPTION: '1'}})

        rows = device_rows(config, DEVICE_ID)

        assert rows.baseline == {MODE: '0', OPTION: '1'}


class TestReadingOfADevice:
    def test_without_a_profile_store_the_rows_show_the_manufacturer_defaults(self, product):
        rows = device_rows(configuration(product), DEVICE_ID)

        assert rows.baseline == {} and all(r['device_value'] is None for r in rows.rows)
        assert all(r['value'] == r['default'] for r in rows.rows)

    def test_the_values_of_the_reading_are_the_baseline_of_the_rows(self, product):
        store = FakeStore({'values': {MODE: '1', DELAY: '9'}})

        rows = device_rows(configuration(product, store=store), DEVICE_ID)

        by_id = {r['id']: r for r in rows.rows}
        assert rows.baseline == {MODE: '1', DELAY: '9'}
        assert (by_id[MODE]['device_value'], by_id[MODE]['value'], by_id[DELAY]['value']) == ('1', '1', '9')

    def test_the_store_is_asked_for_the_device_by_address_product_hash_and_record(self, product):
        store = FakeStore({'values': {}})
        config = configuration(product, store=store, device={'individual_address': '1.2.3', 'device_id': DEVICE_ID})

        device_rows(config, DEVICE_ID)

        assert len(store.calls) == 1 and store.apps == [config.app]
        assert store.calls[0] == {'address': '1.2.3', 'product_sha256': SHA, 'device': config.device}

    @pytest.mark.parametrize('error', [KeyError, TypeError, ValueError, OSError], ids=safe_id)
    def test_a_reading_that_cannot_be_used_leaves_the_defaults(self, product, error):
        rows = device_rows(configuration(product, store=FakeStore(error=error('x'))), DEVICE_ID)

        assert rows.baseline == {} and all(r['device_value'] is None for r in rows.rows)

    def test_other_errors_of_the_store_are_not_hidden(self, product):
        with pytest.raises(RuntimeError):
            device_rows(configuration(product, store=FakeStore(error=RuntimeError('broken'))), DEVICE_ID)

    @pytest.mark.parametrize('values', [None, (), 'x', 5], ids=safe_id)
    def test_values_of_a_reading_that_are_no_dictionary_are_ignored(self, product, values):
        rows = device_rows(configuration(product, store=FakeStore({'values': values})), DEVICE_ID)

        assert rows.baseline == {}

    def test_the_value_source_of_a_decoded_row_is_added_to_the_row(self, product):
        report = {'values': {MODE: '1'}, 'parameters': [{'id': MODE, 'value_source': 'derived'},
                                                        {'id': DELAY, 'value_source': 'inactive'},
                                                        {'id': 'M-other_R-9', 'value_source': 'device'}]}

        rows = device_rows(configuration(product, store=FakeStore(report)), DEVICE_ID)

        by_id = {r['id']: r for r in rows.rows}
        assert by_id[MODE]['value_source'] == 'derived' and by_id[DELAY]['value_source'] == 'inactive'
        assert all('value_source' not in r for r in rows.rows if r['id'] not in (MODE, DELAY))


class TestRowsOfADevice:
    def test_the_rows_are_those_of_the_product_without_the_download_decisions(self, product):
        rows = device_rows(configuration(product), DEVICE_ID)

        assert [r['id'] for r in rows.rows] == [MODE, DELAY]
        assert OPTION in [r['id'] for r in describe_parameters(rows.app)]

    def test_the_answer_holds_the_application_and_a_value_object(self, product):
        config = configuration(product)

        rows = device_rows(config, DEVICE_ID)

        assert isinstance(rows, DeviceRows) and rows.app is config.app and rows.notes == []

    def test_a_decision_with_a_download_option_is_left_out_too(self, product):
        config = configuration(product, entries={DEVICE_ID: {}},
                               described={'proposals': {}, 'download_options': {OPTION: '0'}})

        assert [r['id'] for r in device_rows(config, DEVICE_ID).rows] == [MODE, DELAY]

    def test_an_unknown_device_raises_the_error_of_the_catalog(self, product):
        with pytest.raises(KeyError):
            device_rows(configuration(product), 'f' * 32)

    def test_the_device_is_taken_from_the_catalog_once(self, product):
        config = configuration(product)

        device_rows(config, DEVICE_ID)

        assert config.calls.count(('_catalog', DEVICE_ID)) == 1


class TestDeviceParameterSearch:
    def test_the_search_runs_over_the_rows_of_the_device(self, product):
        store = FakeStore({'values': {MODE: '1'}})

        answer = device_parameter_search(configuration(product, store=store), DEVICE_ID, 'mode', False, False)

        assert hit_ids(answer) == [MODE] and answer['hits'][0]['value'] == 'b'
        assert answer['hits'][0]['source'] == 'gerät' and answer['notes'] == []

    def test_the_filters_are_passed_on(self, product):
        store = FakeStore({'values': {MODE: '1'}})
        config = configuration(product, store=store)

        assert hit_ids(device_parameter_search(config, DEVICE_ID, '', True, False)) == [MODE]
        assert hit_ids(device_parameter_search(config, DEVICE_ID, '', False, True)) == [DELAY, MODE]
        assert hit_ids(device_parameter_search(configuration(product), DEVICE_ID, '', False, True)) == [MODE]

    def test_the_group_is_passed_on(self, product):
        config = configuration(product)

        assert hit_ids(device_parameter_search(config, DEVICE_ID, '', False, False, ['general'])) == [DELAY, MODE]
        assert hit_ids(device_parameter_search(config, DEVICE_ID, '', False, False, ['other'])) == []

    def test_the_hidden_rows_are_counted_for_only_relevant(self, product):
        answer = device_parameter_search(configuration(product), DEVICE_ID, '', False, True)

        assert hit_ids(answer) == [MODE] and answer['hidden'] == 1

    def test_the_notes_of_the_device_replace_the_notes_of_the_search(self, product):
        config = configuration(product, entries={DEVICE_ID: {}}, described=ValueError('stale'))

        answer = device_parameter_search(config, DEVICE_ID, '', False, False)

        assert len(answer['notes']) == 1

    def test_a_query_that_is_too_long_is_refused_before_the_device_is_read(self, product):
        config = configuration(product)

        with refused():
            device_parameter_search(config, DEVICE_ID, 'x' * (MAX_QUERY + 1), False, False)

        assert config.calls == []

    def test_a_group_that_is_too_long_is_refused_before_the_device_is_read(self, product):
        config = configuration(product)

        with refused():
            device_parameter_search(config, DEVICE_ID, '', False, False, ['p'] * (MAX_GROUP_PARTS + 1))

        assert config.calls == []

    def test_the_query_is_collapsed_before_it_is_used(self, product):
        assert hit_ids(device_parameter_search(configuration(product), DEVICE_ID, '  mode  ', False, False)) == [MODE]
