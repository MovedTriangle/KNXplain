"""Room templates: definitions, the index of applications, deviations, object suggestions, preview and commit."""
import copy
import re
from contextlib import contextmanager

import pytest
from pydantic import ValidationError

from configuration.conftest import refused, translated
from devices.profile_data import hex_id
from knxplain.i18n import using_language
from knxplain.projects.changes import RemoveFunctionUnit, apply_change
from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.function_groups import GroupConflict
from knxplain.projects.model import ProjectModel
from knxplain.projects.room_templates import (
    Application, ApplyConflict, MAX_FUNCTIONS, MAX_NAME, MAX_PLANS, MAX_ROOMS, RoomTemplate, StalePreview,
    TemplateConflict, TemplateFunction, TooManyFunctions, _plan, _reviewed, apply_duplicate, commit_template,
    create_template, delete_template, deviations, duplicate_note, mark_override, preview_apply, preview_duplicate,
    suggested_note, template_catalog, update_template, validate_room_templates,
)
from projects.template_data import (  # noqa: F401
    House, MAIN_ONLY, SWITCH, fresh_caches, object_id, sentence, standard_house,
)

pytestmark = pytest.mark.usefixtures('fresh_caches')

HEX = re.compile(r'[0-9a-f]{32}')
KITCHEN, HALL, BEDROOM, STAIRS = 'room-kitchen', 'room-hall', 'room-bedroom', 'room-stairs'


def apply_template(model, template_id, room_ids, preview_token, bindings=None):
    """The reviewed plans of a template, as `commit_template` takes them."""
    plans = _plan(model, None, room_ids, {"template_id": template_id}, bindings, False)
    return [plan for _, plan in _reviewed(plans, preview_token)]


def light(name='Light', **more):
    return {'template_id': 'switch', 'name': name, **more}


def stored_function(number, name='Light', template_id='switch', **more):
    return {'id': hex_id(number), 'template_id': template_id, 'name': name, 'trade': None, 'dpts': {}, **more}


def stored(number, name='Standard', functions=(), *, version=1, retired=(), applications=None):
    return {'id': hex_id(number), 'name': name, 'version': version, 'functions': list(functions),
            'retired': list(retired), 'applications': applications or {}}


def application(room=KITCHEN, function=1, overrides=()):
    return {'room_id': room, 'template_function_id': hex_id(function), 'overrides': list(overrides)}


def raw_with(*templates, house=None):
    raw = (house or standard_house()).raw()
    raw['room_templates'] = {t['id']: copy.deepcopy(t) for t in templates}
    return raw


def created(functions=None, name='Standard', house=None):
    """The project with one template of the given functions; returns (raw, template)."""
    raw, _, template = create_template((house or standard_house()).raw(), name=name,
                                       functions=[light()] if functions is None else functions, live=set())
    return raw, template


def preview_of(raw, template_id, rooms, bindings=None):
    return preview_apply(ProjectModel(raw), template_id, list(rooms), bindings)


def commit(raw, template_id, rooms, bindings=None, *, live=None):
    """Preview, commit and apply the plans to the project, as the interface does. Returns (project, plans)."""
    model = ProjectModel(raw)
    preview = preview_apply(model, template_id, list(rooms), bindings)
    units = set(raw.get('function_units', {})) if live is None else live
    result, _, plans = commit_template(model, raw, template_id, list(rooms), preview['preview_token'], units,
                                       preview['bindings'])
    for plan in plans:
        for change in plan.changes:
            apply_change(result, change)
    return result, plans


def function_ids(template):
    return [f['id'] for f in template['functions']]


@contextmanager
def conflict():
    """The refusal of a plan without any applicable entry. Its text joins the (translated) conflicts, so it is a
    plain `str`; the translations are checked on the conflicts in `preview`."""
    with using_language('de'), pytest.raises(ApplyConflict) as caught:
        yield caught
    assert caught.value.preview['conflicts']


def reason(model, data):
    """The text of the validator that refused `data`: the error object that pydantic keeps in its context."""
    with using_language('de'), pytest.raises(ValidationError) as caught:
        model.model_validate(data)
    return caught.value.errors()[0]['ctx']['error'].args[0]


class TestNotesAndErrors:
    def test_the_notes_are_translated(self):
        assert translated(suggested_note())
        assert translated(duplicate_note())

    def test_the_notes_follow_the_language(self):
        with using_language('de'):
            assert suggested_note() != 'Objects are suggested to the rooms and linked only with “Apply”.'
            assert translated(duplicate_note())

    def test_too_many_functions_names_the_limit_and_a_code(self):
        with refused(TooManyFunctions) as caught:
            raise TooManyFunctions()

        assert caught.value.code == 'too_many_functions'
        assert caught.value.args[0].values == {'count': MAX_PLANS}

    def test_the_conflicts_of_a_refused_plan_form_its_text(self):
        error = ApplyConflict({'conflicts': ['first', 'second'], 'ok': False})

        assert str(error) == 'first; second'

    def test_the_conflicts_are_repeated_as_errors_in_a_copy(self):
        preview = {'conflicts': ['first'], 'ok': False}

        error = ApplyConflict(preview)
        error.preview['errors'].append('more')

        assert error.preview['errors'] == ['first', 'more']
        assert error.preview['conflicts'] == ['first']
        assert error.preview['ok'] is False
        assert 'errors' not in preview

    def test_the_error_classes_belong_to_the_edit_errors(self):
        assert issubclass(StalePreview, EditError)
        assert issubclass(TooManyFunctions, EditError)
        assert issubclass(ApplyConflict, EditError)
        assert issubclass(TemplateConflict, GroupConflict)

    def test_the_limits_are_the_documented_ones(self):
        assert (MAX_NAME, MAX_FUNCTIONS, MAX_ROOMS, MAX_PLANS) == (60, 30, 200, 60)


class TestTemplateFunction:
    def data(self, **more):
        return {'id': hex_id(1), 'template_id': 'switch', 'name': 'Light', **more}

    def test_a_function_normalizes_its_name_and_data_types(self):
        found = TemplateFunction.model_validate(self.data(name='  Ceiling   light ', dpts={'switch': '1.1'}))

        assert found.name == 'Ceiling light'
        assert found.dpts == {'switch': '1.001'}
        assert found.trade is None

    @pytest.mark.parametrize('name', ('', 'x' * 121))
    def test_the_name_must_have_1_to_120_characters(self, name):
        with pytest.raises(ValidationError):
            TemplateFunction.model_validate(self.data(name=name))

    def test_a_name_of_120_characters_is_accepted(self):
        assert TemplateFunction.model_validate(self.data(name='x' * 120))

    def test_a_name_of_spaces_is_refused_with_its_own_text(self):
        found = reason(TemplateFunction, self.data(name='   '))

        assert found.source == 'Please give every template function a name.'

    def test_the_template_must_be_known(self):
        assert reason(TemplateFunction, self.data(template_id='unknown')).source == 'Unknown function template.'

    def test_the_roles_must_belong_to_the_template(self):
        found = reason(TemplateFunction, self.data(dpts={'brightness': '5.001'}))

        assert found.source == 'Unknown role in the template function.'

    def test_a_role_of_the_template_is_accepted(self):
        assert TemplateFunction.model_validate(self.data(template_id='dimming', dpts={'brightness': '5.001'}))

    @pytest.mark.parametrize('trade', (None, 0, 1, 31))
    def test_the_trade_may_be_empty_or_0_to_31(self, trade):
        assert TemplateFunction.model_validate(self.data(trade=trade)).trade == trade

    @pytest.mark.parametrize('trade', (-1, 32, 100))
    def test_another_trade_is_refused(self, trade):
        found = reason(TemplateFunction, self.data(trade=trade))

        assert found.source == 'The trade must have a number from 0 to 31.'

    def test_a_data_type_is_checked(self):
        found = reason(TemplateFunction, self.data(dpts={'switch': '999.999'}))

        assert found.source == 'Please choose a known datapoint type with main and sub type.'

    def test_an_unknown_template_is_named_before_an_unknown_role(self):
        found = reason(TemplateFunction, self.data(template_id='unknown', dpts={'nothing': '1.001'}, trade=99))

        assert found.source == 'Unknown function template.'

    def test_an_unknown_role_is_named_before_a_wrong_trade(self):
        found = reason(TemplateFunction, self.data(dpts={'nothing': '1.001'}, trade=99))

        assert found.source == 'Unknown role in the template function.'

    @pytest.mark.parametrize('identifier', ('', 'A' * 32, 'a' * 31, 'a' * 33))
    def test_the_id_is_32_lowercase_hex_characters(self, identifier):
        with pytest.raises(ValidationError):
            TemplateFunction.model_validate(self.data(id=identifier))

    def test_unknown_fields_are_refused(self):
        with pytest.raises(ValidationError):
            TemplateFunction.model_validate(self.data(objects=[]))

    def test_two_functions_do_not_share_the_default_data_types(self):
        first = TemplateFunction.model_validate(self.data())
        first.dpts['switch'] = '1.001'

        assert TemplateFunction.model_validate(self.data()).dpts == {}


class TestApplicationAndTemplateRecords:
    def test_an_application_names_a_room_a_function_and_its_marked_fields(self):
        found = Application.model_validate({'room_id': 'r', 'template_function_id': hex_id(1),
                                            'overrides': ['name', 'addresses']})

        assert found.overrides == ['name', 'addresses']

    def test_an_application_has_no_marks_by_default(self):
        assert Application.model_validate({'room_id': 'r', 'template_function_id': hex_id(1)}).overrides == []

    @pytest.mark.parametrize('make', (
        lambda: {'room_id': '', 'template_function_id': hex_id(1)},
        lambda: {'room_id': 'r', 'template_function_id': 'x'},
        lambda: {'room_id': 'r', 'template_function_id': hex_id(1), 'overrides': ['color']},
        lambda: {'room_id': 'r', 'template_function_id': hex_id(1), 'extra': 1},
    ), ids=('empty_room', 'bad_function_id', 'unknown_mark', 'extra_field'))
    def test_an_invalid_application_is_refused(self, make):
        with pytest.raises(ValidationError):
            Application.model_validate(make())

    def test_all_four_fields_can_be_marked(self):
        data = {'room_id': 'r', 'template_function_id': hex_id(1), 'overrides': ['name', 'room', 'dpts', 'addresses']}

        assert len(Application.model_validate(data).overrides) == 4

    def test_a_template_without_functions_is_valid(self):
        found = RoomTemplate.model_validate(stored(1))

        assert (found.functions, found.retired, found.applications) == ([], [], {})

    def test_the_defaults_of_two_templates_are_not_shared(self):
        data = {'id': hex_id(1), 'name': 'T', 'version': 1}
        first = RoomTemplate.model_validate(data)
        first.functions.append(1)
        first.applications['x'] = 1

        again = RoomTemplate.model_validate(data)

        assert (again.functions, again.applications) == ([], {})

    @pytest.mark.parametrize('version', (0, -1))
    def test_the_version_starts_at_1(self, version):
        with pytest.raises(ValidationError):
            RoomTemplate.model_validate(stored(1, version=version))

    @pytest.mark.parametrize('name', ('', 'x' * 61))
    def test_the_name_must_have_1_to_60_characters(self, name):
        with pytest.raises(ValidationError):
            RoomTemplate.model_validate(stored(1, name=name))

    def test_a_name_of_60_characters_is_accepted(self):
        assert RoomTemplate.model_validate(stored(1, name='x' * 60))

    def test_a_template_holds_at_most_30_functions(self):
        RoomTemplate.model_validate(stored(1, functions=[stored_function(n) for n in range(10, 40)]))
        with pytest.raises(ValidationError):
            RoomTemplate.model_validate(stored(1, functions=[stored_function(n) for n in range(10, 41)]))

    def test_retired_functions_are_not_limited(self):
        assert RoomTemplate.model_validate(stored(1, retired=[stored_function(n) for n in range(10, 50)]))

    def test_function_ids_are_unique_across_functions_and_retired(self):
        data = stored(1, functions=[stored_function(5)], retired=[stored_function(5)])

        assert reason(RoomTemplate, data).source == 'Template functions need unique ids.'

    def test_function_ids_are_unique_within_the_functions(self):
        data = stored(1, functions=[stored_function(5), stored_function(5)])

        assert reason(RoomTemplate, data).source == 'Template functions need unique ids.'

    def test_function_ids_are_unique_within_the_retired(self):
        data = stored(1, retired=[stored_function(5), stored_function(5)])

        assert reason(RoomTemplate, data).source == 'Template functions need unique ids.'

    @pytest.mark.parametrize('key', ('x', 'a' * 31, 'a' * 33, 'A' * 32, 'g' * 32, ''))
    def test_an_application_is_saved_under_the_id_of_its_function_unit(self, key):
        data = stored(1, applications={key: application()})

        assert reason(RoomTemplate, data).source == 'Applications are saved under the id of their function.'

    def test_a_valid_application_key_is_accepted(self):
        assert RoomTemplate.model_validate(stored(1, applications={hex_id(9): application()}))

    def test_one_bad_key_among_good_ones_is_found(self):
        data = stored(1, applications={hex_id(9): application(), 'bad': application()})

        assert reason(RoomTemplate, data).source == 'Applications are saved under the id of their function.'


class TestValidateRoomTemplates:
    def test_a_project_without_templates_is_valid(self):
        validate_room_templates({})
        validate_room_templates({'room_templates': None})

    def test_templates_under_their_ids_are_valid(self):
        validate_room_templates({'room_templates': {hex_id(1): stored(1), hex_id(2): stored(2)}})

    def test_an_empty_dictionary_is_valid(self):
        validate_room_templates({'room_templates': {}})

    @pytest.mark.parametrize('make', (lambda: [], lambda: [stored(1)], lambda: 'x', lambda: 0),
                             ids=('empty_list', 'list_of_templates', 'text', 'number'))
    def test_templates_must_be_a_dictionary(self, make):
        with refused() as caught:
            validate_room_templates({'room_templates': make()})

        assert caught.value.args[0].source.startswith('Room templates must be saved as separate')

    def test_a_template_must_be_saved_under_its_id(self):
        with refused() as caught:
            validate_room_templates({'room_templates': {hex_id(2): stored(1)}})

        assert caught.value.args[0].source == 'Room templates are saved under their id.'

    def test_every_template_is_checked(self):
        with pytest.raises(ValidationError):
            validate_room_templates({'room_templates': {hex_id(1): stored(1), hex_id(2): stored(2, version=0)}})


class TestCreateTemplate:
    def test_a_template_with_its_functions_is_added(self):
        raw = standard_house().raw()

        result, messages, template = create_template(raw, name='Standard', live=set(), functions=[
            light('Ceiling', trade=1, dpts={'switch': '1.1'}), {'template_id': 'dimming', 'name': 'Dimmer'}])

        assert HEX.fullmatch(template['id'])
        assert result['room_templates'] == {template['id']: template}
        assert (template['name'], template['version'], template['retired'], template['applications']) == (
            'Standard', 1, [], {})
        assert [(f['template_id'], f['name'], f['trade'], f['dpts']) for f in template['functions']] == [
            ('switch', 'Ceiling', 1, {'switch': '1.001'}), ('dimming', 'Dimmer', None, {})]
        assert len(messages) == 1

    def test_the_functions_get_their_own_ids(self):
        _, _, template = create_template({}, name='T', live=set(), functions=[light('A'), light('B')])

        assert all(HEX.fullmatch(i) for i in function_ids(template))
        assert len(set(function_ids(template))) == 2

    def test_a_given_function_id_is_kept_and_an_empty_one_is_replaced(self):
        _, _, template = create_template({}, name='T', live=set(), functions=[
            light('A', id=hex_id(7)), light('B', id='')])

        assert function_ids(template)[0] == hex_id(7)
        assert HEX.fullmatch(function_ids(template)[1])

    def test_the_project_is_not_changed_in_place(self):
        raw = standard_house().raw()
        before = copy.deepcopy(raw)

        create_template(raw, name='T', live=set(), functions=[light()])

        assert raw == before

    def test_the_other_templates_stay_and_get_pruned_by_the_live_units(self):
        other = stored(2, 'Other', [stored_function(5)], applications={hex_id(80): application(function=5),
                                                                        hex_id(81): application(function=5)})
        raw = raw_with(other)

        result, _, template = create_template(raw, name='T', live=set((hex_id(80),)), functions=[])

        assert set(result['room_templates']) == {hex_id(2), template['id']}
        assert set(result['room_templates'][hex_id(2)]['applications']) == {hex_id(80)}

    def test_retired_functions_of_other_templates_stay_while_a_unit_uses_them(self):
        other = stored(2, 'Other', [], retired=[stored_function(5), stored_function(6)],
                       applications={hex_id(80): application(function=5)})

        result, _, _ = create_template(raw_with(other), name='T', live={hex_id(80)}, functions=[])

        assert [f['id'] for f in result['room_templates'][hex_id(2)]['retired']] == [hex_id(5)]

    def test_the_name_is_cleaned(self):
        _, messages, template = create_template({}, name='  Standard   room ', live=set(), functions=[])

        assert template['name'] == 'Standard room'
        assert messages[0].values['name'] == 'Standard room'

    def test_a_name_that_is_no_text_is_read_as_text(self):
        _, _, template = create_template({}, name=5, live=set(), functions=[])

        assert template['name'] == '5'

    @pytest.mark.parametrize('name', ('', '   '))
    def test_an_empty_name_is_refused(self, name):
        with refused(EditError) as caught:
            create_template({}, name=name, live=set(), functions=[])

        assert caught.value.args[0].values == {'count': MAX_NAME}

    def test_a_name_of_60_characters_is_accepted_and_61_is_not(self):
        assert create_template({}, name='x' * 60, live=set(), functions=[])
        with refused(EditError):
            create_template({}, name='x' * 61, live=set(), functions=[])

    def test_the_length_of_the_name_is_taken_after_cleaning(self):
        _, _, template = create_template({}, name='  ' + 'x' * 60 + '   ', live=set(), functions=[])

        assert len(template['name']) == 60

    def test_at_most_30_functions_are_accepted(self):
        _, _, template = create_template({}, name='T', live=set(), functions=[light(f'F{n}') for n in range(30)])

        assert len(template['functions']) == 30
        with refused(EditError) as caught:
            create_template({}, name='T', live=set(), functions=[light(f'F{n}') for n in range(31)])

        assert caught.value.args[0].values == {'count': MAX_FUNCTIONS}

    def test_an_unknown_function_template_is_refused_with_its_reason(self):
        with sentence('Unknown function template.'):
            create_template({}, name='T', live=set(), functions=[{'template_id': 'nothing', 'name': 'A'}])

    def test_an_invalid_value_is_named_by_its_field_path(self):
        with refused(EditError) as caught:
            create_template({}, name='T', live=set(), functions=[light('ok'), light('x' * 121)])

        assert caught.value.args[0].values == {'field': 'functions.1.name'}

    def test_a_missing_field_is_named_too(self):
        with refused(EditError) as caught:
            create_template({}, name='T', live=set(), functions=[{'name': 'A'}])

        assert caught.value.args[0].values == {'field': 'functions.0.template_id'}

    def test_a_message_names_the_template_and_counts_the_functions(self):
        _, messages, _ = create_template({}, name='Standard', live=set(), functions=[light('A'), light('B')])

        assert translated(messages[0])
        assert messages[0].values == {'name': 'Standard', 'count': 2}
        assert 'functions' in messages[0].source

    def test_the_result_shares_no_data_with_the_project(self):
        other = stored(2, 'Other', [stored_function(5)], applications={hex_id(80): application(function=5)})
        raw = raw_with(other)
        before = copy.deepcopy(raw)

        result, _, _ = create_template(raw, name='T', live={hex_id(80)}, functions=[light()])
        result['devices'][hex_id(1)]['name'] = 'Changed'
        result['room_templates'][hex_id(2)]['applications'][hex_id(80)]['overrides'].append('name')
        result['room_templates'][hex_id(2)]['functions'][0]['name'] = 'Changed'

        assert raw == before

    def test_a_message_uses_the_singular_for_one_function(self):
        _, messages, _ = create_template({}, name='Standard', live=set(), functions=[light()])

        assert translated(messages[0])
        assert messages[0].values['count'] == 1
        assert 'function' in messages[0].source and 'functions' not in messages[0].source

    def test_a_template_without_functions_uses_the_plural(self):
        _, messages, _ = create_template({}, name='Standard', live=set(), functions=[])

        assert messages[0].values['count'] == 0
        assert 'functions' in messages[0].source

    def test_a_damaged_template_in_the_project_stops_the_save(self):
        raw = raw_with(stored(2, version=0))

        with pytest.raises(EditError):
            create_template(raw, name='T', live=set(), functions=[])

    def test_a_template_under_another_id_stops_the_save(self):
        raw = {'room_templates': {hex_id(3): stored(2)}}

        with sentence('Room templates are saved under their id.'):
            create_template(raw, name='T', live=set(), functions=[])


class TestUpdateTemplate:
    def setup_template(self):
        a, b = stored_function(1, 'A'), stored_function(2, 'B')
        units = {hex_id(80): application(KITCHEN, 1), hex_id(81): application(HALL, 2)}
        return raw_with(stored(9, 'Std', [a, b], version=3, applications=units)), {hex_id(80), hex_id(81)}

    def test_the_new_definition_raises_the_version_by_one(self):
        raw, live = self.setup_template()

        result, messages, template = update_template(
            raw, hex_id(9), name='Renamed', version=3, live=live,
            functions=[stored_function(1, 'A2'), stored_function(2, 'B')])

        assert result['room_templates'][hex_id(9)] == template
        assert (template['name'], template['version']) == ('Renamed', 4)
        assert [f['name'] for f in template['functions']] == ['A2', 'B']
        assert translated(messages[0])
        assert messages[0].values == {'name': 'Renamed', 'version': 4}

    def test_the_project_is_not_changed_in_place(self):
        raw, live = self.setup_template()
        before = copy.deepcopy(raw)

        update_template(raw, hex_id(9), name='X', version=3, live=live, functions=[])

        assert raw == before

    def test_a_removed_function_is_retired_while_a_unit_refers_to_it(self):
        raw, live = self.setup_template()

        _, _, template = update_template(raw, hex_id(9), name='Std', version=3, live=live,
                                         functions=[stored_function(1, 'A')])

        assert function_ids(template) == [hex_id(1)]
        assert [f['id'] for f in template['retired']] == [hex_id(2)]
        assert set(template['applications']) == {hex_id(80), hex_id(81)}

    def test_a_removed_function_is_dropped_when_no_unit_is_left(self):
        raw, _ = self.setup_template()

        _, _, template = update_template(raw, hex_id(9), name='Std', version=3, live={hex_id(80)},
                                         functions=[stored_function(1, 'A')])

        assert template['retired'] == []
        assert set(template['applications']) == {hex_id(80)}

    def test_the_applications_of_vanished_units_are_pruned(self):
        raw, _ = self.setup_template()

        _, _, template = update_template(raw, hex_id(9), name='Std', version=3, live=set(),
                                         functions=[stored_function(1), stored_function(2, 'B')])

        assert template['applications'] == {}

    def test_retired_functions_stay_in_front_of_newly_retired_ones(self):
        a, b, c = stored_function(1, 'A'), stored_function(2, 'B'), stored_function(3, 'C')
        units = {hex_id(80): application(KITCHEN, 1), hex_id(81): application(KITCHEN, 2),
                 hex_id(82): application(KITCHEN, 3)}
        raw = raw_with(stored(9, 'Std', [b, c], retired=[a], applications=units))

        _, _, template = update_template(raw, hex_id(9), name='Std', version=1, live=set(units), functions=[b])

        assert [f['id'] for f in template['retired']] == [hex_id(1), hex_id(3)]

    def test_a_retired_function_can_return_by_its_id(self):
        a, b = stored_function(1, 'A'), stored_function(2, 'B')
        raw = raw_with(stored(9, 'Std', [a], retired=[b], applications={hex_id(80): application(KITCHEN, 2)}))

        _, _, template = update_template(raw, hex_id(9), name='Std', version=1, live={hex_id(80)}, functions=[a, b])

        assert function_ids(template) == [hex_id(1), hex_id(2)]
        assert template['retired'] == []

    def test_a_new_function_gets_an_id_and_old_ones_without_an_id_are_retired(self):
        raw, live = self.setup_template()

        _, _, template = update_template(raw, hex_id(9), name='Std', version=3, live=live, functions=[light('New')])

        assert HEX.fullmatch(template['functions'][0]['id'])
        assert [f['id'] for f in template['retired']] == [hex_id(1), hex_id(2)]

    def test_the_other_templates_stay_but_are_pruned(self):
        raw, live = self.setup_template()
        raw['room_templates'][hex_id(8)] = stored(8, 'Other', [stored_function(5)],
                                                  applications={hex_id(90): application(HALL, 5)})

        result, _, _ = update_template(raw, hex_id(9), name='Std', version=3, live=live, functions=[])

        assert result['room_templates'][hex_id(8)]['applications'] == {}
        assert result['room_templates'][hex_id(8)]['functions'] == raw['room_templates'][hex_id(8)]['functions']

    def test_a_template_that_is_gone_is_refused(self):
        raw, live = self.setup_template()

        with refused(NotFound):
            update_template(raw, hex_id(7), name='Std', version=3, live=live, functions=[])

    @pytest.mark.parametrize('version', (2, 4, 1))
    def test_a_template_of_another_version_is_refused(self, version):
        raw, live = self.setup_template()

        with refused(TemplateConflict):
            update_template(raw, hex_id(9), name='Std', version=version, live=live, functions=[])

    def test_a_missing_template_is_reported_before_the_version(self):
        with refused(NotFound):
            update_template({}, hex_id(7), name='Std', version=99, live=set(), functions=[])

    def test_a_project_without_templates_has_none_to_update(self):
        with refused(NotFound):
            update_template({'room_templates': None}, hex_id(7), name='Std', version=1, live=set(), functions=[])

    def test_an_invalid_name_is_refused(self):
        raw, live = self.setup_template()

        with refused(EditError):
            update_template(raw, hex_id(9), name='', version=3, live=live, functions=[])

    def test_the_version_check_reads_the_stored_version(self):
        raw, live = self.setup_template()
        result, _, _ = update_template(raw, hex_id(9), name='Std', version=3, live=live, functions=[])

        with refused(TemplateConflict):
            update_template(result, hex_id(9), name='Std', version=3, live=live, functions=[])
        assert update_template(result, hex_id(9), name='Std', version=4, live=live, functions=[])


class TestDeleteTemplate:
    def test_a_template_is_removed_and_the_other_ones_stay(self):
        raw = raw_with(stored(1, 'First', version=2), stored(2, 'Second'))

        result, messages = delete_template(raw, hex_id(1), version=2, live=set())

        assert set(result['room_templates']) == {hex_id(2)}
        assert translated(messages[0])
        assert messages[0].values == {'name': 'First'}

    def test_the_project_is_not_changed_in_place(self):
        raw = raw_with(stored(1))
        before = copy.deepcopy(raw)

        delete_template(raw, hex_id(1), version=1, live=set())

        assert raw == before

    def test_the_other_templates_are_pruned_by_the_live_units(self):
        other = stored(2, 'Second', [stored_function(5)], applications={hex_id(90): application(function=5)})

        result, _ = delete_template(raw_with(stored(1), other), hex_id(1), version=1, live=set())

        assert result['room_templates'][hex_id(2)]['applications'] == {}

    def test_a_template_that_is_gone_is_refused(self):
        with refused(NotFound):
            delete_template(raw_with(stored(1)), hex_id(2), version=1, live=set())

    @pytest.mark.parametrize('version', (0, 2))
    def test_a_template_of_another_version_is_refused(self, version):
        with refused(TemplateConflict):
            delete_template(raw_with(stored(1)), hex_id(1), version=version, live=set())

    def test_the_last_template_can_be_removed(self):
        result, _ = delete_template(raw_with(stored(1)), hex_id(1), version=1, live=set())

        assert result['room_templates'] == {}


class TestMarkOverride:
    def raw(self):
        return {'room_templates': {
            hex_id(1): stored(1, applications={hex_id(80): application(overrides=['room'])}),
            hex_id(2): stored(2, applications={hex_id(81): application(overrides=())})}}

    def test_a_field_is_added_in_the_order_of_the_fields(self):
        raw = self.raw()

        mark_override(raw, hex_id(80), 'name')

        assert raw['room_templates'][hex_id(1)]['applications'][hex_id(80)]['overrides'] == ['name', 'room']

    def test_a_field_that_is_marked_already_stays_once(self):
        raw = self.raw()

        mark_override(raw, hex_id(80), 'room')
        mark_override(raw, hex_id(80), 'room')

        assert raw['room_templates'][hex_id(1)]['applications'][hex_id(80)]['overrides'] == ['room']

    @pytest.mark.parametrize('field', ('name', 'room', 'dpts', 'addresses'))
    def test_every_field_can_be_marked(self, field):
        raw = self.raw()

        mark_override(raw, hex_id(81), field)

        assert raw['room_templates'][hex_id(2)]['applications'][hex_id(81)]['overrides'] == [field]

    def test_the_function_is_looked_up_in_every_template(self):
        raw = self.raw()

        mark_override(raw, hex_id(81), 'dpts')

        assert raw['room_templates'][hex_id(1)]['applications'][hex_id(80)]['overrides'] == ['room']

    def test_the_result_holds_all_marks_in_the_order_of_the_fields(self):
        raw = self.raw()
        for field in ('addresses', 'dpts', 'name'):
            mark_override(raw, hex_id(80), field)

        assert raw['room_templates'][hex_id(1)]['applications'][hex_id(80)]['overrides'] == [
            'name', 'room', 'dpts', 'addresses']

    @pytest.mark.parametrize('field', ('color', '', 'Name'))
    def test_an_unknown_field_is_refused(self, field):
        with refused(EditError):
            mark_override(self.raw(), hex_id(80), field)

    def test_a_function_without_a_template_is_refused(self):
        with refused(NotFound):
            mark_override(self.raw(), hex_id(99), 'name')

    def test_a_project_without_templates_has_no_function_of_a_template(self):
        with refused(NotFound):
            mark_override({}, hex_id(80), 'name')
        with refused(NotFound):
            mark_override({'room_templates': None}, hex_id(80), 'name')

    def test_an_unknown_field_is_named_before_a_missing_function(self):
        with refused(EditError) as caught:
            mark_override({}, hex_id(80), 'color')

        assert not isinstance(caught.value, NotFound)


class TestDeviations:
    def function(self, **more):
        return {'template_id': 'dimming', 'name': 'Light', 'trade': None, 'dpts': {}, **more}

    def unit(self, **more):
        roles = {'switch': {'dpt': '1.001', 'custom_address': False},
                 'brightness': {'dpt': '5.001', 'custom_address': False}}
        return {'name': 'Light', 'room_id': KITCHEN, 'roles': roles, **more}

    def test_a_unit_like_its_template_function_has_no_deviation(self):
        assert deviations(self.function(), self.unit(), KITCHEN) == []

    def test_another_name_is_a_deviation(self):
        assert deviations(self.function(), self.unit(name='Lamp'), KITCHEN) == ['name']

    def test_another_room_is_a_deviation(self):
        assert deviations(self.function(), self.unit(), HALL) == ['room']

    def test_another_data_type_is_a_deviation(self):
        unit = self.unit()
        unit['roles']['brightness']['dpt'] = '5.004'

        assert deviations(self.function(), unit, KITCHEN) == ['dpts']

    def test_a_custom_address_is_a_deviation(self):
        unit = self.unit()
        unit['roles']['switch']['custom_address'] = True

        assert deviations(self.function(), unit, KITCHEN) == ['addresses']

    def test_a_role_without_a_stored_type_has_the_default_of_the_template(self):
        unit = self.unit()
        unit['roles']['brightness']['dpt'] = None
        del unit['roles']['switch']['dpt']

        assert deviations(self.function(), unit, KITCHEN) == []

    def test_the_type_of_the_template_function_replaces_the_default(self):
        function = self.function(dpts={'brightness': '5.004'})
        unit = self.unit()

        assert deviations(function, unit, KITCHEN) == ['dpts']
        unit['roles']['brightness']['dpt'] = '5.004'
        assert deviations(function, unit, KITCHEN) == []

    def test_an_empty_type_of_the_template_function_means_the_default(self):
        assert deviations(self.function(dpts={'brightness': ''}), self.unit(), KITCHEN) == []

    def test_the_deviations_come_in_the_order_of_the_fields(self):
        unit = self.unit(name='Lamp', room_id=HALL)
        unit['roles']['switch']['custom_address'] = True
        unit['roles']['brightness']['dpt'] = '5.004'

        assert deviations(self.function(), unit, KITCHEN) == ['name', 'room', 'dpts', 'addresses']

    def test_a_function_without_data_types_and_trade_is_read(self):
        function = {'template_id': 'dimming', 'name': 'Light'}

        assert deviations(function, self.unit(), KITCHEN) == []
        assert deviations({**function, 'dpts': None}, self.unit(), KITCHEN) == []

    def test_a_role_that_the_template_does_not_know_has_no_default(self):
        unit = self.unit()
        unit['roles']['mystery'] = {'dpt': '1.001'}

        assert deviations(self.function(), unit, KITCHEN) == ['dpts']

    def test_a_role_without_any_type_and_default_is_no_deviation(self):
        unit = self.unit()
        unit['roles']['mystery'] = {}

        assert deviations(self.function(), unit, KITCHEN) == []

    def test_the_name_is_compared_exactly(self):
        assert deviations(self.function(), self.unit(name='light'), KITCHEN) == ['name']

    def test_a_unit_without_roles_has_no_deviation_in_types_and_addresses(self):
        assert deviations(self.function(), self.unit(roles={}), KITCHEN) == []


def linked(raw, oid, address='9/1/1'):
    """Link an object of the project to a group address, so that it is no longer free."""
    raw['communication_objects'][oid]['group_address_links'].append(address)
    group = raw['group_addresses'].setdefault(address, {'name': 'Foreign', 'dpt': SWITCH,
                                                        'communication_object_ids': []})
    group['communication_object_ids'].append(oid)


def explicit(room, function, **roles):
    return {room: {function: {role: list(objects) for role, objects in roles.items()}}}


class TestCatalog:
    def test_a_project_without_templates_has_an_empty_catalog(self):
        assert template_catalog(standard_house().model()) == []

    def test_a_template_without_applications_lists_its_functions(self):
        raw, template = created([light('Light', trade=1)])

        (entry,) = template_catalog(ProjectModel(raw))

        assert (entry['id'], entry['name'], entry['version']) == (template['id'], 'Standard', 1)
        assert entry['applications'] == 0
        assert entry['rooms'] == []
        assert entry['applied'] == []
        assert [(f['id'], f['name'], f['trade'], f['dpts']) for f in entry['functions']] == [
            (template['functions'][0]['id'], 'Light', 1, {})]
        assert set(entry) == {'id', 'name', 'version', 'functions', 'applications', 'rooms', 'applied'}

    def test_a_function_carries_the_name_of_its_function_template(self):
        raw, _ = created([light(), {'template_id': 'dimming', 'name': 'Dimmer'}])

        (entry,) = template_catalog(ProjectModel(raw))

        assert [f['template_name'] for f in entry['functions']] == ['Switch light', 'Dim light']

    def test_the_names_of_the_function_templates_follow_the_language(self):
        raw, _ = created()

        with using_language('de'):
            (entry,) = template_catalog(ProjectModel(raw))

        assert entry['functions'][0]['template_name'] != 'Switch light'
        assert translated(entry['functions'][0]['template_name'])

    def test_the_templates_are_sorted_by_name_without_regard_to_case_and_then_by_id(self):
        raw = raw_with(stored(5, 'beta'), stored(4, 'Alpha'), stored(3, 'alpha'), stored(6, 'Zeta'))

        found = template_catalog(ProjectModel(raw))

        assert [e['id'] for e in found] == [hex_id(3), hex_id(4), hex_id(5), hex_id(6)]

    def test_the_applications_name_function_room_and_marks(self):
        raw, template = created([light('Light'), light('Lamp')])
        raw, _ = commit(raw, template['id'], [KITCHEN, BEDROOM])

        (entry,) = template_catalog(ProjectModel(raw))

        assert entry['applications'] == 3
        assert entry['rooms'] == [BEDROOM, KITCHEN]
        assert sorted((a['function'], a['room'], a['room_id']) for a in entry['applied']) == [
            ('Lamp', 'Kitchen', KITCHEN), ('Light', 'Bedroom', BEDROOM), ('Light', 'Kitchen', KITCHEN)]
        assert all(a['overrides'] == [] and HEX.fullmatch(a['function_id']) for a in entry['applied'])
        assert {a['template_function_id'] for a in entry['applied']} == set(function_ids(template))
        assert all(set(a) == {'function_id', 'function', 'room_id', 'room', 'template_function_id', 'overrides'}
                   for a in entry['applied'])

    def test_the_function_name_is_the_one_of_the_live_unit(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN])
        unit = next(iter(raw['function_units'].values()))
        unit['name'] = 'Renamed on site'

        (entry,) = template_catalog(ProjectModel(raw))

        assert entry['applied'][0]['function'] == 'Renamed on site'
        assert entry['functions'][0]['name'] == 'Light'

    def test_an_application_of_a_vanished_unit_does_not_count(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN])
        raw['room_templates'][template['id']]['applications'][hex_id(99)] = application(HALL, 1)

        (entry,) = template_catalog(ProjectModel(raw))

        assert entry['applications'] == 1
        assert entry['rooms'] == [KITCHEN]
        assert len(entry['applied']) == 1

    def test_a_room_that_is_gone_shows_its_id(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN])
        raw['room_templates'][template['id']]['applications'][next(iter(raw['function_units']))][
            'room_id'] = 'room-gone'

        (entry,) = template_catalog(ProjectModel(raw))

        assert (entry['applied'][0]['room_id'], entry['applied'][0]['room']) == ('room-gone', 'room-gone')

    def test_a_unit_that_deviates_is_marked_by_the_fields(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN])
        uid, unit = next(iter(raw['function_units'].items()))
        unit['name'] = 'Other'
        raw['room_templates'][template['id']]['applications'][uid]['room_id'] = HALL  # the unit stays in the kitchen

        (entry,) = template_catalog(ProjectModel(raw))

        assert entry['applied'][0]['overrides'] == ['name', 'room']

    def test_a_custom_address_and_another_type_are_deviations(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN])
        unit = next(iter(raw['function_units'].values()))
        unit['roles']['switch']['custom_address'] = True
        raw['room_templates'][template['id']]['functions'][0]['dpts'] = {'switch_status': '1.002'}

        (entry,) = template_catalog(ProjectModel(raw))

        assert entry['applied'][0]['overrides'] == ['dpts', 'addresses']

    def test_a_mark_of_the_index_joins_the_derived_deviations_in_the_order_of_the_fields(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN])
        uid = next(iter(raw['function_units']))
        raw['function_units'][uid]['name'] = 'Other'
        raw['room_templates'][template['id']]['applications'][uid]['overrides'] = ['addresses', 'room']

        (entry,) = template_catalog(ProjectModel(raw))

        assert entry['applied'][0]['overrides'] == ['name', 'room', 'addresses']

    def test_a_retired_function_still_defines_its_deviations(self):
        raw, template = created([light('Light'), light('Lamp')])
        raw, _ = commit(raw, template['id'], [KITCHEN])
        live = set(raw['function_units'])
        updated, _, _ = update_template(raw, template['id'], name='Standard', version=1, live=live,
                                        functions=template['functions'][:1])
        retired_unit = next(u for u in updated['function_units'].values() if u['name'] == 'Lamp')
        retired_unit['name'] = 'Changed'

        (entry,) = template_catalog(ProjectModel(updated))

        lamp = next(a for a in entry['applied'] if a['function'] == 'Changed')
        assert lamp['overrides'] == ['name']
        assert entry['functions'] == [{**template['functions'][0], 'template_name': 'Switch light'}]

    def test_an_unknown_definition_leaves_only_the_explicit_marks(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN])
        uid = next(iter(raw['function_units']))
        raw['function_units'][uid]['name'] = 'Other'
        entry = raw['room_templates'][template['id']]['applications'][uid]
        entry['template_function_id'] = hex_id(404)
        entry['overrides'] = ['dpts']

        (found,) = template_catalog(ProjectModel(raw))

        assert found['applied'][0]['overrides'] == ['dpts']

    def test_a_project_without_function_units_has_no_applications(self):
        raw = raw_with(stored(1, 'T', [stored_function(1)], applications={hex_id(80): application(KITCHEN, 1)}))

        (entry,) = template_catalog(ProjectModel(raw))
        preview = preview_of(raw, hex_id(1), [KITCHEN])

        assert (entry['applications'], entry['rooms'], entry['applied']) == (0, [], [])
        assert [row['action'] for row in preview['plans']] == ['add']

    def test_the_catalog_does_not_change_the_project(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN])
        before = copy.deepcopy(raw)

        template_catalog(ProjectModel(raw))

        assert raw == before


class TestChoosingRooms:
    def test_at_least_one_room_is_needed(self):
        raw, template = created()

        with refused(EditError) as caught:
            preview_of(raw, template['id'], [])

        assert caught.value.args[0].values == {'count': MAX_ROOMS}

    def test_the_most_rooms_that_are_accepted_are_200(self):
        raw, template = created()

        with refused(EditError) as caught:
            preview_of(raw, template['id'], [f'unknown-{n}' for n in range(200)])

        assert caught.value.args[0].values == {'room': 'unknown-0'}

    def test_201_rooms_are_too_many(self):
        raw, template = created()

        with refused(EditError) as caught:
            preview_of(raw, template['id'], [f'unknown-{n}' for n in range(201)])

        assert caught.value.args[0].values == {'count': MAX_ROOMS}

    def test_a_room_may_be_chosen_only_once(self):
        raw, template = created()

        with refused(EditError) as caught:
            preview_of(raw, template['id'], [KITCHEN, HALL, KITCHEN])

        assert caught.value.args[0].source == 'Every room may be chosen only once.'

    def test_an_unknown_room_is_named(self):
        raw, template = created()

        with refused(EditError) as caught:
            preview_of(raw, template['id'], [KITCHEN, 'room-nowhere'])

        assert caught.value.args[0].values == {'room': 'room-nowhere'}

    @pytest.mark.parametrize('space', ('board', 'floor-0', 'building', 'cabinet'))
    def test_a_space_that_is_no_room_is_refused_by_name(self, space):
        raw, template = created()
        names = {'board': 'Board room', 'floor-0': 'Ground floor', 'building': 'House', 'cabinet': 'Cabinet'}

        with refused(EditError) as caught:
            preview_of(raw, template['id'], [space])

        assert caught.value.args[0].values == {'name': names[space]}

    @pytest.mark.parametrize('room', (KITCHEN, HALL, STAIRS))
    def test_a_room_a_corridor_and_a_stairway_are_rooms(self, room):
        raw, template = created()

        assert preview_of(raw, template['id'], [room])['template_id'] == template['id']

    def test_objects_for_rooms_that_are_not_chosen_are_refused(self):
        raw, template = created()
        function = template['functions'][0]['id']
        bindings = {BEDROOM: {function: {}}, HALL: {function: {}}, KITCHEN: {function: {}}}

        with refused(EditError) as caught:
            preview_of(raw, template['id'], [KITCHEN], bindings)

        assert caught.value.args[0].values == {'rooms': f'{BEDROOM}, {HALL}'}

    def test_a_template_that_is_gone_is_refused_before_the_rooms(self):
        raw, _ = created()

        with refused(NotFound):
            preview_of(raw, hex_id(404), [])

    def test_a_project_without_templates_has_none(self):
        with refused(NotFound):
            preview_of(standard_house().raw(), hex_id(1), [KITCHEN])

    def test_the_room_order_decides_the_order_of_the_plans(self):
        raw, template = created()

        rooms = [row['room_id'] for row in preview_of(raw, template['id'], [BEDROOM, KITCHEN])['plans']]

        assert rooms == [BEDROOM, KITCHEN]


class TestSuggestions:
    def test_a_room_gets_a_receiving_actuator_object_a_button_and_a_status_object(self):
        raw, template = created()

        preview = preview_of(raw, template['id'], [KITCHEN])

        (function,) = template['functions']
        assert preview['bindings'] == {KITCHEN: {function['id']: {
            'switch': [object_id(1, 'O-1'), object_id(2)], 'switch_status': [object_id(1, 'O-2')]}}}
        assert preview['suggested_bindings'] == preview['bindings']
        assert preview['ok'] and preview['conflicts'] == []

    def test_each_room_gets_the_objects_of_its_own_devices(self):
        raw, template = created()

        preview = preview_of(raw, template['id'], [HALL, BEDROOM])

        (function,) = template['functions']
        assert preview['bindings'][HALL][function['id']] == {
            'switch': [object_id(4, 'O-1')], 'switch_status': [object_id(4, 'O-2')]}
        assert preview['bindings'][BEDROOM][function['id']] == {
            'switch': [object_id(5, 'O-1')], 'switch_status': [object_id(5, 'O-2')]}

    def test_a_device_below_the_room_belongs_to_the_room(self):
        house = standard_house()
        house.space('Gallery', 'Room', 'room-gallery', 'room-hall')
        house.space('Alcove', 'DistributionBoard', 'alcove', 'room-gallery')
        house.actuator(6, 'alcove')
        raw, template = created(house=house)

        hall = preview_of(raw, template['id'], [HALL])
        gallery = preview_of(raw, template['id'], [HALL, 'room-gallery'])

        (function,) = template['functions']
        assert hall['bindings'][HALL][function['id']]['switch'] == [object_id(4, 'O-1')]
        assert gallery['bindings'][HALL][function['id']]['switch'] == [object_id(4, 'O-1')]
        assert gallery['bindings']['room-gallery'][function['id']]['switch'] == [object_id(6, 'O-1')]

    def test_an_object_is_not_suggested_to_two_rooms(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Hall', 'Room', 'hall', 'flat')
        house.space('Gallery', 'Room', 'gallery', 'hall')
        house.actuator(6, 'gallery')
        raw, template = created(house=house)

        preview = preview_of(raw, template['id'], ['hall', 'gallery'])

        (function,) = template['functions']
        assert preview['bindings'] == {'hall': {function['id']: {
            'switch': [object_id(6, 'O-1')], 'switch_status': [object_id(6, 'O-2')]}}}
        assert [row['room_id'] for row in preview['plans']] == ['hall']
        assert preview['ok'] is False

    def test_the_room_of_a_device_in_the_deeper_room_is_filled_first_by_the_nearer_device(self):
        """A device in the room itself sorts before one in a space below it: the location tuple is shorter."""
        raw, template = created([light('Light'), light('Lamp')])

        preview = preview_of(raw, template['id'], [KITCHEN])

        light_id, lamp_id = function_ids(template)
        assert preview['bindings'][KITCHEN][light_id]['switch'][0] == object_id(1, 'O-1')
        assert preview['bindings'][KITCHEN][lamp_id]['switch'] == [object_id(3, 'O-1')]

    def test_a_button_serves_only_one_function(self):
        raw, template = created([light('Light'), light('Lamp')])

        preview = preview_of(raw, template['id'], [KITCHEN])

        light_id, lamp_id = function_ids(template)
        assert object_id(2) in preview['bindings'][KITCHEN][light_id]['switch']
        assert object_id(2) not in preview['bindings'][KITCHEN][lamp_id]['switch']

    def test_objects_that_have_a_group_address_are_not_free(self):
        raw, template = created()
        linked(raw, object_id(1, 'O-1'))
        linked(raw, object_id(1, 'O-2'))

        preview = preview_of(raw, template['id'], [KITCHEN])

        (function,) = template['functions']
        assert preview['bindings'][KITCHEN][function['id']]['switch'][0] == object_id(3, 'O-1')

    def test_objects_with_communication_off_are_not_free(self):
        raw, template = created()
        raw['communication_objects'][object_id(1, 'O-1')]['flags']['communication'] = False

        preview = preview_of(raw, template['id'], [KITCHEN])

        (function,) = template['functions']
        assert preview['bindings'][KITCHEN][function['id']]['switch'][0] == object_id(3, 'O-1')

    def test_a_device_without_a_room_gives_no_object(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        house.actuator(1, 'room')
        raw, template = created(house=house)
        assert preview_of(raw, template['id'], ['room'])['ok'] is True
        raw['locations']['Flat']['spaces']['Room']['devices'].clear()

        assert preview_of(raw, template['id'], ['room'])['ok'] is False

    def test_objects_are_ordered_by_device_name_then_object_number_then_id(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        house.actuator(1, 'room', name='Zed', objects=2)
        house.actuator(3, 'room', name='Alpha', objects=2)
        house.actuator(2, 'room', name='Alpha', objects=2)
        raw, template = created([light('A'), light('B'), light('C')], house=house)

        preview = preview_of(raw, template['id'], ['room'])

        first, second, third = (preview['bindings']['room'][f]['switch'][0] for f in function_ids(template))
        assert (first, second, third) == (object_id(2), object_id(3), object_id(1))

    def test_the_object_numbers_of_one_device_decide_when_the_device_is_the_same(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        device = house.device(1, hardware='Switch Actuator')
        house.object(device, 'O-9', 9, 'Late', 'Switch', SWITCH, write=True)
        house.object(device, 'O-3', 3, 'Early', 'Switch', SWITCH, write=True)
        house.object(device, 'O-4', 4, 'Status', 'Status', SWITCH, transmit=True)
        house.place(device, 'room')
        raw, template = created(house=house)

        preview = preview_of(raw, template['id'], ['room'])

        (function,) = template['functions']
        assert preview['bindings']['room'][function['id']]['switch'] == [object_id(1, 'O-3')]

    def test_equal_names_and_numbers_are_ordered_by_the_object_id(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        house.actuator(2, 'room', name='Same', objects=1)
        house.actuator(1, 'room', name='Same', objects=1)
        raw, template = created(house=house)

        preview = preview_of(raw, template['id'], ['room'])

        (function,) = template['functions']
        assert preview['bindings']['room'][function['id']]['switch'] == [object_id(1)]

    def test_a_device_that_is_no_actuator_never_receives(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        device = house.device(1, hardware='Display')
        house.object(device, 'O-1', 1, 'Show', 'Switch', SWITCH, write=True)
        house.place(device, 'room')
        raw, template = created(house=house)

        preview = preview_of(raw, template['id'], ['room'])

        assert preview['ok'] is False
        assert preview['bindings'] == {}

    @pytest.mark.parametrize('make', (lambda: [], lambda: [{'main': 5, 'sub': 1}], lambda: [{'main': 1, 'sub': 8}]),
                             ids=('no_type', 'level', 'other_subtype'))
    def test_an_object_without_a_fitting_data_type_is_not_suggested(self, make):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        device = house.device(1, hardware='Switch Actuator')
        house.object(device, 'O-1', 1, 'Odd', 'Switch', None, write=True)
        house.objects[f'{device}/O-1']['dpts'] = make()
        house.place(device, 'room')
        raw, template = created(house=house)

        assert preview_of(raw, template['id'], ['room'])['ok'] is False

    def test_an_object_with_the_main_type_only_fits(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        device = house.device(1, hardware='Switch Actuator')
        house.object(device, 'O-1', 1, 'Main', 'Switch', {'main': 1, 'sub': None}, write=True)
        house.place(device, 'room')
        raw, template = created(house=house)

        preview = preview_of(raw, template['id'], ['room'])

        assert preview['ok'] is True

    def test_a_button_that_sends_another_type_is_not_a_sender(self):
        house = standard_house()
        raw, template = created(house=house)
        raw['communication_objects'][object_id(2)]['dpts'] = [{'main': 5, 'sub': 1}]

        preview = preview_of(raw, template['id'], [KITCHEN])

        (function,) = template['functions']
        assert preview['bindings'][KITCHEN][function['id']]['switch'] == [object_id(1, 'O-1')]

    def test_a_button_object_that_cannot_send_is_not_a_sender(self):
        raw, template = created()
        raw['communication_objects'][object_id(2)]['flags'].update(transmit=False, write=True)

        preview = preview_of(raw, template['id'], [KITCHEN])

        (function,) = template['functions']
        assert preview['bindings'][KITCHEN][function['id']]['switch'] == [object_id(1, 'O-1')]

    def test_a_status_role_takes_a_sending_actuator_object_and_no_sensor(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        house.actuator(1, 'room')
        house.button(2, 'room', dpt={'main': 1, 'sub': 1})
        raw, template = created(house=house)

        preview = preview_of(raw, template['id'], ['room'])

        (function,) = template['functions']
        assert preview['bindings']['room'][function['id']]['switch_status'] == [object_id(1, 'O-2')]

    def test_an_optional_status_role_stays_empty_without_an_actuator_object(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        device = house.device(1, hardware='Switch Actuator')
        house.object(device, 'O-1', 1, 'Switch', 'Switch', SWITCH, write=True)
        house.place(device, 'room')
        house.button(2, 'room')
        raw, template = created(house=house)

        preview = preview_of(raw, template['id'], ['room'])

        (function,) = template['functions']
        assert preview['ok']
        assert set(preview['bindings']['room'][function['id']]) == {'switch'}

    def test_a_required_status_role_may_take_a_sensor(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        house.button(1, 'room', dpt={'main': 1, 'sub': 19})
        house.button(2, 'room', dpt={'main': 1, 'sub': 2})
        raw, template = created([{'template_id': 'window_contact', 'name': 'Window'}], house=house)

        preview = preview_of(raw, template['id'], ['room'])

        (function,) = template['functions']
        assert preview['bindings']['room'][function['id']] == {'open': [object_id(1)]}

    def test_a_required_status_role_prefers_an_actuator_object(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        house.button(1, 'room', dpt={'main': 1, 'sub': 19})
        device = house.device(2, hardware='Switch Actuator')
        house.object(device, 'O-1', 1, 'Open', 'Status', {'main': 1, 'sub': 19}, transmit=True)
        house.place(device, 'room')
        raw, template = created([{'template_id': 'window_contact', 'name': 'Window'}], house=house)

        preview = preview_of(raw, template['id'], ['room'])

        (function,) = template['functions']
        assert preview['bindings']['room'][function['id']]['open'] == [object_id(2)]

    def test_a_required_status_role_needs_an_object_that_sends(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        device = house.device(1, hardware='Sensor')
        house.object(device, 'O-1', 1, 'Open', 'Status', {'main': 1, 'sub': 19}, write=True)
        house.place(device, 'room')
        raw, template = created([{'template_id': 'window_contact', 'name': 'Window'}], house=house)

        (conflict,) = preview_of(raw, template['id'], ['room'])['conflicts']

        assert translated(conflict)
        assert conflict.values['role'] == 'Window open'

    def test_a_required_status_role_needs_an_object_of_its_data_type(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        house.button(1, 'room', dpt={'main': 5, 'sub': 1})
        raw, template = created([{'template_id': 'window_contact', 'name': 'Window'}], house=house)

        (conflict,) = preview_of(raw, template['id'], ['room'])['conflicts']

        assert translated(conflict)
        assert conflict.values['role'] == 'Window open'

    def test_the_data_type_of_the_template_function_decides(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        device = house.device(1, hardware='Switch Actuator')
        house.object(device, 'O-1', 1, 'Level', 'Switch', {'main': 5, 'sub': 1}, write=True)
        house.object(device, 'O-2', 2, 'Level', 'Status', {'main': 5, 'sub': 1}, transmit=True)
        house.place(device, 'room')
        raw, template = created([light(dpts={'switch': '5.001', 'switch_status': '5.001'})], house=house)

        preview = preview_of(raw, template['id'], ['room'])

        (function,) = template['functions']
        assert preview['ok']
        assert preview['bindings']['room'][function['id']] == {
            'switch': [object_id(1, 'O-1')], 'switch_status': [object_id(1, 'O-2')]}
        assert len(preview['plans'][0]['addresses']) == 2

    def test_an_object_that_a_function_takes_is_not_given_to_a_role_again(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        device = house.device(1, hardware='Switch Actuator')
        house.object(device, 'O-1', 1, 'Both', 'Both', SWITCH, write=True, transmit=True)
        house.place(device, 'room')
        raw, template = created(house=house)

        preview = preview_of(raw, template['id'], ['room'])

        (function,) = template['functions']
        assert preview['bindings']['room'][function['id']] == {'switch': [object_id(1)]}

    def test_a_room_without_objects_is_a_conflict_that_names_the_role(self):
        raw, template = created()

        preview = preview_of(raw, template['id'], [STAIRS])

        assert preview['ok'] is False
        assert preview['plans'] == [] and preview['bindings'] == {} and preview['suggested_bindings'] == {}
        (conflict,) = preview['conflicts']
        assert translated(conflict)
        assert conflict.values == {'room': 'Stairs', 'role': 'Switching', 'function': 'Light'}

    def test_the_first_missing_required_role_is_named(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('Room', 'Room', 'room', 'flat')
        raw, template = created([{'template_id': 'window_contact', 'name': 'Window'}], house=house)

        (conflict,) = preview_of(raw, template['id'], ['room'])['conflicts']

        assert conflict.values['role'] == 'Window open'


class TestExplicitObjects:
    def test_given_objects_are_used_instead_of_suggestions(self):
        raw, template = created()
        (function,) = template['functions']
        given = explicit(KITCHEN, function['id'], switch=[object_id(3, 'O-1')], switch_status=[object_id(3, 'O-2')])

        preview = preview_of(raw, template['id'], [KITCHEN], given)

        assert preview['bindings'] == given
        assert preview['suggested_bindings'] == {}
        assert preview['ok']

    def test_suggestions_and_given_objects_can_be_mixed(self):
        raw, template = created()
        (function,) = template['functions']
        given = explicit(KITCHEN, function['id'], switch=[object_id(3, 'O-1')])

        preview = preview_of(raw, template['id'], [KITCHEN, HALL], given)

        assert preview['bindings'][KITCHEN] == given[KITCHEN]
        assert set(preview['suggested_bindings']) == {HALL}
        assert set(preview['bindings']) == {KITCHEN, HALL}

    def test_given_objects_are_kept_from_the_suggestions_for_other_functions(self):
        raw, template = created([light('Light'), light('Lamp')])
        light_id, lamp_id = function_ids(template)
        given = explicit(KITCHEN, lamp_id, switch=[object_id(1, 'O-1')], switch_status=[object_id(1, 'O-2')])

        preview = preview_of(raw, template['id'], [KITCHEN], given)

        assert preview['bindings'][KITCHEN][lamp_id] == given[KITCHEN][lamp_id]
        assert preview['bindings'][KITCHEN][light_id]['switch'][0] == object_id(3, 'O-1')

    def test_an_object_cannot_be_given_to_two_functions_of_one_adoption(self):
        raw, template = created([light('Light'), light('Lamp')])
        light_id, lamp_id = function_ids(template)
        both = {KITCHEN: {light_id: {'switch': [object_id(1, 'O-1')]}, lamp_id: {'switch': [object_id(1, 'O-1')]}}}

        preview = preview_of(raw, template['id'], [KITCHEN], both)

        assert preview['ok'] is False
        (conflict,) = preview['conflicts']
        assert translated(conflict)
        assert conflict.values['object'] == 'Channel – Switch (Objekt 1)'
        assert (conflict.values['room'], conflict.values['function']) == ('Kitchen', 'Lamp')
        assert list(preview['bindings'][KITCHEN]) == [light_id]

    def test_an_object_of_a_conflicting_function_stays_free(self):
        raw, template = created([light('Light'), light('Lamp')])
        light_id, lamp_id = function_ids(template)
        both = {KITCHEN: {light_id: {'switch': [object_id(1, 'O-1'), hex_id(404) + '/O-1']},
                          lamp_id: {'switch': [object_id(1, 'O-1')]}}}

        preview = preview_of(raw, template['id'], [KITCHEN], both)

        assert [row['function'] for row in preview['plans']] == ['Lamp']
        assert len(preview['conflicts']) == 1

    def test_given_empty_roles_are_not_replaced_by_suggestions(self):
        raw, template = created()
        (function,) = template['functions']

        preview = preview_of(raw, template['id'], [KITCHEN], {KITCHEN: {function['id']: {}}})

        assert preview['ok'] is False
        assert preview['plans'] == []
        assert preview['conflicts'][0].startswith('Kitchen · Light: ')

    def test_objects_for_another_function_do_not_count_for_this_one(self):
        raw, template = created()

        preview = preview_of(raw, template['id'], [KITCHEN], {KITCHEN: {hex_id(404): {}}})

        assert preview['ok'] is True

    def test_a_problem_of_the_plan_names_the_room_and_the_function(self):
        raw, template = created()
        (function,) = template['functions']
        given = explicit(KITCHEN, function['id'], switch=[object_id(2)])  # the button cannot receive

        preview = preview_of(raw, template['id'], [KITCHEN], given)

        assert preview['ok'] is False
        (conflict,) = preview['conflicts']
        assert conflict.startswith('Kitchen · Light: ')
        assert len(conflict) > len('Kitchen · Light: ')

    def test_a_given_object_with_an_unknown_type_is_a_warning_of_the_plan(self):
        raw, template = created()
        raw['communication_objects'][object_id(1, 'O-1')]['dpts'] = []
        (function,) = template['functions']
        given = explicit(KITCHEN, function['id'], switch=[object_id(1, 'O-1')])

        preview = preview_of(raw, template['id'], [KITCHEN], given)

        assert preview['ok'] is True
        assert len(preview['plans'][0]['warnings']) == 1
        assert preview['plans'][0]['errors'] == []

    def test_the_result_shares_no_lists_with_the_given_bindings(self):
        raw, template = created()
        (function,) = template['functions']
        given = explicit(KITCHEN, function['id'], switch=[object_id(3, 'O-1')])

        preview = preview_of(raw, template['id'], [KITCHEN], given)
        preview['plans'][0]['bindings']['switch'].append('changed')
        preview['bindings'][KITCHEN][function['id']]['switch'].append('changed')

        assert given[KITCHEN][function['id']]['switch'] == [object_id(3, 'O-1')]

    def test_the_given_bindings_are_not_changed(self):
        raw, template = created()
        (function,) = template['functions']
        given = explicit(KITCHEN, function['id'], switch=[object_id(3, 'O-1')])
        before = copy.deepcopy(given)

        preview_of(raw, template['id'], [KITCHEN], given)

        assert given == before

    def test_the_preview_does_not_change_the_project(self):
        raw, template = created()
        before = copy.deepcopy(raw)

        preview_of(raw, template['id'], [KITCHEN, HALL, BEDROOM])

        assert raw == before


class TestPreview:
    def test_the_preview_holds_exactly_these_fields(self):
        raw, template = created()

        preview = preview_of(raw, template['id'], [KITCHEN])

        assert set(preview) == {'template_id', 'ok', 'functions', 'removals', 'addresses', 'conflicts',
                                'preview_token', 'plans', 'bindings', 'suggested_bindings', 'objects', 'notes'}
        assert preview['template_id'] == template['id']
        assert (preview['ok'], preview['functions'], preview['removals'], preview['addresses']) == (True, 1, 0, 2)

    def test_the_counts_cover_all_rooms(self):
        raw, template = created()

        preview = preview_of(raw, template['id'], [KITCHEN, HALL, BEDROOM])

        assert (preview['functions'], preview['removals'], preview['addresses']) == (3, 0, 6)
        assert len(preview['plans']) == 3

    def test_a_plan_row_names_the_room_the_function_and_its_addresses(self):
        raw, template = created()
        (function,) = template['functions']

        (row,) = preview_of(raw, template['id'], [KITCHEN])['plans']

        assert set(row) == {'action', 'room_id', 'room', 'template_function_id', 'function', 'function_id',
                            'addresses', 'bindings', 'ok', 'errors', 'warnings', 'descriptions'}
        assert (row['action'], row['room_id'], row['room'], row['function']) == ('add', KITCHEN, 'Kitchen', 'Light')
        assert row['template_function_id'] == function['id']
        assert HEX.fullmatch(row['function_id'])
        assert row['addresses'] == ['1/0/10', '1/0/11']
        assert row['bindings'] == {'switch': [object_id(1, 'O-1'), object_id(2)],
                                   'switch_status': [object_id(1, 'O-2')]}
        assert row['ok'] is True and row['errors'] == [] and row['warnings'] == []
        assert len(row['descriptions']) == 5
        assert translated(row['descriptions'][0])

    def test_the_rooms_take_the_next_free_block_of_their_area(self):
        raw, template = created([light('Light'), light('Lamp')])

        preview = preview_of(raw, template['id'], [KITCHEN, BEDROOM])

        assert [(row['room_id'], row['function'], row['addresses'][0]) for row in preview['plans']] == [
            (KITCHEN, 'Light', '1/0/10'), (KITCHEN, 'Lamp', '1/0/20'), (BEDROOM, 'Light', '1/1/10')]

    def test_the_labels_name_the_suggested_objects(self):
        raw, template = created()

        preview = preview_of(raw, template['id'], [KITCHEN])

        assert preview['objects'] == {
            object_id(1, 'O-1'): {'name': 'Channel – Switch (Objekt 1)', 'device': 'Actuator 1'},
            object_id(1, 'O-2'): {'name': 'Channel – Status (Objekt 2)', 'device': 'Actuator 1'},
            object_id(2): {'name': 'Button – Press (Objekt 1)', 'device': 'Button 2'}}

    def test_the_notes_start_with_the_hint_about_suggestions(self):
        raw, template = created()

        notes = preview_of(raw, template['id'], [KITCHEN])['notes']

        assert len(notes) == 1
        assert notes[0] == suggested_note()

    def test_a_conflict_leaves_the_entry_out_and_keeps_the_others(self):
        raw, template = created()

        preview = preview_of(raw, template['id'], [STAIRS, KITCHEN])

        assert preview['ok'] is False
        assert [row['room_id'] for row in preview['plans']] == [KITCHEN]
        assert (preview['functions'], preview['addresses']) == (1, 2)
        assert len(preview['conflicts']) == 1

    def test_the_token_is_the_same_for_the_same_state(self):
        raw, template = created()

        first = preview_of(raw, template['id'], [KITCHEN, HALL])['preview_token']

        assert first == preview_of(copy.deepcopy(raw), template['id'], [KITCHEN, HALL])['preview_token']
        assert re.fullmatch(r'[0-9a-f]{64}', first)

    def test_the_token_changes_with_the_rooms_their_order_and_the_project(self):
        raw, template = created()
        base = preview_of(raw, template['id'], [KITCHEN, HALL])['preview_token']
        renamed = copy.deepcopy(raw)
        renamed['devices'][hex_id(4)]['name'] = 'Renamed'

        assert preview_of(raw, template['id'], [HALL, KITCHEN])['preview_token'] != base
        assert preview_of(raw, template['id'], [KITCHEN])['preview_token'] != base
        assert preview_of(renamed, template['id'], [KITCHEN, HALL])['preview_token'] != base

    def test_the_token_changes_with_the_objects(self):
        raw, template = created()
        (function,) = template['functions']
        base = preview_of(raw, template['id'], [KITCHEN])['preview_token']
        other = explicit(KITCHEN, function['id'], switch=[object_id(3, 'O-1')], switch_status=[object_id(3, 'O-2')])

        assert preview_of(raw, template['id'], [KITCHEN], other)['preview_token'] != base

    def test_the_token_covers_a_room_that_adds_nothing(self):
        """The same plans for another choice of rooms is another review: the room list is part of the token."""
        raw, template = created()
        model = ProjectModel(raw)
        (function,) = template['functions']
        given = explicit(KITCHEN, function['id'], switch=[object_id(1, 'O-1')])
        preview = preview_apply(model, template['id'], [KITCHEN, STAIRS], given)

        assert preview['plans'] and len(preview['plans']) == 1
        with refused(StalePreview):
            apply_template(model, template['id'], [KITCHEN], preview['preview_token'], given)

    def test_the_lists_of_the_result_are_independent_copies(self):
        raw, template = created()

        preview = preview_of(raw, template['id'], [KITCHEN])
        (function,) = template['functions']
        preview['bindings'][KITCHEN][function['id']]['switch'].append('changed')

        assert 'changed' not in preview['suggested_bindings'][KITCHEN][function['id']]['switch']
        assert 'changed' not in preview['plans'][0]['bindings']['switch']

    def test_the_token_depends_on_the_template(self):
        raw, first = created()
        raw, _, second = create_template(raw, name='Second', functions=[light()], live=set())

        assert (preview_of(raw, first['id'], [KITCHEN])['preview_token']
                != preview_of(raw, second['id'], [KITCHEN])['preview_token'])


class TestLimitOfPlans:
    def many_rooms(self, count):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        for number in range(count):
            house.space(f'Room {number}', 'Room', f'room-{number}', 'flat')
        raw, template = created(house=house)
        return raw, template, [f'room-{number}' for number in range(count)]

    def test_60_entries_are_planned(self):
        raw, template, rooms = self.many_rooms(MAX_PLANS)

        preview = preview_of(raw, template['id'], rooms)

        assert len(preview['conflicts']) == 60
        assert preview['ok'] is False

    def test_61_entries_are_too_many(self):
        raw, template, rooms = self.many_rooms(MAX_PLANS + 1)

        with refused(TooManyFunctions) as caught:
            preview_of(raw, template['id'], rooms)

        assert caught.value.code == 'too_many_functions'

    def test_the_limit_counts_functions_times_rooms(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('A', 'Room', 'room-a', 'flat')
        house.space('B', 'Room', 'room-b', 'flat')
        house.space('C', 'Room', 'room-c', 'flat')
        raw, template = created([light(f'F{n}') for n in range(30)], house=house)

        assert len(preview_of(raw, template['id'], ['room-a', 'room-b'])['conflicts']) == 60
        with refused(TooManyFunctions):
            preview_of(raw, template['id'], ['room-a', 'room-b', 'room-c'])


class TestApplyTemplate:
    def test_the_plans_of_the_reviewed_objects_come_back_in_order(self):
        raw, template = created([light('Light'), light('Lamp')])
        model = ProjectModel(raw)
        preview = preview_apply(model, template['id'], [KITCHEN])

        plans = apply_template(model, template['id'], [KITCHEN], preview['preview_token'], preview['bindings'])

        assert [plan.function['name'] for plan in plans] == ['Light', 'Lamp']
        assert all(plan.ok for plan in plans)
        assert [plan.addresses[0]['address'] for plan in plans] == ['1/0/10', '1/0/20']

    def test_only_the_sent_objects_are_linked(self):
        raw, template = created()
        model = ProjectModel(raw)
        token = preview_apply(model, template['id'], [KITCHEN])['preview_token']

        with conflict() as caught:
            apply_template(model, template['id'], [KITCHEN], token)

        assert caught.value.preview['ok'] is False
        assert translated(caught.value.preview['conflicts'][0])
        assert caught.value.preview['conflicts'][0].values == {'room': 'Kitchen', 'function': 'Light'}
        assert caught.value.preview['errors'] == caught.value.preview['conflicts']

    def test_a_refused_plan_shows_its_conflicts_as_its_text(self):
        raw, template = created()
        model = ProjectModel(raw)

        with pytest.raises(ApplyConflict) as caught:
            apply_template(model, template['id'], [STAIRS], 'token', {STAIRS: {template['functions'][0]['id']: {}}})

        assert str(caught.value) == '; '.join(caught.value.preview['conflicts'])

    def test_a_token_of_another_state_is_stale(self):
        raw, template = created()
        model = ProjectModel(raw)
        preview = preview_apply(model, template['id'], [KITCHEN, HALL])
        kitchen_only = {KITCHEN: preview['bindings'][KITCHEN]}

        with refused(StalePreview):
            apply_template(model, template['id'], [KITCHEN], preview['preview_token'], kitchen_only)

    def test_a_token_of_a_changed_project_is_stale(self):
        raw, template = created()
        preview = preview_of(raw, template['id'], [KITCHEN])
        raw['devices'][hex_id(1)]['name'] = 'Renamed'

        with refused(StalePreview):
            apply_template(ProjectModel(raw), template['id'], [KITCHEN], preview['preview_token'],
                           preview['bindings'])

    def test_a_token_of_other_objects_is_stale(self):
        raw, template = created()
        model = ProjectModel(raw)
        preview = preview_apply(model, template['id'], [KITCHEN])
        (function,) = template['functions']
        other = explicit(KITCHEN, function['id'], switch=[object_id(3, 'O-1')])

        with refused(StalePreview):
            apply_template(model, template['id'], [KITCHEN], preview['preview_token'], other)

    def test_nothing_to_apply_is_refused_with_its_own_text(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN])

        with refused(EditError) as caught:
            apply_template(ProjectModel(raw), template['id'], [KITCHEN], 'any token')

        assert caught.value.args[0].source == 'There is nothing to apply.'
        assert not isinstance(caught.value, (StalePreview, ApplyConflict))

    def test_conflicts_are_reported_before_the_token_is_compared(self):
        raw, template = created()

        with conflict():
            apply_template(ProjectModel(raw), template['id'], [STAIRS], 'any token')

    def test_the_applicable_entries_go_ahead_when_others_conflict(self):
        raw, template = created()
        model = ProjectModel(raw)
        (function,) = template['functions']
        bindings = explicit(KITCHEN, function['id'], switch=[object_id(1, 'O-1')])
        preview = preview_apply(model, template['id'], [KITCHEN, STAIRS], bindings)

        plans = apply_template(model, template['id'], [KITCHEN, STAIRS], preview['preview_token'], bindings)

        assert preview['ok'] is False
        assert len(plans) == 1

    def test_the_template_must_exist(self):
        raw, _ = created()

        with refused(NotFound):
            apply_template(ProjectModel(raw), hex_id(404), [KITCHEN], 'any token')


class TestCommitTemplate:
    def prepared(self, functions=None, rooms=(KITCHEN, HALL)):
        raw, template = created(functions)
        model = ProjectModel(raw)
        preview = preview_apply(model, template['id'], list(rooms))
        return raw, template, model, preview

    def test_the_index_lists_every_new_unit_with_its_room_and_function(self):
        raw, template, model, preview = self.prepared()

        result, messages, plans = commit_template(model, raw, template['id'], [KITCHEN, HALL],
                                                  preview['preview_token'], set(), preview['bindings'])

        index = result['room_templates'][template['id']]['applications']
        assert index == {plan.function['id']: {'room_id': row['room_id'],
                                               'template_function_id': row['template_function_id'], 'overrides': []}
                         for plan, row in zip(plans, preview['plans'])}
        assert len(index) == 2
        assert len(plans) == 2 and all(plan.ok for plan in plans)

    def test_the_message_counts_the_planned_and_the_removed_functions(self):
        raw, template, model, preview = self.prepared()

        _, messages, _ = commit_template(model, raw, template['id'], [KITCHEN, HALL], preview['preview_token'], set(),
                                         preview['bindings'])

        assert len(messages) == 1
        assert translated(messages[0])
        assert messages[0].values == {'name': 'Standard', 'added': 2, 'removed': 0}

    def test_the_project_is_not_changed_in_place(self):
        raw, template, model, preview = self.prepared()
        before = copy.deepcopy(raw)

        commit_template(model, raw, template['id'], [KITCHEN, HALL], preview['preview_token'], set(),
                        preview['bindings'])

        assert raw == before

    def test_the_template_keeps_its_definition_and_version(self):
        raw, template, model, preview = self.prepared()

        result, _, _ = commit_template(model, raw, template['id'], [KITCHEN, HALL], preview['preview_token'], set(),
                                       preview['bindings'])

        stored_template = result['room_templates'][template['id']]
        assert {k: v for k, v in stored_template.items() if k != 'applications'} == {
            k: v for k, v in template.items() if k != 'applications'}

    def test_a_stale_token_is_refused(self):
        raw, template, model, preview = self.prepared()

        with refused(StalePreview):
            commit_template(model, raw, template['id'], [KITCHEN], preview['preview_token'], set(),
                            {KITCHEN: preview['bindings'][KITCHEN]})

    def test_a_wrong_token_is_refused(self):
        raw, template, model, preview = self.prepared()

        with refused(StalePreview):
            commit_template(model, raw, template['id'], [KITCHEN, HALL], '0' * 64, set(), preview['bindings'])

    def test_the_commit_needs_the_objects_and_suggests_none(self):
        raw, template, model, preview = self.prepared()

        with conflict() as caught:
            commit_template(model, raw, template['id'], [KITCHEN, HALL], preview['preview_token'], set())

        assert len(caught.value.preview['conflicts']) == 2

    def test_the_units_that_are_gone_leave_the_index(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN])
        old = next(iter(raw['function_units']))
        model = ProjectModel(raw)
        preview = preview_apply(model, template['id'], [HALL])

        kept, _, _ = commit_template(model, raw, template['id'], [HALL], preview['preview_token'], {old},
                                     preview['bindings'])
        dropped, _, _ = commit_template(model, raw, template['id'], [HALL], preview['preview_token'], set(),
                                        preview['bindings'])

        assert old in kept['room_templates'][template['id']]['applications']
        assert len(kept['room_templates'][template['id']]['applications']) == 2
        assert old not in dropped['room_templates'][template['id']]['applications']
        assert len(dropped['room_templates'][template['id']]['applications']) == 1

    def test_the_result_with_the_planned_changes_is_a_valid_project(self):
        raw, template = created([light('Light'), light('Lamp')])

        result, plans = commit(raw, template['id'], [KITCHEN, BEDROOM])

        model = ProjectModel(result)
        assert len(result['function_units']) == len(plans) == 3
        assert {u['name'] for u in model.project_data()['function_units'].values()} == {'Light', 'Lamp'}
        assert set(result['room_templates'][template['id']]['applications']) == set(result['function_units'])

    def test_after_the_commit_the_same_rooms_have_nothing_left_to_apply(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN])

        preview = preview_of(raw, template['id'], [KITCHEN])

        assert preview['plans'] == [] and preview['functions'] == 0
        assert preview['ok'] is True

    def test_a_second_template_keeps_its_own_index(self):
        raw, first = created()
        raw, _, second = create_template(raw, name='Second', functions=[light('Other')], live=set())
        raw, _ = commit(raw, first['id'], [KITCHEN])

        raw, _ = commit(raw, second['id'], [HALL])

        assert len(raw['room_templates'][first['id']]['applications']) == 1
        assert len(raw['room_templates'][second['id']]['applications']) == 1


class TestAFunctionThatLeavesTheTemplate:
    def updated(self):
        raw, template = created([light('Light'), light('Lamp')])
        raw, _ = commit(raw, template['id'], [KITCHEN])
        raw, _, template = update_template(raw, template['id'], name='Standard', version=1,
                                           live=set(raw['function_units']),
                                           functions=copy.deepcopy(template['functions'][:1]))
        return raw, template

    def unit(self, raw, name):
        return next(uid for uid, unit in raw['function_units'].items() if unit['name'] == name)

    def test_its_unit_is_removed_before_new_functions_are_added(self):
        raw, template = self.updated()

        preview = preview_of(raw, template['id'], [KITCHEN, HALL])

        assert [(row['action'], row['room_id'], row['function']) for row in preview['plans']] == [
            ('remove', KITCHEN, 'Lamp'), ('add', HALL, 'Light')]
        assert (preview['functions'], preview['removals']) == (1, 1)
        assert preview['ok'] is True

    def test_the_removal_row_names_the_unit_and_its_addresses(self):
        raw, template = self.updated()

        removal, _ = preview_of(raw, template['id'], [KITCHEN, HALL])['plans']

        assert removal['function_id'] == self.unit(raw, 'Lamp')
        assert removal['addresses'] == ['1/0/20', '1/0/21']
        assert removal['bindings'] == {}
        assert removal['ok'] is True and removal['errors'] == [] and removal['warnings'] == []
        assert len(removal['descriptions']) == 1 and translated(removal['descriptions'][0])
        assert removal['template_function_id'] == template['retired'][0]['id']

    def test_the_block_of_a_removed_function_is_free_for_the_additions(self):
        raw, template = self.updated()

        _, addition = preview_of(raw, template['id'], [KITCHEN, HALL])['plans']

        assert addition['addresses'] == ['1/0/20', '1/0/21']

    def test_the_notes_count_the_functions_that_exist_already(self):
        raw, template = self.updated()

        notes = preview_of(raw, template['id'], [KITCHEN, HALL])['notes']

        assert len(notes) == 3 and all(translated(n) for n in notes)
        assert notes[0] == suggested_note()
        assert notes[1].values == {'count': 1}
        assert 'function of the template is' in notes[1].source
        assert 'are not carried over' in notes[2].source

    def test_the_notes_use_the_plural_for_several_functions(self):
        raw, template = created([light('Light'), light('Lamp')])
        raw, _ = commit(raw, template['id'], [KITCHEN])

        notes = preview_of(raw, template['id'], [KITCHEN])['notes']

        assert translated(notes[1])
        assert notes[1].values == {'count': 2}
        assert 'functions of the template are' in notes[1].source

    def test_the_count_adds_up_over_the_rooms(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN, HALL, BEDROOM])

        notes = preview_of(raw, template['id'], [KITCHEN, HALL])['notes']

        assert notes[1].values == {'count': 2}

    def test_a_room_without_applications_has_no_such_notes(self):
        raw, template = self.updated()

        preview = preview_of(raw, template['id'], [HALL])

        assert len(preview['notes']) == 1

    def test_the_other_rooms_are_not_touched(self):
        raw, template = self.updated()

        preview = preview_of(raw, template['id'], [HALL])

        assert [row['action'] for row in preview['plans']] == ['add']

    def test_the_commit_removes_the_unit_and_its_entry_in_the_index(self):
        raw, template = self.updated()
        lamp = self.unit(raw, 'Lamp')

        result, plans = commit(raw, template['id'], [KITCHEN, HALL])

        index = result['room_templates'][template['id']]['applications']
        assert lamp not in result['function_units'] and lamp not in index
        assert len(index) == 2
        assert result['room_templates'][template['id']]['retired'] == []
        assert len(plans) == 2
        ProjectModel(result)

    def test_the_message_of_the_commit_counts_the_removals(self):
        raw, template = self.updated()
        model = ProjectModel(raw)
        preview = preview_apply(model, template['id'], [KITCHEN, HALL])

        _, messages, _ = commit_template(model, raw, template['id'], [KITCHEN, HALL], preview['preview_token'],
                                         set(raw['function_units']), preview['bindings'])

        assert messages[0].values == {'name': 'Standard', 'added': 1, 'removed': 1}

    def test_a_removal_needs_no_objects(self):
        raw, template = self.updated()

        plans = apply_template(ProjectModel(raw), template['id'], [KITCHEN],
                               preview_of(raw, template['id'], [KITCHEN])['preview_token'])

        assert [plan.changes for plan in plans] == [(RemoveFunctionUnit(self.unit(raw, 'Lamp')),)]
        assert plans[0].ok
        assert plans[0].function['name'] == 'Lamp'
        assert translated(plans[0].descriptions[0])

    def test_a_unit_with_a_derived_deviation_stays_and_is_noted(self):
        raw, template = self.updated()
        raw['function_units'][self.unit(raw, 'Lamp')]['name'] = 'Lamp 2'

        preview = preview_of(raw, template['id'], [KITCHEN])

        assert preview['plans'] == [] and preview['removals'] == 0 and preview['ok']
        assert len(preview['notes']) == 4
        assert preview['notes'][3].values == {'room': 'Kitchen', 'function': 'Lamp 2', 'why': 'name'}
        assert translated(preview['notes'][3])

    def test_the_deviations_are_listed_in_the_order_of_the_fields(self):
        raw, template = self.updated()
        uid = self.unit(raw, 'Lamp')
        raw['function_units'][uid]['name'] = 'Lamp 2'
        raw['function_units'][uid]['roles']['switch']['custom_address'] = True

        preview = preview_of(raw, template['id'], [KITCHEN])

        assert preview['notes'][3].values['why'] == 'name, addresses'

    def test_a_mark_of_the_index_keeps_the_unit_too(self):
        raw, template = self.updated()
        mark_override(raw, self.unit(raw, 'Lamp'), 'dpts')

        preview = preview_of(raw, template['id'], [KITCHEN])

        assert preview['plans'] == []
        assert preview['notes'][3].values['why'] == 'dpts'

    def test_a_unit_of_an_unknown_template_function_stays_with_a_reason(self):
        raw, template = self.updated()
        uid = self.unit(raw, 'Lamp')
        raw['room_templates'][template['id']]['applications'][uid]['template_function_id'] = hex_id(404)

        preview = preview_of(raw, template['id'], [KITCHEN])

        assert preview['plans'] == []
        assert translated(preview['notes'][3].values['why'])
        assert preview['notes'][3].values['why'].source == 'template function unknown'

    def test_a_mark_is_named_before_the_unknown_template_function(self):
        raw, template = self.updated()
        uid = self.unit(raw, 'Lamp')
        entry = raw['room_templates'][template['id']]['applications'][uid]
        entry['template_function_id'], entry['overrides'] = hex_id(404), ['name']

        preview = preview_of(raw, template['id'], [KITCHEN])

        assert preview['notes'][3].values['why'] == 'name'

    def test_the_removal_row_names_the_room(self):
        raw, template = self.updated()

        removal, _ = preview_of(raw, template['id'], [KITCHEN, HALL])['plans']

        assert (removal['room_id'], removal['room']) == (KITCHEN, 'Kitchen')

    def test_the_description_of_a_removal_names_the_function(self):
        raw, template = self.updated()
        (plan,) = apply_template(ProjectModel(raw), template['id'], [KITCHEN],
                                 preview_of(raw, template['id'], [KITCHEN])['preview_token'])

        assert plan.descriptions[0].values == {'name': 'Lamp'}
        assert 'Lamp' in plan.descriptions[0]

    def test_all_functions_of_a_room_that_leave_the_template_are_removed(self):
        raw, template = created([light('Light'), light('Lamp')])
        raw, _ = commit(raw, template['id'], [KITCHEN])
        raw, _, template = update_template(raw, template['id'], name='Standard', version=1,
                                           live=set(raw['function_units']), functions=[])

        preview = preview_of(raw, template['id'], [KITCHEN])

        assert sorted(row['function'] for row in preview['plans']) == ['Lamp', 'Light']
        assert preview['removals'] == 2 and preview['functions'] == 0

    def test_every_unit_that_stays_is_noted(self):
        raw, template = created([light('Light'), light('Lamp')])
        raw, _ = commit(raw, template['id'], [KITCHEN])
        raw, _, template = update_template(raw, template['id'], name='Standard', version=1,
                                           live=set(raw['function_units']), functions=[])
        for unit in raw['function_units'].values():
            unit['name'] += ' 2'

        notes = preview_of(raw, template['id'], [KITCHEN])['notes']

        assert sorted(note.values['function'] for note in notes[1:]) == ['Lamp 2', 'Light 2']

    def test_the_commit_tolerates_a_unit_that_the_index_no_longer_lists(self):
        raw, template = self.updated()
        model = ProjectModel(raw)
        preview = preview_apply(model, template['id'], [KITCHEN])

        result, _, plans = commit_template(model, raw, template['id'], [KITCHEN], preview['preview_token'], set(), {})

        assert len(plans) == 1
        assert result['room_templates'][template['id']]['applications'] == {}

    def test_an_index_entry_of_a_vanished_unit_is_applied_again(self):
        raw, template = created()
        raw, _ = commit(raw, template['id'], [KITCHEN])
        (uid,) = raw['function_units']
        del raw['function_units'][uid]
        for address in ('1/0/10', '1/0/11'):
            del raw['group_addresses'][address]
        for obj in raw['communication_objects'].values():
            obj['group_address_links'] = []

        preview = preview_of(raw, template['id'], [KITCHEN])

        assert [row['action'] for row in preview['plans']] == ['add']
        assert preview['notes'] == [suggested_note()]


class TestDuplicates:
    def committed(self, **function):
        raw, template = created([light(**function)])
        raw, _ = commit(raw, template['id'], [KITCHEN])
        (uid,) = raw['function_units']
        return raw, uid

    def test_a_function_is_planned_for_another_room_with_its_structure(self):
        raw, uid = self.committed()

        preview = preview_duplicate(ProjectModel(raw), uid, [HALL])

        (row,) = preview['plans']
        assert (row['action'], row['room_id'], row['function']) == ('add', HALL, 'Light')
        assert row['addresses'] == ['1/0/20', '1/0/21']
        assert preview['function_id'] == uid
        assert 'template_id' not in preview
        assert preview['ok'] and preview['functions'] == 1

    def test_the_bindings_are_given_per_room_and_role(self):
        raw, uid = self.committed()

        preview = preview_duplicate(ProjectModel(raw), uid, [HALL])

        assert preview['bindings'] == {HALL: {'switch': [object_id(4, 'O-1')], 'switch_status': [object_id(4, 'O-2')]}}
        assert preview['suggested_bindings'] == preview['bindings']

    def test_the_objects_of_the_original_are_not_copied(self):
        raw, uid = self.committed()

        preview = preview_duplicate(ProjectModel(raw), uid, [KITCHEN])

        assert object_id(1, 'O-1') not in preview['bindings'][KITCHEN]['switch']
        assert preview['bindings'][KITCHEN]['switch'][0] == object_id(3, 'O-1')

    def test_a_room_without_free_objects_is_a_conflict(self):
        raw, uid = self.committed()

        preview = preview_duplicate(ProjectModel(raw), uid, [HALL, STAIRS])

        assert preview['ok'] is False
        assert preview['bindings'] == {HALL: preview['bindings'][HALL]}
        assert preview['suggested_bindings'].keys() == {HALL}

    def test_the_notes_end_with_the_hint_about_the_duplicate(self):
        raw, uid = self.committed()

        notes = preview_duplicate(ProjectModel(raw), uid, [HALL])['notes']

        assert notes[0] == suggested_note()
        assert notes[-1] == duplicate_note()
        assert len(notes) == 2

    def test_given_objects_win_over_suggestions(self):
        raw, uid = self.committed()
        given = {HALL: {'switch': [object_id(4, 'O-1')]}}

        preview = preview_duplicate(ProjectModel(raw), uid, [HALL, BEDROOM], given)

        assert preview['bindings'][HALL] == {'switch': [object_id(4, 'O-1')]}
        assert set(preview['suggested_bindings']) == {BEDROOM}

    def test_the_trade_and_the_data_types_are_taken_over(self):
        raw, uid = self.committed(trade=4)

        preview = preview_duplicate(ProjectModel(raw), uid, [HALL])

        assert preview['plans'][0]['addresses'][0].startswith('4/0/')

    def test_a_data_type_that_differs_from_the_default_is_taken_over(self):
        house = House()
        house.space('Flat', 'Floor', 'flat')
        house.space('A', 'Room', 'room-a', 'flat')
        house.space('B', 'Room', 'room-b', 'flat')
        for number, room in ((1, 'room-a'), (2, 'room-b')):
            device = house.device(number, hardware='Switch Actuator')
            house.object(device, 'O-1', 1, 'Switch', 'Switch', MAIN_ONLY, write=True)
            house.object(device, 'O-2', 2, 'Status', 'Status', MAIN_ONLY, transmit=True)
            house.place(device, room)
        raw, template = created([light(dpts={'switch_status': '1.002'})], house=house)
        raw, _ = commit(raw, template['id'], ['room-a'])
        (uid,) = raw['function_units']
        model = ProjectModel(raw)
        preview = preview_duplicate(model, uid, ['room-b'])

        (plan,) = apply_duplicate(model, uid, ['room-b'], preview['preview_token'], preview['bindings'])

        assert [(a['role'], a['dpt']) for a in plan.addresses] == [('switch', '1.001'), ('switch_status', '1.002')]

    def test_a_function_that_is_gone_is_refused(self):
        raw, _ = self.committed()

        with refused(NotFound):
            preview_duplicate(ProjectModel(raw), hex_id(404), [HALL])
        with refused(NotFound):
            apply_duplicate(ProjectModel(raw), hex_id(404), [HALL], 'token')

    def test_a_project_without_functions_has_none_to_duplicate(self):
        with refused(NotFound):
            preview_duplicate(standard_house().model(), hex_id(1), [HALL])

    def test_the_rooms_are_checked(self):
        raw, uid = self.committed()

        with refused(EditError):
            preview_duplicate(ProjectModel(raw), uid, ['board'])
        with refused(EditError) as caught:
            preview_duplicate(ProjectModel(raw), uid, [HALL], {BEDROOM: {'switch': []}})

        assert caught.value.args[0].values == {'rooms': BEDROOM}

    def test_the_reviewed_duplicate_comes_back_as_plans(self):
        raw, uid = self.committed()
        model = ProjectModel(raw)
        preview = preview_duplicate(model, uid, [HALL, BEDROOM])

        plans = apply_duplicate(model, uid, [HALL, BEDROOM], preview['preview_token'], preview['bindings'])

        assert [plan.function['room_id'] for plan in plans] == [HALL, BEDROOM]
        assert [plan.function['name'] for plan in plans] == ['Light', 'Light']
        assert all(plan.ok for plan in plans)

    def test_the_plans_can_be_applied_to_the_project(self):
        raw, uid = self.committed()
        model = ProjectModel(raw)
        preview = preview_duplicate(model, uid, [HALL])
        (plan,) = apply_duplicate(model, uid, [HALL], preview['preview_token'], preview['bindings'])

        for change in plan.changes:
            apply_change(raw, change)

        assert len(ProjectModel(raw).project_data()['function_units']) == 2

    def test_a_stale_token_is_refused(self):
        raw, uid = self.committed()
        model = ProjectModel(raw)
        preview = preview_duplicate(model, uid, [HALL])

        with refused(StalePreview):
            apply_duplicate(model, uid, [HALL], 'stale', preview['bindings'])

    def test_a_token_of_other_rooms_is_stale(self):
        raw, uid = self.committed()
        model = ProjectModel(raw)
        preview = preview_duplicate(model, uid, [HALL, BEDROOM])

        with refused(StalePreview):
            apply_duplicate(model, uid, [HALL], preview['preview_token'], {HALL: preview['bindings'][HALL]})

    def test_a_duplicate_needs_the_objects(self):
        raw, uid = self.committed()
        model = ProjectModel(raw)
        preview = preview_duplicate(model, uid, [HALL])

        with conflict() as caught:
            apply_duplicate(model, uid, [HALL], preview['preview_token'])

        assert caught.value.preview['function_id'] == uid

    def test_objects_that_are_given_without_roles_are_no_objects(self):
        raw, uid = self.committed()

        with conflict() as caught:
            apply_duplicate(ProjectModel(raw), uid, [KITCHEN, HALL], 'token', {KITCHEN: {}, HALL: {}})

        assert len(caught.value.preview['conflicts']) == 2

    def test_the_token_differs_from_the_one_of_a_template_application(self):
        raw, uid = self.committed()
        template_id = next(iter(raw['room_templates']))

        assert (preview_duplicate(ProjectModel(raw), uid, [HALL])['preview_token']
                != preview_of(raw, template_id, [HALL])['preview_token'])

    def test_the_duplicate_does_not_change_the_project(self):
        raw, uid = self.committed()
        before = copy.deepcopy(raw)

        preview_duplicate(ProjectModel(raw), uid, [HALL])

        assert raw == before
