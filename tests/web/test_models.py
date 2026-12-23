"""The limits of the request bodies: patterns, lengths, strict types and unknown fields."""
import pytest
from pydantic import ValidationError

from knxplain.web.models import (AdoptionPick, AdoptionRequest, ConnectionsRequest, FunctionCommitRequest,
                                 LinkRequest, ManualAssignment, ManualFileRequest, ProductFileRequest, SwitchRequest)

HEX64 = 'a' * 64
CONSUMER = {'kind': 'consumer', 'request': {'template_id': 't', 'name': 'n'}}
PICK = {'key': 'a' * 16, 'name': 'n'}


def refused(model, **data):
    with pytest.raises(ValidationError):
        model(**data)


class TestTokens:
    def test_a_token_of_64_small_hex_digits_is_accepted(self):
        assert FunctionCommitRequest(template_id='t', name='n', preview_token=HEX64).preview_token == HEX64

    @pytest.mark.parametrize('token', ['a' * 63, 'a' * 65, 'A' * 64, 'g' * 64],
                             ids=['short', 'long', 'capital', 'letter'])
    def test_any_other_token_is_refused(self, token):
        refused(FunctionCommitRequest, template_id='t', name='n', preview_token=token)
        refused(LinkRequest, sender='s', receiver='r', preview_token=token)

    @pytest.mark.parametrize('key', ['a' * 15, 'a' * 17, 'G' * 16], ids=['short', 'long', 'letter'])
    def test_an_adoption_key_has_16_hex_digits(self, key):
        assert AdoptionPick(**PICK).key == PICK['key']
        refused(AdoptionPick, key=key, name='n')


class TestListLengths:
    @pytest.mark.parametrize('count, valid', [(0, False), (1, True), (30, True), (31, False)],
                             ids=['none', 'one', 'limit', 'over'])
    def test_connections_take_one_to_thirty_entries(self, count, valid):
        data = {'entries': [CONSUMER] * count}

        if valid:
            assert len(ConnectionsRequest(**data).entries) == count
        else:
            refused(ConnectionsRequest, **data)

    @pytest.mark.parametrize('count, valid', [(0, False), (1, True), (500, True), (501, False)],
                             ids=['none', 'one', 'limit', 'over'])
    def test_an_adoption_takes_one_to_500_picks(self, count, valid):
        data = {'digest': HEX64, 'accepted': [PICK] * count}

        if valid:
            assert len(AdoptionRequest(**data).accepted) == count
        else:
            refused(AdoptionRequest, **data)

    def test_a_manual_takes_at_most_200_applications_and_a_name_at_most_200_characters(self):
        assert len(ManualAssignment(application_ids=['a'] * 200).application_ids) == 200
        refused(ManualAssignment, application_ids=['a'] * 201)
        assert AdoptionPick(key='a' * 16, name='n' * 200)
        refused(AdoptionPick, key='a' * 16, name='n' * 201)

    @pytest.mark.parametrize('model', [ManualFileRequest, ProductFileRequest], ids=['manual', 'product'])
    def test_a_file_name_has_1_to_255_characters(self, model):
        assert model(filename='f' * 255, content_base64='').filename == 'f' * 255
        refused(model, filename='', content_base64='')
        refused(model, filename='f' * 256, content_base64='')

    @pytest.mark.parametrize('model, limit', [(ManualFileRequest, 70_000_000), (ProductFileRequest, 140_000_000)],
                             ids=['manual', 'product'])
    def test_the_content_of_a_file_is_bounded(self, model, limit):
        schema = model.model_json_schema()['properties']['content_base64']

        assert schema['maxLength'] == limit


class TestStrictness:
    def test_a_switch_value_is_a_boolean_and_nothing_else_is_taken(self):
        assert SwitchRequest(value=False).value is False
        refused(SwitchRequest, value=1)
        refused(SwitchRequest, value=True, extra=1)


class TestLinkFields:
    def test_a_field_that_no_link_uses_is_refused(self):
        refused(LinkRequest, sender='a', receiver='b', group='1/1')
