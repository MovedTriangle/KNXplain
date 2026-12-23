"""The communication objects of a channel of a device: where the product file places them and what the project holds."""
import pytest

from configuration.activation_xml import (
    MD, MODULE, assign, instance, module_definition, module_ref, otherwise, when, with_modules)
from configuration.conftest import APP, refused
from downloads.ids import safe_id
from knxplain.products.parameters import describe_parameters
from knxplain.projects.model import ProjectModel
from knxplain.projects.parameter_objects import channel_objects, device_channel_objects
from projects.parameter_data import (
    FakeConfiguration, block, channel, device_record, group_record, hex_id, obj, object_record, param, product_file,
    program, project_raw, ref, switch_on)

C1, C2, B1 = f'{APP}_C1', f'{APP}_C2', f'{APP}_B1'
PARAMETERS = ((1, 'E3', '0', 'Function', 'Func'),)
FUNCTIONS = {n: f'FunctionText="Function {n}"' for n in range(1, 10)}
DEVICE = hex_id(1)


def board(dynamic=None, objects=tuple(range(1, 8)), **more):
    """Channel A (object 1 always, object 2 for the function `dimmer`, object 3 for `switch`), Channel B (object 4 and
    in the block `Block` object 5) and object 6 outside every channel."""
    if dynamic is None:
        dynamic = (channel('C1', 'Channel A', param(1), obj(1), switch_on(1, when('1', obj(2)), when('2', obj(3))))
                   + channel('C2', 'Channel B', obj(4), block('B1', 'Block', obj(5))) + obj(6))
    return program(PARAMETERS, dynamic=dynamic, objects=objects, object_attributes=FUNCTIONS, **more)


def rows_of(app, **values):
    return describe_parameters(app, {ref(int(number)): value for number, value in values.items()})


def numbers(found):
    return [entry['number'] for entry in found]


def none_in_the_project(number):
    return None


def objects(app, channel_ids, lookup=none_in_the_project, rows=None):
    return channel_objects(app, describe_parameters(app, {}) if rows is None else rows, channel_ids, lookup)


class TestObjectsOfAChannel:
    def test_the_objects_of_a_channel_come_from_its_place_in_the_product_file(self):
        app = board()

        assert numbers(objects(app, [C1])) == [1] and numbers(objects(app, [C2])) == [4, 5]

    def test_the_values_of_the_parameters_decide_which_branch_places_an_object(self):
        app = board()

        assert numbers(objects(app, [C1], rows=rows_of(app, **{'1': '1'}))) == [1, 2]
        assert numbers(objects(app, [C1], rows=rows_of(app, **{'1': '2'}))) == [1, 3]
        assert numbers(objects(app, [C1], rows=rows_of(app, **{'1': '0'}))) == [1]

    def test_a_block_below_the_channel_narrows_the_channel(self):
        app = board()

        assert numbers(objects(app, [C2, B1])) == [5]

    def test_a_channel_holds_the_objects_of_its_blocks(self):
        assert numbers(objects(board(), [C2])) == [4, 5]

    def test_an_object_outside_every_channel_is_in_the_general_group(self):
        assert numbers(objects(board(), ['general'])) == [6]

    def test_a_longer_path_than_the_one_of_an_object_does_not_match(self):
        assert objects(board(), [C1, B1]) == []

    def test_a_path_must_match_from_its_first_id(self):
        assert objects(board(), [B1]) == [] and objects(board(), [B1, C2]) == []

    def test_an_unknown_channel_has_no_objects(self):
        assert objects(board(), ['nothing']) == []

    @pytest.mark.parametrize('channel_ids', [(), '', ' ', None, 5, ('',), (' ', '')], ids=safe_id)
    def test_an_empty_channel_has_no_objects(self, channel_ids):
        assert objects(board(), channel_ids if not isinstance(channel_ids, tuple) else list(channel_ids)) == []

    def test_a_channel_may_be_a_tuple_and_its_ids_are_trimmed(self):
        assert numbers(objects(board(), (f' {C2} ',))) == [4, 5]

    def test_a_channel_with_too_many_parts_is_refused(self):
        with refused():
            objects(board(), ['p'] * 11)

    def test_the_objects_are_sorted_by_their_number(self):
        app = board(channel('C1', 'Channel A', obj(3), obj(1), obj(2)))

        assert numbers(objects(app, [C1])) == [1, 2, 3]

    def test_an_object_with_two_references_is_listed_once_with_its_first_reference(self):
        refs = (f'<ComObjectRef Id="{APP}_O-1_R-2" RefId="{APP}_O-1" Text="Second"/>')
        app = board(channel('C1', 'Channel A', obj(1), obj(1, 2)), refs=refs)
        calls = []

        found = objects(app, [C1], lookup=lambda number: calls.append(number))

        assert numbers(found) == [1] and found[0]['label'] == 'Object 1' and calls == [1]

    def test_a_reference_that_the_application_does_not_know_is_skipped(self):
        app = board(channel('C1', 'Channel A', obj(1), obj(99)))

        assert numbers(objects(app, [C1])) == [1]

    def test_an_object_without_a_number_is_skipped(self):
        app = board(channel('C1', 'Channel A', obj(1), obj(2)), unnumbered=(2,))
        calls = []

        found = objects(app, [C1], lookup=lambda number: calls.append(number))

        assert numbers(found) == [1] and calls == [1]

    def test_the_project_is_asked_only_for_the_objects_of_the_channel(self):
        calls = []

        objects(board(), [C2], lookup=lambda number: calls.append(number))

        assert calls == [4, 5]


class TestWhatTheEntryHolds:
    def test_an_object_of_the_project_gives_its_text_and_group_addresses(self):
        found = objects(board(), [C1], lookup=lambda number: {
            'text': 'Kitchen light', 'addresses': [{'address': '1/1/1', 'name': 'Light'}]})

        assert found == [{'number': 1, 'label': 'Kitchen light', 'function': 'Function 1', 'present': True,
                          'addresses': [{'address': '1/1/1', 'name': 'Light'}]}]

    def test_an_object_that_the_project_lacks_is_not_present_and_takes_the_text_of_the_product(self):
        found = objects(board(), [C1])

        assert found == [{'number': 1, 'label': 'Object 1', 'function': 'Function 1', 'present': False,
                          'addresses': []}]

    def test_the_text_of_the_project_is_cleaned_of_placeholders_and_colons(self):
        found = objects(board(), [C1], lookup=lambda number: {'text': 'Channel {{ChNo}} Switch :', 'addresses': []})

        assert found[0]['label'] == 'Channel Switch'

    def test_a_text_that_is_no_string_gives_an_empty_label(self):
        found = objects(board(), [C1], lookup=lambda number: {'text': None, 'addresses': []})

        assert found[0]['label'] == '' and found[0]['present'] is True

    def test_letters_at_the_end_of_a_text_are_kept(self):
        found = objects(board(), [C1], lookup=lambda number: {'text': 'Relais X', 'addresses': []})

        assert found[0]['label'] == 'Relais X'

    def test_the_text_of_the_product_is_cleaned_too(self):
        app = board(object_texts={1: 'Out {{0}}:'})

        assert objects(app, [C1])[0]['label'] == 'Out'

    def test_a_product_text_without_content_is_replaced_by_a_label_with_the_object_number(self):
        app = board(object_texts={1: '{{0}}'})

        assert '1' in objects(app, [C1])[0]['label'] and objects(app, [C1])[0]['label'] != ''

    def test_a_project_text_that_is_empty_stays_empty(self):
        found = objects(board(), [C1], lookup=lambda number: {'text': '', 'addresses': []})

        assert found[0]['label'] == '' and found[0]['present'] is True

    def test_the_function_text_is_cleaned(self):
        app = program(PARAMETERS, dynamic=channel('C1', 'Channel A', obj(1)), objects=(1,),
                      object_attributes={1: 'FunctionText="Switch {{0}}:"'})

        assert objects(app, [C1])[0]['function'] == 'Switch'

    def test_an_object_without_a_function_text_has_an_empty_one(self):
        app = program(PARAMETERS, dynamic=channel('C1', 'Channel A', obj(1)), objects=(1,))

        assert objects(app, [C1])[0]['function'] == ''

    def test_the_addresses_are_a_copy_of_the_list_of_the_project(self):
        addresses = [{'address': '1/1/1', 'name': 'Light'}]

        found = objects(board(), [C1], lookup=lambda number: {'text': 'x', 'addresses': addresses})
        found[0]['addresses'].append({'address': '9/9/9', 'name': ''})

        assert addresses == [{'address': '1/1/1', 'name': 'Light'}]

    def test_the_entry_has_exactly_these_fields(self):
        assert set(objects(board(), [C1])[0]) == {'number', 'label', 'function', 'present', 'addresses'}


class TestPlacement:
    def test_an_element_that_is_hidden_by_access_none_takes_its_objects_with_it(self):
        app = board(f'<Channel Id="{C1}" Text="Channel A" Access="None">{obj(1)}</Channel>' + obj(2))

        assert objects(app, [C1]) == [] and numbers(objects(app, ['general'])) == [2]

    def test_an_object_reference_with_access_none_is_not_placed(self):
        app = board(channel('C1', 'Channel A', obj(1, access='None'), obj(2)))

        assert numbers(objects(app, [C1])) == [2]

    def test_a_choose_with_access_none_places_nothing(self):
        app = board(channel('C1', 'Channel A', f'<choose ParamRefId="{ref(1)}" Access="None">'
                            f'<when default="true">{obj(1)}</when></choose>', obj(2)))

        assert numbers(objects(app, [C1])) == [2]

    def test_a_parameter_reference_places_no_object_and_does_not_end_the_walk(self):
        app = board(channel('C1', 'Channel A', param(1), obj(1), param(1), obj(2)))

        assert numbers(objects(app, [C1])) == [1, 2]

    def test_an_assignment_changes_the_values_that_later_chooses_see(self):
        app = board(channel('C1', 'Channel A', assign(1, '2'), switch_on(1, when('2', obj(3)), otherwise(obj(1)))))

        assert numbers(objects(app, [C1])) == [3]

    def test_the_default_branch_is_taken_when_no_other_branch_fits(self):
        app = board(channel('C1', 'Channel A', switch_on(1, when('1', obj(2)), otherwise(obj(3)))))

        assert numbers(objects(app, [C1])) == [3]
        assert numbers(objects(app, [C1], rows=rows_of(app, **{'1': '1'}))) == [2]

    def test_a_choose_without_a_fitting_branch_places_nothing(self):
        app = board(channel('C1', 'Channel A', switch_on(1, when('1', obj(2))), obj(1)))

        assert numbers(objects(app, [C1])) == [1]

    def test_a_group_with_the_same_text_as_its_parent_does_not_add_a_step(self):
        app = board(channel('C1', 'Channel A', f'<ParameterBlock Id="{B1}" Text="Channel A">{obj(2)}</ParameterBlock>'))

        assert numbers(objects(app, [C1])) == [2] and objects(app, [C1, B1]) == []

    def test_a_group_without_a_text_adds_no_step(self):
        app = board(channel('C1', 'Channel A', f'<ParameterBlock Id="{B1}" Text="">{obj(2)}</ParameterBlock>'))

        assert numbers(objects(app, [C1])) == [2] and objects(app, [C1, B1]) == []

    def test_the_text_of_the_path_is_joined_with_an_arrow_when_groups_are_compared(self):
        inner = f'<ParameterBlock Id="{APP}_B2" Text="Channel A › Block">{obj(3)}</ParameterBlock>'
        app = board(channel('C1', 'Channel A', block('B1', 'Block', inner)))

        assert numbers(objects(app, [C1, B1])) == [3] and objects(app, [C1, B1, f'{APP}_B2']) == []

    def test_a_group_without_an_id_is_known_by_its_position_like_in_the_rows_of_the_parameters(self):
        app = board(f'<Channel Text="Channel A">{param(1)}{obj(1)}</Channel>')
        ids = describe_parameters(app, {})[0]['group_ids']

        assert ids[0].startswith('pos:') and numbers(objects(app, ids)) == [1]
        assert objects(app, ['general']) == []

    def test_a_group_of_the_wrong_name_is_not_a_group(self):
        app = board(f'<Channel Id="{C1}" Text="Channel A">{obj(1)}</Channel>')

        assert numbers(objects(app, [C1])) == [1]


class TestPlacementDetails:
    def test_the_walk_does_not_depend_on_the_xml_namespace(self):
        app = board(plain=True)

        assert numbers(objects(app, [C1])) == [1] and numbers(objects(app, [C2])) == [4, 5]

    def test_a_reference_that_is_unknown_or_unnumbered_or_repeated_does_not_stop_the_walk(self):
        refs = f'<ComObjectRef Id="{APP}_O-1_R-2" RefId="{APP}_O-1"/>'
        app = board(channel('C1', 'Channel A', obj(99), obj(2), obj(1), obj(1, 2), obj(3)), refs=refs,
                    unnumbered=(2,))

        assert numbers(objects(app, [C1])) == [1, 3]

    def test_a_group_with_the_text_of_the_root_adds_no_step(self):
        app = board(f'<Channel Id="{C1}" Text="General">{obj(1)}</Channel>')

        assert numbers(objects(app, ['general'])) == [1] and objects(app, [C1]) == []

    def test_chooses_inside_a_branch_are_walked_with_the_same_values(self):
        inner = switch_on(1, when('0', obj(2)), otherwise(obj(3)))
        app = board(channel('C1', 'Channel A', switch_on(1, when('0', inner), otherwise(obj(4)))))

        assert numbers(objects(app, [C1])) == [2]
        assert numbers(objects(app, [C1], rows=rows_of(app, **{'1': '2'}))) == [4]

    def test_an_assignment_inside_a_branch_changes_the_values_for_the_rest_of_the_branch(self):
        inner = assign(1, '1') + switch_on(1, when('1', obj(2)), otherwise(obj(3)))
        app = board(channel('C1', 'Channel A', switch_on(1, otherwise(inner))))

        assert numbers(objects(app, [C1])) == [2]

    def test_a_group_below_a_choose_compares_its_text_with_the_group_around_the_choose(self):
        same = f'<ParameterBlock Id="{B1}" Text="Channel A">{obj(2)}</ParameterBlock>'
        app = board(channel('C1', 'Channel A', switch_on(1, otherwise(same))))

        assert numbers(objects(app, [C1])) == [2] and objects(app, [C1, B1]) == []

    def test_a_group_below_a_choose_still_gets_its_step_when_its_text_differs(self):
        other = f'<ParameterBlock Id="{B1}" Text="Block">{obj(2)}</ParameterBlock>'
        app = board(channel('C1', 'Channel A', switch_on(1, otherwise(other))))

        assert numbers(objects(app, [C1, B1])) == [2]

    def test_a_group_without_a_text_leaves_the_group_text_as_it_was(self):
        inner = f'<ParameterBlock Id="{APP}_B2" Text="Channel A">{obj(2)}</ParameterBlock>'
        app = board(channel('C1', 'Channel A', f'<ParameterBlock Id="{B1}" Text="">{inner}</ParameterBlock>'))

        assert numbers(objects(app, [C1])) == [2] and objects(app, [C1, f'{APP}_B2']) == []

    def test_a_group_without_an_id_is_keyed_by_its_position_below_its_parent(self):
        app = board(channel('C1', 'Channel A', f'<ParameterBlock Text="Sub">{param(1)}{obj(2)}</ParameterBlock>'))
        ids = describe_parameters(app, {})[0]['group_ids']

        assert ids[0] == C1 and ids[1].startswith(f'pos:{C1}/') and numbers(objects(app, ids)) == [2]


class TestModules:
    def module_app(self, *, name=None, dynamic_in_module=None, module_text='<ComObjectRefRef RefId="{ref}"/>'):
        """The module MD with the object 5 in its dynamic part, placed once inside the channel Channel A."""
        static = (f'<ParameterTypes><ParameterType Id="{MD}_PT-1"><TypeRestriction Base="Value" SizeInBit="8">'
                  f'<Enumeration Text="a" Value="0"/><Enumeration Text="b" Value="1"/></TypeRestriction>'
                  f'</ParameterType></ParameterTypes>'
                  f'<Parameters><Parameter Id="{MD}_P-1" Name="Mode" ParameterType="{MD}_PT-1" Value="0"/></Parameters>'
                  f'<ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/></ParameterRefs>'
                  f'<ComObjects><ComObject Id="{MD}_O-5" Number="5" Text="Module object" ObjectSize="1 Bit"/>'
                  f'<ComObject Id="{MD}_O-6" Number="6" Text="Other" ObjectSize="1 Bit"/></ComObjects>'
                  f'<ComObjectRefs><ComObjectRef Id="{MD}_O-5_R-1" RefId="{MD}_O-5"/>'
                  f'<ComObjectRef Id="{MD}_O-6_R-1" RefId="{MD}_O-6"/></ComObjectRefs>')
        inside = dynamic_in_module or f'<ComObjectRefRef RefId="{MD}_O-5_R-1"/>'
        label = '' if name is None else f' Name="{name}"'
        module = f'<Module Id="{MODULE}" RefId="{MD}"{label}/>'
        return with_modules(module_definition(static, inside), objects=(1,), static=(
            f'<ParameterTypes/><Parameters/><ParameterRefs/>'), dynamic=channel('C1', 'Channel A', obj(1), module))

    def test_the_object_of_a_module_is_placed_where_the_module_stands(self):
        app = self.module_app()

        found = objects(app, [C1])

        assert numbers(found) == [1, 5]

    def test_a_named_module_starts_its_own_path_with_its_id(self):
        app = self.module_app(name='Module X')

        assert numbers(objects(app, [C1])) == [1]
        assert numbers(objects(app, [MODULE])) == [5]

    def test_an_unnamed_module_adds_no_step(self):
        assert objects(self.module_app(), [C1, MODULE]) == [] and objects(self.module_app(), [MODULE]) == []

    def test_the_values_of_the_module_decide_its_branches(self):
        inside = (f'<choose ParamRefId="{MD}_R-1"><when test="1"><ComObjectRefRef RefId="{MD}_O-5_R-1"/></when>'
                  f'<when default="true"><ComObjectRefRef RefId="{MD}_O-6_R-1"/></when></choose>')
        app = self.module_app(dynamic_in_module=inside)
        key = instance(MODULE, 'R-1')

        assert numbers(objects(app, [C1])) == [1, 6]
        assert numbers(objects(app, [C1], rows=describe_parameters(app, {key: '1'}))) == [1, 5]

    def blocks(self, *, name=None, text='{{A-1}}', value='Kitchen', tag='NumericArg'):
        """A module whose dynamic part holds a block with the given text, placed in the channel Channel A."""
        static = (f'<ComObjects><ComObject Id="{MD}_O-5" Number="5" Text="Module object" ObjectSize="1 Bit"/>'
                  f'</ComObjects><ComObjectRefs><ComObjectRef Id="{MD}_O-5_R-1" RefId="{MD}_O-5"/></ComObjectRefs>')
        inside = (f'<ParameterBlock Id="{MD}_PB-1" Text="{text}"><ComObjectRefRef RefId="{MD}_O-5_R-1"/>'
                  f'</ParameterBlock>')
        label = '' if name is None else f' Name="{name}"'
        given = '' if value is None else f' Value="{value}"'
        module = f'<Module Id="{MODULE}" RefId="{MD}"{label}><{tag} RefId="{MD}_A-1"{given}/></Module>'
        return with_modules(module_definition(static, inside), objects=(1,), static='',
                            dynamic=channel('C1', 'Channel A', obj(1), module))

    def test_an_argument_of_the_module_fills_the_text_of_a_group_in_it(self):
        app = self.blocks()

        assert numbers(objects(app, [C1, instance(MODULE, 'PB-1')])) == [5]

    def test_a_text_argument_fills_the_text_of_a_group_too(self):
        app = self.blocks(tag='TextArg')

        assert numbers(objects(app, [C1, instance(MODULE, 'PB-1')])) == [5]

    def test_an_argument_without_a_value_leaves_the_text_of_the_group_empty(self):
        app = self.blocks(value=None)

        assert objects(app, [C1, instance(MODULE, 'PB-1')]) == [] and numbers(objects(app, [C1])) == [1, 5]

    def test_an_element_that_is_no_argument_does_not_fill_a_text(self):
        app = self.blocks(tag='Other')

        assert objects(app, [C1, instance(MODULE, 'PB-1')]) == []

    def test_a_group_whose_text_stays_empty_after_the_arguments_adds_no_step(self):
        app = self.blocks(text='{{Other}}')

        assert objects(app, [C1, instance(MODULE, 'PB-1')]) == [] and numbers(objects(app, [C1])) == [1, 5]

    def test_a_group_in_an_unnamed_module_with_the_text_of_the_surrounding_group_adds_no_step(self):
        app = self.blocks(text='Channel A')

        assert objects(app, [C1, instance(MODULE, 'PB-1')]) == [] and numbers(objects(app, [C1])) == [1, 5]

    def test_a_group_in_a_named_module_with_the_name_of_the_module_adds_no_step(self):
        app = self.blocks(name='Module X', text='Module X')

        assert numbers(objects(app, [MODULE])) == [5] and objects(app, [MODULE, instance(MODULE, 'PB-1')]) == []

    def test_a_group_in_a_named_module_with_another_text_adds_a_step(self):
        app = self.blocks(name='Module X', text='Channel A')

        assert numbers(objects(app, [MODULE, instance(MODULE, 'PB-1')])) == [5]

    def test_an_object_reference_without_an_id_in_a_module_is_skipped(self):
        app = self.module_app(dynamic_in_module=f'<ComObjectRefRef/><ComObjectRefRef RefId="{MD}_O-5_R-1"/>')

        assert numbers(objects(app, [C1])) == [1, 5]

    def test_a_module_that_the_product_does_not_define_places_nothing(self):
        app = with_modules(module_definition('', ''), objects=(1,), static='',
                           dynamic=channel('C1', 'Channel A', obj(1), module_ref(instance='M-x', definition='unknown')))

        assert numbers(objects(app, [C1])) == [1]


# ---- the objects of a device ---------------------------------------------------------------------------------------

def project_model(*, links=('1/1/1', '9/9/9')):
    ids = [f'{DEVICE}/O-{n}_R-1' for n in (1, 2, 4)]
    raw = project_raw(
        [device_record(DEVICE, '1.1.1', 'Actuator', objects=ids)],
        {ids[0]: object_record(DEVICE, 1, 'Light {{0}}:', write=True, links=links),
         ids[1]: object_record(DEVICE, 2, 'Dimming', write=True),
         ids[2]: object_record(DEVICE, 4, 'Feedback', transmit=True, links=['1/1/2'])},
        {'1/1/1': group_record('Kitchen light', [ids[0]]), '1/1/2': group_record('Feedback', [ids[2]])})
    return ProjectModel(raw)


class TestDeviceChannelObjects:
    def configuration(self, tmp_path, **more):
        device = {'device_id': DEVICE, 'individual_address': '1.1.1'}
        return FakeConfiguration(board(), product_file(tmp_path), device=device, model=project_model(), **more)

    def test_the_answer_holds_the_objects_of_the_channel_and_the_notes(self, tmp_path):
        answer = device_channel_objects(self.configuration(tmp_path), DEVICE, [C1])

        assert set(answer) == {'objects', 'notes'} and answer['notes'] == []
        assert answer['objects'] == [{
            'number': 1, 'label': 'Light', 'function': 'Function 1', 'present': True,
            'addresses': [{'address': '1/1/1', 'name': 'Kitchen light'}, {'address': '9/9/9', 'name': ''}]}]

    def test_an_object_that_the_project_does_not_hold_is_not_present(self, tmp_path):
        answer = device_channel_objects(self.configuration(tmp_path), DEVICE, [C2])

        assert [(o['number'], o['present']) for o in answer['objects']] == [(4, True), (5, False)]
        assert answer['objects'][1]['label'] == 'Object 5' and answer['objects'][1]['addresses'] == []

    def test_an_object_without_links_has_no_addresses(self, tmp_path):
        answer = device_channel_objects(self.configuration(tmp_path), DEVICE, [C1])

        general = device_channel_objects(self.configuration(tmp_path), DEVICE, ['general'])

        assert general['objects'][0]['present'] is False
        assert answer['objects'][0]['addresses'][0]['address'] == '1/1/1'

    def test_the_objects_of_the_draft_values_are_shown(self, tmp_path):
        config = self.configuration(tmp_path, entries={DEVICE: {}}, described={'proposals': {ref(1): '1'}})

        answer = device_channel_objects(config, DEVICE, [C1])

        assert numbers(answer['objects']) == [1, 2] and answer['objects'][1]['present'] is True

    def test_the_notes_of_the_device_are_passed_on(self, tmp_path):
        config = self.configuration(tmp_path, entries={DEVICE: {}}, described=ValueError('stale'))

        assert len(device_channel_objects(config, DEVICE, [C1])['notes']) == 1

    def test_a_channel_that_is_too_long_is_refused_before_the_device_is_read(self, tmp_path):
        config = self.configuration(tmp_path)

        with refused():
            device_channel_objects(config, DEVICE, ['p'] * 11)

        assert config.calls == []

    def test_a_channel_that_is_no_list_has_no_objects(self, tmp_path):
        assert device_channel_objects(self.configuration(tmp_path), DEVICE, None)['objects'] == []

    def test_an_unknown_device_raises_the_error_of_the_catalog(self, tmp_path):
        with pytest.raises(KeyError):
            device_channel_objects(self.configuration(tmp_path), 'f' * 32, [C1])
