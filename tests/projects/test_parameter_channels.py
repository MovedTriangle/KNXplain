"""Intents and channel copy of the board "Geräteparameter": proposals computed from the product file and the rows."""
import copy

import pytest

from configuration.activation_xml import MD, MODULE, instance, module_definition, when, with_modules
from configuration.conftest import APP, refused, translated
from downloads.ids import safe_id
from knxplain.products.parameters import describe_parameters, validate_parameters
from knxplain.projects.parameter_channels import (
    DELAY_WORDS, MAX_TARGETS, apply_intent, copy_channel, copy_proposal, dependent_later_note, device_channel_copy,
    _driver, _options_of, _parts, device_intent, device_intent_options)
from projects.parameter_data import (
    FakeConfiguration, FakeStore, channel, make_row, param, product_file, program, ref, switch_on)

C1, C2 = f'{APP}_C1', f'{APP}_C2'
FUNCTION_A, DIM_A, DELAY_A, MODE_A, BROKEN_A = ref(1), ref(2), ref(3), ref(4), ref(6)
FUNCTION_B, DIM_B, DELAY_B, MODE_B, BROKEN_B = ref(11), ref(12), ref(13), ref(14), ref(16)
INFO_A, EXTRA_A, SIDE, SIDE_LEVEL = ref(5), ref(7), ref(8), ref(9)
OFF, DIMMER, SWITCH = '0', '1', '2'


def intent_options(app, channel, rows=None):
    """The intents of a channel under `rows` (default: the manufacturer defaults), as `device_intent_options` finds them."""
    rows = describe_parameters(app, {}) if rows is None else rows
    driver = _driver(app, rows, _parts(channel))
    return [] if driver is None else _options_of(driver)


def lights(*, extra=False, side=False, info=False):
    """Two channels with the same parameters. The driver `Function` (off, dimmer, switch; default dimmer) shows `Dim
    time` and `Delay time` for the dimmer and `Dim time`, `Mode` and `Broken` (a default that is no option) for the
    switch. `extra` adds `Extra` to Channel A only, `side` adds Channel C with a driver `Side` that shows `Side level`
    for the value 1, `info` adds the read-only `Info` to the switch branch of Channel A."""
    first = [(1, 'E3', '1', 'Function', 'Function_0'), (2, 'U8', '5', 'Dim time', 'DimTime_0'),
             (3, 'Time', '10', 'Delay time', 'Delay_0'), (4, 'E3', '0', 'Mode', 'Mode_0'),
             (6, 'E3', '7', 'Broken', 'Broken_0')]
    second = [(number + 10, kind, default, text, name.replace('_0', '_1'))
              for number, kind, default, text, name in first]
    more = [(7, 'U8', '1', 'Extra', 'Extra_0')] * extra
    more += [(5, 'U8', '4', 'Info', 'Info_0', 'Access="Read"')] * info
    more += [(8, 'E3', '0', 'Side', 'Side_2'), (9, 'U8', '3', 'Side level', 'SideLevel_2')] * side

    def body(driver, dim, delay, mode, broken, shown=''):
        return (param(driver) + switch_on(driver, when('1', param(dim), param(delay)),
                                          when('2', param(dim), param(mode), param(broken), shown)))

    dynamic = (channel('C1', 'Channel A', body(1, 2, 3, 4, 6, param(5) if info else '') + (param(7) if extra else ''))
               + channel('C2', 'Channel B', body(11, 12, 13, 14, 16)))
    if side:
        dynamic += channel('C3', 'Channel C', param(8), switch_on(8, when('1', param(9))))
    return program(first + second + more, dynamic=dynamic)


def rows_of(app, draft=None, baseline=None):
    return describe_parameters(app, draft or {}, baseline=baseline or {})


def by_id(rows):
    return {row['id']: row for row in rows}


def patched(rows, key, **changes):
    """A copy of the rows in which the row `key` has the changed fields."""
    new = copy.deepcopy(rows)
    by_id(new)[key].update(changes)
    return new


def values_of(options):
    return [option['value'] for option in options]


class TestIntentOptions:
    def test_the_options_of_the_driver_parameter_are_the_intents_of_the_channel(self):
        options = intent_options(lights(), [C1])

        assert options == [{'parameter_id': FUNCTION_A, 'value': '0', 'label': 'off'},
                           {'parameter_id': FUNCTION_A, 'value': '1', 'label': 'dimmer'},
                           {'parameter_id': FUNCTION_A, 'value': '2', 'label': 'switch'}]

    def test_every_channel_has_its_own_driver(self):
        assert {o['parameter_id'] for o in intent_options(lights(), [C2])} == {FUNCTION_B}

    @pytest.mark.parametrize('make', [
        lambda: C1, lambda: [C1], lambda: (C1,), lambda: [f' {C1} '], lambda: [C1, ' '], lambda: ['', C1]],
        ids=['text', 'list', 'tuple', 'padded', 'blank-after', 'blank-before'])
    def test_a_channel_is_given_as_one_id_as_a_list_or_as_a_tuple(self, make):
        assert values_of(intent_options(lights(), make())) == ['0', '1', '2']

    @pytest.mark.parametrize('channel_ids', [None, '', ' ', (), 5, ('',), 'nothing', ('nothing',), (C1, 'nothing')],
                             ids=safe_id)
    def test_an_unknown_or_empty_channel_has_no_intents(self, channel_ids):
        assert intent_options(lights(), channel_ids) == []

    def test_the_rows_default_to_the_manufacturer_defaults(self):
        app = lights()

        assert intent_options(app, [C1]) == intent_options(app, [C1], rows_of(app))

    def test_a_channel_that_shows_only_its_driver_has_no_intents(self):
        app = lights()

        assert intent_options(app, [C1], rows_of(app, {FUNCTION_A: OFF})) == []

    def test_the_values_of_the_rows_decide_which_parameters_are_visible_in_the_channel(self):
        app = lights()

        assert values_of(intent_options(app, [C1], rows_of(app, {FUNCTION_A: SWITCH}))) == ['0', '1', '2']

    def test_a_text_of_an_option_that_is_empty_is_replaced_by_its_value(self):
        app = lights()
        rows = rows_of(app)
        by_id(rows)[FUNCTION_A]['options'] = [{'value': '0', 'text': ''}, {'value': '1', 'text': ' on '},
                                              {'value': '2'}]

        assert [o['label'] for o in intent_options(app, [C1], rows)] == ['0', 'on', '2']

    def test_an_option_without_a_text_value_or_that_is_no_dictionary_is_left_out(self):
        app = lights()
        rows = rows_of(app)
        by_id(rows)[FUNCTION_A]['options'] = [{'value': '0', 'text': 'off'}, {'text': 'no value'}, 'junk',
                                              {'value': 1, 'text': 'number'}, {'value': '2', 'text': 'switch'}]

        assert values_of(intent_options(app, [C1], rows)) == ['0', '2']

    @pytest.mark.parametrize('make', [
        lambda: {'kind': 'integer'}, lambda: {'editable': False}, lambda: {'editable': 'yes'},
        lambda: {'visible': False}, lambda: {'visible': 1}, lambda: {'options': None}, lambda: {'options': 'abc'},
        lambda: {'options': [{'value': '0'}]}],
        ids=['integer', 'not-editable', 'editable-text', 'hidden', 'visible-number', 'no-options', 'text-options',
             'one-option'])
    def test_a_driver_that_is_no_visible_editable_enumeration_with_a_choice_is_no_intent(self, make):
        app = lights()

        assert intent_options(app, [C1], patched(rows_of(app), FUNCTION_A, **make())) == []

    def test_a_driver_with_two_options_is_an_intent(self):
        app = lights()
        rows = patched(rows_of(app), FUNCTION_A, options=[{'value': '0', 'text': 'off'}, {'value': '1', 'text': 'on'}])

        assert values_of(intent_options(app, [C1], rows)) == ['0', '1']

    def test_the_driver_row_must_be_present_in_the_rows(self):
        app = lights()
        rows = [row for row in rows_of(app) if row['id'] != FUNCTION_A]

        assert intent_options(app, [C1], rows) == []

    def test_a_visible_parameter_of_the_channel_that_no_choose_encloses_means_no_intent(self):
        app = lights()
        rows = rows_of(app) + [make_row('M-other_R-77', path=((C1, 'Channel A'),), kind='integer')]

        assert intent_options(app, [C1], rows) == []

    def test_a_hidden_parameter_of_the_channel_does_not_matter(self):
        app = lights()
        rows = rows_of(app) + [make_row('M-other_R-77', path=((C1, 'Channel A'),), kind='integer', visible=False)]

        assert values_of(intent_options(app, [C1], rows)) == ['0', '1', '2']

    def test_a_visible_parameter_of_another_channel_does_not_matter(self):
        app = lights()
        rows = rows_of(app) + [make_row('M-other_R-77', path=((C2, 'Channel B'),), kind='integer')]

        assert values_of(intent_options(app, [C1], rows)) == ['0', '1', '2']

    def test_a_parameter_without_a_visible_flag_of_exactly_true_is_not_a_member(self):
        app = lights()
        rows = rows_of(app) + [make_row('M-other_R-77', path=((C1, 'Channel A'),), kind='integer', visible='yes')]

        assert values_of(intent_options(app, [C1], rows)) == ['0', '1', '2']


class TestDriverChoice:
    """Apps whose drivers lie outside the channel, so that more than one choose can enclose it."""

    def nested(self, *, inner_first=True):
        """The parameters 1 and 4 (enumerations) outside every channel. The channel holds the parameters 2 and 3 inside
        a choose on 1 that holds a choose on 4."""
        parameters = [(1, 'E3', '1', 'Outer', 'Outer'), (4, 'E3', '1', 'Inner', 'Inner'),
                      (2, 'U8', '5', 'First', 'First_0'), (3, 'U8', '6', 'Second', 'Second_0')]
        inside = switch_on(4, when('1', param(2), param(3)))
        dynamic = param(1) + param(4) + channel('C1', 'Channel A', switch_on(1, when('1', inside)))
        return program(parameters, dynamic=dynamic)

    def test_the_innermost_choose_that_encloses_the_whole_channel_gives_the_driver(self):
        options = intent_options(self.nested(), [C1])

        assert {o['parameter_id'] for o in options} == {ref(4)} and values_of(options) == ['0', '1', '2']

    def test_the_outer_driver_is_not_taken_when_an_inner_one_encloses_the_same_parameters(self):
        assert ref(1) not in {o['parameter_id'] for o in intent_options(self.nested(), [C1])}

    def test_with_two_chooses_of_the_same_depth_the_first_in_sorted_order_wins(self):
        parameters = [(1, 'E3', '1', 'First', 'First'), (4, 'E3', '1', 'Second', 'Second'),
                      (2, 'U8', '5', 'One', 'One_0'), (3, 'U8', '6', 'Two', 'Two_0')]
        crossed = (switch_on(1, when('1', switch_on(4, when('1', param(2)))))
                   + switch_on(4, when('1', switch_on(1, when('1', param(3))))))
        app = program(parameters, dynamic=param(1) + param(4) + channel('C1', 'Channel A', crossed))

        assert {o['parameter_id'] for o in intent_options(app, [C1])} == {ref(1)}

    def test_a_choose_on_a_parameter_that_also_encloses_a_parameter_outside_the_channel_is_no_intent(self):
        parameters = [(1, 'E3', '1', 'Driver', 'Driver'), (2, 'U8', '5', 'In', 'In_0'), (3, 'U8', '6', 'Out', 'Out_1')]
        dynamic = (param(1) + channel('C1', 'Channel A', switch_on(1, when('1', param(2))))
                   + channel('C2', 'Channel B', switch_on(1, when('1', param(3)))))
        app = program(parameters, dynamic=dynamic)

        assert intent_options(app, [C1]) == [] and intent_options(app, [C2]) == []

    def test_a_hidden_parameter_outside_the_channel_does_not_stop_the_intent(self):
        parameters = [(1, 'E3', '1', 'Driver', 'Driver'), (2, 'U8', '5', 'In', 'In_0'), (3, 'U8', '6', 'Out', 'Out_1')]
        dynamic = (param(1) + channel('C1', 'Channel A', switch_on(1, when('1', param(2))))
                   + channel('C2', 'Channel B', switch_on(1, when('2', param(3)))))
        app = program(parameters, dynamic=dynamic)

        assert {o['parameter_id'] for o in intent_options(app, [C1])} == {ref(1)}

    def test_the_driver_itself_outside_the_channel_does_not_count_as_reaching_outside(self):
        app = self.nested()

        assert intent_options(app, [C1])

    def test_a_choose_on_a_parameter_that_sits_in_its_own_choose_gives_no_intent(self):
        parameters = [(1, 'E3', '1', 'Selfish', 'Selfish_0')]
        app = program(parameters, dynamic=channel('C1', 'Channel A', switch_on(1, when('1', param(1)))))

        assert intent_options(app, [C1]) == []

    def test_a_driver_outside_every_group_is_found_for_the_channel_below_its_choose(self):
        parameters = [(1, 'E3', '1', 'Driver', 'Driver'), (2, 'U8', '5', 'In', 'In_0')]
        app = program(parameters, dynamic=param(1) + switch_on(1, when('1', channel('C1', 'Channel A', param(2)))))

        assert {o['parameter_id'] for o in intent_options(app, [C1])} == {ref(1)}

    def test_an_assignment_changes_the_values_under_which_the_chooses_are_walked(self):
        parameters = [(1, 'E3', '0', 'Driver', 'Driver_0'), (2, 'U8', '5', 'In', 'In_0')]
        assign = f'<Assign TargetParamRefRef="{ref(1)}" Value="1"/>'
        dynamic = channel('C1', 'Channel A', param(1), assign, switch_on(1, when('1', param(2))))
        app = program(parameters, dynamic=dynamic)

        assert {o['parameter_id'] for o in intent_options(app, [C1])} == {ref(1)}

    def test_a_parameter_that_is_hidden_by_access_none_is_not_walked(self):
        parameters = [(1, 'E3', '1', 'Driver', 'Driver_0'), (2, 'U8', '5', 'In', 'In_0'),
                      (3, 'U8', '6', 'Out', 'Out_0')]
        hidden = f'<ParameterBlock Id="{APP}_B9" Text="Hidden" Access="None">{param(3)}</ParameterBlock>'
        dynamic = channel('C1', 'Channel A', param(1), switch_on(1, when('1', param(2), hidden)))
        app = program(parameters, dynamic=dynamic)

        assert {o['parameter_id'] for o in intent_options(app, [C1])} == {ref(1)}

    def test_a_hidden_element_does_not_replace_the_place_of_a_parameter_that_is_shown(self):
        parameters = [(1, 'E3', '1', 'Driver', 'Driver_0'), (2, 'U8', '5', 'In', 'In_0')]
        again = f'<ParameterBlock Id="{APP}_B9" Text="Again" Access="None">{param(2)}</ParameterBlock>'
        dynamic = channel('C1', 'Channel A', param(1), switch_on(1, when('1', param(2))), again)
        app = program(parameters, dynamic=dynamic)

        assert {o['parameter_id'] for o in intent_options(app, [C1])} == {ref(1)}

    def test_a_hidden_element_does_not_stop_the_walk_of_the_elements_after_it(self):
        parameters = [(1, 'E3', '1', 'Driver', 'Driver_0'), (2, 'U8', '5', 'In', 'In_0')]
        hidden = f'<ParameterBlock Id="{APP}_B9" Text="Hidden" Access="None"/>'
        app = program(parameters, dynamic=channel('C1', 'Channel A', hidden, param(1),
                                                  switch_on(1, when('1', param(2)))))

        assert {o['parameter_id'] for o in intent_options(app, [C1])} == {ref(1)}

    def test_the_walk_does_not_depend_on_the_xml_namespace(self):
        parameters = [(1, 'E3', '1', 'Driver', 'Driver_0'), (2, 'U8', '5', 'In', 'In_0')]
        app = program(parameters, dynamic=channel('C1', 'Channel A', param(1), switch_on(1, when('1', param(2)))),
                      plain=True)

        assert {o['parameter_id'] for o in intent_options(app, [C1])} == {ref(1)}

    def test_a_choose_without_a_parameter_does_not_disturb_the_other_chooses(self):
        parameters = [(1, 'E3', '1', 'Driver', 'Driver_0'), (2, 'U8', '5', 'In', 'In_0'),
                      (3, 'U8', '6', 'Other', 'O_0')]
        blank = f'<choose><when default="true">{param(3)}</when></choose>'
        body = param(1) + switch_on(1, when('1', param(2))) + blank
        app = program(parameters, dynamic=channel('C1', 'Channel A', body))

        assert intent_options(app, [C1]) == []

    def test_a_choose_that_does_not_enclose_everything_does_not_stop_the_search_for_a_better_one(self):
        parameters = [(1, 'E3', '1', 'First', 'First'), (4, 'E3', '1', 'Second', 'Second'),
                      (2, 'U8', '5', 'One', 'One_0'), (3, 'U8', '6', 'Two', 'Two_0')]
        inner = param(2) + switch_on(1, when('1', param(3)))
        dynamic = param(1) + param(4) + channel('C1', 'Channel A', switch_on(4, when('1', inner)))
        app = program(parameters, dynamic=dynamic)

        assert {o['parameter_id'] for o in intent_options(app, [C1])} == {ref(4)}

    def test_the_driver_inside_its_own_choose_is_no_parameter_that_the_choose_reaches_outside_with(self):
        parameters = [(1, 'E3', '1', 'Driver', 'Driver'), (2, 'U8', '5', 'In', 'In_0')]
        dynamic = switch_on(1, when('1', param(1), channel('C1', 'Channel A', param(2))))
        app = program(parameters, dynamic=dynamic)

        assert {o['parameter_id'] for o in intent_options(app, [C1])} == {ref(1)}

    def test_a_choose_that_is_hidden_by_access_none_gives_no_enclosure(self):
        parameters = [(1, 'E3', '1', 'Driver', 'Driver_0'), (2, 'U8', '5', 'In', 'In_0')]
        hidden = f'<choose ParamRefId="{ref(1)}" Access="None"><when test="1">{param(2)}</when></choose>'
        app = program(parameters, dynamic=channel('C1', 'Channel A', param(1), hidden))

        assert intent_options(app, [C1]) == []


class TestModulesInChannels:
    def module_app(self):
        """A channel with one instance of the module MD. Its driver `Mode` shows `Level` for the value 1."""
        static = (f'<ParameterTypes><ParameterType Id="{MD}_PT-1"><TypeRestriction Base="Value" SizeInBit="8">'
                  f'<Enumeration Text="a" Value="0"/><Enumeration Text="b" Value="1"/></TypeRestriction>'
                  f'</ParameterType><ParameterType Id="{MD}_PT-2"><TypeNumber Type="unsignedInt" SizeInBit="8" '
                  f'minInclusive="0" maxInclusive="9"/></ParameterType></ParameterTypes>'
                  f'<Parameters><Parameter Id="{MD}_P-1" Name="Mode" ParameterType="{MD}_PT-1" Value="1" Text="Mode"/>'
                  f'<Parameter Id="{MD}_P-2" Name="Level" ParameterType="{MD}_PT-2" Value="3" Text="Level"/>'
                  f'</Parameters><ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/>'
                  f'<ParameterRef Id="{MD}_R-2" RefId="{MD}_P-2"/></ParameterRefs>')
        inside = (f'<ParameterRefRef RefId="{MD}_R-1"/><choose ParamRefId="{MD}_R-1"><when test="1">'
                  f'<ParameterRefRef RefId="{MD}_R-2"/></when></choose>')
        module = f'<Module Id="{MODULE}" RefId="{MD}"/>'
        return with_modules(module_definition(static, inside), static='', dynamic=channel('C1', 'Channel A', module))

    def test_the_driver_of_a_module_in_the_channel_is_found(self):
        app = self.module_app()

        options = intent_options(app, [C1])

        assert {o['parameter_id'] for o in options} == {instance(MODULE, 'R-1')} and values_of(options) == ['0', '1']

    def test_the_values_of_the_module_decide_its_visible_parameters(self):
        app = self.module_app()
        rows = rows_of(app, {instance(MODULE, 'R-1'): '0'})

        assert intent_options(app, [C1], rows) == []

    def test_a_module_that_the_product_does_not_define_places_nothing(self):
        app = with_modules(module_definition('', ''), static='',
                           dynamic=channel('C1', 'Channel A', f'<Module Id="M-x" RefId="{APP}_MD-unknown"/>'))

        assert intent_options(app, [C1]) == []

    def test_a_product_without_module_definitions_places_no_module(self):
        app = program((), dynamic=channel('C1', 'Channel A', f'<Module Id="M-x" RefId="{APP}_MD-1"/>'))

        assert intent_options(app, [C1]) == []

    def test_a_module_without_static_part_or_parameter_references_does_not_disturb(self):
        definition = (f'<ModuleDef Id="{MD}" Name="m"><Arguments/><Dynamic/></ModuleDef>')
        placed = channel('C1', 'Channel A', f'<Module Id="{MODULE}" RefId="{MD}"/>')
        bare = with_modules(definition, static='', dynamic=placed)
        no_refs = with_modules(module_definition('<ParameterTypes/>', ''), static='', dynamic=placed)

        assert intent_options(bare, [C1]) == [] and intent_options(no_refs, [C1]) == []


def intent(value, parameter=FUNCTION_A):
    return {'parameter_id': parameter, 'value': value}


def apply(app, value, *, draft=None, baseline=None, channel_ids=(C1,), parameter=FUNCTION_A):
    return apply_intent(app, rows_of(app, draft, baseline), list(channel_ids), intent(value, parameter), baseline or {})


class TestApplyIntent:
    def test_the_driver_gets_the_value_and_the_newly_visible_parameters_their_defaults(self):
        result = apply(lights(), SWITCH)

        assert result['set'] == {FUNCTION_A: SWITCH, MODE_A: '0'}
        assert result['defaults_applied'] == [MODE_A]
        assert result['label'] == 'switch'

    def test_a_default_that_the_validator_refuses_is_listed_as_rejected_with_its_text(self):
        result = apply(lights(), SWITCH)

        assert [entry['id'] for entry in result['rejected']] == [BROKEN_A]
        assert result['rejected'][0]['label'] == 'Broken' and isinstance(result['rejected'][0]['reason'], str)
        assert result['rejected'][0]['reason']

    def test_the_parameters_of_the_channel_that_the_intent_hides_are_listed_as_hidden(self):
        result = apply(lights(), SWITCH)

        assert result['hidden'] == [DELAY_A]

    def test_the_driver_itself_is_never_hidden(self):
        result = apply(lights(), OFF)

        assert FUNCTION_A not in result['hidden'] and result['hidden'] == [DIM_A, DELAY_A]

    def test_the_other_channel_is_not_touched(self):
        result = apply(lights(), SWITCH)

        assert not {DIM_B, DELAY_B, MODE_B, FUNCTION_B} & set(result['hidden']) and FUNCTION_B not in result['set']

    def test_no_default_is_applied_when_nothing_becomes_visible(self):
        result = apply(lights(), OFF)

        assert result['set'] == {FUNCTION_A: OFF} and result['defaults_applied'] == [] and result['rejected'] == []

    def test_a_value_of_the_channel_that_differs_from_its_default_and_stays_visible_is_kept(self):
        app = lights()

        result = apply(app, SWITCH, draft={DIM_A: '9'})

        assert result['kept'] == [DIM_A] and DIM_A not in result['set']

    def test_a_value_of_the_device_that_differs_from_its_default_is_kept_too(self):
        app = lights()

        result = apply(app, SWITCH, baseline={DIM_A: '9'})

        assert result['kept'] == [DIM_A]

    def test_a_changed_value_of_a_parameter_that_the_intent_hides_is_not_kept(self):
        result = apply(lights(), SWITCH, draft={DELAY_A: '20'})

        assert result['kept'] == [] and result['hidden'] == [DELAY_A]

    def test_the_draft_values_that_the_intent_hides_leave_the_draft(self):
        result = apply(lights(), SWITCH, draft={DELAY_A: '20', DIM_A: '9'})

        assert result['removed'] == [DELAY_A]

    def test_the_draft_values_that_stay_usable_are_not_removed(self):
        result = apply(lights(), SWITCH, draft={DIM_A: '9'})

        assert result['removed'] == []

    def test_a_draft_value_of_another_channel_is_not_removed(self):
        result = apply(lights(), SWITCH, draft={DELAY_B: '20'})

        assert result['removed'] == []

    def test_a_parameter_that_is_already_changed_does_not_get_its_default_again(self):
        app = lights()
        rows = rows_of(app, {MODE_A: '1'})
        rows = patched(rows, MODE_A, visible=True)

        result = apply_intent(app, rows, [C1], intent(SWITCH), {})

        assert MODE_A not in result['defaults_applied']

    def test_choosing_the_value_that_is_set_changes_nothing(self):
        result = apply(lights(), DIMMER)

        assert result == {'set': {}, 'defaults_applied': [], 'kept': [], 'rejected': [], 'removed': [], 'hidden': [],
                          'label': 'dimmer'}

    def test_choosing_the_set_value_lists_the_changed_parameters_that_stay(self):
        result = apply(lights(), DIMMER, draft={DIM_A: '9', DELAY_B: '20'})

        assert result['kept'] == [DIM_A]

    def test_choosing_the_set_value_does_not_list_the_driver_as_kept(self):
        result = apply(lights(), DIMMER, draft={FUNCTION_A: DIMMER, DIM_A: '9'})
        rows = rows_of(lights(), {FUNCTION_A: DIMMER, DIM_A: '9'})
        changed_driver = patched(rows, FUNCTION_A, default='0')

        again = apply_intent(lights(), changed_driver, [C1], intent(DIMMER), {})

        assert result['kept'] == [DIM_A] and again['kept'] == [DIM_A]

    def test_the_value_of_the_driver_in_a_draft_counts_as_its_current_value(self):
        result = apply(lights(), DIMMER, draft={FUNCTION_A: SWITCH})

        assert result['set'] == {FUNCTION_A: DIMMER, DELAY_A: '10'} and result['defaults_applied'] == [DELAY_A]
        assert result['removed'] == []

    def test_the_channel_may_be_one_text(self):
        app = lights()

        result = apply_intent(app, rows_of(app), C1, intent(SWITCH), {})

        assert result['set'][FUNCTION_A] == SWITCH

    def test_a_channel_without_intents_is_refused(self):
        app = lights()

        with refused():
            apply_intent(app, rows_of(app), ['nothing'], intent(SWITCH), {})

    def test_another_parameter_is_no_intent_of_the_channel(self):
        app = lights()

        with refused():
            apply_intent(app, rows_of(app), [C1], intent(SWITCH, DIM_A), {})

    def test_a_value_that_is_no_option_is_refused(self):
        app = lights()

        with refused():
            apply_intent(app, rows_of(app), [C1], intent('9'), {})

    @pytest.mark.parametrize('wanted', [None, 'text', 5, ('x',)], ids=safe_id)
    def test_an_intent_that_is_no_dictionary_is_refused(self, wanted):
        app = lights()

        with refused():
            apply_intent(app, rows_of(app), [C1], wanted, {})

    def test_the_two_refusals_answer_with_different_texts(self):
        app = lights()
        with refused() as nothing:
            apply_intent(app, rows_of(app), ['nothing'], intent(SWITCH), {})
        with refused() as choice:
            apply_intent(app, rows_of(app), [C1], intent('9'), {})
        with refused() as parameter:
            apply_intent(app, rows_of(app), [C1], intent(SWITCH, DIM_A), {})

        sources = {nothing.value.args[0].source, choice.value.args[0].source}
        assert len(sources) == 2 and parameter.value.args[0].source == choice.value.args[0].source

    def test_the_reason_of_a_rejected_value_is_the_text_of_the_validator(self):
        app = lights()
        with pytest.raises(ValueError) as expected:
            validate_parameters(app, {FUNCTION_A: SWITCH, MODE_A: '0', BROKEN_A: '7'})

        assert apply(app, SWITCH)['rejected'][0]['reason'] == str(expected.value)

    def test_a_parameter_that_cannot_be_edited_gets_no_default(self):
        result = apply(lights(info=True), SWITCH)

        assert INFO_A not in result['set'] and INFO_A not in result['defaults_applied']
        assert INFO_A not in [entry['id'] for entry in result['rejected']]

    def test_a_newly_visible_parameter_that_the_device_holds_with_another_value_keeps_that_value(self):
        result = apply(lights(), SWITCH, baseline={MODE_A: '1'})

        assert MODE_A not in result['set'] and MODE_A not in result['defaults_applied']
        assert result['kept'] == [MODE_A]

    def test_a_draft_value_that_the_device_state_keeps_visible_stays_in_the_draft(self):
        app = lights(side=True)

        result = apply(app, SWITCH, draft={SIDE_LEVEL: '4'}, baseline={SIDE: '1'})

        assert result['removed'] == [] and result['set'][FUNCTION_A] == SWITCH

    def test_the_proposal_is_validated_with_the_state_of_the_device(self):
        app = lights(side=True)

        result = apply(app, SWITCH, draft={SIDE_LEVEL: '4'}, baseline={SIDE: '1'})

        assert result['set'] == {FUNCTION_A: SWITCH, MODE_A: '0'}
        assert [entry['id'] for entry in result['rejected']] == [BROKEN_A]

    def test_the_rows_and_the_draft_are_not_changed(self):
        app = lights()
        rows = rows_of(app, {DIM_A: '9'})
        before = copy.deepcopy(rows)

        apply_intent(app, rows, [C1], intent(SWITCH), {})

        assert rows == before

    def test_a_rejected_entry_has_its_id_label_and_reason(self):
        entry = apply(lights(), SWITCH)['rejected'][0]

        assert set(entry) == {'id', 'label', 'reason'}

    def test_the_result_has_exactly_these_fields(self):
        assert set(apply(lights(), SWITCH)) == {'set', 'defaults_applied', 'kept', 'rejected', 'removed', 'hidden',
                                                'label'}

    def test_the_proposal_is_valid_together_with_the_draft(self):
        app = lights()
        result = apply(app, SWITCH, draft={DIM_A: '9'})

        validate_parameters(app, {DIM_A: '9', **result['set']})

    def test_values_of_the_draft_are_checked_together_with_the_proposal(self):
        app = lights()
        rows = rows_of(app, {DIM_A: '9'})

        result = apply_intent(app, rows, [C1], intent(SWITCH), {})

        assert FUNCTION_A in result['set'] and result['removed'] == []

    def test_a_refused_value_does_not_stop_the_others(self):
        result = apply(lights(), SWITCH)

        assert FUNCTION_A in result['set'] and MODE_A in result['set'] and BROKEN_A not in result['set']

    def test_a_draft_that_is_invalid_on_its_own_rejects_every_value(self):
        app = lights()
        rows = rows_of(app, {DIM_A: '999'})

        result = apply_intent(app, rows, [C1], intent(SWITCH), {})

        assert result['set'] == {} and {FUNCTION_A, MODE_A, BROKEN_A} <= {e['id'] for e in result['rejected']}
        assert result['defaults_applied'] == []


# ---- copy of a channel on hand-made rows ---------------------------------------------------------------------------

A_PATH, B_PATH = (('c1', 'Channel A'),), (('c2', 'Channel B'),)


def source_row(identifier, label, value, *, name=..., **more):
    fields = {'path': A_PATH, 'text': label, 'name': f'{label}_0' if name is ... else name, 'default': '0',
              'value': value, 'kind': 'integer', **more}
    return make_row(identifier, **fields)


def target_row(identifier, label, value, *, name=..., **more):
    fields = {'path': B_PATH, 'text': label, 'name': f'{label}_1' if name is ... else name, 'default': '0',
              'value': value, 'kind': 'integer', **more}
    return make_row(identifier, **fields)


def copied(rows, source=('c1',), targets=(('c2',),), include_delays=True):
    return copy_channel(rows, list(source), [list(target) for target in targets], include_delays)


class TestCopiedValues:
    def test_a_value_that_differs_from_the_target_is_proposed_for_the_matching_parameter(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3')]

        assert copied(rows) == {'values': {'t1': '7'}, 'skipped': [], 'reset': []}

    def test_a_value_that_the_target_already_has_is_not_proposed(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '7')]

        assert copied(rows)['values'] == {}

    def test_a_value_that_the_device_of_the_target_already_holds_is_not_proposed(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3', device_value='7')]

        assert copied(rows)['values'] == {}

    def test_a_target_draft_that_hides_the_device_value_of_the_source_is_reset(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3', device_value='7', proposed=True)]

        result = copied(rows)

        assert result['values'] == {} and result['reset'] == ['t1']

    def test_a_target_value_that_is_no_draft_is_not_reset(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3', device_value='7')]

        assert copied(rows)['reset'] == []

    def test_a_target_whose_value_already_is_the_source_value_is_not_reset(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '7', device_value='7', proposed=True)]

        assert copied(rows)['reset'] == []

    def test_every_matching_parameter_is_copied(self):
        rows = [source_row('s1', 'Level', '7'), source_row('s2', 'Speed', '8'),
                target_row('t1', 'Level', '3'), target_row('t2', 'Speed', '4')]

        assert copied(rows)['values'] == {'t1': '7', 't2': '8'}

    def test_the_parameters_are_matched_by_the_name_without_the_channel_index(self):
        rows = [source_row('s1', 'x', '7', name='OnDelay_0'), target_row('t1', 'x', '3', name='OnDelay_1'),
                source_row('s2', 'x', '5', name=' Level_12 '), target_row('t2', 'x', '3', name='Level_7')]

        assert copied(rows)['values'] == {'t1': '7', 't2': '5'}

    @pytest.mark.parametrize('source_name, target_name, matches', [
        ('Name', 'Name', True), ('Name_0', 'Name', True), ('Name', 'Name_9', True), ('Name2', 'Name', False),
        ('A_1_2', 'A_1_3', True), ('A_1_2', 'A_9_3', False), ('Name_0x', 'Name_1x', False),
        ('Other_0', 'Name_1', False), ('name_0', 'Name_1', False)], ids=safe_id)
    def test_the_definition_is_the_name_without_a_trailing_number(self, source_name, target_name, matches):
        rows = [source_row('s1', 'x', '7', name=source_name), target_row('t1', 'x', '3', name=target_name)]

        assert (copied(rows)['values'] == {'t1': '7'}) is matches

    @pytest.mark.parametrize('name', [None, '', '   ', '_0', ' _12 ', 5], ids=safe_id)
    def test_a_parameter_without_a_usable_name_has_no_counterpart(self, name):
        rows = [source_row('s1', 'Level', '7', name=name), target_row('t1', 'Level', '3', name=name)]

        result = copied(rows)

        assert result['values'] == {} and [entry['id'] for entry in result['skipped']] == ['s1']

    def test_a_name_with_blanks_around_it_matches_the_clean_name(self):
        rows = [source_row('s1', 'Level', '7', name='  Level_0 '), target_row('t1', 'Level', '3', name='Level')]

        assert copied(rows)['values'] == {'t1': '7'}

    def test_a_source_without_a_value_or_that_cannot_be_edited_is_left_out_without_a_note(self):
        rows = [make_row('s1', path=A_PATH, name='A_0', value=None, default=None),
                source_row('s2', 'B', '7', editable=False),
                source_row('s3', 'C', '7', editable='yes'), source_row('s4', 'D', '7', visible=False),
                target_row('t1', 'A', '3'), target_row('t2', 'B', '3'), target_row('t3', 'C', '3'),
                target_row('t4', 'D', '3')]
        rows[0]['value'] = None

        assert copied(rows) == {'values': {}, 'skipped': [], 'reset': []}

    def test_a_source_that_is_left_out_does_not_stop_the_sources_after_it(self):
        rows = [make_row('s0', path=A_PATH, name='A_0', value=None, default=None),
                source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3')]
        rows[0]['value'] = None

        assert copied(rows)['values'] == {'t1': '7'}

    def test_a_label_that_is_skipped_does_not_stop_the_sources_after_it(self):
        rows = [make_row('s0', path=A_PATH, text='Name', name='Name_0', kind='text', default='x'),
                source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3')]

        result = copied(rows)

        assert result['values'] == {'t1': '7'} and [entry['id'] for entry in result['skipped']] == ['s0']

    def test_a_target_that_is_hidden_is_no_counterpart(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3', visible=False)]

        result = copied(rows)

        assert result['values'] == {} and len(result['skipped']) == 1

    def test_a_target_that_cannot_be_edited_still_takes_part(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3', editable=False)]

        assert copied(rows)['values'] == {'t1': '7'}

    def test_a_target_row_without_a_usable_name_does_not_disturb(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t0', 'x', '1', name=None), target_row('t1', 'Level', '3'),
                target_row('t2', 'y', '1', name='')]

        assert copied(rows)['values'] == {'t1': '7'}


class TestSkippedValues:
    def test_a_parameter_without_a_counterpart_is_skipped_with_the_labels_of_both_channels(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t1', 'Other', '3')]

        result = copied(rows)

        assert result['values'] == {}
        assert len(result['skipped']) == 1
        entry = result['skipped'][0]
        assert (entry['id'], entry['label'], entry['channel'], entry['channel_ids']) == (
            's1', 'Level', ['Channel B'], ['c2'])
        assert translated(entry['reason'])

    def test_several_counterparts_are_skipped_and_none_is_guessed(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3'),
                target_row('t2', 'Level', '4', path=B_PATH)]

        result = copied(rows)

        assert result['values'] == {} and [entry['id'] for entry in result['skipped']] == ['s1']

    def test_a_counterpart_with_another_kind_is_skipped(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3', kind='text')]
        rows[1]['kind'] = 'float'

        assert copied(rows)['values'] == {} and len(copied(rows)['skipped']) == 1

    def test_a_counterpart_with_another_range_is_skipped(self):
        low = [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3', max='100')]
        high = [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3', min='1')]

        assert copied(low)['values'] == {} and copied(high)['values'] == {}
        assert len(copied(low)['skipped']) == 1 and len(copied(high)['skipped']) == 1

    def test_a_counterpart_with_other_options_is_skipped(self):
        def enum(maker, identifier, values, value):
            return maker(identifier, 'Mode', value, kind='enum', options=[{'value': v, 'text': v} for v in values])

        same = [enum(source_row, 's1', '01', '1'), enum(target_row, 't1', '01', '0')]
        other = [enum(source_row, 's1', '01', '1'), enum(target_row, 't1', '012', '0')]
        order = [enum(source_row, 's1', '01', '1'), enum(target_row, 't1', '10', '0')]

        assert copied(same)['values'] == {'t1': '1'}
        assert copied(other)['values'] == {} and copied(order)['values'] == {}
        assert len(copied(other)['skipped']) == 1 and len(copied(order)['skipped']) == 1

    def test_options_that_are_no_dictionaries_are_ignored_when_the_definitions_are_compared(self):
        source = source_row('s1', 'Mode', '1', kind='enum', options=[{'value': '0'}, 'junk', {'value': '1'}])
        target = target_row('t1', 'Mode', '0', kind='enum', options=[{'value': '0'}, {'value': '1'}])

        assert copied([source, target])['values'] == {'t1': '1'}

    def test_missing_options_equal_empty_options(self):
        source = source_row('s1', 'Level', '7', options=None)
        target = target_row('t1', 'Level', '3')
        target.pop('options', None)

        assert copied([source, target])['values'] == {'t1': '7'}

    def test_the_three_reasons_differ(self):
        missing = copied([source_row('s1', 'Level', '7')])['skipped'][0]['reason']
        several = copied([source_row('s1', 'Level', '7'), target_row('t1', 'Level', '1'),
                        target_row('t2', 'Level', '2')])['skipped'][0]['reason']
        narrow = copied([source_row('s1', 'Level', '7'), target_row('t1', 'Level', '1', max='9')])
        range_ = narrow['skipped'][0]['reason']

        assert len({missing.source, several.source, range_.source}) == 3
        assert all(translated(reason) for reason in (missing, several, range_))

    def test_a_target_without_rows_is_named_by_its_ids(self):
        result = copied([source_row('s1', 'Level', '7')], targets=(('nowhere', 'deeper'),))

        assert result['skipped'][0]['channel'] == ['nowhere', 'deeper'] and result['skipped'][0]['channel_ids'] == [
            'nowhere', 'deeper']

    def test_the_labels_of_a_target_with_two_levels_have_two_texts(self):
        deep = (('c2', 'Channel B'), ('b2', 'Block'))
        rows = [source_row('s1', 'Level', '7'), make_row('t9', path=deep, name='Other_0', kind='integer')]

        result = copied(rows, targets=(('c2', 'b2'),))

        assert result['skipped'][0]['channel'] == ['Channel B', 'Block']

    def test_the_labels_of_a_shallow_target_are_cut_to_its_depth(self):
        deep = (('c2', 'Channel B'), ('b2', 'Block'))
        rows = [source_row('s1', 'Level', '7'), make_row('t9', path=deep, name='Other_0', kind='integer')]

        assert copied(rows)['skipped'][0]['channel'] == ['Channel B']

    def test_the_target_labels_come_from_a_hidden_row_too(self):
        rows = [source_row('s1', 'Level', '7'), target_row('t1', 'Other', '3', visible=False)]

        assert copied(rows)['skipped'][0]['channel'] == ['Channel B']

    def test_the_skipped_entry_has_exactly_these_fields(self):
        assert set(copied([source_row('s1', 'Level', '7')])['skipped'][0]) == {'id', 'label', 'channel', 'channel_ids',
                                                                           'reason'}


class TestLabelsAndDelays:
    def test_a_label_of_the_channel_is_never_copied(self):
        rows = [make_row('s1', path=A_PATH, text='Name', name='Name_0', kind='text', default='x'),
                make_row('t1', path=B_PATH, text='Name', name='Name_1', kind='text', default='y', value='z')]

        result = copied(rows)

        assert result['values'] == {}
        assert [(e['id'], e['channel']) for e in result['skipped']] == [('s1', ['Channel A'])]
        assert translated(result['skipped'][0]['reason'])

    @pytest.mark.parametrize('label', ['Verzögerung', 'verzoegerung', 'Zeit', 'Delay', 'time', 'DELAY on', 'Run Timer',
                                       'Ein-Verzögerung'], ids=safe_id)
    def test_a_parameter_with_a_delay_word_in_its_label_is_left_out_without_the_option(self, label):
        rows = [source_row('s1', label, '7'), target_row('t1', label, '3')]

        off = copied(rows, include_delays=False)
        on = copied(rows, include_delays=True)

        assert off['values'] == {} and [e['id'] for e in off['skipped']] == ['s1']
        assert on['values'] == {'t1': '7'} and on['skipped'] == []

    def test_a_duration_is_a_delay_whatever_its_label_says(self):
        rows = [source_row('s1', 'Level', '7', kind='duration'), target_row('t1', 'Level', '3', kind='duration')]

        assert copied(rows, include_delays=False)['values'] == {}
        assert copied(rows, include_delays=True)['values'] == {'t1': '7'}

    @pytest.mark.parametrize('label', ['Brightness', 'Level', 'Ratio'], ids=safe_id)
    def test_other_parameters_are_copied_without_the_delay_option_too(self, label):
        rows = [source_row('s1', label, '7'), target_row('t1', label, '3')]

        assert copied(rows, include_delays=False)['values'] == {'t1': '7'}

    def test_the_delay_words_are_searched_in_the_label_and_not_in_the_name(self):
        rows = [source_row('s1', 'Level', '7', name='Delay_0'), target_row('t1', 'Level', '3', name='Delay_1')]

        assert copied(rows, include_delays=False)['values'] == {'t1': '7'}

    def test_the_two_reasons_for_a_parameter_that_is_not_taken_over_differ(self):
        label = copied([make_row('s1', path=A_PATH, text='N', name='N_0', kind='text', default='x')])['skipped'][0]
        delay = copied([source_row('s1', 'Delay', '7')], include_delays=False)['skipped'][0]

        assert label['reason'].source != delay['reason'].source and translated(delay['reason'])

    def test_the_words_of_the_pattern_match_without_regard_to_case(self):
        assert DELAY_WORDS.search('VERZÖGERUNG') and DELAY_WORDS.search('Time') and not DELAY_WORDS.search('Level')


class TestSourcesAndTargets:
    def rows(self):
        return [source_row('s1', 'Level', '7'), target_row('t1', 'Level', '3'),
                make_row('u1', path=(('c3', 'Channel C'),), text='Level', name='Level_2', default='0', value='1',
                         kind='integer')]

    def test_every_target_gets_its_own_values(self):
        result = copied(self.rows(), targets=(('c2',), ('c3',)))

        assert result['values'] == {'t1': '7', 'u1': '7'}

    def test_a_target_that_equals_the_source_is_left_out(self):
        assert copied(self.rows(), targets=(('c1',), ('c2',)))['values'] == {'t1': '7'}

    def test_the_source_channel_is_never_a_target_of_its_own_copy(self):
        rows = [source_row('s1', 'Level', '7'), source_row('s2', 'Level', '8', name='Level_5')]

        assert copied(rows, targets=(('c1',),)) == {'values': {}, 'skipped': [], 'reset': []}

    def test_a_target_given_twice_is_handled_once(self):
        result = copied(self.rows(), targets=(('c2',), ('c2',)), source=('c3',))

        assert result['values'] == {'t1': '1'} and len(result['skipped']) == 0

    def test_a_target_given_twice_is_skipped_once_per_missing_parameter(self):
        rows = [source_row('s1', 'Level', '7')]

        assert len(copied(rows, targets=(('c9',), ('c9',)))['skipped']) == 1

    def test_blank_targets_are_left_out(self):
        assert copied(self.rows(), targets=((' ',), ('',), ('c2',)))['values'] == {'t1': '7'}
        assert copy_channel(self.rows(), ['c1'], [[], [' ']], True) == {'values': {}, 'skipped': [], 'reset': []}

    def test_the_targets_may_be_one_text_or_a_tuple_of_lists(self):
        assert copy_channel(self.rows(), ['c1'], 'c2', True)['values'] == {'t1': '7'}
        assert copy_channel(self.rows(), ['c1'], (['c2'],), True)['values'] == {'t1': '7'}
        assert copy_channel(self.rows(), ('c1',), ['c2'], True)['values'] == {'t1': '7'}

    @pytest.mark.parametrize('targets', [None, 5, b'c2'], ids=safe_id)
    def test_targets_that_are_no_text_or_list_mean_no_target(self, targets):
        assert copy_channel(self.rows(), ['c1'], targets, True) == {'values': {}, 'skipped': [], 'reset': []}

    @pytest.mark.parametrize('source', [None, '', (), ('nowhere',), 5], ids=safe_id)
    def test_a_source_without_parameters_gives_an_empty_result(self, source):
        assert copy_channel(self.rows(), source, [['c2']], True) == {'values': {}, 'skipped': [], 'reset': []}

    def test_a_source_that_is_a_path_of_two_levels_takes_only_the_parameters_below_it(self):
        deep = (('c1', 'Channel A'), ('b1', 'Block'))
        rows = [make_row('s1', path=deep, text='Level', name='Level_0', default='0', value='5', kind='integer'),
                source_row('s2', 'Other', '6'), target_row('t1', 'Level', '3'), target_row('t2', 'Other', '3')]

        assert copy_channel(rows, ['c1', 'b1'], [['c2']], True)['values'] == {'t1': '5'}
        assert copy_channel(rows, ['c1'], [['c2']], True)['values'] == {'t1': '5', 't2': '6'}

    @pytest.mark.parametrize('rows', [None, 'rows', 5, b'rows'], ids=safe_id)
    def test_rows_that_are_no_list_give_an_empty_result(self, rows):
        assert copy_channel(rows, ['c1'], [['c2']], True) == {'values': {}, 'skipped': [], 'reset': []}

    def test_rows_without_an_id_or_that_are_no_dictionaries_are_ignored(self):
        rows = self.rows() + ['junk', None, {'text': 'no id'}, {'id': 5}]

        assert copy_channel(rows, ['c1'], [['c2']], True)['values'] == {'t1': '7'}

    def test_the_rows_may_be_a_tuple(self):
        assert copy_channel(tuple(self.rows()), ['c1'], [['c2']], True)['values'] == {'t1': '7'}

    def test_the_rows_are_not_changed_and_every_call_has_its_own_result(self):
        rows = self.rows()
        before = copy.deepcopy(rows)

        first = copy_channel(rows, ['c1'], [['c2']], True)
        first['values']['x'] = 1
        first['skipped'].append(1)

        assert rows == before and copy_channel(rows, ['c1'], [['c2']], True)['values'] == {'t1': '7'}

    def test_the_result_has_exactly_the_three_fields(self):
        assert set(copy_channel(self.rows(), ['c1'], [['c2']], True)) == {'values', 'skipped', 'reset'}


# ---- copy proposals and the proposals of the routes ----------------------------------------------------------------

def proposal(app, source, targets, *, draft=None, baseline=None, include_delays=True):
    return copy_proposal(app, rows_of(app, draft, baseline), baseline or {}, source, targets, include_delays)


class TestCopyProposal:
    def test_a_changed_value_is_proposed_for_the_other_channel_with_its_change_shown(self):
        result = proposal(lights(), [C1], [[C2]], draft={DIM_A: '9'})

        assert result['values'] == {DIM_B: '9'}
        assert result['changes'] == [{'id': DIM_B, 'label': 'Dim time', 'path': ['Channel B'], 'path_ids': [C2],
                                      'from': '5', 'to': '9'}]
        assert (result['removed'], result['kept'], result['defaults_applied'], result['notes']) == ([], [], [], [])

    def test_the_result_has_exactly_these_fields(self):
        assert set(proposal(lights(), [C1], [[C2]])) == {'values', 'changes', 'removed', 'kept', 'skipped',
                                                         'defaults_applied', 'notes'}

    def test_an_enumeration_is_shown_with_the_texts_of_its_options(self):
        result = proposal(lights(), [C1], [[C2]], draft={FUNCTION_A: SWITCH})

        assert result['changes'][0]['from'] == 'dimmer' and result['changes'][0]['to'] == 'switch'

    def test_delays_are_left_out_when_the_option_is_off_and_listed_as_skipped(self):
        result = proposal(lights(), [C1], [[C2]], draft={DELAY_A: '20'}, include_delays=False)

        assert result['values'] == {}
        assert [entry['id'] for entry in result['skipped']] == [DIM_A, DELAY_A]  # "Dim time" has a delay word, too
        assert all(translated(entry['reason']) for entry in result['skipped'])

    def test_delays_are_copied_when_the_option_is_on(self):
        assert proposal(lights(), [C1], [[C2]], draft={DELAY_A: '20'})['values'] == {DELAY_B: '20'}

    def test_a_value_that_the_validator_refuses_is_skipped_with_its_text(self):
        result = proposal(lights(), [C1], [[C2]], draft={DIM_A: '999'})

        assert result['values'] == {} and result['changes'] == []
        assert [entry['id'] for entry in result['skipped']] == [DIM_B]
        assert result['skipped'][0]['label'] == 'Dim time' and result['skipped'][0]['reason']

    def test_values_that_the_copy_checks_are_checked_together_with_the_draft_of_the_target(self):
        result = proposal(lights(), [C1], [[C2]], draft={DIM_A: '9', DIM_B: '7'})

        assert result['values'] == {DIM_B: '9'} and result['removed'] == []

    def test_a_draft_value_of_the_target_that_the_copy_hides_is_listed_as_removed(self):
        result = proposal(lights(), [C1], [[C2]], draft={FUNCTION_A: SWITCH, DELAY_B: '20'})

        assert result['values'] == {FUNCTION_B: SWITCH}
        assert result['removed'] == [{'id': DELAY_B, 'label': 'Delay time', 'reason': result['removed'][0]['reason']}]
        assert translated(result['removed'][0]['reason'])

    def test_a_draft_value_of_the_target_that_the_device_already_holds_is_reset(self):
        result = proposal(lights(), [C1], [[C2]], draft={DIM_B: '7'}, baseline={DIM_A: '9', DIM_B: '9'})

        assert result['values'] == {} and [entry['id'] for entry in result['removed']] == [DIM_B]
        assert translated(result['removed'][0]['reason'])

    def test_the_reasons_for_hiding_and_for_resetting_differ(self):
        hidden = proposal(lights(), [C1], [[C2]], draft={FUNCTION_A: SWITCH, DELAY_B: '20'})['removed'][0]['reason']
        reset = proposal(lights(), [C1], [[C2]], draft={DIM_B: '7'}, baseline={DIM_A: '9', DIM_B: '9'})['removed'][0][
            'reason']

        assert hidden.source != reset.source

    def test_the_driver_shows_more_parameters_and_a_note_says_that_they_can_follow_later(self):
        result = proposal(lights(), [C1], [[C2]], draft={FUNCTION_A: SWITCH})

        assert result['notes'] == [dependent_later_note()] and translated(result['notes'][0])
        missing = {entry['id'] for entry in result['skipped']}
        assert {MODE_A, BROKEN_A} <= missing

    def test_no_note_when_nothing_is_missing_in_the_target(self):
        assert proposal(lights(), [C1], [[C2]], draft={DIM_A: '9'})['notes'] == []

    def test_no_note_when_the_copied_values_do_not_show_the_missing_parameters(self):
        parameters = [(1, 'U8', '5', 'Level', 'Level_0'), (2, 'U8', '5', 'Extra', 'Extra_0'),
                      (3, 'U8', '5', 'Level', 'Level_1')]
        dynamic = channel('C1', 'Channel A', param(1), param(2)) + channel('C2', 'Channel B', param(3))
        app = program(parameters, dynamic=dynamic)

        result = proposal(app, [C1], [[C2]], draft={ref(1): '9'})

        assert result['values'] == {ref(3): '9'} and [entry['id'] for entry in result['skipped']] == [ref(2)]
        assert result['notes'] == []

    def test_a_driver_that_is_copied_shows_the_parameters_that_were_missing(self):
        result = proposal(lights(), [C1], [[C2]], draft={FUNCTION_A: OFF, DIM_A: '9'})

        assert result['values'] == {FUNCTION_B: OFF}

    def test_no_note_when_nothing_is_copied(self):
        assert proposal(lights(), [C1], [[C2]])['notes'] == []

    def test_the_note_needs_a_parameter_that_has_no_counterpart(self):
        app = lights()
        rows = rows_of(app, {FUNCTION_A: SWITCH})
        rows = [row for row in rows if row['id'] not in (MODE_A, BROKEN_A)]

        result = copy_proposal(app, rows, {}, [C1], [[C2]], True)

        assert result['values'] == {FUNCTION_B: SWITCH} and result['notes'] == []

    def test_a_channel_without_parameters_gives_an_empty_proposal(self):
        result = proposal(lights(), ['nowhere'], [[C2]])

        assert result['values'] == {} and result['skipped'] == [] and result['changes'] == []

    def test_a_target_that_does_not_exist_lists_every_parameter_as_skipped(self):
        result = proposal(lights(), [C1], [['nowhere']])

        assert {entry['id'] for entry in result['skipped']} == {FUNCTION_A, DIM_A, DELAY_A}
        assert all(entry['channel_ids'] == ['nowhere'] for entry in result['skipped'])
        assert result['notes'] == []

    def test_the_target_may_be_given_as_one_text(self):
        assert proposal(lights(), C1, C2, draft={DIM_A: '9'})['values'] == {DIM_B: '9'}

    def test_two_targets_are_copied_in_one_proposal(self):
        parameters = [(n, 'U8', '5', 'Level', f'Level_{n}') for n in (1, 2, 3)]
        dynamic = ''.join(channel(f'C{n}', f'Channel {n}', param(n)) for n in (1, 2, 3))
        app = program(parameters, dynamic=dynamic)
        rows = rows_of(app, {ref(1): '9'})

        result = copy_proposal(app, rows, {}, [f'{APP}_C1'], [[f'{APP}_C2'], [f'{APP}_C3']], True)

        assert result['values'] == {ref(2): '9', ref(3): '9'}

    def test_a_value_that_the_state_of_the_device_hides_is_refused_even_when_the_rows_do_not_know_the_state(self):
        app = lights()
        rows = rows_of(app, {DELAY_A: '20'})

        result = copy_proposal(app, rows, {FUNCTION_B: SWITCH}, [C1], [[C2]], True)

        assert result['values'] == {} and [entry['id'] for entry in result['skipped']] == [DELAY_B]
        assert result['skipped'][0]['reason']

    def test_a_change_is_shown_with_the_group_that_the_draft_of_the_target_gives_it(self):
        draft = {FUNCTION_A: SWITCH, FUNCTION_B: SWITCH, MODE_A: '1'}

        result = proposal(lights(), [C1], [[C2]], draft=draft)

        assert result['values'] == {MODE_B: '1'}
        assert result['changes'][0]['path'] == ['Channel B'] and result['changes'][0]['path_ids'] == [C2]

    def test_the_proposal_for_a_new_value_shows_the_old_value_of_the_row(self):
        result = proposal(lights(), [C1], [[C2]], draft={DIM_A: '9', DIM_B: '7'})

        assert result['changes'][0]['from'] == '7'


class TestCopyWithTheStateOfTheDevice:
    """Both channels show the switch branch because the device holds the driver value 2."""

    BASELINE = {FUNCTION_A: SWITCH, FUNCTION_B: SWITCH}

    def copy(self, draft, **keywords):
        return proposal(lights(extra=True), [C1], [[C2]], draft=draft, baseline=self.BASELINE, **keywords)

    def test_a_value_is_checked_against_the_parameters_that_the_device_state_shows(self):
        result = self.copy({MODE_A: '1'})

        assert result['values'] == {MODE_B: '1'} and result['skipped'] == [result['skipped'][0]]
        assert [entry['id'] for entry in result['skipped']] == [EXTRA_A]

    def test_the_change_is_shown_with_the_group_of_the_parameter_as_the_device_state_shows_it(self):
        change = self.copy({MODE_A: '1'})['changes'][0]

        assert change['path'] == ['Channel B'] and change['path_ids'] == [C2]
        assert (change['from'], change['to']) == ('off', 'dimmer')

    def test_a_draft_value_that_the_device_state_keeps_visible_does_not_leave_the_draft(self):
        result = self.copy({DIM_A: '9', BROKEN_A: '1', BROKEN_B: '1'})

        assert result['values'] == {DIM_B: '9'} and result['removed'] == []

    def test_a_missing_parameter_gives_no_note_when_the_copy_shows_nothing_new_in_the_target(self):
        result = self.copy({DIM_A: '9'})

        assert result['values'] == {DIM_B: '9'} and result['notes'] == []

    def test_an_unknown_parameter_in_the_draft_leaves_the_draft(self):
        app = lights()
        rows = rows_of(app, {DIM_A: '9'}) + [{'id': 'M-unknown_R-1', 'proposed': True, 'value': '1', 'visible': False}]

        result = copy_proposal(app, rows, {}, [C1], [[C2]], True)

        assert [entry['id'] for entry in result['removed']] == ['M-unknown_R-1']
        assert result['removed'][0]['label'] == 'M-unknown_R-1'


class TestHiddenNotes:
    def small(self, dependents):
        """A driver with `dependents` parameters. The value 1 shows all of them, the value 2 only the first."""
        numbers = list(range(2, 2 + dependents))
        parameters = [(1, 'E3', '1', 'Function', 'Function_0')] + [(n, 'U8', '5', f'P{n}', f'P{n}_0') for n in numbers]
        shown = ''.join(param(n) for n in numbers)
        dynamic = channel('C1', 'Channel A', param(1), switch_on(1, when('1', shown), when('2', param(numbers[0]))))
        return program(parameters, dynamic=dynamic)

    def note(self, tmp_path, dependents, value):
        config = FakeConfiguration(self.small(dependents), product_file(tmp_path),
                                   device={'individual_address': '1.1.7', 'device_id': 'a' * 32},
                                   described={'fingerprint': 'fp'})
        return device_intent(config, 'a' * 32, [C1], ref(1), value)['notes']

    def test_a_note_names_the_option_and_the_one_parameter_when_the_whole_channel_is_hidden(self, tmp_path):
        notes = self.note(tmp_path, 1, OFF)

        assert len(notes) == 1 and translated(notes[0]) and notes[0].values == {'count': 1, 'option': 'off'}

    def test_a_note_names_the_option_and_the_parameters_when_the_whole_channel_is_hidden(self, tmp_path):
        notes = self.note(tmp_path, 2, OFF)

        assert len(notes) == 1 and translated(notes[0]) and notes[0].values == {'count': 2, 'option': 'off'}

    def test_the_notes_for_one_and_for_several_hidden_parameters_of_the_whole_channel_differ(self, tmp_path):
        assert self.note(tmp_path, 1, OFF)[0].source != self.note(tmp_path, 2, OFF)[0].source

    def test_a_note_says_how_many_parameters_of_the_channel_are_hidden(self, tmp_path):
        notes = self.note(tmp_path, 3, SWITCH)

        assert len(notes) == 1 and translated(notes[0]) and notes[0].values == {'count': 2}

    def test_the_notes_for_one_and_for_several_hidden_parameters_differ(self, tmp_path):
        assert self.note(tmp_path, 2, SWITCH)[0].source != self.note(tmp_path, 3, SWITCH)[0].source

    def test_nothing_hidden_gives_no_note(self, tmp_path):
        assert self.note(tmp_path, 1, SWITCH) == []


class TestRouteProposals:
    """`device_intent_options`, `device_intent` and `device_channel_copy` with a prepared `ConfigurationDraft`."""

    DEVICE = 'a' * 32

    def configuration(self, tmp_path, *, draft=None, options=None, fingerprint='fp-1', described=None):
        proposals = draft or {}
        entries = {self.DEVICE: {}} if proposals else {}
        described = described if described is not None else {
            'fingerprint': fingerprint, 'proposals': proposals, 'download_options': options or {}}
        return FakeConfiguration(lights(), product_file(tmp_path), device={'individual_address': '1.1.7',
                                                                           'device_id': self.DEVICE},
                                 entries=entries, described=described)

    def test_the_driver_of_a_channel_with_its_current_value_and_options(self, tmp_path):
        answer = device_intent_options(self.configuration(tmp_path), self.DEVICE, [C1])

        assert answer['parameter'] == {'id': FUNCTION_A, 'label': 'Function'} and answer['current'] == '1'
        assert values_of(answer['options']) == ['0', '1', '2'] and answer['notes'] == []

    def test_the_current_value_follows_the_draft(self, tmp_path):
        config = self.configuration(tmp_path, draft={FUNCTION_A: SWITCH})

        assert device_intent_options(config, self.DEVICE, [C1])['current'] == '2'

    def test_a_channel_without_a_driver_has_no_parameter_and_no_options(self, tmp_path):
        answer = device_intent_options(self.configuration(tmp_path), self.DEVICE, ['nowhere'])

        assert answer == {'parameter': None, 'current': None, 'options': [], 'notes': []}

    def test_the_notes_of_the_device_are_passed_on(self, tmp_path):
        config = self.configuration(tmp_path, draft={FUNCTION_A: SWITCH})
        config.described = ValueError('stale')

        assert len(device_intent_options(config, self.DEVICE, ['nowhere'])['notes']) == 1
        assert len(device_intent_options(config, self.DEVICE, [C1])['notes']) == 1

    @pytest.mark.parametrize('make', [lambda: [], lambda: None, lambda: '', lambda: [' '], lambda: 5],
                             ids=['empty-list', 'none', 'empty-text', 'blank', 'number'])
    def test_a_missing_channel_is_refused_before_the_device_is_read(self, tmp_path, make):
        config = self.configuration(tmp_path)

        with refused():
            device_intent_options(config, self.DEVICE, make())

        assert config.calls == []

    def test_a_channel_with_too_many_parts_is_refused(self, tmp_path):
        with refused():
            device_intent_options(self.configuration(tmp_path), self.DEVICE, ['p'] * 11)

    def test_an_unknown_device_raises_the_error_of_the_catalog(self, tmp_path):
        with pytest.raises(KeyError):
            device_intent_options(self.configuration(tmp_path), 'f' * 32, [C1])

    def test_the_proposal_of_an_intent_comes_with_the_basis_it_was_computed_on(self, tmp_path):
        config = self.configuration(tmp_path, fingerprint='fp-7', draft={DIM_A: '9'})

        answer = device_intent(config, self.DEVICE, [C1], FUNCTION_A, SWITCH)

        assert answer['fingerprint'] == 'fp-7'
        assert answer['draft'] == {'parameters': {DIM_A: '9'}, 'download_options': {}}

    def test_the_basis_holds_the_download_options_of_the_saved_draft(self, tmp_path):
        from xml.etree import ElementTree
        from configuration.service_fixtures import product_xml
        from knxplain.products.application import Application
        option = f'{APP}_R-3'
        app = Application(ElementTree.fromstring(product_xml(selector=True)))
        config = FakeConfiguration(app, product_file(tmp_path), device={'individual_address': '1.1.7',
                                                                        'device_id': self.DEVICE},
                                   entries={self.DEVICE: {}}, described={
                                       'fingerprint': 'fp-3', 'proposals': {}, 'download_options': {option: '1'}})

        answer = device_channel_copy(config, self.DEVICE, ['general'], [['nowhere']], True)

        assert answer['draft'] == {'parameters': {}, 'download_options': {option: '1'}}

    def test_a_description_without_proposals_and_options_gives_an_empty_basis(self, tmp_path):
        config = self.configuration(tmp_path, described={'fingerprint': 'fp-4'})

        answer = device_channel_copy(config, self.DEVICE, [C1], [[C2]], True)

        assert answer['draft'] == {'parameters': {}, 'download_options': {}} and answer['fingerprint'] == 'fp-4'

    def test_the_basis_does_not_share_data_with_the_description(self, tmp_path):
        described = {'fingerprint': 'fp-4', 'proposals': {}, 'download_options': {}}
        config = self.configuration(tmp_path, described=described)

        answer = device_channel_copy(config, self.DEVICE, [C1], [[C2]], True)
        answer['draft']['parameters']['x'] = '1'

        assert config.described['proposals'] == {}

    def test_the_basis_is_read_for_the_asked_device(self, tmp_path):
        config = self.configuration(tmp_path)

        device_intent(config, self.DEVICE, [C1], FUNCTION_A, SWITCH)
        device_channel_copy(config, self.DEVICE, [C1], [[C2]], True)

        assert config.calls.count(('describe', self.DEVICE)) == 2

    def test_the_state_of_the_device_counts_for_a_copy(self, tmp_path):
        config = self.configuration(tmp_path, draft={MODE_A: '1'})
        config.profile_store = FakeStore({'values': {FUNCTION_A: SWITCH, FUNCTION_B: SWITCH}})

        answer = device_channel_copy(config, self.DEVICE, [C1], [[C2]], True)

        assert answer['values'] == {MODE_B: '1'}

    def test_a_parameter_that_the_intent_shows_through_the_state_of_the_device_is_shown_with_its_group(self, tmp_path):
        parameters = [(1, 'E3', '1', 'Function', 'Function_0'), (2, 'U8', '5', 'Level', 'Level_0'),
                      (3, 'U8', '6', 'Always', 'Always_0'), (8, 'E3', '0', 'Side', 'Side')]
        dynamic = param(8) + channel('C1', 'Channel A', param(1), switch_on(
            1, when('1', param(3)), when('2', switch_on(8, when('1', param(2))))))
        config = FakeConfiguration(program(parameters, dynamic=dynamic), product_file(tmp_path),
                                   device={'individual_address': '1.1.7', 'device_id': self.DEVICE},
                                   described={'fingerprint': 'fp'}, store=FakeStore({'values': {ref(8): '1'}}))

        answer = device_intent(config, self.DEVICE, [C1], ref(1), SWITCH)

        assert answer['values'] == {ref(1): SWITCH, ref(2): '5'}
        assert [change['path'] for change in answer['changes']] == [['Channel A'], ['Channel A']]

    def test_the_state_of_the_device_counts_for_an_intent(self, tmp_path):
        config = self.configuration(tmp_path)
        config.profile_store = FakeStore({'values': {MODE_A: '1'}})

        answer = device_intent(config, self.DEVICE, [C1], FUNCTION_A, SWITCH)

        assert MODE_A not in answer['values'] and [entry['id'] for entry in answer['kept']] == [MODE_A]

    def test_the_proposal_of_an_intent_lists_values_changes_and_defaults(self, tmp_path):
        answer = device_intent(self.configuration(tmp_path), self.DEVICE, [C1], FUNCTION_A, SWITCH)

        assert answer['values'] == {FUNCTION_A: SWITCH, MODE_A: '0'} and answer['defaults_applied'] == [MODE_A]
        assert [change['id'] for change in answer['changes']] == [FUNCTION_A, MODE_A]
        assert answer['changes'][1]['path'] == ['Channel A'] and answer['changes'][1]['path_ids'] == [C1]
        assert answer['changes'][0] == {'id': FUNCTION_A, 'label': 'Function', 'path': ['Channel A'],
                                        'path_ids': [C1], 'from': 'dimmer', 'to': 'switch'}
        assert [entry['id'] for entry in answer['skipped']] == [BROKEN_A]

    def test_the_proposal_of_an_intent_keeps_changed_values_with_their_shown_value(self, tmp_path):
        config = self.configuration(tmp_path, draft={DIM_A: '9'})

        answer = device_intent(config, self.DEVICE, [C1], FUNCTION_A, SWITCH)

        assert answer['kept'] == [{'id': DIM_A, 'label': 'Dim time', 'value': '9'}]

    def test_the_draft_values_that_the_intent_hides_leave_the_draft_with_a_reason(self, tmp_path):
        config = self.configuration(tmp_path, draft={DELAY_A: '20'})

        answer = device_intent(config, self.DEVICE, [C1], FUNCTION_A, SWITCH)

        assert [entry['id'] for entry in answer['removed']] == [DELAY_A] and translated(answer['removed'][0]['reason'])

    def test_a_note_says_that_part_of_the_channel_is_hidden(self, tmp_path):
        answer = device_intent(self.configuration(tmp_path), self.DEVICE, [C1], FUNCTION_A, SWITCH)

        assert len(answer['notes']) == 1 and translated(answer['notes'][0])
        assert answer['notes'][0].values == {'count': 1}

    def test_a_note_says_that_the_whole_channel_is_hidden(self, tmp_path):
        answer = device_intent(self.configuration(tmp_path), self.DEVICE, [C1], FUNCTION_A, OFF)

        assert translated(answer['notes'][0])
        assert answer['notes'][0].values == {'count': 2, 'option': 'off'}

    def test_the_two_hidden_notes_differ(self, tmp_path):
        part = device_intent(self.configuration(tmp_path), self.DEVICE, [C1], FUNCTION_A, SWITCH)['notes'][0]
        whole = device_intent(self.configuration(tmp_path), self.DEVICE, [C1], FUNCTION_A, OFF)['notes'][0]

        assert part.source != whole.source

    def test_a_note_says_that_the_channel_is_already_set(self, tmp_path):
        answer = device_intent(self.configuration(tmp_path), self.DEVICE, [C1], FUNCTION_A, DIMMER)

        assert answer['values'] == {} and len(answer['notes']) == 1 and translated(answer['notes'][0])

    def test_the_notes_of_the_device_come_first(self, tmp_path):
        config = self.configuration(tmp_path, draft={DELAY_A: '20'})
        config.described = {'fingerprint': 'fp', 'proposals': {DELAY_A: '20'}}
        original = config.describe
        state = {'calls': 0}

        def describe(device_id):
            state['calls'] += 1
            if state['calls'] == 1:
                return original(device_id)
            raise ValueError('stale')

        config.describe = describe

        answer = device_intent(config, self.DEVICE, [C1], FUNCTION_A, DIMMER)

        assert len(answer['notes']) == 2 and answer['notes'][0].source != answer['notes'][1].source

    def test_an_intent_that_the_product_does_not_offer_is_refused(self, tmp_path):
        with refused():
            device_intent(self.configuration(tmp_path), self.DEVICE, [C1], DIM_A, '1')
        with refused():
            device_intent(self.configuration(tmp_path), self.DEVICE, [C1], FUNCTION_A, '9')

    def test_a_missing_channel_is_refused_before_the_basis_is_read(self, tmp_path):
        config = self.configuration(tmp_path)

        with refused():
            device_intent(config, self.DEVICE, [], FUNCTION_A, SWITCH)

        assert config.calls == []

    def test_a_saved_draft_that_no_longer_fits_is_refused_with_the_error_of_describe(self, tmp_path):
        config = self.configuration(tmp_path, described=ValueError('outdated'))

        with pytest.raises(ValueError):
            device_intent(config, self.DEVICE, [C1], FUNCTION_A, SWITCH)

    def test_the_proposal_of_a_copy_comes_with_the_basis_it_was_computed_on(self, tmp_path):
        config = self.configuration(tmp_path, fingerprint='fp-9', draft={DIM_A: '9'})

        answer = device_channel_copy(config, self.DEVICE, [C1], [[C2]], True)

        assert answer['fingerprint'] == 'fp-9' and answer['draft']['parameters'] == {DIM_A: '9'}
        assert answer['values'] == {DIM_B: '9'} and answer['notes'] == []

    def test_the_delay_option_is_passed_on(self, tmp_path):
        config = self.configuration(tmp_path, draft={DELAY_A: '20'})

        assert device_channel_copy(config, self.DEVICE, [C1], [[C2]], True)['values'] == {DELAY_B: '20'}
        assert device_channel_copy(config, self.DEVICE, [C1], [[C2]], False)['values'] == {}

    def test_the_notes_of_the_device_come_before_the_notes_of_the_copy(self, tmp_path):
        config = self.configuration(tmp_path, draft={FUNCTION_A: SWITCH})
        original, state = config.describe, {'calls': 0}

        def describe(device_id):
            state['calls'] += 1
            if state['calls'] == 1:
                return original(device_id)
            raise ValueError('stale')

        config.describe = describe

        answer = device_channel_copy(config, self.DEVICE, [C1], [[C2]], True)

        assert len(answer['notes']) == 1 and answer['notes'][0] != dependent_later_note()
        assert translated(answer['notes'][0])

    def test_the_notes_of_the_device_and_of_the_copy_are_joined(self, tmp_path):
        config = self.configuration(tmp_path, draft={FUNCTION_A: SWITCH})

        answer = device_channel_copy(config, self.DEVICE, [C1], [[C2]], True)

        assert answer['notes'] == [dependent_later_note()]

    def test_a_source_that_is_missing_is_refused_first(self, tmp_path):
        config = self.configuration(tmp_path)
        with refused() as source:
            device_channel_copy(config, self.DEVICE, [], [], True)
        with refused() as targets:
            device_channel_copy(config, self.DEVICE, [C1], [], True)

        assert source.value.args[0].source != targets.value.args[0].source and config.calls == []

    @pytest.mark.parametrize('make', [lambda: None, lambda: 'c2', lambda: [], lambda: (), lambda: {}],
                             ids=['none', 'text', 'empty-list', 'empty-tuple', 'empty-dict'])
    def test_targets_that_are_no_list_or_are_empty_are_refused(self, tmp_path, make):
        with refused():
            device_channel_copy(self.configuration(tmp_path), self.DEVICE, [C1], make(), True)

    def test_a_target_without_an_id_is_refused(self, tmp_path):
        with refused():
            device_channel_copy(self.configuration(tmp_path), self.DEVICE, [C1], [[C2], []], True)

    def test_the_maximum_number_of_targets_is_allowed_and_one_more_is_refused(self, tmp_path):
        many = [[f'{APP}_C{n}'] for n in range(MAX_TARGETS)]

        answer = device_channel_copy(self.configuration(tmp_path), self.DEVICE, [C1], many, True)
        with refused() as caught:
            device_channel_copy(self.configuration(tmp_path), self.DEVICE, [C1], many + [[C2]], True)

        assert answer['values'] == {} and caught.value.args[0].values == {'count': MAX_TARGETS}

    def test_the_target_ids_are_checked_like_a_channel(self, tmp_path):
        with refused():
            device_channel_copy(self.configuration(tmp_path), self.DEVICE, [C1], [['p'] * 11], True)

    def test_an_unknown_device_raises_the_error_of_the_catalog_for_a_copy(self, tmp_path):
        config = self.configuration(tmp_path)

        with pytest.raises(KeyError):
            device_channel_copy(config, 'f' * 32, [C1], [[C2]], True)

    def test_the_target_may_hold_the_ids_of_a_path(self, tmp_path):
        config = self.configuration(tmp_path, draft={DIM_A: '9'})

        assert device_channel_copy(config, self.DEVICE, [C1], [[' ' + C2 + ' ']], True)['values'] == {DIM_B: '9'}
