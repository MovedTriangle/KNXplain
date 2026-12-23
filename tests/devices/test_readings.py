"""The stored form of a device reading: only source evidence, in format 2."""
import json

import pytest

from configuration.conftest import refused
from devices.adoption_fakes import KNOWN_ID, OLD_ID
from downloads.ids import safe_id
from knxplain.devices.readings import minimal_reading, reading_bytes

FORMAT = 'knxplain-device-reading'


def record(**changes):
    base = {'format': FORMAT, 'version': 2, 'snapshot': {'address': '1.1.1'}, 'device_id': OLD_ID,
            'profile_name': 'acme_a4_' + OLD_ID}
    return base | changes


class TestMinimalReading:
    def test_a_valid_record_keeps_everything_but_the_decoded_catalogue(self):
        full = record(decoded={'parameters': [1, 2]}, saved_at='2026-12-21')

        assert minimal_reading(full) == record(saved_at='2026-12-21')

    def test_a_record_without_decoded_data_is_returned_as_a_copy(self):
        source = record()

        result = minimal_reading(source)

        assert result == source and result is not source

    def test_the_given_record_is_not_changed(self):
        source = record(decoded={'x': 1})

        minimal_reading(source)

        assert 'decoded' in source

    def test_the_order_of_the_keys_is_kept(self):
        assert list(minimal_reading(record(decoded={}, extra=1))) == [
            'format', 'version', 'snapshot', 'device_id', 'profile_name', 'extra']

    @pytest.mark.parametrize('stored', [None, [], 'text', 5, [record()]], ids=safe_id)
    def test_a_value_that_is_no_dictionary_is_refused(self, stored):
        with refused() as caught:
            minimal_reading(stored)

        assert caught.value.args[0].source.startswith('The reading must be in the current format 2')

    @pytest.mark.parametrize('changes', [
        {'format': 'knxplain-device-profile'},
        {'format': None},
        {'version': 1},
        {'version': 3},
        {'version': '2'},
        {'version': 2.0},
        {'version': True},
        {'version': None},
        {'snapshot': None},
        {'snapshot': []},
        {'snapshot': 'x'},
    ], ids=safe_id)
    def test_a_record_of_another_format_version_or_without_a_snapshot_is_refused(self, changes):
        with refused() as caught:
            minimal_reading(record(**changes))

        assert caught.value.args[0].source.startswith('The reading must be in the current format 2')

    @pytest.mark.parametrize('missing', ['format', 'version', 'snapshot'])
    def test_a_missing_part_is_refused_with_the_same_text(self, missing):
        stored = record()
        del stored[missing]

        with refused() as caught:
            minimal_reading(stored)

        assert caught.value.args[0].source.startswith('The reading must be in the current format 2')

    def test_an_empty_snapshot_is_accepted(self):
        assert minimal_reading(record(snapshot={}))['snapshot'] == {}

    @pytest.mark.parametrize('changes', [
        {'profile_name': 'acme_a4_' + KNOWN_ID},
        {'profile_name': ''},
        {'device_id': '1.1.1'},
        {'device_id': None},
    ], ids=safe_id)
    def test_the_record_must_name_its_device_by_a_permanent_identifier_and_profile_name(self, changes):
        with refused():
            minimal_reading(record(**changes))

    def test_a_record_without_device_keys_is_refused(self):
        stored = record()
        del stored['device_id']

        with refused():
            minimal_reading(stored)


class TestReadingBytes:
    def test_the_bytes_are_indented_json_with_a_final_newline(self):
        stored = {'format': FORMAT, 'version': 2, 'snapshot': {}, 'device_id': OLD_ID,
                  'profile_name': 'acme_a4_' + OLD_ID}

        assert reading_bytes(stored) == (
            '{\n  "format": "knxplain-device-reading",\n  "version": 2,\n  "snapshot": {},\n'
            f'  "device_id": "{OLD_ID}",\n  "profile_name": "acme_a4_{OLD_ID}"\n}}\n').encode()

    def test_non_ascii_text_is_written_as_utf8_and_not_escaped(self):
        data = reading_bytes(record(snapshot={'name': 'Küche'}))

        assert 'Küche'.encode() in data and b'\\u' not in data

    def test_the_decoded_catalogue_is_not_stored(self):
        data = json.loads(reading_bytes(record(decoded={'big': 'catalogue'})))

        assert 'decoded' not in data and data['snapshot'] == {'address': '1.1.1'}

    def test_the_keys_keep_their_order(self):
        data = json.loads(reading_bytes(record(snapshot={'b': 1, 'a': 2})))

        assert list(data['snapshot']) == ['b', 'a']

    def test_an_invalid_record_writes_nothing(self):
        with refused():
            reading_bytes(record(version=1))
