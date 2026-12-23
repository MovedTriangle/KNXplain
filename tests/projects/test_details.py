"""Project name, address, bus connection and view: cleaning the input and the changes that follow from it."""
import copy

import pytest

from configuration.conftest import refused, translated
from downloads.ids import safe_id
from knxplain.projects.details import (
    ADDRESS_FIELDS, COMMUNICATION_TYPES, MAX_TEXT_LENGTH, advanced_view, change_details, clean_address,
    clean_communication, project_details)
from knxplain.projects.editing import EditError
from projects.storage_data import fresh_caches  # noqa: F401

pytestmark = pytest.mark.usefixtures('fresh_caches')

ADDRESS = {'street': 'Main Street 1', 'postal_code': '12345', 'city': 'Town', 'country': 'Utopia'}
EMPTY_ADDRESS = dict.fromkeys(ADDRESS_FIELDS, '')
GATEWAY = {'type': 'ip', 'host': '10.10.1.61'}


def label(length, char='a'):
    return char * length


def host_of(*lengths):
    return '.'.join(label(length) for length in lengths)


def meta_of(**fields):
    return {'name': 'House', 'address': dict(ADDRESS), 'settings': {'communication': dict(GATEWAY)}, **fields}


def raw_of():
    return {'info': {'name': 'House', 'group_address_style': 'ThreeLevel'}, 'devices': {}}


def kind(message):
    """A short tag for the text of a change message. Every message must have a German text."""
    assert translated(message)
    source = message.source
    for tag, word in (('name', 'name'), ('address', 'Address'), ('removed', 'removed'), ('gateway', 'gateway'),
                      ('on', 'on'), ('off', 'off')):
        if (source.startswith(word) if word == 'Address' else source.endswith(word) if word in ('on', 'off')
                else word in source):
            return tag
    return source


def change(meta=None, name='House', address=None, communication=GATEWAY, advanced=None):
    return change_details(raw_of(), meta if meta is not None else meta_of(), name,
                          dict(ADDRESS) if address is None else address,
                          dict(communication) if communication else communication, advanced)


class TestCleanAddress:
    def test_all_four_fields_are_returned_in_their_order(self):
        cleaned = clean_address({'country': 'X', 'city': 'Y'})

        assert list(cleaned) == ['street', 'postal_code', 'city', 'country']
        assert cleaned == {'street': '', 'postal_code': '', 'city': 'Y', 'country': 'X'}

    def test_an_empty_address_gives_four_empty_fields(self):
        assert clean_address({}) == EMPTY_ADDRESS

    def test_blanks_are_collapsed_and_trimmed(self):
        assert clean_address({'street': '  Main \t  Street\n 1  '})['street'] == 'Main Street 1'

    def test_a_number_is_turned_into_text(self):
        assert clean_address({'postal_code': 12345})['postal_code'] == '12345'

    def test_a_field_of_exactly_the_longest_length_is_accepted(self):
        assert clean_address({'city': label(MAX_TEXT_LENGTH)})['city'] == label(MAX_TEXT_LENGTH)

    def test_a_field_one_character_too_long_is_refused_with_the_limit(self):
        with refused(EditError) as caught:
            clean_address({'city': label(MAX_TEXT_LENGTH + 1)})

        assert caught.value.args[0].values == {'max': MAX_TEXT_LENGTH}

    def test_the_length_counts_after_the_blanks_are_collapsed(self):
        padded = label(MAX_TEXT_LENGTH) + ' ' * 50

        assert clean_address({'street': padded})['street'] == label(MAX_TEXT_LENGTH)

    def test_any_field_can_be_too_long(self):
        for field in ADDRESS_FIELDS:
            with refused(EditError):
                clean_address({field: label(MAX_TEXT_LENGTH + 1)})

    def test_an_unknown_field_is_refused_and_named_in_order(self):
        with refused(EditError) as caught:
            clean_address({'street': 'x', 'zeta': 1, 'alpha': 2})

        assert caught.value.args[0].values == {'fields': 'alpha, zeta'}

    def test_the_unknown_field_is_refused_before_the_length(self):
        with refused(EditError) as caught:
            clean_address({'city': label(500), 'zeta': 1})

        assert 'fields' in caught.value.args[0].values

    def test_the_input_stays_as_it_was(self):
        address = {'street': '  x  '}

        clean_address(address)

        assert address == {'street': '  x  '}


class TestCleanCommunication:
    @pytest.mark.parametrize('make', [lambda: None, lambda: {}], ids=['none', 'empty'])
    def test_no_connection_is_none(self, make):
        assert clean_communication(make()) is None

    def test_a_gateway_with_an_ip_address_is_kept_as_type_and_host_only(self):
        cleaned = clean_communication({'type': 'ip', 'host': '10.10.1.61', 'port': 3671})

        assert cleaned == {'type': 'ip', 'host': '10.10.1.61'}

    def test_the_host_is_trimmed(self):
        assert clean_communication({'type': 'ip', 'host': '  192.168.0.5 \n'})['host'] == '192.168.0.5'

    @pytest.mark.parametrize('host', ['::1', '2001:db8::1', '127.0.0.1', '255.255.255.255'])
    def test_an_ip_address_of_either_family_is_accepted(self, host):
        assert clean_communication({'type': 'ip', 'host': host})['host'] == host

    @pytest.mark.parametrize('host', ['gateway', 'knx-gw.local', 'GW1.Example.COM', 'a', '9lives', 'a-b-c'])
    def test_a_host_name_is_accepted(self, host):
        assert clean_communication({'type': 'ip', 'host': host})['host'] == host

    @pytest.mark.parametrize('host', ['', '   ', 'bad host', '-bad', 'bad-', 'a..b', 'a.', '.a', 'a_b', 'knx/gw',
                                      'a.-b', 'a-.b', 'a:b'], ids=safe_id)
    def test_a_host_that_is_neither_an_address_nor_a_name_is_refused(self, host):
        with refused(EditError):
            clean_communication({'type': 'ip', 'host': host})

    def test_a_missing_host_is_refused(self):
        with refused(EditError):
            clean_communication({'type': 'ip'})

    def test_a_label_of_63_characters_is_accepted_and_one_of_64_is_not(self):
        assert clean_communication({'type': 'ip', 'host': label(63)})['host'] == label(63)
        with refused(EditError):
            clean_communication({'type': 'ip', 'host': label(64)})

    def test_a_label_of_two_characters_and_of_62_characters_are_accepted(self):
        assert clean_communication({'type': 'ip', 'host': label(2)})['host'] == 'aa'
        assert clean_communication({'type': 'ip', 'host': label(62)})['host'] == label(62)

    def test_a_host_name_of_253_characters_is_accepted_and_one_of_254_is_not(self):
        assert clean_communication({'type': 'ip', 'host': host_of(63, 63, 63, 61)})['host'] == host_of(63, 63, 63, 61)
        with refused(EditError):
            clean_communication({'type': 'ip', 'host': host_of(63, 63, 63, 62)})

    def test_a_dash_inside_a_label_is_fine_at_its_ends_it_is_not(self):
        assert clean_communication({'type': 'ip', 'host': 'a-1.b-2'})['host'] == 'a-1.b-2'

    @pytest.mark.parametrize('kind', ['serial', 'IP', '', None, 5], ids=safe_id)
    def test_a_type_other_than_ip_is_refused_with_the_possible_types(self, kind):
        with refused(EditError) as caught:
            clean_communication({'type': kind, 'host': '10.0.0.1'})

        assert caught.value.args[0].values == {'types': ', '.join(COMMUNICATION_TYPES)}

    def test_a_missing_type_is_refused(self):
        with refused(EditError):
            clean_communication({'host': '10.0.0.1'})

    def test_a_wrong_host_hides_the_internal_error_of_the_address_check(self):
        with refused(EditError) as caught:
            clean_communication({'type': 'ip', 'host': 'bad host'})

        assert caught.value.__cause__ is None and caught.value.__suppress_context__ is True

    def test_the_type_is_checked_before_the_host(self):
        with refused(EditError) as caught:
            clean_communication({'type': 'x', 'host': 'bad host'})

        assert 'types' in caught.value.args[0].values


class TestAdvancedView:
    def test_an_enabled_view_is_advanced(self):
        assert advanced_view({'settings': {'view': {'advanced': True}}}) is True

    @pytest.mark.parametrize('view', [None, 'on', {}, {'advanced': False}, {'advanced': 1}, {'advanced': 'yes'},
                                      ('advanced',)], ids=safe_id)
    def test_everything_else_is_the_normal_view(self, view):
        assert advanced_view({'settings': {'view': copy.deepcopy(view)}}) is False

    def test_a_project_without_a_view_entry_is_the_normal_view(self):
        assert advanced_view({}) is False
        assert advanced_view({'settings': {}}) is False


class TestProjectDetails:
    def test_the_page_shows_name_address_bus_connection_and_view(self):
        details = project_details(meta_of(settings={'communication': dict(GATEWAY), 'view': {'advanced': True}}))

        assert details == {'name': 'House', 'address': ADDRESS, 'communication': GATEWAY, 'advanced_view': True}

    def test_a_project_without_address_and_settings_has_empty_fields(self):
        details = project_details({'name': 'Bare'})

        assert details == {'name': 'Bare', 'address': EMPTY_ADDRESS, 'communication': None, 'advanced_view': False}

    def test_a_missing_address_field_is_empty_and_an_extra_one_is_not_shown(self):
        details = project_details({'name': 'x', 'address': {'city': 'Town', 'planet': 'Mars'}})

        assert details['address'] == {'street': '', 'postal_code': '', 'city': 'Town', 'country': ''}

    def test_the_address_fields_keep_their_order(self):
        details = project_details({'name': 'x', 'address': {'country': 'a', 'street': 'b'}})

        assert list(details['address']) == list(ADDRESS_FIELDS)


class TestChangeDetails:
    def test_nothing_changed_means_no_message(self):
        new, update, messages = change()

        assert messages == []
        assert new == raw_of()
        assert update == {'name': 'House', 'address': ADDRESS, 'settings': {'communication': GATEWAY}}

    def test_the_name_goes_into_the_project_info_and_the_input_stays(self):
        raw = raw_of()
        before = copy.deepcopy(raw)

        new, update, messages = change_details(raw, meta_of(), '  New   name ', dict(ADDRESS), dict(GATEWAY))

        assert new['info'] == {'name': 'New name', 'group_address_style': 'ThreeLevel'}
        assert raw == before
        assert update['name'] == 'New name'
        assert [kind(m) for m in messages] == ['name']
        assert messages[0].values == {'old': 'House', 'new': 'New name'}

    def test_a_name_that_differs_only_in_blanks_is_no_change(self):
        _, _, messages = change(name='  House ')

        assert messages == []

    def test_an_empty_name_is_refused(self):
        with refused(EditError):
            change(name='   ')

    def test_a_changed_address_is_cleaned_stored_and_reported(self):
        new_address = {**ADDRESS, 'city': '  Other   Town '}

        _, update, messages = change(address=new_address)

        assert update['address'] == {**ADDRESS, 'city': 'Other Town'}
        assert [kind(m) for m in messages] == ['address']

    def test_an_address_that_differs_only_in_blanks_is_no_change(self):
        _, _, messages = change(address={**ADDRESS, 'city': ' Town  '})

        assert messages == []

    def test_a_missing_address_field_counts_as_empty(self):
        _, update, messages = change(address={'city': 'Town'})

        assert update['address'] == {'street': '', 'postal_code': '', 'city': 'Town', 'country': ''}
        assert [kind(m) for m in messages] == ['address']

    def test_an_invalid_address_is_refused(self):
        with refused(EditError):
            change(address={'planet': 'Mars'})

    def test_a_new_gateway_is_stored_and_named_in_the_message(self):
        _, update, messages = change(communication={'type': 'ip', 'host': ' gateway.local '})

        assert update['settings']['communication'] == {'type': 'ip', 'host': 'gateway.local'}
        assert [kind(m) for m in messages] == ['gateway']
        assert messages[0].values == {'host': 'gateway.local'}

    def test_the_first_gateway_of_a_project_is_reported(self):
        meta = meta_of(settings={})

        _, update, messages = change(meta, communication=GATEWAY)

        assert update['settings'] == {'communication': GATEWAY}
        assert [kind(m) for m in messages] == ['gateway']

    def test_removing_the_gateway_is_reported_and_leaves_no_entry(self):
        _, update, messages = change(communication=None)

        assert 'communication' not in update['settings']
        assert [kind(m) for m in messages] == ['removed']

    def test_no_gateway_stays_no_gateway_without_a_message(self):
        meta = meta_of(settings={})

        _, update, messages = change(meta, communication=None)

        assert update['settings'] == {} and messages == []

    @pytest.mark.parametrize('make', [lambda: None, lambda: {}], ids=['none', 'empty'])
    def test_an_empty_connection_removes_it(self, make):
        _, update, _ = change_details(raw_of(), meta_of(), 'House', dict(ADDRESS), make())

        assert 'communication' not in update['settings']

    def test_an_invalid_gateway_is_refused(self):
        with refused(EditError):
            change(communication={'type': 'ip', 'host': 'bad host'})

    def test_the_same_gateway_with_blanks_is_no_change(self):
        _, _, messages = change(communication={'type': 'ip', 'host': ' 10.10.1.61 '})

        assert messages == []


class TestView:
    def test_without_a_wish_the_advanced_view_stays_on(self):
        meta = meta_of(settings={'view': {'advanced': True}})

        _, update, messages = change(meta, communication=None)

        assert update['settings'] == {'view': {'advanced': True}}
        assert messages == []

    def test_without_a_wish_the_normal_view_stays_normal(self):
        _, update, messages = change(advanced=None)

        assert 'view' not in update['settings'] and messages == []

    def test_switching_the_advanced_view_on_is_stored_and_reported(self):
        _, update, messages = change(advanced=True)

        assert update['settings']['view'] == {'advanced': True}
        assert [kind(m) for m in messages] == ['on']

    def test_switching_it_off_removes_the_entry_and_is_reported(self):
        meta = meta_of(settings={'communication': dict(GATEWAY), 'view': {'advanced': True}})

        _, update, messages = change(meta, advanced=False)

        assert 'view' not in update['settings']
        assert [kind(m) for m in messages] == ['off']

    def test_asking_for_what_is_already_so_changes_nothing(self):
        on = meta_of(settings={'communication': dict(GATEWAY), 'view': {'advanced': True}})

        assert change(on, advanced=True)[2] == []
        assert change(advanced=False)[2] == []

    def test_a_stored_view_that_is_not_advanced_is_not_kept(self):
        meta = meta_of(settings={'communication': dict(GATEWAY), 'view': {'advanced': False, 'other': 1}})

        _, update, messages = change(meta)

        assert update['settings'] == {'communication': GATEWAY} and messages == []


class TestSettings:
    def test_other_settings_stay_but_the_old_language_goes(self):
        meta = meta_of(settings={'communication': dict(GATEWAY), 'language': 'de', 'product_directories': ['x'],
                                 'custom': {'a': 1}})

        _, update, messages = change(meta)

        assert update['settings'] == {'communication': GATEWAY, 'product_directories': ['x'], 'custom': {'a': 1}}
        assert messages == []

    def test_the_metadata_stay_as_they_were(self):
        meta = meta_of(settings={'communication': dict(GATEWAY), 'language': 'de'})
        before = copy.deepcopy(meta)

        change(meta, communication=None, advanced=True)

        assert meta == before

    def test_a_project_without_settings_in_the_metadata_still_changes(self):
        meta = {'name': 'House', 'address': dict(ADDRESS)}

        _, update, messages = change(meta, communication=None)

        assert update['settings'] == {} and messages == []

    def test_all_changes_are_reported_in_a_fixed_order(self):
        meta = meta_of(settings={'communication': dict(GATEWAY)})

        _, _, messages = change(meta, name='Other', address={'city': 'Elsewhere'},
                                communication={'type': 'ip', 'host': 'new.local'}, advanced=True)

        assert [kind(m) for m in messages] == ['name', 'address', 'gateway', 'on']

    def test_the_update_holds_exactly_name_address_and_settings(self):
        _, update, _ = change()

        assert set(update) == {'name', 'address', 'settings'}
