"""Project routes: tree and details, gateway, product databases, manuals and the guided setup."""
import base64

import pytest

from configuration.conftest import APP
from configuration.service_fixtures import DEVICE, OTHER, project_raw, product_xml
from downloads.ids import safe_id
from knxplain.projects.adoption import project_digest
from knxplain.projects.editing import EditError
from knxplain.web.routes import project
from products.conftest import HARDWARE_XML, MASTER_XML, make_pdf, write_knxprod
from projects.storage_data import create, house, model
from web.project_data import (FOREIGN, Rig, german, isolated, pending, refusal, translated_text)  # noqa: F401

APP2 = APP.replace('00B0', '00B1')
THIRD, DUMMY = 'c' * 32, 'd' * 32
GATEWAY = {'type': 'ip', 'host': '127.0.0.2'}
MANUAL = make_pdf('Switch actuator AKK-0410.03', 'Staircase time')


def b64(data):
    return base64.b64encode(data).decode()


def details(**changes):
    body = {'name': 'House', 'address': {'city': ''}, 'communication': None}
    return {**body, **changes}


def rig_for(tmp_path, raw=None, *, settings=None, **options):
    store = create(tmp_path, raw)
    if settings is not None:
        store.save('test_settings', [], meta_update={'settings': settings})
    return Rig(tmp_path, project, store=store, **options)


def read_only(tmp_path):
    return Rig(tmp_path, project, model=model())


def hardware(application=APP, label='Switch actuator', order='AKK-0410.03'):
    xml = HARDWARE_XML.replace(APP, application).replace('Switch actuator 4-fold 10A', label)
    return xml.replace('AKK-0410.03', order)


def knxprod(path, application=APP, **entries):
    write_knxprod(path, {f'M-0083/{APP}.xml': None, f'M-0083/{application}.xml':
                         product_xml().replace(APP, application)},
                  application=None, **{'hardware': hardware(application), 'master': MASTER_XML, **entries})
    return path


def devices_rig(tmp_path, devices=(DEVICE, OTHER), *, rows=None, settings=None, files=True):
    """A project of actuators with their product database. `rows` changes device rows ({device id: {field: value}})."""
    raw = project_raw(devices)
    for device_id, changes in (rows or {}).items():
        raw['devices'][device_id].update(changes)
    rig = rig_for(tmp_path, raw, settings=settings)
    if files:
        rig.store.product_data_folder.mkdir(parents=True, exist_ok=True)
        knxprod(rig.store.product_data_folder / 'mdt.knxprod')
    return rig


def upload(rig, name='new.knxprod', data=None, **options):
    if data is None:
        data = knxprod(rig.tmp_path / 'source.knxprod', APP2).read_bytes()
    return rig.client.post('/api/project/product-data', json={'filename': name, 'content_base64': b64(data)}, **options)


def add_manual(rig, data=MANUAL, name='AKK.pdf', **options):
    return rig.client.post('/api/project/manuals', json={'filename': name, 'content_base64': b64(data)}, **options)


class TestTree:
    def test_an_editable_project_lists_its_name_and_tree(self, tmp_path):
        rig = rig_for(tmp_path)

        body = rig.client.get('/api/project').json()

        assert body == {'info': {'name': 'Test'}, 'tree': rig.web.ctx.model.tree, 'editable': True,
                        'advanced_view': False}

    def test_the_advanced_view_of_the_project_is_reported(self, tmp_path):
        rig = rig_for(tmp_path, settings={'view': {'advanced': True}})

        assert rig.client.get('/api/project').json()['advanced_view'] is True

    def test_a_read_only_project_is_not_editable_and_has_no_advanced_view(self, tmp_path):
        body = read_only(tmp_path).client.get('/api/project').json()

        assert (body['editable'], body['advanced_view']) == (False, False)


class TestReadingDetails:
    def test_the_details_name_the_gateway_of_the_project_and_that_no_connection_exists(self, tmp_path):
        rig = rig_for(tmp_path, settings={'communication': GATEWAY})

        body = rig.client.get('/api/project/details').json()

        assert body['communication'] == GATEWAY
        assert (body['gateway_fixed_by_environment'], body['connected']) == (False, False)

    def test_a_gateway_from_the_environment_and_an_open_connection_are_reported(self, tmp_path):
        rig = rig_for(tmp_path, gateway_ip='127.0.0.9')
        rig.web.state['bus'] = type('Bus', (), {'connected': True})()

        body = rig.client.get('/api/project/details').json()

        assert (body['gateway_fixed_by_environment'], body['connected']) == (True, True)

    def test_a_read_only_project_has_no_details(self, tmp_path):
        rig = read_only(tmp_path)

        detail = refusal(rig, 409, lambda: rig.client.get('/api/project/details'))

        assert detail == german('This project is read-only.')


class TestSavingDetails:
    def test_name_address_gateway_and_view_are_saved(self, tmp_path):
        rig = rig_for(tmp_path)

        answer = rig.client.put('/api/project/details', json=details(
            name='Office', address={'city': 'Bonn'}, communication=GATEWAY, advanced_view=True))

        body = answer.json()
        assert answer.status_code == 200
        assert (body['name'], body['address']['city'], body['communication']) == ('Office', 'Bonn', GATEWAY)
        assert body['advanced_view'] is True and body['connected'] is False and body['dropped_plans'] == []
        assert len(body['messages']) == 4 and rig.actions()[-1] == 'edit_details'
        assert rig.store.meta['name'] == 'Office'
        assert rig.web.link['host'] == GATEWAY['host'] and rig.hosts == []
        assert not rig.web.edit_lock.locked() and not rig.web.bus_lock.locked()

    def test_without_a_view_field_the_advanced_view_stays(self, tmp_path):
        rig = rig_for(tmp_path, settings={'view': {'advanced': True}})

        body = rig.client.put('/api/project/details', json=details(name='Office')).json()

        assert body['advanced_view'] is True

    def test_a_new_gateway_ends_the_old_connection(self, tmp_path):
        rig = rig_for(tmp_path, settings={'communication': GATEWAY})
        with rig.client:
            rig.client.portal.call(rig.web.ensure_bus)

            body = rig.client.put('/api/project/details',
                                  json=details(communication={'type': 'ip', 'host': '127.0.0.3'})).json()

        assert rig.closed == ['127.0.0.2'] and body['connected'] is False
        assert rig.web.link['host'] == '127.0.0.3'

    def test_an_unchanged_gateway_keeps_the_connection(self, tmp_path):
        rig = rig_for(tmp_path, settings={'communication': GATEWAY})
        with rig.client:
            rig.client.portal.call(rig.web.ensure_bus)

            body = rig.client.put('/api/project/details', json=details(name='Office', communication=GATEWAY)).json()

        assert rig.closed == [] and body['connected'] is True

    def test_removing_the_gateway_removes_the_host(self, tmp_path):
        rig = rig_for(tmp_path, settings={'communication': GATEWAY})

        rig.client.put('/api/project/details', json=details())

        assert rig.web.link['host'] is None

    def test_a_gateway_from_the_environment_stays(self, tmp_path):
        rig = rig_for(tmp_path, gateway_ip='127.0.0.9')

        rig.client.put('/api/project/details', json=details(communication=GATEWAY))

        assert rig.web.link['host'] == '127.0.0.9'

    @pytest.mark.parametrize(('change', 'source'), [
        ({'communication': {'type': 'ip', 'host': 'no host'}},
         'This is neither a valid IP address nor a valid host name of the gateway.'),
        ({}, 'There is nothing to change.')], ids=safe_id)
    def test_an_invalid_or_empty_change_is_refused(self, tmp_path, change, source):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 422, lambda: rig.client.put('/api/project/details', json=details(**change)))

        assert detail == german(source)

    def test_a_busy_bus_refuses_the_change(self, tmp_path):
        rig = rig_for(tmp_path)
        rig.web.refresh['state'] = 'running'

        detail = refusal(rig, 409, lambda: rig.client.put('/api/project/details', json=details(name='Office')))

        assert detail == german('A scan, a bus search, a dry run or an adoption is running.')

    def test_an_unresolved_device_job_refuses_the_change(self, tmp_path):
        rig = rig_for(tmp_path)
        pending(rig, 'programming')

        refusal(rig, 409, lambda: rig.client.put('/api/project/details', json=details(name='Office')))

    def test_a_read_only_project_refuses_the_change(self, tmp_path):
        rig = read_only(tmp_path)

        detail = refusal(rig, 409, lambda: rig.client.put('/api/project/details', json=details(name='Office')))

        assert detail == german('This project is read-only.')


class TestProductData:
    def test_the_files_of_the_project_are_listed(self, tmp_path):
        rig = devices_rig(tmp_path)

        body = rig.client.get('/api/project/product-data').json()

        assert [f['name'] for f in body['files']] == ['mdt.knxprod'] and body['editable'] is True

    def test_a_read_only_project_has_no_files(self, tmp_path):
        body = read_only(tmp_path).client.get('/api/project/product-data').json()

        assert body == {'files': [], 'editable': False}

    def test_a_checked_database_is_added(self, tmp_path):
        rig = devices_rig(tmp_path)

        answer = upload(rig)

        body = answer.json()
        assert answer.status_code == 201 and body['added'] is True and body['name'] == 'new.knxprod'
        assert [f['name'] for f in body['files']] == ['mdt.knxprod', 'new.knxprod']
        assert not rig.web.edit_lock.locked()

    @pytest.mark.parametrize('content', ['not base64!', 'UEsDBA==\n', 'abc'], ids=['text', 'newline', 'padding'])
    def test_a_content_that_is_no_base64_is_refused(self, tmp_path, content):
        rig = devices_rig(tmp_path)

        detail = refusal(rig, 422, lambda: rig.client.post(
            '/api/project/product-data', json={'filename': 'new.knxprod', 'content_base64': content}))

        assert detail == german('The file could not be read.')

    def test_a_file_that_is_no_database_is_refused(self, tmp_path):
        rig = devices_rig(tmp_path)

        detail = refusal(rig, 422, lambda: upload(rig, data=b'text'))

        assert detail == german('{name} is not a readable product database.', name='new.knxprod')
        assert not (rig.store.product_data_folder / 'new.knxprod').exists()

    @pytest.mark.parametrize('headers', FOREIGN, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_add_a_database(self, tmp_path, headers):
        rig = devices_rig(tmp_path)

        refusal(rig, 403, lambda: upload(rig, headers=headers))

        assert not (rig.store.product_data_folder / 'new.knxprod').exists()

    def test_the_download_is_the_database_itself(self, tmp_path):
        rig = devices_rig(tmp_path)

        answer = rig.client.get('/api/project/product-data/mdt.knxprod/file')

        assert answer.content == (rig.store.product_data_folder / 'mdt.knxprod').read_bytes()
        assert answer.headers['content-type'] == 'application/zip'
        assert answer.headers['content-disposition'] == 'attachment; filename="mdt.knxprod"'

    @pytest.mark.parametrize(('name', 'status'), [('other.knxprod', 404), ('mdt.zip', 422), ('.knxprod', 422)],
                             ids=['missing', 'suffix', 'hidden'])
    def test_a_download_of_an_unknown_or_invalid_name_is_refused(self, tmp_path, name, status):
        rig = devices_rig(tmp_path)

        detail = refusal(rig, status, lambda: rig.client.get(f'/api/project/product-data/{name}/file'))

        assert translated_text(detail)

    def test_a_database_without_a_device_is_deleted(self, tmp_path):
        rig = devices_rig(tmp_path)
        upload(rig)

        body = rig.client.delete('/api/project/product-data/new.knxprod').json()

        assert [f['name'] for f in body['files']] == ['mdt.knxprod']
        assert not rig.web.edit_lock.locked()

    @pytest.mark.parametrize(('devices', 'source', 'count'), [
        ((DEVICE,), 'Needed by {count} device.', 1), ((DEVICE, OTHER), 'Needed by {count} devices.', 2)],
        ids=['one', 'two'])
    def test_a_database_that_devices_need_stays(self, tmp_path, devices, source, count):
        rig = devices_rig(tmp_path, devices)

        detail = refusal(rig, 409, lambda: rig.client.delete('/api/project/product-data/mdt.knxprod'))

        assert detail == german(source, count=count)
        assert (rig.store.product_data_folder / 'mdt.knxprod').exists()

    def test_deleting_an_unknown_database_is_refused(self, tmp_path):
        rig = devices_rig(tmp_path)

        refusal(rig, 404, lambda: rig.client.delete('/api/project/product-data/other.knxprod'))

    @pytest.mark.parametrize('headers', FOREIGN, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_delete_a_database(self, tmp_path, headers):
        rig = devices_rig(tmp_path, files=False)
        rig.store.product_data_folder.mkdir(parents=True, exist_ok=True)
        knxprod(rig.store.product_data_folder / 'unused.knxprod', APP2)

        refusal(rig, 403, lambda: rig.client.delete('/api/project/product-data/unused.knxprod', headers=headers))

        assert (rig.store.product_data_folder / 'unused.knxprod').exists()


class TestManuals:
    def test_a_manual_is_kept_and_its_products_are_suggested(self, tmp_path):
        rig = devices_rig(tmp_path)

        answer = add_manual(rig)

        body = answer.json()
        assert answer.status_code == 201 and body['added'] is True and body['suggestions'] == [APP]
        assert body['manual']['name'] == 'AKK.pdf' and body['manual']['pages'] == 2
        assert body['manual']['application_ids'] == [] and body['manual']['products'] == []
        assert len(body['manual']['id']) == 64

    def test_the_same_manual_again_is_not_new(self, tmp_path):
        rig = devices_rig(tmp_path)
        add_manual(rig)

        assert add_manual(rig).json()['added'] is False

    @pytest.mark.parametrize(('content', 'source'), [
        ('!!', 'The file could not be read.'), ('UEsDBA==\n', 'The file could not be read.'),
        (b64(b'text'), 'The file is not a readable PDF.')], ids=['text', 'newline', 'no-pdf'])
    def test_an_unreadable_upload_is_refused(self, tmp_path, content, source):
        rig = devices_rig(tmp_path)

        detail = refusal(rig, 422, lambda: rig.client.post(
            '/api/project/manuals', json={'filename': 'x.pdf', 'content_base64': content}))

        assert detail == german(source)
        assert not rig.store.manuals_folder.exists()

    @pytest.mark.parametrize('headers', FOREIGN, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_add_a_manual(self, tmp_path, headers):
        rig = devices_rig(tmp_path)

        refusal(rig, 403, lambda: add_manual(rig, headers=headers))

        assert not rig.store.manuals_folder.exists()

    def test_the_list_holds_manuals_and_products_of_the_devices_with_product_data(self, tmp_path):
        rig = devices_rig(tmp_path, (DEVICE, OTHER, THIRD, DUMMY), rows={
            OTHER: {'application': APP2}, THIRD: {'application': 'M-0099_A-0001-01-0001'},
            DUMMY: {'hardware_name': 'Dummy'}}, files=False)
        rig.store.product_data_folder.mkdir(parents=True, exist_ok=True)
        knxprod(rig.store.product_data_folder / 'a.knxprod', APP, hardware=hardware(APP, 'beta', 'B-1'))
        knxprod(rig.store.product_data_folder / 'b.knxprod', APP2, hardware=hardware(APP2, 'Alpha', 'A-1'))
        manual_id = add_manual(rig).json()['manual']['id']
        rig.client.put(f'/api/project/manuals/{manual_id}', json={'application_ids': [APP]})

        body = rig.client.get('/api/project/manuals').json()

        assert body['products'] == [{'application_id': APP2, 'label': 'Alpha', 'order_number': 'A-1'},
                                    {'application_id': APP, 'label': 'beta', 'order_number': 'B-1'}]
        assert body['manuals'][0]['products'] == ['beta'] and body['editable'] is True

    def test_a_product_without_hardware_data_takes_the_name_of_the_device(self, tmp_path):
        rig = devices_rig(tmp_path, (DEVICE,), files=False)
        rig.store.product_data_folder.mkdir(parents=True, exist_ok=True)
        knxprod(rig.store.product_data_folder / 'a.knxprod', hardware=None,
                master=MASTER_XML.replace('Id="M-0083"', 'Id="M-9999"'))

        product = rig.client.get('/api/project/manuals').json()['products'][0]
        block = rig.client.get('/api/project/product-files').json()['products'][0]

        assert (product['label'], product['order_number']) == ('Actuator 1.1.4', '')
        assert block['manufacturer'] == ''

    def test_an_empty_order_number_is_skipped(self, tmp_path):
        rig = devices_rig(tmp_path, (DEVICE,), files=False)
        rig.store.product_data_folder.mkdir(parents=True, exist_ok=True)
        second = ('<Product Id="M-0083_H-1_P-2" Text="Second" OrderNumber="Z-9"/>')
        xml = hardware(order='').replace('</Products>', second + '</Products>')
        knxprod(rig.store.product_data_folder / 'a.knxprod', hardware=xml.replace('AKK-0416.03', ''))

        product = rig.client.get('/api/project/manuals').json()['products'][0]

        assert product['order_number'] == 'Z-9'

    def test_the_confirmed_products_are_stored(self, tmp_path):
        rig = devices_rig(tmp_path)
        manual_id = add_manual(rig).json()['manual']['id']

        body = rig.client.put(f'/api/project/manuals/{manual_id}', json={'application_ids': [APP]}).json()

        assert body['application_ids'] == [APP] and body['products'] == ['Switch actuator']

    def test_an_unknown_product_is_refused(self, tmp_path):
        rig = devices_rig(tmp_path)
        manual_id = add_manual(rig).json()['manual']['id']
        stored = (rig.store.manuals_folder / f'{manual_id}.json').read_bytes()

        detail = refusal(rig, 422, lambda: rig.client.put(
            f'/api/project/manuals/{manual_id}', json={'application_ids': [APP, APP2]}))

        assert detail == german('Unknown product.')
        assert (rig.store.manuals_folder / f'{manual_id}.json').read_bytes() == stored

    @pytest.mark.parametrize('headers', FOREIGN, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_assign_or_delete_a_manual(self, tmp_path, headers):
        rig = devices_rig(tmp_path)
        manual_id = add_manual(rig).json()['manual']['id']
        stored = (rig.store.manuals_folder / f'{manual_id}.json').read_bytes()
        url = f'/api/project/manuals/{manual_id}'

        refusal(rig, 403, lambda: rig.client.put(url, json={'application_ids': [APP]}, headers=headers))
        refusal(rig, 403, lambda: rig.client.delete(url, headers=headers))

        assert (rig.store.manuals_folder / f'{manual_id}.json').read_bytes() == stored

    def test_the_file_is_shown_inline_under_its_name(self, tmp_path):
        rig = devices_rig(tmp_path)
        manual_id = add_manual(rig).json()['manual']['id']

        answer = rig.client.get(f'/api/project/manuals/{manual_id}/file')

        assert answer.content == MANUAL
        assert answer.headers['content-type'] == 'application/pdf'
        assert answer.headers['content-disposition'] == 'inline; filename="AKK.pdf"'

    def test_a_manual_can_be_deleted(self, tmp_path):
        rig = devices_rig(tmp_path)
        manual_id = add_manual(rig).json()['manual']['id']

        answer = rig.client.delete(f'/api/project/manuals/{manual_id}')

        assert answer.json() == {} and rig.client.get('/api/project/manuals').json()['manuals'] == []

    @pytest.mark.parametrize('call', [
        lambda client: client.get(f'/api/project/manuals/{"0" * 64}/file'),
        lambda client: client.delete(f'/api/project/manuals/{"0" * 64}'),
        lambda client: client.put(f'/api/project/manuals/{"0" * 64}', json={'application_ids': []}),
    ], ids=['file', 'delete', 'assign'])
    def test_an_unknown_manual_is_not_found(self, tmp_path, call):
        rig = devices_rig(tmp_path)

        detail = refusal(rig, 404, lambda: call(rig.client))

        assert detail == german('This manual does not exist.')

    def test_a_read_only_project_has_no_manuals(self, tmp_path):
        rig = read_only(tmp_path)

        detail = refusal(rig, 409, lambda: rig.client.get('/api/project/manuals'))

        assert detail == german('This project is read-only.')


class TestProductFilesPage:
    def test_devices_files_and_manuals_form_blocks(self, tmp_path):
        rig = devices_rig(tmp_path)
        upload(rig)
        manual_id = add_manual(rig).json()['manual']['id']
        rig.client.put(f'/api/project/manuals/{manual_id}', json={'application_ids': [APP]})

        body = rig.client.get('/api/project/product-files').json()

        block, = body['products']
        assert (block['application_id'], block['devices'], block['label']) == (APP, 2, 'Switch actuator')
        assert (block['manufacturer'], block['order_number']) == ('MDT technologies', 'AKK-0410.03')
        assert [f['name'] for f in block['files']] == ['mdt.knxprod', 'AKK.pdf']
        assert [f['name'] for f in body['unassigned']['files']] == ['new.knxprod'] and body['editable'] is True

    def test_a_device_without_product_data_is_a_missing_block(self, tmp_path):
        rig = devices_rig(tmp_path, (DEVICE,), files=False)

        block, = rig.client.get('/api/project/product-files').json()['products']

        assert block['missing'] is True and block['label'] == 'Actuator 1.1.4'
        assert (block['application_id'], block['manufacturer'], block['order_number']) == ('', '', '')


class TestProductFilesPageDevices:
    def test_dummies_are_left_out_and_devices_after_a_skipped_one_are_still_read(self, tmp_path):
        rig = devices_rig(tmp_path, (DUMMY, THIRD, DEVICE), rows={
            DUMMY: {'hardware_name': 'Dummy'}, THIRD: {'application': 'M-0099_A-0001-01-0001'}})

        blocks = rig.client.get('/api/project/product-files').json()['products']

        assert [(b['application_id'], b['devices']) for b in blocks] == [(APP, 1), ('', 1)]

    def test_a_product_without_a_text_is_labelled_with_the_device(self, tmp_path):
        rig = devices_rig(tmp_path, (DEVICE,), files=False)
        rig.store.product_data_folder.mkdir(parents=True, exist_ok=True)
        knxprod(rig.store.product_data_folder / 'a.knxprod', hardware=hardware(label='').replace(
            'Switch actuator 4-fold 16A', ''))

        block, = rig.client.get('/api/project/product-files').json()['products']

        assert block['label'] == 'Actuator 1.1.4'

    def test_a_manual_of_a_product_that_left_the_project_names_its_application(self, tmp_path):
        rig = devices_rig(tmp_path, (DEVICE,))
        manual_id = add_manual(rig).json()['manual']['id']
        rig.client.put(f'/api/project/manuals/{manual_id}', json={'application_ids': [APP]})
        (rig.store.product_data_folder / 'mdt.knxprod').unlink()

        manual, = rig.client.get('/api/project/manuals').json()['manuals']

        assert manual['products'] == [APP]

    def test_a_manual_without_a_file_suffix_is_still_a_pdf(self, tmp_path):
        rig = devices_rig(tmp_path)
        manual_id = add_manual(rig, name='manual').json()['manual']['id']

        answer = rig.client.get(f'/api/project/manuals/{manual_id}/file')

        assert answer.headers['content-type'] == 'application/pdf'


class TestSetupState:
    def test_a_project_reports_its_state_digest_and_what_a_new_start_drops(self, tmp_path):
        rig = rig_for(tmp_path, house())

        body = rig.client.get('/api/project/setup').json()

        assert (body['state'], body['step'], body['start_mode']) == ('new', None, None)
        assert body['digest'] == project_digest(rig.store.data)
        assert body['counts'] == {'group_addresses': 2, 'links': 3, 'functions': 1, 'devices': 2}

    def test_missing_collections_count_as_empty(self, tmp_path):
        rig = rig_for(tmp_path, house(function=False))
        for field in ('function_units', 'group_addresses'):
            rig.store.data[field] = None
        for row in rig.store.data['communication_objects'].values():
            row['group_address_links'] = None

        counts = rig.client.get('/api/project/setup').json()['counts']

        assert counts == {'group_addresses': 0, 'links': 0, 'functions': 0, 'devices': 2}

    def test_a_project_without_communication_objects_counts_no_links(self, tmp_path):
        rig = rig_for(tmp_path, house())
        del rig.store.data['communication_objects']

        assert rig.client.get('/api/project/setup').json()['counts']['links'] == 0

    def test_a_read_only_project_is_never_offered_a_setup(self, tmp_path):
        body = read_only(tmp_path).client.get('/api/project/setup').json()

        assert body == {'state': 'done', 'step': None, 'start_mode': None, 'digest': '', 'counts': {}}


class TestSavingSetup:
    def test_a_new_step_is_saved_and_the_state_is_returned(self, tmp_path):
        rig = rig_for(tmp_path)

        answer = rig.client.put('/api/project/setup', json={'state': 'running', 'step': 'adopt'})

        assert answer.status_code == 200
        assert (answer.json()['state'], answer.json()['step']) == ('running', 'adopt')
        assert answer.json()['digest'] == project_digest(rig.store.data)
        assert rig.actions()[-1] == 'edit_setup' and 'adopt' in rig.store.meta['history'][-1]['detail']
        assert not rig.web.edit_lock.locked()

    def test_declining_is_saved(self, tmp_path):
        rig = rig_for(tmp_path)

        body = rig.client.put('/api/project/setup', json={'state': 'declined'}).json()

        assert body['state'] == 'declined'

    def test_a_forbidden_change_is_refused(self, tmp_path):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 422, lambda: rig.client.put('/api/project/setup', json={'state': 'done'}))

        assert translated_text(detail)

    def test_a_read_only_project_refuses_the_setup(self, tmp_path):
        rig = read_only(tmp_path)

        detail = refusal(rig, 409, lambda: rig.client.put('/api/project/setup', json={'state': 'declined'}))

        assert detail == german('This project is read-only.')


def start(rig, mode, *, confirmed=True, digest=None, **options):
    body = {'mode': mode, 'confirmed': confirmed, 'digest': digest or project_digest(rig.store.data)}
    return rig.client.post('/api/project/setup/start-mode', json=body, **options)


class TestStartMode:
    def test_adopt_keeps_every_link_and_needs_no_confirmation(self, tmp_path):
        rig = rig_for(tmp_path)
        links = rig.store.data['group_addresses']

        answer = start(rig, 'adopt', confirmed=False)

        body = answer.json()
        assert answer.status_code == 200 and body['without_product_data'] == []
        assert body['state'] == {'state': 'running', 'step': 'building', 'start_mode': 'adopt'}
        assert rig.store.data['group_addresses'] == links and rig.actions()[-1] == 'setup_start_mode'
        assert 'adopt' in body['messages'][0] and translated_text(body['messages'][0])
        assert not rig.web.edit_lock.locked()

    def test_relink_drops_every_link_and_keeps_the_devices_as_they_are(self, tmp_path):
        rig = devices_rig(tmp_path)

        body = start(rig, 'relink').json()

        assert rig.store.data['group_addresses'] == {} and body['without_product_data'] == []
        assert body['state']['start_mode'] == 'relink'
        assert rig.web.configuration.entries() == {}

    def test_fresh_sets_every_device_to_its_defaults_and_names_the_others(self, tmp_path):
        rig = devices_rig(tmp_path, (DEVICE, OTHER), rows={OTHER: {'application': 'M-0099_A-0001-01-0001'}})
        rig.web.configuration.save(DEVICE, {f'{APP}_R-1': '1'}, rig.web.configuration.describe(DEVICE)['fingerprint'])

        body = start(rig, 'fresh').json()

        assert body['without_product_data'] == ['Actuator 1.1.5']
        assert rig.web.configuration.entries()[DEVICE]['parameters'] == {f'{APP}_R-1': '0'}
        assert rig.store.data['group_addresses'] == {}

    def test_a_device_without_a_name_is_listed_by_its_id(self, tmp_path):
        rig = devices_rig(tmp_path, (DEVICE,), rows={DEVICE: {'name': ''}}, files=False)

        assert start(rig, 'fresh').json()['without_product_data'] == [DEVICE]

    @pytest.mark.parametrize('mode', ['relink', 'fresh'])
    def test_dropping_links_needs_a_confirmation(self, tmp_path, mode):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 422, lambda: start(rig, mode, confirmed=False))

        assert detail == german('A new start deletes every link. Please confirm explicitly.')

    def test_a_refused_setup_change_is_reported_and_saves_nothing(self, tmp_path, monkeypatch):
        def refuse(*args, **kwargs):
            raise EditError(german('Unknown setup step: {step}.', step='x'))
        monkeypatch.setattr(project, 'change_setup', refuse)
        rig = rig_for(tmp_path)

        detail = refusal(rig, 422, lambda: start(rig, 'relink'))

        assert detail == german('Unknown setup step: {step}.', step='x')

    def test_a_stale_digest_is_refused(self, tmp_path):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 409, lambda: start(rig, 'adopt', digest='0' * 64))

        assert detail == german('The project changed. Please reload.')

    @pytest.mark.parametrize(('mode', 'status'), [('relink', 409), ('fresh', 409), ('adopt', 200)])
    def test_open_changes_only_allow_adopting(self, tmp_path, mode, status):
        rig = rig_for(tmp_path)
        rig.web.draft.plans = lambda: [{'id': 'p'}]
        before = rig.saved()

        answer = start(rig, mode)

        assert answer.status_code == status, answer.text
        assert (rig.saved() == before) is (status == 409)
        assert not rig.web.edit_lock.locked()
        if status == 409:
            assert translated_text(answer.json()['detail'])

    @pytest.mark.parametrize('headers', FOREIGN, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_choose_the_start_mode(self, tmp_path, headers):
        rig = rig_for(tmp_path)

        refusal(rig, 403, lambda: start(rig, 'relink', headers=headers))

    @pytest.mark.parametrize('kind', ['commissioning', 'programming'])
    def test_an_unresolved_device_job_refuses_the_start_mode(self, tmp_path, kind):
        rig = rig_for(tmp_path)
        pending(rig, kind)

        refusal(rig, 409, lambda: start(rig, 'relink'))

    def test_a_read_only_project_refuses_the_start_mode(self, tmp_path):
        rig = read_only(tmp_path)

        refusal(rig, 409, lambda: rig.client.post(
            '/api/project/setup/start-mode', json={'mode': 'adopt', 'digest': 'x'}))


class TestReadOnlyProjectViews:
    @pytest.mark.parametrize('url', ['/api/project/product-files', '/api/project/product-data/a.knxprod/file'],
                             ids=['page', 'download'])
    def test_a_project_without_a_file_has_no_product_files(self, tmp_path, url):
        rig = read_only(tmp_path)

        assert translated_text(refusal(rig, 409, lambda: rig.client.get(url)))
