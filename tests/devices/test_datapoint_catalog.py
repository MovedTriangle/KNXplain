"""The DPT reference: canonical names, exact lookups and the report of the library codecs."""
import hashlib
import json
from pathlib import Path

import pytest

from configuration.conftest import translated
from downloads.ids import safe_id
from knxplain.devices import datapoint_catalog as module
from knxplain.devices.datapoint_catalog import (canonical_dpt, catalog_with_codec_support, datapoint_catalog,
                                                datapoint_source_path, describe_datapoint)

SOURCE = {'title': 'Synthetic', 'sha256': 'ab' * 32}
ENTRIES = [
    {'id': '1.001', 'name': 'DPT_Switch', 'label_de': 'Schalten f\u00fcr'},
    {'id': '9.001', 'name': 'DPT_Value_Temp', 'label_de': 'Temperatur'},
    {'id': '999.999', 'name': 'DPT_Nobody', 'label_de': 'Niemand'},
]


class FakeResource:
    """What `importlib.resources.files(...).joinpath(...)` returns: text in UTF-8 bytes and a path."""

    def __init__(self, log, name=''):
        self.log, self.name = log, name

    def joinpath(self, name):
        return FakeResource(self.log, name)

    def read_text(self, encoding=None):
        self.log.append(self.name)
        document = json.dumps({'source': SOURCE, 'entries': ENTRIES}, ensure_ascii=False)
        # a reader without an explicit encoding would fail here on the umlaut
        return document.encode('utf-8').decode(encoding or 'ascii')

    def __str__(self):
        return f'/fake/{self.name}'


@pytest.fixture(autouse=True)
def fresh_caches():
    """Three functions keep their result for the whole process; a mutated function must run again."""
    for function in (module.datapoint_catalog, module._by_id, module._entries_with_codec_support):
        function.cache_clear()
    yield
    for function in (module.datapoint_catalog, module._by_id, module._entries_with_codec_support):
        function.cache_clear()


@pytest.fixture
def reads(monkeypatch):
    """The synthetic catalog instead of the shipped one; the list names every resource that was read."""
    log = []
    monkeypatch.setattr(module, 'files', lambda package: FakeResource(log) if package == 'knxplain.devices' else None)
    return log


class TestCanonicalDpt:
    @pytest.mark.parametrize('value, canonical', [
        ('1.001', '1.001'), ('1.1', '1.001'), ('9.30', '9.030'), ('9.030', '9.030'), ('0.0', '0.000'),
        ('1.1000', '1.1000'), ('  1.001  ', '1.001'), ('1.001\n', '1.001'), ('00001.00001', '1.001'),
        ('65535.65535', '65535.65535'), ('65535.1', '65535.001'), ('1.65535', '1.65535'),
        ('12345.12345', '12345.12345'),
        ('232.600', '232.600'),
    ], ids=safe_id)
    def test_main_and_sub_are_numbers_and_the_sub_has_three_digits_at_least(self, value, canonical):
        assert canonical_dpt(value) == canonical

    @pytest.mark.parametrize('value', [
        '', '1', '5', '1.', '.1', 'a.b', '1.a', 'a.1', '1.001.2', '1,001', '-1.1', '1.-1', '+1.1', '1 . 1', '1. 1',
        '65536.1', '1.65536', '99999.1', '1.99999', '100000.1', '1.100000', '000001.1', '1.000001', '1/001',
        '1.001 x', '\u0663.\u0663',
    ], ids=safe_id)
    def test_a_main_type_alone_and_a_malformed_or_out_of_range_name_stay_unknown(self, value):
        assert canonical_dpt(value) is None

    def test_a_number_may_have_five_digits_with_leading_zeros(self):
        assert canonical_dpt('00001.00002') == '1.002'


class TestCatalog:
    def test_the_catalog_is_read_from_the_json_resource_in_utf8(self, reads):
        catalog = datapoint_catalog()
        assert reads == ['data/datapoint_catalog.json']
        assert catalog == {'source': SOURCE, 'entries': ENTRIES}

    def test_the_catalog_is_read_once(self, reads):
        first = datapoint_catalog()
        assert datapoint_catalog() is first
        describe_datapoint('1.001')
        assert reads == ['data/datapoint_catalog.json']


class TestDescribeDatapoint:
    def test_an_exact_match_gives_the_entry(self, reads):
        assert describe_datapoint('9.001') == ENTRIES[1]

    @pytest.mark.parametrize('value', ['1.1', ' 1.001 ', '1.001'], ids=safe_id)
    def test_the_name_is_made_canonical_before_the_lookup(self, reads, value):
        assert describe_datapoint(value)['name'] == 'DPT_Switch'

    @pytest.mark.parametrize('value', ['1', '9', '1.002', '2.001', '1.0011', 'x', '', '999.998'])
    def test_an_unknown_type_and_a_main_type_alone_give_none(self, reads, value):
        assert describe_datapoint(value) is None

    def test_a_type_without_codec_is_still_described(self, reads):
        assert describe_datapoint('999.999')['label_de'] == 'Niemand'


class TestSourcePath:
    def test_the_original_pdf_is_beside_the_catalog_in_the_data_folder(self, reads):
        path = datapoint_source_path()
        assert path == Path('/fake/data/datapoint_types.pdf') and isinstance(path, Path)

    def test_the_shipped_pdf_is_the_one_that_the_shipped_catalog_names(self):
        path = datapoint_source_path()
        assert path.name == 'datapoint_types.pdf'
        assert hashlib.sha256(path.read_bytes()).hexdigest() == datapoint_catalog()['source']['sha256']


class TestCodecSupport:
    def test_an_entry_is_marked_by_the_library_that_can_decode_it(self, reads):
        marks = {entry['id']: entry['library_codec_available'] for entry in catalog_with_codec_support()['entries']}
        assert marks == {'1.001': True, '9.001': True, '999.999': False}

    def test_the_entries_keep_their_own_fields_and_their_order(self, reads):
        report = catalog_with_codec_support()
        assert [entry['id'] for entry in report['entries']] == ['1.001', '9.001', '999.999']
        assert all(entry.items() >= source.items() for entry, source in zip(report['entries'], ENTRIES))

    def test_the_catalog_itself_gets_no_codec_mark(self, reads):
        catalog_with_codec_support()
        assert 'library_codec_available' not in datapoint_catalog()['entries'][0]

    def test_the_count_is_the_number_of_entries_with_a_codec(self, reads):
        assert catalog_with_codec_support()['library_codec_count'] == 2

    def test_the_source_of_the_catalog_is_passed_on(self, reads):
        assert catalog_with_codec_support()['source'] == SOURCE

    def test_the_note_is_a_translated_text_and_the_report_has_nothing_else(self, reads):
        report = catalog_with_codec_support()
        assert translated(report['codec_note_de'])
        assert set(report) == {'source', 'entries', 'codec_note_de', 'library_codec_count'}

    def test_the_entries_are_a_new_list_on_each_call(self, reads):
        first = catalog_with_codec_support()
        first['entries'].append({'id': 'x'})
        assert len(catalog_with_codec_support()['entries']) == 3

    def test_the_library_is_asked_once_for_the_whole_process(self, reads):
        assert catalog_with_codec_support()['entries'] is not None
        before = module._entries_with_codec_support.cache_info().hits
        catalog_with_codec_support()
        assert module._entries_with_codec_support.cache_info().hits == before + 1


class TestShippedCatalog:
    def test_every_entry_has_a_canonical_id_and_is_found_again(self):
        entries = datapoint_catalog()['entries']
        assert entries and all(canonical_dpt(entry['id']) == entry['id'] for entry in entries)
        assert all(describe_datapoint(entry['id']) is entry for entry in entries)

    def test_the_source_counts_the_entries_that_the_catalog_lists(self):
        catalog = datapoint_catalog()
        assert catalog['source']['definition_entries'] == len(catalog['entries'])

    def test_the_switch_type_is_known_and_has_a_codec(self):
        assert describe_datapoint('1.001')['name'] == 'DPT_Switch'
        marks = {e['id']: e['library_codec_available'] for e in catalog_with_codec_support()['entries']}
        assert marks['1.001'] is True
        assert 0 < catalog_with_codec_support()['library_codec_count'] <= len(marks)
