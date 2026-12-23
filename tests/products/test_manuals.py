import json

import pytest

from products.conftest import make_pdf
from knxplain import i18n
from knxplain.i18n import Translated, using_language
from knxplain.products.manual_store import ManualStore
from knxplain.products.manuals import ManualError, find_passages, index_manual, suggest_products
from knxplain.products.overview import DeviceProduct, overview

MANUAL = make_pdf('Switch actuator AKK-0410.03 and AKK-0416.03', 'Staircase time: from 1 to 3600 s',
                  'Enertex KNX PowerSupply 960 data')
APP_A, APP_B = 'M-0083_A-00B0-32-0B5E', 'M-0083_A-00B1-10-1111'


def refused_in_german(call):
    with using_language('de'), pytest.raises(ManualError) as caught:
        call()
    message = caught.value.args[0]
    assert isinstance(message, Translated) and message.source in i18n.catalog('de')


class TestReadingManuals:
    def test_index_holds_name_hash_and_page_texts(self):
        manual = index_manual(MANUAL, 'AKK.pdf')
        assert manual['name'] == 'AKK.pdf' and len(manual['sha256']) == 64
        assert manual['pages'][1] == 'Staircase time: from 1 to 3600 s'

    @pytest.mark.parametrize('data', [b'', b'%PDF-1.4 broken', b'not a pdf at all', make_pdf('')])
    def test_empty_broken_or_textless_files_are_refused(self, data):
        refused_in_german(lambda: index_manual(data, 'x.pdf'))

    def test_oversized_files_are_refused(self, monkeypatch):
        monkeypatch.setattr('knxplain.products.manuals.MAX_BYTES', 10)
        refused_in_german(lambda: index_manual(MANUAL, 'x.pdf'))

    def test_products_are_suggested_by_order_number_before_name(self):
        pages = index_manual(MANUAL, 'AKK.pdf')['pages']
        products = [{'application_id': 'n', 'label': 'Enertex® KNX PowerSupply 960³', 'order_number': ''},
                    {'application_id': 'o', 'label': '', 'order_number': 'AKK-0410.03'},
                    {'application_id': 'short', 'label': 'KNX', 'order_number': 'AKK'},
                    {'application_id': 'none', 'label': 'Dimmer actuator', 'order_number': 'DA-0001'}]
        assert [p['application_id'] for p in suggest_products(pages, products)] == ['o', 'n']

    def test_passages_name_the_page_and_match_whole_words_only(self):
        pages = ['Intro', 'The Variante is a model. Staircase   TIME setting here.', 'staircase time again']
        found = find_passages(pages, ['staircase time', 'Varian', 'at'])
        assert found == [{'page': 2, 'text': 'The Variante is a model. Staircase TIME setting here.'},
                         {'page': 3, 'text': 'staircase time again'}]
        assert find_passages(pages, ['staircase time'], limit=1) == found[:1]
        assert find_passages(pages, [None, 'abc', 'xyz12']) == []

    def test_a_file_of_exactly_the_size_limit_is_read(self, monkeypatch):
        monkeypatch.setattr('knxplain.products.manuals.MAX_BYTES', len(MANUAL))
        assert index_manual(MANUAL, 'x.pdf')['pages']

    def test_four_character_terms_and_order_numbers_and_eight_character_names_count(self):
        pages = ['Model ABCD from Gira. Dimmer12 inside.']
        assert find_passages(pages, ['abcd']) == [{'page': 1, 'text': 'Model ABCD from Gira. Dimmer12 inside.'}]
        products = [{'application_id': 'number', 'label': '', 'order_number': 'ABCD'},
                    {'application_id': 'name', 'label': 'Dimmer12', 'order_number': ''}]
        assert [p['application_id'] for p in suggest_products(pages, products)] == ['number', 'name']

    def test_products_are_ranked_by_their_number_of_hits(self):
        pages = ['XYZ-1 once. AB-1234 and AB-1234 twice. Long name here, Long name here, Long name here.']
        products = [{'application_id': 'name', 'label': 'Long name here', 'order_number': ''},
                    {'application_id': 'once', 'label': '', 'order_number': 'XYZ-1'},
                    {'application_id': 'twice', 'label': '', 'order_number': 'AB-1234'}]
        assert [p['application_id'] for p in suggest_products(pages, products)] == ['twice', 'once', 'name']

    def test_page_breaks_do_not_join_words(self):
        pages = ['Order AKK-04', '10.03 is no hit']
        assert suggest_products(pages, [{'application_id': 'x', 'label': '', 'order_number': 'AKK-0410.03'}]) == []

    def test_long_pages_show_a_marked_window_around_the_hit(self):
        page = 'a ' * 400 + 'TARGET' + ' b' * 400
        [passage] = find_passages([page], ['target'])
        assert passage['text'].startswith('… ') and passage['text'].endswith(' …') and 'TARGET' in passage['text']
        assert len(passage['text']) < 450


class TestManualStore:
    def test_adding_the_same_manual_twice_keeps_its_confirmed_products(self, tmp_path):
        store = ManualStore(tmp_path / 'manuals')
        entry, new = store.add(MANUAL, 'AKK.pdf')
        assert new is True and entry['application_ids'] == []
        store.assign(entry['sha256'], [APP_B, APP_A, APP_A])
        again, new = store.add(MANUAL, 'renamed.pdf')
        assert new is False and again['application_ids'] == [APP_A, APP_B] and again['name'] == 'AKK.pdf'
        assert store.file(entry['sha256']).read_bytes() == MANUAL
        assert sorted(p.name for p in (tmp_path / 'manuals').iterdir()) == [f"{entry['sha256']}.json",
                                                                             f"{entry['sha256']}.pdf"]

    def test_listing_lookup_by_product_and_removal(self, tmp_path):
        store = ManualStore(tmp_path / 'manuals')
        assert store.all() == []
        first, _ = store.add(MANUAL, 'b-manual.pdf')
        second, _ = store.add(make_pdf('Dimmer DA-0001'), 'A-manual.pdf')
        store.assign(first['sha256'], [APP_A])
        assert [m['name'] for m in store.all()] == ['A-manual.pdf', 'b-manual.pdf']
        assert [m['sha256'] for m in store.for_application(APP_A)] == [first['sha256']]
        store.remove(first['sha256'])
        assert [m['name'] for m in store.all()] == ['A-manual.pdf']
        assert not (tmp_path / 'manuals' / f"{first['sha256']}.pdf").exists()

    @pytest.mark.parametrize('manual_id', ['0' * 64, '../secret', 'A' * 64, '', None])
    def test_unknown_or_unsafe_ids_are_refused(self, tmp_path, manual_id):
        store = ManualStore(tmp_path / 'manuals')
        for call in (store.get, store.file, store.remove):
            refused_in_german(lambda: call(manual_id))

    def test_nested_folder_old_entries_and_a_missing_pdf_are_handled(self, tmp_path):
        store = ManualStore(tmp_path / 'project' / 'data' / 'manuals')
        entry, _ = store.add(MANUAL, 'AKK.pdf')
        (store.folder / f"{entry['sha256']}.json").write_text(json.dumps({'name': 'AKK.pdf', 'sha256': entry['sha256'],
                                                                          'pages': []}))
        assert store.for_application(APP_A) == []
        store.file(entry['sha256']).unlink()
        store.remove(entry['sha256'])
        assert store.all() == []

    def test_index_written_through_a_temporary_file(self, tmp_path):
        store = ManualStore(tmp_path / 'manuals')
        entry, _ = store.add(MANUAL, 'AKK.pdf')
        stored = json.loads((tmp_path / 'manuals' / f"{entry['sha256']}.json").read_text())
        assert stored == entry and not list((tmp_path / 'manuals').glob('*.tmp'))


class TestOverview:
    def devices(self):
        return [DeviceProduct('Actuator 1', APP_A, 'MDT_AKK.knxprod', 'AKK-0410.03', 'MDT', 'AKK-0410.03'),
                DeviceProduct('Actuator 2', APP_A, 'MDT_AKK.knxprod', 'AKK-0410.03', 'MDT', 'AKK-0410.03'),
                DeviceProduct('Coupler', '', None, '', 'ABB', ''),
                DeviceProduct('Dimmer', APP_B, None, 'Dimmer', 'Gira', 'DA-1')]

    def manual(self, name, *apps):
        return {'sha256': name * 64, 'name': f'{name}.pdf', 'pages': ['p1', 'p2'], 'application_ids': list(apps)}

    def test_devices_of_one_product_share_a_block_with_its_files(self):
        result = overview(self.devices(), ['MDT_AKK.knxprod', 'unused.knxprod', 'Old.vd5'],
                          [self.manual('b', APP_A), self.manual('a', APP_A), self.manual('c', 'M-9999_A-0')])
        dimmer, akk, coupler = result['products']
        assert (akk['devices'], akk['label'], akk['manufacturer']) == (2, 'AKK-0410.03', 'MDT')
        assert (akk['application_id'], akk['order_number']) == (APP_A, 'AKK-0410.03')
        assert akk['files'][1]['id'] == 'a' * 64
        assert [f['name'] for f in akk['files']] == ['MDT_AKK.knxprod', 'a.pdf', 'b.pdf']
        assert akk['files'][0] == {'kind': 'knxprod', 'name': 'MDT_AKK.knxprod', 'used_by': 2, 'deletable': False,
                                   'href': '/api/project/product-data/MDT_AKK.knxprod/file'}
        assert akk['files'][1]['pages'] == 2 and akk['files'][1]['href'] == f"/api/project/manuals/{'a' * 64}/file"
        assert dimmer['files'] == [] and 'missing' not in dimmer
        assert (coupler['missing'], coupler['label'], coupler['files']) == (True, 'Coupler', [])

    def test_unused_files_and_manuals_are_listed_apart_and_only_knxprod_can_be_deleted(self):
        result = overview(self.devices(), ['unused.knxprod', 'MDT_AKK.knxprod', 'Old.vd5'],
                          [self.manual('c', 'M-9999_A-0'), self.manual('d')])
        loose = result['unassigned']['files']
        assert [(f['name'], f.get('deletable')) for f in loose] == [('Old.vd5', False), ('unused.knxprod', True),
                                                                    ('c.pdf', None), ('d.pdf', None)]

    def test_devices_without_product_data_stay_separate_blocks(self):
        devices = [DeviceProduct('Coupler A', '', None, '', 'ABB', ''), DeviceProduct('Coupler B', '', None, '', 'ABB',
                                                                                      '')]
        assert [b['label'] for b in overview(devices, [], [])['products']] == ['Coupler A', 'Coupler B']

    def test_file_names_are_quoted_in_links(self):
        devices = [DeviceProduct('X', APP_A, 'Gira 2024 #1.knxprod', 'X', 'Gira', '')]
        [block] = overview(devices, ['Gira 2024 #1.knxprod'], [])['products']
        assert block['files'][0]['href'] == '/api/project/product-data/Gira%202024%20%231.knxprod/file'
