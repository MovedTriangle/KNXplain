"""Test cases of the logic simulation: the stored format, listing, creating, replacing and deleting."""
import copy

import pytest
from pydantic import ValidationError

from configuration.conftest import refused, translated
from downloads.ids import safe_id
from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.logic_cases import (
    MAX_CASES, MAX_EXPECT, MAX_NAME, MAX_OBJECT_ID, MAX_VALUE, LogicCase, case_list, delete_case, put_case,
    validate_test_cases)

ID_A, ID_B, ID_C = 'a' * 32, 'b' * 32, 'c' * 32
STIMULUS = {'sender_object_id': 'd1/O-1', 'value': 'on'}
EXPECT = [{'object_id': 'd2/O-2', 'value': 'off'}]


def record(case_id=ID_A, name='Light on', stimulus=None, expect=None):
    return {'id': case_id, 'name': name, 'stimulus': dict(stimulus or STIMULUS),
            'expect': [dict(e) for e in (expect or EXPECT)]}


def put(raw, case_id=ID_A, *, name='Light on', stimulus=None, expect=None):
    return put_case(raw, case_id, name=name, stimulus=STIMULUS if stimulus is None else stimulus,
                    expect=EXPECT if expect is None else expect)


def source_of(call):
    with refused(EditError) as caught:
        call()
    return caught.value.args[0].source


class TestValidation:
    def test_a_project_without_the_field_is_valid(self):
        assert validate_test_cases({}) is None
        assert validate_test_cases({'test_cases': None}) is None

    def test_a_project_with_cases_under_their_ids_is_valid(self):
        raw = {'test_cases': {ID_A: record(ID_A), ID_B: record(ID_B, name='Other')}}

        assert validate_test_cases(raw) is None

    @pytest.mark.parametrize('make', [lambda: 'text', lambda: [], lambda: 5, lambda: ()],
                             ids=['text', 'list', 'number', 'tuple'])
    def test_a_field_that_is_no_dictionary_is_refused(self, make):
        with refused():
            validate_test_cases({'test_cases': make()})

    def test_exactly_the_maximum_number_of_cases_is_valid_and_one_more_is_refused(self):
        def cases(count):
            return {f'{number:032x}': record(f'{number:032x}') for number in range(count)}

        assert validate_test_cases({'test_cases': cases(MAX_CASES)}) is None
        with refused():
            validate_test_cases({'test_cases': cases(MAX_CASES + 1)})

    def test_a_case_under_another_key_than_its_id_is_refused(self):
        with refused():
            validate_test_cases({'test_cases': {ID_B: record(ID_A)}})

    def test_the_two_refusals_of_the_collection_answer_with_different_texts(self):
        with refused() as shape:
            validate_test_cases({'test_cases': []})
        with refused() as key:
            validate_test_cases({'test_cases': {ID_B: record(ID_A)}})

        assert shape.value.args[0].source != key.value.args[0].source

    def test_the_refusal_of_a_wrong_collection_names_the_maximum(self):
        with refused() as caught:
            validate_test_cases({'test_cases': []})

        assert caught.value.args[0].values == {'count': MAX_CASES}

    def test_a_case_that_breaks_the_format_raises_the_validation_error_of_the_model(self):
        with pytest.raises(ValidationError):
            validate_test_cases({'test_cases': {ID_A: record(ID_A, name='')}})


class TestLogicCaseFormat:
    @pytest.mark.parametrize('field, make', [
        ('id', lambda: 'A' * 32), ('id', lambda: 'a' * 31), ('id', lambda: 'a' * 33), ('id', lambda: 'g' * 32),
        ('name', lambda: ''), ('name', lambda: 'n' * (MAX_NAME + 1)),
        ('stimulus', lambda: {'sender_object_id': '', 'value': 'on'}),
        ('stimulus', lambda: {'sender_object_id': 'x' * (MAX_OBJECT_ID + 1), 'value': 'on'}),
        ('stimulus', lambda: {'sender_object_id': 'x', 'value': ''}),
        ('stimulus', lambda: {'sender_object_id': 'x', 'value': 'v' * (MAX_VALUE + 1)}),
        ('stimulus', lambda: {'sender_object_id': 'x', 'value': 'on', 'extra': 1}),
        ('expect', lambda: []),
        ('expect', lambda: [{'object_id': 'y', 'value': 'v'}] * (MAX_EXPECT + 1)),
        ('expect', lambda: [{'object_id': '', 'value': 'v'}]),
        ('expect', lambda: [{'object_id': 'y' * (MAX_OBJECT_ID + 1), 'value': 'v'}]),
        ('expect', lambda: [{'object_id': 'y', 'value': 'v' * (MAX_VALUE + 1)}]),
        ('expect', lambda: [{'object_id': 'y', 'value': ''}]),
    ], ids=['id-upper', 'id-short', 'id-long', 'id-not-hex', 'name-empty', 'name-long', 'sender-empty', 'sender-long',
            'stimulus-value-empty', 'stimulus-value-long', 'stimulus-extra', 'expect-empty', 'expect-many',
            'expect-object-empty', 'expect-object-long', 'expect-value-long', 'expect-value-empty'])
    def test_a_value_outside_the_limits_is_refused(self, field, make):
        with pytest.raises(ValidationError):
            LogicCase.model_validate({**record(), field: make()})

    def test_values_exactly_at_the_limits_are_valid(self):
        longest = record(name='n' * MAX_NAME,
                         stimulus={'sender_object_id': 'x' * MAX_OBJECT_ID, 'value': 'v' * MAX_VALUE},
                         expect=[{'object_id': 'y' * MAX_OBJECT_ID, 'value': 'v' * MAX_VALUE}] * MAX_EXPECT)

        assert LogicCase.model_validate(longest).model_dump() == longest

    def test_a_field_that_the_format_does_not_know_is_refused(self):
        with pytest.raises(ValidationError):
            LogicCase.model_validate({**record(), 'comment': 'x'})

    def test_surrounding_blanks_of_the_texts_are_stripped(self):
        case = LogicCase.model_validate(record(name='  Light  ', stimulus={'sender_object_id': ' d1 ', 'value': ' on '},
                                               expect=[{'object_id': ' d2 ', 'value': ' off '}]))

        assert (case.name, case.stimulus.sender_object_id, case.stimulus.value) == ('Light', 'd1', 'on')
        assert (case.expect[0].object_id, case.expect[0].value) == ('d2', 'off')


class TestCaseList:
    def test_a_project_without_cases_has_none(self):
        assert case_list({}) == [] and case_list({'test_cases': None}) == [] and case_list({'test_cases': {}}) == []

    def test_the_cases_are_sorted_by_name_without_regard_to_case_and_then_by_id(self):
        raw = {'test_cases': {ID_C: record(ID_C, name='alpha'), ID_B: record(ID_B, name='Alpha'),
                              ID_A: record(ID_A, name='Zulu')}}

        assert [case['id'] for case in case_list(raw)] == [ID_B, ID_C, ID_A]

    def test_the_list_is_a_copy_of_the_stored_cases(self):
        raw = {'test_cases': {ID_A: record(ID_A)}}
        before = copy.deepcopy(raw)

        listed = case_list(raw)
        listed[0]['expect'][0]['value'] = 'changed'
        listed[0]['name'] = 'changed'

        assert raw == before


class TestPutCase:
    def test_a_new_case_is_stored_in_a_copy_of_the_project_and_reported_as_created(self):
        raw = {'info': {'name': 'House'}}

        new, messages, case = put(raw)

        assert raw == {'info': {'name': 'House'}}
        assert new == {'info': {'name': 'House'}, 'test_cases': {ID_A: record()}}
        assert case == record() and len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'name': 'Light on'}

    def test_replacing_a_case_reports_a_save_instead_of_a_creation(self):
        created = put({})[1][0]
        raw = put({})[0]

        new, messages, case = put(raw, name='Light off')

        assert new['test_cases'] == {ID_A: record(name='Light off')}
        assert translated(messages[0]) and translated(created)
        assert messages[0].source != created.source and messages[0].values == {'name': 'Light off'}
        assert 'saved' in messages[0].source and 'created' in created.source
        assert case['name'] == 'Light off'

    def test_other_cases_stay_when_one_is_added(self):
        raw = {'test_cases': {ID_B: record(ID_B, name='Other')}}

        new, _, _ = put(raw)

        assert set(new['test_cases']) == {ID_A, ID_B} and new['test_cases'][ID_B] == record(ID_B, name='Other')

    def test_the_stored_project_is_not_changed(self):
        raw = {'test_cases': {ID_B: record(ID_B, name='Other')}}
        before = copy.deepcopy(raw)
        stimulus, expect = dict(STIMULUS), [dict(e) for e in EXPECT]

        new, _, case = put(raw, stimulus=stimulus, expect=expect)
        new['test_cases'][ID_B]['name'] = 'changed'
        case['name'] = 'changed'

        assert raw == before and stimulus == STIMULUS and expect == EXPECT

    def test_the_answer_shares_no_other_data_with_the_given_project(self):
        raw = {'info': {'name': 'House'}}

        new, _, _ = put(raw)
        new['info']['name'] = 'changed'

        assert raw == {'info': {'name': 'House'}}

    def test_the_name_is_collapsed_to_single_blanks(self):
        _, _, case = put({}, name='  Light \t  on\n ')

        assert case['name'] == 'Light on'

    @pytest.mark.parametrize('name', ['', '   ', 'n' * (MAX_NAME + 1)], ids=safe_id)
    def test_a_name_that_is_empty_or_too_long_is_refused(self, name):
        with refused(EditError):
            put({}, name=name)

    def test_a_name_of_the_maximum_length_is_accepted(self):
        assert put({}, name='n' * MAX_NAME)[2]['name'] == 'n' * MAX_NAME

    def test_a_value_that_is_no_text_is_taken_as_its_text(self):
        assert put({}, name=42)[2]['name'] == '42'

    def test_an_invalid_case_names_the_faulty_field(self):
        with refused(EditError) as caught:
            put({}, stimulus={'sender_object_id': 'x', 'value': ''})

        assert caught.value.args[0].values == {'field': 'stimulus.value'}

    def test_a_field_inside_a_list_is_named_with_its_position(self):
        with refused(EditError) as caught:
            put({}, expect=[{'object_id': 'y', 'value': 'v'}, {'object_id': '', 'value': 'v'}])

        assert caught.value.args[0].values == {'field': 'expect.1.object_id'}

    def test_a_case_id_that_is_no_hex_id_is_refused(self):
        with refused(EditError):
            put({}, 'not-hex')

    def test_the_validation_error_is_the_cause_of_the_refusal(self):
        with refused(EditError) as caught:
            put({}, name='')

        assert isinstance(caught.value.__cause__, ValidationError)

    def test_a_new_case_is_refused_when_the_maximum_is_reached_but_replacing_one_is_not(self):
        full = {'test_cases': {f'{number:032x}': record(f'{number:032x}') for number in range(1, MAX_CASES + 1)}}

        with refused(EditError) as caught:
            put(full, ID_A)
        new, _, _ = put(full, f'{1:032x}', name='Changed')

        assert len(new['test_cases']) == MAX_CASES and new['test_cases'][f'{1:032x}']['name'] == 'Changed'
        assert 'count' in caught.value.args[0].values and caught.value.args[0].values['count'] == MAX_CASES

    def test_one_case_below_the_maximum_still_accepts_a_new_one(self):
        almost = {'test_cases': {f'{number:032x}': record(f'{number:032x}') for number in range(1, MAX_CASES)}}

        new, _, _ = put(almost, ID_A)

        assert len(new['test_cases']) == MAX_CASES

    def test_the_size_refusal_differs_from_the_format_refusal(self):
        full = {'test_cases': {f'{number:032x}': record(f'{number:032x}') for number in range(1, MAX_CASES + 1)}}

        assert source_of(lambda: put(full, ID_A)) != source_of(lambda: put({}, name=''))


class TestDeleteCase:
    def test_a_case_is_removed_from_a_copy_and_reported_by_name(self):
        raw = {'test_cases': {ID_A: record(ID_A), ID_B: record(ID_B, name='Other')}}
        before = copy.deepcopy(raw)

        new, messages = delete_case(raw, ID_A)

        assert raw == before and set(new['test_cases']) == {ID_B}
        assert len(messages) == 1 and translated(messages[0]) and messages[0].values == {'name': 'Light on'}

    def test_the_answer_shares_no_data_with_the_given_project(self):
        raw = {'info': {'name': 'House'}, 'test_cases': {ID_A: record(ID_A), ID_B: record(ID_B, name='Other')}}
        before = copy.deepcopy(raw)

        new, _ = delete_case(raw, ID_A)
        new['info']['name'] = 'changed'
        new['test_cases'][ID_B]['expect'][0]['value'] = 'changed'

        assert raw == before

    def test_the_last_case_removes_the_field_so_that_the_file_stays_as_it_was(self):
        raw = {'info': {'name': 'House'}, 'test_cases': {ID_A: record(ID_A)}}

        new, _ = delete_case(raw, ID_A)

        assert new == {'info': {'name': 'House'}}

    def test_an_unknown_case_is_not_found(self):
        with refused(NotFound):
            delete_case({'test_cases': {ID_A: record(ID_A)}}, ID_B)

    def test_a_project_without_cases_does_not_know_the_case_either(self):
        with refused(NotFound):
            delete_case({}, ID_A)
