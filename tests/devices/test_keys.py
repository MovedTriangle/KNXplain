"""Permanent device identifiers and profile names: slugs and checks of a project."""

import pytest

from configuration.conftest import refused
from devices.adoption_fakes import KNOWN_ID, OLD_ID, project
from downloads.ids import safe_id
from knxplain.devices.keys import (
    UnsupportedArtifact, profile_name, reading_name, reject_unsupported_artifact, require_device_id,
    slug, with_device_keys)


def device_with(**changes):
    return project()['devices'][OLD_ID] | changes


class TestSlug:
    @pytest.mark.parametrize('value, expected', [
        ('Acme', 'acme'),
        ('ACME GmbH', 'acme_gmbh'),
        ('Müller & Söhne', 'muller_sohne'),
        ('  --Ab--  ', 'ab'),
        ('a   b', 'a_b'),
        ('a-b/c.d', 'a_b_c_d'),
        ('a_b', 'a_b'),
        ('Type 4x16A', 'type_4x16a'),
        ('ß', ''),
        ('---', ''),
        ('', ''),
        (None, 'none'),
        (12, '12'),
    ], ids=safe_id)
    def test_a_slug_holds_only_lowercase_ascii_letters_digits_and_single_underscores(self, value, expected):
        assert slug(value) == expected


class TestProfileName:
    def test_the_name_is_made_of_manufacturer_product_and_identifier(self):
        assert profile_name({'manufacturer_name': 'Acme', 'order_number': 'A 4'}, OLD_ID) == 'acme_a_4_' + OLD_ID

    def test_the_order_number_wins_over_the_hardware_name(self):
        device = {'manufacturer_name': 'Acme', 'order_number': 'A4', 'hardware_name': 'Actuator'}

        assert profile_name(device, OLD_ID) == 'acme_a4_' + OLD_ID

    def test_without_an_order_number_the_hardware_name_is_used(self):
        device = {'manufacturer_name': 'Acme', 'order_number': '', 'hardware_name': 'Actuator'}

        assert profile_name(device, OLD_ID) == 'acme_actuator_' + OLD_ID

    @pytest.mark.parametrize('device, expected', [
        ({}, 'hersteller_geraet_'),
        ({'manufacturer_name': None, 'order_number': None, 'hardware_name': None}, 'hersteller_geraet_'),
        ({'manufacturer_name': '--', 'order_number': '++'}, 'hersteller_geraet_'),
        ({'manufacturer_name': 'Acme'}, 'acme_geraet_'),
        ({'order_number': 'X1'}, 'hersteller_x1_'),
    ], ids=safe_id)
    def test_missing_parts_are_replaced_by_fixed_words(self, device, expected):
        assert profile_name(device, OLD_ID) == expected + OLD_ID

    def test_the_parts_are_cut_to_35_and_60_characters(self):
        device = {'manufacturer_name': 'm' * 50, 'order_number': 'p' * 80}

        assert profile_name(device, OLD_ID) == 'm' * 35 + '_' + 'p' * 60 + '_' + OLD_ID

    def test_a_part_of_exactly_the_limit_is_not_cut(self):
        device = {'manufacturer_name': 'm' * 35, 'order_number': 'p' * 60}

        assert profile_name(device, OLD_ID) == 'm' * 35 + '_' + 'p' * 60 + '_' + OLD_ID

    def test_a_generated_name_always_passes_the_profile_name_check(self):
        device = {'manufacturer_name': 'm' * 50, 'order_number': 'p' * 80, 'device_id': OLD_ID}

        assert reading_name(device | {'profile_name': profile_name(device, OLD_ID)}) == profile_name(device, OLD_ID)


class TestRequireDeviceId:
    def test_a_permanent_identifier_is_returned(self):
        assert require_device_id(OLD_ID) == OLD_ID

    @pytest.mark.parametrize('value', [
        '1.1.1', OLD_ID.upper(), 'a' * 31, 'a' * 33, 'g' * 32, OLD_ID + '\n', '', None, 5, b'a' * 32, ['a'] * 32,
    ], ids=safe_id)
    def test_everything_else_is_refused_with_a_translated_text(self, value):
        with refused():
            require_device_id(value)


class TestReadingName:
    @staticmethod
    def device(**changes):
        return {'device_id': OLD_ID, 'profile_name': 'acme_a4_' + OLD_ID} | changes

    def test_the_stored_profile_name_is_returned(self):
        assert reading_name(self.device()) == 'acme_a4_' + OLD_ID

    @pytest.mark.parametrize('name', [
        'acme_a4_' + KNOWN_ID,  # the identifier of another device
        'acme_a4_' + OLD_ID.upper(),
        'ACME_a4_' + OLD_ID,
        'acme a4_' + OLD_ID,
        OLD_ID,
        '_' + OLD_ID,
        'x' * 101 + '_' + OLD_ID,
        'acme_a4_' + OLD_ID + '\n',
        '',
    ], ids=safe_id)
    def test_a_name_without_the_pattern_or_of_another_device_is_refused(self, name):
        with refused() as caught:
            reading_name(self.device(profile_name=name))

        assert caught.value.args[0].source.startswith('Invalid device profile name')

    def test_a_missing_profile_name_is_refused(self):
        with refused():
            reading_name({'device_id': OLD_ID})

    def test_a_name_of_exactly_100_characters_before_the_identifier_is_accepted(self):
        name = 'x' * 100 + '_' + OLD_ID

        assert reading_name(self.device(profile_name=name)) == name

    def test_an_address_instead_of_the_identifier_is_refused_first(self):
        with refused() as caught:
            reading_name({'device_id': '1.1.1', 'profile_name': 'acme_a4_' + OLD_ID})

        assert caught.value.args[0].source.startswith('A permanent device identifier is expected')


class TestWithDeviceKeys:
    @staticmethod
    def inventory(**devices):
        return {'devices': devices}

    def test_a_valid_inventory_is_returned_as_an_unchanged_copy(self):
        raw = project()

        result, changed = with_device_keys(raw)

        assert result == raw and result is not raw and changed is False
        assert result['devices'][OLD_ID] is not raw['devices'][OLD_ID]

    def test_a_missing_profile_name_is_added_and_reported_as_a_change(self):
        raw = project()
        del raw['devices'][OLD_ID]['profile_name']

        result, changed = with_device_keys(raw)

        assert result['devices'][OLD_ID]['profile_name'] == 'acme_a4_' + OLD_ID and changed is True
        assert 'profile_name' not in raw['devices'][OLD_ID]

    def test_a_present_profile_name_is_not_replaced(self):
        raw = project()
        raw['devices'][OLD_ID]['profile_name'] = 'other_name_' + OLD_ID

        result, changed = with_device_keys(raw)

        assert result['devices'][OLD_ID]['profile_name'] == 'other_name_' + OLD_ID and changed is False

    def test_the_change_of_one_device_is_reported_even_if_a_later_device_is_complete(self):
        raw = project()
        del raw['devices'][OLD_ID]['profile_name']

        _, changed = with_device_keys(raw)

        assert changed is True

    def test_a_project_without_devices_is_valid(self):
        assert with_device_keys({}) == ({}, False)
        assert with_device_keys({'devices': {}}) == ({'devices': {}}, False)

    @pytest.mark.parametrize('raw', [[], None, 'devices', {'devices': []}, {'devices': None}], ids=safe_id)
    def test_a_project_without_a_device_dictionary_is_refused(self, raw):
        with refused() as caught:
            with_device_keys(raw)

        assert caught.value.args[0].source.startswith('Invalid device inventory')

    @pytest.mark.parametrize('record', [None, [], 'text', 5], ids=safe_id)
    def test_a_device_that_is_no_dictionary_is_refused(self, record):
        with refused() as caught:
            with_device_keys(self.inventory(**{OLD_ID: record}))

        assert caught.value.args[0].source.startswith('Invalid device record')

    @pytest.mark.parametrize('address', ['1.1.1', OLD_ID.upper(), 'a' * 31, 'a' * 33, 'g' * 32, OLD_ID + '\n'],
                             ids=safe_id)
    def test_a_device_must_be_keyed_by_a_permanent_identifier(self, address):
        with refused() as caught:
            with_device_keys(self.inventory(**{address: {'device_id': address, 'profile_name': 'x_' + address}}))

        assert caught.value.args[0].source.startswith('Devices must be referenced by permanent identifiers')

    def test_the_identifier_inside_the_device_must_equal_its_key(self):
        with refused() as caught:
            with_device_keys(self.inventory(**{OLD_ID: {'device_id': KNOWN_ID, 'profile_name': 'x_' + OLD_ID}}))

        assert caught.value.args[0].source.startswith('Devices must be referenced by permanent identifiers')

    def test_a_device_without_an_identifier_inside_is_refused(self):
        with refused():
            with_device_keys(self.inventory(**{OLD_ID: {'profile_name': 'x_' + OLD_ID}}))

    def test_an_integer_key_is_refused_by_the_first_check(self):
        with refused() as caught:
            with_device_keys({'devices': {5: {'device_id': 5}}})

        assert caught.value.args[0].source.startswith('Devices must be referenced by permanent identifiers')

    @pytest.mark.parametrize('name', ['x_' + KNOWN_ID, 'X_' + OLD_ID, 'x' * 101 + '_' + OLD_ID, '', 5, ['x'], OLD_ID],
                             ids=safe_id)
    def test_a_profile_name_without_the_pattern_or_of_another_device_is_refused(self, name):
        raw = self.inventory(**{OLD_ID: device_with(profile_name=name)})

        with refused() as caught:
            with_device_keys(raw)

        assert caught.value.args[0].source.startswith('Invalid device profile name')

    def test_a_profile_name_of_none_counts_as_missing(self):
        raw = self.inventory(**{OLD_ID: device_with(profile_name=None)})

        result, changed = with_device_keys(raw)

        assert result['devices'][OLD_ID]['profile_name'] == 'acme_a4_' + OLD_ID and changed is True

    def test_the_first_bad_device_stops_the_check(self):
        raw = project()
        raw['devices'][KNOWN_ID]['profile_name'] = 'bad'

        with refused():
            with_device_keys(raw)


class TestRejectUnsupportedArtifact:
    FORMAT = 'knxplain-device-profile'

    @pytest.mark.parametrize('row', [
        {'format': FORMAT, 'version': 1},
        {'format': FORMAT, 'version': 3},
        {'format': FORMAT, 'version': '2'},
        {'format': FORMAT, 'version': 2.0},
        {'format': FORMAT, 'version': True},
        {'format': FORMAT, 'version': None},
        {'format': FORMAT},
        {'version': 2, 'legacy': {}},
        {'legacy': 1},
        {'format': None, 'legacy': 1},
    ], ids=safe_id)
    def test_an_old_or_foreign_version_of_a_known_file_is_refused(self, row):
        with refused(UnsupportedArtifact):
            reject_unsupported_artifact(row, self.FORMAT, 'legacy')

    @pytest.mark.parametrize('row', [
        {'format': FORMAT, 'version': 2},
        {'format': FORMAT, 'version': 2, 'legacy': 1},
        {'format': 'other-format', 'version': 1},
        {'format': 'other-format', 'legacy': 1},
        {'format': 'other-format'},
        {'version': 1},
        {},
        [],
        None,
        'text',
        5,
    ], ids=safe_id)
    def test_a_current_file_and_data_of_another_kind_pass(self, row):
        reject_unsupported_artifact(row, self.FORMAT, 'legacy')

    def test_the_error_is_a_value_error_so_that_callers_can_catch_it_as_such(self):
        assert issubclass(UnsupportedArtifact, ValueError)
