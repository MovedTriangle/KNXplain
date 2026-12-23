from typing import Literal

import pytest
from pydantic import BaseModel, Field, ValidationError, field_validator

from knxplain import i18n
from knxplain.i18n.validation import error_text, message, request_errors


@pytest.fixture(autouse=True)
def english(monkeypatch):
    monkeypatch.setitem(i18n._state, 'language', 'en')


class Room(BaseModel):
    name: str = Field(min_length=1, max_length=20)
    floor: int = Field(ge=-2, le=10)
    kind: Literal['room', 'corridor'] = 'room'

    @field_validator('name')
    @classmethod
    def no_slash(cls, value):
        if '/' in value:
            raise ValueError(i18n.t('A room name must not contain a slash.'))
        return value


def errors_of(data):
    with pytest.raises(ValidationError) as caught:
        Room.model_validate(data)
    return caught.value


@pytest.mark.parametrize('kind, ctx, expected', [
    ('string_too_short', {'min_length': 1}, 'Please enter a value.'),
    ('string_too_short', {'min_length': 3}, 'At least 3 characters.'),
    ('string_too_long', {'max_length': 1}, 'At most 1 character.'),
    ('too_short', {'min_length': 2}, 'At least 2 entries.'),
    ('too_long', {'max_length': 1}, 'At most 1 entry.'),
    ('greater_than_equal', {'ge': 0}, 'At least 0.'),
    ('less_than_equal', {'le': 10}, 'At most 10.'),
    ('greater_than', {'gt': 1.5}, 'Greater than 1.5.'),
    ('less_than', {'lt': 0}, 'Less than 0.'),
    ('int_parsing', {}, 'A whole number is expected.'),
    ('missing', None, 'This field is required.'),
    ('some_future_pydantic_kind', {}, 'The value is not valid.'),
    ('value_error', {}, 'The value is not valid.'),
])
def test_message_maps_each_error_kind_to_a_short_text(kind, ctx, expected):
    assert message({'type': kind, 'ctx': ctx}) == expected


KNOWN_KINDS = ['missing', 'int_parsing', 'int_type', 'int_from_float', 'float_parsing', 'float_type', 'string_type',
               'bool_parsing', 'bool_type', 'literal_error', 'enum', 'string_pattern_mismatch', 'extra_forbidden',
               'list_type', 'dict_type', 'model_type', 'model_attributes_type']
LIMITS = [('string_too_short', {'min_length': 1}), ('string_too_long', {'max_length': 2}),
          ('too_short', {'min_length': 1}), ('too_short', {'min_length': 3}),
          ('too_long', {'max_length': 1}), ('too_long', {'max_length': 4}), ('greater_than', {'gt': 0}),
          ('less_than', {'lt': 0}), ('greater_than_equal', {'ge': 0}), ('less_than_equal', {'le': 0})]


@pytest.mark.parametrize('kind, ctx', [(kind, {}) for kind in KNOWN_KINDS] + LIMITS)
def test_every_known_kind_has_its_own_text_in_both_languages(monkeypatch, kind, ctx):
    error = {'type': kind, 'ctx': ctx}
    english_text = message(error)
    monkeypatch.setitem(i18n._state, 'language', 'de')
    german_text = message(error)
    assert english_text != 'The value is not valid.'
    assert german_text != english_text  # a text without catalog entry would stay English in the German interface


def test_message_keeps_the_text_of_an_own_validator():
    assert message({'type': 'value_error', 'ctx': {'error': ValueError('No slash.')}}) == 'No slash.'
    assert message({'type': 'assertion_error', 'ctx': {'error': 'Must be even.'}}) == 'Must be even.'


def test_error_text_lists_one_line_per_field_in_pydantic_order():
    error = errors_of({'name': '', 'floor': 11, 'kind': 'garage'})
    assert error_text(error) == ('Field name: Please enter a value.; Field floor: At most 10.; '
                                 'Field kind: This value is not allowed.')


class Device(BaseModel):
    address: str = Field(pattern=r'^\d+\.\d+\.\d+$')


class Line(BaseModel):
    devices: list[Device]


def test_error_text_names_a_nested_field_with_its_full_path():
    with pytest.raises(ValidationError) as caught:
        Line.model_validate({'devices': [{'address': '1.1.4'}, {'address': '1.1'}]})
    assert error_text(caught.value) == 'Field devices.1.address: The format is not valid.'


def test_error_text_of_a_model_level_error_has_no_field_prefix():
    assert error_text(errors_of('not a dict')) == 'The kind of value is not valid.'


def test_error_text_of_other_errors_is_their_own_text():
    assert error_text(ValueError('Port 3671 is busy.')) == 'Port 3671 is busy.'


def test_own_validator_text_is_translated_with_the_active_language(monkeypatch):
    monkeypatch.setitem(i18n._CATALOGS, 'de', {'A room name must not contain a slash.': 'Kein Schrägstrich.',
                                               'Field {field}: {message}': 'Feld {field}: {message}'})
    monkeypatch.setitem(i18n._state, 'language', 'de')
    assert error_text(errors_of({'name': 'a/b', 'floor': 0})) == 'Feld name: Kein Schrägstrich.'


def test_request_errors_keep_the_full_location_and_replace_the_text():
    raw = [{'type': 'missing', 'loc': ('body', 'devices', 0, 'address')},
           {'type': 'int_parsing', 'loc': ('query', 'limit')}]
    assert request_errors(raw) == [
        {'type': 'missing', 'loc': ['body', 'devices', 0, 'address'], 'msg': 'This field is required.'},
        {'type': 'int_parsing', 'loc': ['query', 'limit'], 'msg': 'A whole number is expected.'},
    ]


def test_request_errors_tolerate_entries_without_type_or_loc():
    assert request_errors([{}]) == [{'type': '', 'loc': [], 'msg': 'The value is not valid.'}]
