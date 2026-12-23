"""Function groups: the editable Gewerke with their name and data type entries, and the checks around them."""
import copy
import re
import uuid

import pytest
from pydantic import ValidationError

from configuration.conftest import refused, translated
from devices.profile_data import hex_id
from knxplain.i18n import using_language
from knxplain.projects.custom_addresses import digest
from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.function_groups import (
    FunctionEntry, FunctionGroup, GroupConflict, create_group, default_function_groups, defined_trades,
    delete_group, group_catalog, update_group, validate_function_groups,
)
from knxplain.projects.function_templates import trades
from projects.template_data import entry, fresh_caches, german, group, groups_raw, sentence  # noqa: F401

pytestmark = pytest.mark.usefixtures('fresh_caches')

# main group -> ((entry key, data type), ...)
PRESETS = {
    0: (('central', '1.001'), ('central_status', '1.001')),
    1: (('switch', '1.001'), ('switch_status', '1.001'), ('dim_relative', '3.007'), ('brightness', '5.001'),
        ('brightness_status', '5.001')),
    2: (('move', '1.008'), ('stop', '1.007'), ('position', '5.001'), ('position_status', '5.001'),
        ('slat', '5.001'), ('slat_status', '5.001'), ('wind_alarm', '1.005'), ('lock', '1.003')),
    3: (('setpoint', '9.001'), ('temperature', '9.001'), ('mode', '20.102'), ('mode_status', '20.102'),
        ('control', '5.001'), ('control_status', '5.001'), ('humidity', '9.007'), ('humidity_limit', '1.002'),
        ('frost_alarm', '1.005')),
    4: (('switch', '1.001'), ('switch_status', '1.001'), ('power', '14.056'), ('current', '14.019'),
        ('energy', '13.010')),
    5: (('window_open', '1.019'), ('window_tilted', '1.002'), ('door_open', '1.019'), ('door_locked', '1.002'),
        ('presence', '1.018'), ('brightness', '9.004'), ('switch_output', '1.001')),
    6: (('wind', '9.005'), ('rain', '1.002'), ('outdoor_brightness', '9.004'), ('outdoor_temperature', '9.001')),
    7: (('power', '14.056'), ('energy', '13.010'), ('current', '14.019'), ('voltage', '14.027')),
    8: (('scene', '18.001'), ('scene_status', '17.001')),
    9: (('switch', '1.001'), ('switch_status', '1.001'), ('speed', '5.001'), ('speed_status', '5.001'),
        ('stage', '5.010'), ('stage_status', '5.010'), ('mode', '20.111'), ('mode_status', '20.111')),
    10: (('co2', '9.008'), ('air_quality', '5.001'), ('co2_limit', '1.002'), ('air_quality_limit', '1.002')),
    11: (('alarm', '1.005'), ('status', '1.011'), ('acknowledge', '1.016')),
}
HEX = re.compile(r'[0-9a-f]{32}')


def group_id(main):
    return uuid.uuid5(uuid.NAMESPACE_URL, f'knxplain:function-group:{main}').hex


def two_groups():
    return groups_raw(group(1, 1, [entry(11), entry(12, dpt='9.001')], name='Lighting'),
                      group(2, 2, [entry(21)], name='Shading'))


class TestDefaultFunctionGroups:
    def test_there_is_one_group_for_each_trade(self):
        found = default_function_groups()

        assert sorted(g['main_group'] for g in found.values()) == list(range(12))
        assert {g['name'] for g in found.values()} == set(trades().values())

    def test_a_group_is_keyed_by_its_stable_id(self):
        found = default_function_groups()

        assert all(key == value['id'] for key, value in found.items())
        assert {g['main_group']: g['id'] for g in found.values()} == {main: group_id(main) for main in range(12)}

    def test_the_ids_are_the_same_in_every_project_and_language(self):
        """The ids are derived from fixed keys, so two projects without own groups agree on them."""
        with using_language('de'):
            german_groups = default_function_groups()

        assert group_id(0) == 'c81122fc23fe5447992083bca9fa8101'
        assert set(german_groups) == set(default_function_groups())
        assert default_function_groups()[group_id(0)]['entries'][0]['id'] == uuid.uuid5(
            uuid.NAMESPACE_URL, 'knxplain:function-entry:0:central').hex
        assert default_function_groups()[group_id(1)]['entries'][0]['id'] == 'd114b92babb458f59171b48733d13c70'

    @pytest.mark.parametrize('main', sorted(PRESETS))
    def test_a_group_holds_the_preset_entries_of_its_trade(self, main):
        found = default_function_groups()[group_id(main)]

        assert [e['dpt'] for e in found['entries']] == [dpt for _, dpt in PRESETS[main]]
        assert [e['id'] for e in found['entries']] == [
            uuid.uuid5(uuid.NAMESPACE_URL, f'knxplain:function-entry:{main}:{key}').hex for key, _ in PRESETS[main]]
        assert found['main_group'] == main

    def test_the_entry_ids_are_unique_in_the_whole_catalog(self):
        ids = [e['id'] for g in default_function_groups().values() for e in g['entries']]

        assert len(ids) == len(set(ids)) == sum(len(rows) for rows in PRESETS.values())

    def test_the_names_of_groups_and_entries_have_german_texts(self):
        english = default_function_groups()
        with using_language('de'):
            found = default_function_groups()
            names = trades()

        assert all(translated(name) for name in names.values())
        assert all(found[key]['name'] == names[found[key]['main_group']] for key in found)
        assert all(found[key]['name'] == german(english[key]['name']) for key in found)
        assert [e['name'] for key in found for e in found[key]['entries']] == [
            german(e['name']) for key in found for e in english[key]['entries']]

    def test_the_default_catalog_is_valid(self):
        validate_function_groups({'function_groups': default_function_groups()})

    def test_every_call_returns_a_new_catalog(self):
        first = default_function_groups()
        first[group_id(0)]['entries'].clear()

        assert default_function_groups()[group_id(0)]['entries']


class TestEntryAndGroupRecords:
    def test_an_entry_normalizes_name_and_data_type(self):
        found = FunctionEntry(id=hex_id(1), name='  Dim   value ', dpt='5.1')

        assert (found.name, found.dpt) == ('Dim value', '5.001')

    @pytest.mark.parametrize('name', ('', 'x' * 121))
    def test_an_entry_name_must_have_1_to_120_characters(self, name):
        with pytest.raises(ValidationError):
            FunctionEntry(id=hex_id(1), name=name, dpt='1.001')

    def test_an_entry_name_of_120_characters_is_accepted(self):
        assert len(FunctionEntry(id=hex_id(1), name='x' * 120, dpt='1.001').name) == 120

    def test_an_entry_name_of_spaces_is_refused(self):
        with pytest.raises(ValidationError):
            FunctionEntry(id=hex_id(1), name='   ', dpt='1.001')

    @pytest.mark.parametrize('dpt', ('1', '999.999', 'abc', '', '1.001.1'))
    def test_an_entry_needs_a_known_data_type(self, dpt):
        with pytest.raises(ValidationError):
            FunctionEntry(id=hex_id(1), name='Entry', dpt=dpt)

    @pytest.mark.parametrize('identifier', ('', 'A' * 32, 'a' * 31, 'a' * 33, 'g' * 32))
    def test_an_entry_id_is_32_lowercase_hex_characters(self, identifier):
        with pytest.raises(ValidationError):
            FunctionEntry(id=identifier, name='Entry', dpt='1.001')

    def test_an_entry_refuses_unknown_fields(self):
        with pytest.raises(ValidationError):
            FunctionEntry(id=hex_id(1), name='Entry', dpt='1.001', unit='W')

    def test_an_entry_is_strict_about_types(self):
        with pytest.raises(ValidationError):
            FunctionEntry(id=hex_id(1), name=5, dpt='1.001')

    def test_a_group_normalizes_its_name(self):
        assert FunctionGroup(id=hex_id(1), name=' Light  ing ', main_group=1).name == 'Light ing'

    @pytest.mark.parametrize('main', (0, 1, 31))
    def test_a_group_takes_the_main_groups_0_to_31(self, main):
        assert FunctionGroup(id=hex_id(1), name='G', main_group=main).main_group == main

    @pytest.mark.parametrize('main', (-1, 32, '1', 1.0, True))
    def test_a_group_refuses_other_main_groups(self, main):
        with pytest.raises(ValidationError):
            FunctionGroup(id=hex_id(1), name='G', main_group=main)

    @pytest.mark.parametrize('name', ('', 'x' * 121, '  '))
    def test_a_group_name_must_have_1_to_120_characters(self, name):
        with pytest.raises(ValidationError):
            FunctionGroup(id=hex_id(1), name=name, main_group=1)

    def test_a_group_name_of_120_characters_is_accepted(self):
        assert FunctionGroup(id=hex_id(1), name='x' * 120, main_group=1)

    def test_a_group_has_no_entries_by_default(self):
        assert FunctionGroup(id=hex_id(1), name='G', main_group=1).entries == []

    def test_two_groups_do_not_share_the_default_list_of_entries(self):
        first = FunctionGroup(id=hex_id(1), name='G', main_group=1)
        first.entries.append(FunctionEntry(id=hex_id(2), name='E', dpt='1.001'))

        assert FunctionGroup(id=hex_id(3), name='H', main_group=2).entries == []

    @pytest.mark.parametrize('identifier', ('', 'A' * 32, 'a' * 31, 'a' * 33))
    def test_a_group_id_is_32_lowercase_hex_characters(self, identifier):
        with pytest.raises(ValidationError):
            FunctionGroup(id=identifier, name='G', main_group=1)

    def test_a_group_refuses_unknown_fields(self):
        with pytest.raises(ValidationError):
            FunctionGroup(id=hex_id(1), name='G', main_group=1, color='red')


class TestValidate:
    def test_a_project_without_groups_is_valid(self):
        validate_function_groups({})
        validate_function_groups({'function_groups': None})

    def test_groups_with_different_numbers_and_entries_are_valid(self):
        validate_function_groups(two_groups())

    def test_an_empty_catalog_is_valid(self):
        validate_function_groups({'function_groups': {}})

    @pytest.mark.parametrize('make', (lambda: [], lambda: 'x', lambda: 5, lambda: [group(1, 1)]),
                             ids=('empty_list', 'text', 'number', 'list_of_groups'))
    def test_groups_must_be_a_dictionary(self, make):
        with refused() as caught:
            validate_function_groups({'function_groups': make()})

        assert caught.value.args[0].source.startswith('Function groups must be saved')

    def test_a_group_must_be_saved_under_its_id(self):
        raw = groups_raw(group(1, 1))
        raw['function_groups'] = {hex_id(2): raw['function_groups'][hex_id(1)]}

        with refused() as caught:
            validate_function_groups(raw)

        assert caught.value.args[0].source.startswith('Function groups need unique ids')

    def test_two_groups_may_not_share_a_main_group(self):
        with refused() as caught:
            validate_function_groups(groups_raw(group(1, 1), group(2, 1)))

        assert caught.value.args[0].source.startswith('Function groups need unique ids')

    def test_two_entries_of_one_group_may_not_share_an_id(self):
        with refused() as caught:
            validate_function_groups(groups_raw(group(1, 1, [entry(5), entry(5)])))

        assert caught.value.args[0].source == 'Function entries need unique ids.'

    def test_two_groups_may_not_share_an_entry_id(self):
        with refused() as caught:
            validate_function_groups(groups_raw(group(1, 1, [entry(5)]), group(2, 2, [entry(5)])))

        assert caught.value.args[0].source == 'Function entries need unique ids.'

    def test_the_same_entry_data_under_different_ids_is_valid(self):
        validate_function_groups(groups_raw(group(1, 1, [entry(5)]), group(2, 2, [entry(6)])))

    def test_an_invalid_group_record_is_refused(self):
        raw = groups_raw(group(1, 1))
        raw['function_groups'][hex_id(1)]['main_group'] = 99

        with pytest.raises(ValidationError):
            validate_function_groups(raw)

    def test_a_group_after_the_first_one_is_checked_too(self):
        raw = groups_raw(group(1, 1), group(2, 2))
        raw['function_groups'][hex_id(2)]['entries'] = [{'id': 'bad', 'name': 'x', 'dpt': '1.001'}]

        with pytest.raises(ValidationError):
            validate_function_groups(raw)


class TestCatalog:
    def test_a_project_without_groups_gets_the_defaults_in_the_order_of_the_main_groups(self):
        found = group_catalog({})

        assert [g['main_group'] for g in found] == list(range(12))
        assert [g['id'] for g in found] == [group_id(main) for main in range(12)]

    def test_configured_groups_are_sorted_by_main_group(self):
        raw = groups_raw(group(3, 9), group(1, 20), group(2, 4))

        assert [g['main_group'] for g in group_catalog(raw)] == [4, 9, 20]

    def test_an_entry_of_the_catalog_has_a_fingerprint_of_the_group(self):
        raw = two_groups()

        found = group_catalog(raw)[0]

        assert found['fingerprint'] == digest(raw['function_groups'][hex_id(1)])
        assert {k: v for k, v in found.items() if k != 'fingerprint'} == raw['function_groups'][hex_id(1)]

    def test_the_fingerprint_changes_with_the_group(self):
        first = group_catalog(groups_raw(group(1, 1, [entry(5)])))[0]['fingerprint']
        second = group_catalog(groups_raw(group(1, 1, [entry(5, name='Other')])))[0]['fingerprint']

        assert first != second

    def test_an_empty_catalog_stays_empty(self):
        """`{}` is a catalog without any group, not a missing one."""
        assert group_catalog({'function_groups': {}}) == []

    def test_an_invalid_catalog_is_refused(self):
        with refused():
            group_catalog({'function_groups': 'x'})

    def test_the_catalog_is_a_copy(self):
        raw = two_groups()

        group_catalog(raw)[0]['entries'].clear()

        assert len(raw['function_groups'][hex_id(1)]['entries']) == 2

    def test_the_defaults_have_fingerprints_too(self):
        found = group_catalog({})[0]

        assert found['fingerprint'] == digest(default_function_groups()[group_id(0)])


class TestDefinedTrades:
    def test_a_project_without_groups_has_the_default_trades(self):
        assert defined_trades({}) == {number: name for number, name in trades().items()}

    def test_the_trades_of_a_project_are_its_groups(self):
        assert defined_trades(two_groups()) == {1: 'Lighting', 2: 'Shading'}

    def test_a_project_may_define_trades_above_the_defaults(self):
        assert defined_trades(groups_raw(group(1, 31, name='Special'))) == {31: 'Special'}


class TestCreateGroup:
    def entries(self):
        return [{'name': 'Command', 'dpt': '1.001'}, {'name': 'Level', 'dpt': '5.1'}]

    def test_a_new_group_joins_the_project_with_new_ids(self):
        raw = two_groups()

        result, messages, created = create_group(raw, name='Special', main_group=12, entries=self.entries())

        assert HEX.fullmatch(created['id'])
        assert result['function_groups'][created['id']] == created
        assert {hex_id(1), hex_id(2)} < set(result['function_groups'])
        assert (created['name'], created['main_group']) == ('Special', 12)
        assert [(e['name'], e['dpt']) for e in created['entries']] == [('Command', '1.001'), ('Level', '5.001')]
        assert all(HEX.fullmatch(e['id']) for e in created['entries'])
        assert len({e['id'] for e in created['entries']}) == 2
        assert len(messages) == 1

    def test_the_project_is_not_changed_in_place(self):
        raw = two_groups()
        before = copy.deepcopy(raw)

        create_group(raw, name='Special', main_group=12, entries=self.entries())

        assert raw == before

    def test_the_result_does_not_share_data_with_the_project(self):
        raw = two_groups()

        result, _, _ = create_group(raw, name='Special', main_group=12, entries=[])
        result['function_groups'][hex_id(1)]['entries'].clear()

        assert len(raw['function_groups'][hex_id(1)]['entries']) == 2

    def test_a_given_entry_id_is_kept(self):
        _, _, created = create_group({}, name='Special', main_group=12, entries=[
            {'id': hex_id(77), 'name': 'Kept', 'dpt': '1.001'}, {'id': '', 'name': 'Fresh', 'dpt': '1.001'}])

        assert created['entries'][0]['id'] == hex_id(77)
        assert created['entries'][1]['id'] != hex_id(77)
        assert HEX.fullmatch(created['entries'][1]['id'])

    def test_a_project_without_groups_starts_from_the_defaults(self):
        result, _, created = create_group({}, name='Special', main_group=12, entries=[])

        assert len(result['function_groups']) == 13
        assert set(default_function_groups()) < set(result['function_groups'])
        assert created['id'] in result['function_groups']

    def test_the_message_names_the_group_and_counts_the_entries(self):
        _, messages, _ = create_group({}, name='Special', main_group=12, entries=self.entries())

        assert translated(messages[0])
        assert messages[0].values == {'count': 2, 'name': 'Special'}
        assert 'entries' in messages[0].source

    def test_the_message_uses_the_singular_for_one_entry(self):
        _, messages, _ = create_group({}, name='Special', main_group=12, entries=self.entries()[:1])

        assert translated(messages[0])
        assert messages[0].values == {'count': 1, 'name': 'Special'}
        assert 'entry' in messages[0].source and 'entries' not in messages[0].source

    def test_the_ranges_of_the_project_are_not_changed_in_place(self):
        raw = {'group_ranges': {'12': {'name': 'Old', 'group_ranges': {}}}}

        create_group(raw, name='Special', main_group=12, entries=[])

        assert raw == {'group_ranges': {'12': {'name': 'Old', 'group_ranges': {}}}}

    def test_a_group_without_entries_uses_the_plural(self):
        _, messages, _ = create_group({}, name='Special', main_group=12, entries=[])

        assert messages[0].values['count'] == 0
        assert 'entries' in messages[0].source

    def test_the_name_of_the_group_is_cleaned(self):
        _, messages, created = create_group({}, name='  Spe   cial ', main_group=12, entries=[])

        assert created['name'] == 'Spe cial'
        assert messages[0].values['name'] == 'Spe cial'

    def test_the_range_name_of_the_main_group_follows_the_group(self):
        result, _, _ = create_group({}, name='Special', main_group=12, entries=[])

        assert result['group_ranges']['12'] == {'group_ranges': {}, 'name': 'Special'}

    def test_an_existing_range_keeps_its_middle_groups(self):
        raw = {'group_ranges': {'12': {'name': 'Old', 'group_ranges': {'12/1': {'name': 'Middle'}}}}}

        result, _, _ = create_group(raw, name='Special', main_group=12, entries=[])

        assert result['group_ranges']['12'] == {'name': 'Special', 'group_ranges': {'12/1': {'name': 'Middle'}}}

    def test_other_ranges_stay(self):
        raw = {'group_ranges': {'1': {'name': 'Light', 'group_ranges': {}}}}

        result, _, _ = create_group(raw, name='Special', main_group=12, entries=[])

        assert result['group_ranges']['1'] == {'name': 'Light', 'group_ranges': {}}

    def test_the_main_group_must_not_be_taken(self):
        with sentence('Function groups need unique ids and main group numbers.'):
            create_group(two_groups(), name='Again', main_group=1, entries=[])

    def test_the_main_group_must_not_be_taken_by_a_default_group(self):
        with sentence('Function groups need unique ids and main group numbers.'):
            create_group({}, name='Again', main_group=3, entries=[])

    def test_the_entry_ids_must_not_be_taken(self):
        with sentence('Function entries need unique ids.'):
            create_group(groups_raw(group(1, 1, [entry(5)])), name='G', main_group=2,
                         entries=[{'id': hex_id(5), 'name': 'Same', 'dpt': '1.001'}])

    @pytest.mark.parametrize('main', (-1, 32))
    def test_the_main_group_must_lie_between_0_and_31(self, main):
        with pytest.raises(EditError):
            create_group({}, name='G', main_group=main, entries=[])

    @pytest.mark.parametrize('main', (0, 31))
    def test_the_lowest_and_the_highest_main_group_are_accepted(self, main):
        raw = groups_raw(group(1, 5))

        _, _, created = create_group(raw, name='G', main_group=main, entries=[])

        assert created['main_group'] == main

    def test_an_invalid_group_is_reported_with_its_field_and_reason(self):
        with sentence('Please enter a value.'):
            create_group({}, name='', main_group=12, entries=[])

    def test_an_empty_name_after_cleaning_is_refused(self):
        with sentence('The name must not be empty.'):
            create_group({}, name='   ', main_group=12, entries=[])

    def test_an_entry_without_a_name_is_refused(self):
        with pytest.raises(EditError):
            create_group({}, name='G', main_group=12, entries=[{'dpt': '1.001'}])

    def test_an_entry_without_a_data_type_is_refused(self):
        with pytest.raises(EditError):
            create_group({}, name='G', main_group=12, entries=[{'name': 'x'}])

    def test_an_unknown_data_type_is_refused_with_its_text(self):
        with sentence('Please choose a known datapoint type with main and sub type.'):
            create_group({}, name='G', main_group=12, entries=[{'name': 'x', 'dpt': '999.999'}])

    def test_an_entry_that_is_no_record_is_refused(self):
        with pytest.raises(EditError):
            create_group({}, name='G', main_group=12, entries=[{'name': 5, 'dpt': 7}])

    def test_the_text_of_a_refused_group_is_translated(self):
        with sentence('Function groups need unique ids and main group numbers.'):
            create_group(two_groups(), name='Again', main_group=2, entries=[])


class TestUpdateGroup:
    def fingerprint(self, raw, number=1):
        return next(g['fingerprint'] for g in group_catalog(raw) if g['id'] == hex_id(number))

    def test_a_group_is_replaced_by_its_new_definition(self):
        raw = two_groups()

        result, messages, updated = update_group(
            raw, hex_id(1), name='Light', main_group=1, entries=[{'id': hex_id(11), 'name': 'Renamed', 'dpt': '1.001'}],
            expected=self.fingerprint(raw))

        assert result['function_groups'][hex_id(1)] == updated
        assert updated['id'] == hex_id(1)
        assert updated['name'] == 'Light'
        assert updated['entries'] == [entry(11, 'Renamed')]
        assert result['function_groups'][hex_id(2)] == raw['function_groups'][hex_id(2)]
        assert len(messages) == 1

    def test_the_project_is_not_changed_in_place(self):
        raw = two_groups()
        before = copy.deepcopy(raw)

        update_group(raw, hex_id(1), name='Light', main_group=1, entries=[], expected=self.fingerprint(raw))

        assert raw == before

    def test_a_group_may_move_to_a_free_main_group(self):
        raw = two_groups()

        result, _, updated = update_group(raw, hex_id(1), name='Light', main_group=7, entries=[],
                                          expected=self.fingerprint(raw))

        assert result['function_groups'][hex_id(1)]['main_group'] == 7
        assert result['group_ranges']['7']['name'] == 'Light'

    def test_a_group_may_not_take_the_main_group_of_another_one(self):
        raw = two_groups()

        with sentence('Function groups need unique ids and main group numbers.'):
            update_group(raw, hex_id(1), name='Light', main_group=2, entries=[], expected=self.fingerprint(raw))

    def test_the_message_names_the_group_and_counts_the_entries(self):
        raw = two_groups()

        _, messages, _ = update_group(raw, hex_id(1), name='Light', main_group=1,
                                      entries=[{'name': 'A', 'dpt': '1.001'}], expected=self.fingerprint(raw))

        assert translated(messages[0])
        assert messages[0].values == {'count': 1, 'name': 'Light'}
        assert 'entry' in messages[0].source and 'entries' not in messages[0].source

    def test_the_message_uses_the_plural_for_several_entries(self):
        raw = two_groups()

        _, messages, _ = update_group(raw, hex_id(1), name='Light', main_group=1, entries=[
            {'name': 'A', 'dpt': '1.001'}, {'name': 'B', 'dpt': '1.001'}], expected=self.fingerprint(raw))

        assert translated(messages[0])
        assert messages[0].values == {'count': 2, 'name': 'Light'}
        assert 'entries' in messages[0].source

    def test_the_ranges_of_the_project_are_not_changed_in_place(self):
        raw = groups_raw(group(1, 1, name='Lighting'), ranges={'1': {'name': 'Lighting', 'group_ranges': {}}})

        update_group(raw, hex_id(1), name='Light', main_group=1, entries=[], expected=self.fingerprint(raw))

        assert raw['group_ranges'] == {'1': {'name': 'Lighting', 'group_ranges': {}}}

    def test_the_range_name_of_the_main_group_follows_the_group(self):
        raw = groups_raw(group(1, 1, name='Lighting'), ranges={'1': {'name': 'Lighting', 'group_ranges': {'1/1': {}}}})

        result, _, _ = update_group(raw, hex_id(1), name='Light', main_group=1, entries=[],
                                    expected=self.fingerprint(raw))

        assert result['group_ranges']['1'] == {'name': 'Light', 'group_ranges': {'1/1': {}}}

    def test_a_group_that_is_gone_is_refused(self):
        with refused(NotFound):
            update_group(two_groups(), hex_id(9), name='Light', main_group=1, entries=[], expected='x')

    def test_a_group_that_changed_in_the_meantime_is_refused(self):
        raw = two_groups()
        stale = self.fingerprint(raw)
        raw['function_groups'][hex_id(1)]['name'] = 'Changed elsewhere'

        with refused(GroupConflict):
            update_group(raw, hex_id(1), name='Light', main_group=1, entries=[], expected=stale)

    def test_a_missing_group_is_reported_before_the_fingerprint_is_compared(self):
        with refused(NotFound) as caught:
            update_group(two_groups(), hex_id(9), name='Light', main_group=1, entries=[], expected='wrong')

        assert not isinstance(caught.value, GroupConflict)

    def test_a_default_group_of_a_project_without_groups_can_be_edited(self):
        raw = {}
        expected = group_catalog(raw)[1]['fingerprint']

        result, _, updated = update_group(raw, group_id(1), name='Light', main_group=1, entries=[], expected=expected)

        assert len(result['function_groups']) == 12
        assert result['function_groups'][group_id(1)] == updated

    def test_an_invalid_definition_is_refused_with_its_reason(self):
        raw = two_groups()

        with sentence('The name must not be empty.'):
            update_group(raw, hex_id(1), name=' ', main_group=1, entries=[], expected=self.fingerprint(raw))

    def test_the_fingerprint_of_the_result_is_the_new_expectation(self):
        raw = two_groups()
        result, _, _ = update_group(raw, hex_id(1), name='Light', main_group=1, entries=[],
                                    expected=self.fingerprint(raw))

        with refused(GroupConflict):
            update_group(result, hex_id(1), name='Again', main_group=1, entries=[], expected=self.fingerprint(raw))

        assert update_group(result, hex_id(1), name='Again', main_group=1, entries=[],
                            expected=self.fingerprint(result))


class TestDeleteGroup:
    def fingerprint(self, raw, number=1):
        return next(g['fingerprint'] for g in group_catalog(raw) if g['id'] == hex_id(number))

    def test_a_group_is_removed_and_the_others_stay(self):
        raw = two_groups()

        result, messages = delete_group(raw, hex_id(1), expected=self.fingerprint(raw))

        assert set(result['function_groups']) == {hex_id(2)}
        assert result['function_groups'][hex_id(2)] == raw['function_groups'][hex_id(2)]
        assert len(messages) == 1

    def test_the_message_names_the_group(self):
        raw = two_groups()

        _, messages = delete_group(raw, hex_id(1), expected=self.fingerprint(raw))

        assert translated(messages[0])
        assert messages[0].values == {'name': 'Lighting'}

    def test_the_project_is_not_changed_in_place(self):
        raw = two_groups()
        before = copy.deepcopy(raw)

        delete_group(raw, hex_id(1), expected=self.fingerprint(raw))

        assert raw == before

    def test_the_address_ranges_stay(self):
        raw = groups_raw(group(1, 1, name='Lighting'), group(2, 2),
                         ranges={'1': {'name': 'Lighting', 'group_ranges': {}}})

        result, _ = delete_group(raw, hex_id(1), expected=self.fingerprint(raw))

        assert result['group_ranges'] == {'1': {'name': 'Lighting', 'group_ranges': {}}}

    def test_a_project_without_ranges_gets_none(self):
        raw = two_groups()

        result, _ = delete_group(raw, hex_id(1), expected=self.fingerprint(raw))

        assert 'group_ranges' not in result

    def test_a_default_group_can_be_removed_from_a_project_without_groups(self):
        raw = {}
        expected = group_catalog(raw)[0]['fingerprint']

        result, _ = delete_group(raw, group_id(0), expected=expected)

        assert len(result['function_groups']) == 11
        assert group_id(0) not in result['function_groups']
        assert 'function_groups' not in raw

    def test_the_last_group_can_be_removed(self):
        raw = groups_raw(group(1, 1))

        result, _ = delete_group(raw, hex_id(1), expected=self.fingerprint(raw))

        assert result['function_groups'] == {}

    def test_a_group_that_is_gone_is_refused(self):
        with refused(NotFound):
            delete_group(two_groups(), hex_id(9), expected='x')

    def test_a_group_that_changed_in_the_meantime_is_refused(self):
        raw = two_groups()
        stale = self.fingerprint(raw)
        raw['function_groups'][hex_id(1)]['entries'].append(entry(13))

        with refused(GroupConflict):
            delete_group(raw, hex_id(1), expected=stale)

    def test_a_conflict_is_an_edit_error(self):
        assert issubclass(GroupConflict, EditError)
        assert issubclass(NotFound, EditError)
