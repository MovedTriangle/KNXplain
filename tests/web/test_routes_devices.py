"""The device routes: configuration, parameters, offline files, bus reads, refresh, drafts and device edits.

The bus is a fake. `read_configuration`, `read_serial_identity` and `inspect_archive` are replaced in the route module,
all other parts are real and work on a project in `tmp_path`.
"""
import asyncio
import io
import json
import time
import zipfile

import pytest
from xknx.exceptions import XKNXException

from configuration.conftest import APP
from configuration.service_fixtures import DELAY, DEVICE, MODE, OTHER, product_xml, snapshot, write_product
from knxplain import i18n
from knxplain.configuration.reader import ConfigurationReadError
from knxplain.i18n import t
from knxplain.web.routes import devices as routes
from web.devices_data import DUMMY, GATEWAY, SERIAL, add_dummy_row, missing_fields, recent, site_of

UNKNOWN = 'f' * 32
FOREIGN = {'origin': 'http://evil.example'}
CROSS = {'sec-fetch-site': 'cross-site'}
BASE = f'/api/devices/{DEVICE}'


@pytest.fixture
def make(tmp_path, monkeypatch):
    opened = []

    def build(**options):
        context = site_of(routes, tmp_path, monkeypatch, **options)
        opened.append(context)
        return context.__enter__()

    yield build
    for context in reversed(opened):
        context.__exit__(None, None, None)


@pytest.fixture
def site(make):
    return make()


class Reader:
    """Stands for `read_configuration`: answers with a snapshot of the product and records what was asked."""

    def __init__(self, site, monkeypatch, *, during=None, fail=None, change=None, **options):
        self.calls = []
        self.during, self.fail, self.change, self.options = during, fail, change, options
        self.site = site
        monkeypatch.setattr(routes, 'read_configuration', self)

    async def __call__(self, management, address, app, checksum):
        self.calls.append((management, address, app.id, checksum, self.site.web.bus_lock.locked()))
        if self.during is not None:
            self.during()
        if self.fail is not None:
            raise self.fail
        options = {'finished': recent(seconds=1), 'mode': 0, 'delay': 9, **self.options}
        shot = snapshot(self.site.product, address=address, **options)
        if self.change is not None:
            self.change(shot)
        return shot


def observation(address, serial=SERIAL):
    return {'address': address, 'complete': True, 'read_only': True, 'written': False, 'serial_number': serial,
            'serial_repeat_hex': serial, 'serial_after_probe_hex': serial, 'count_hex': '0001',
            'mask': '0x0705', 'program': {'manufacturer': 0x83, 'number': 0xB0, 'version': 0x32},
            'serial_address_read': {'request_serial': serial, 'addresses': [address],
                                    'status': 'confirmed_at_expected_address',
                                    'responses': [{'source_address': address, 'serial_number': serial}]}}


class Serial:
    """Stands for `read_serial_identity`."""

    def __init__(self, monkeypatch, *, fail=None, serial=SERIAL, **changes):
        self.calls, self.fail, self.serial, self.changes = [], fail, serial, changes
        monkeypatch.setattr(routes, 'read_serial_identity', self)

    async def __call__(self, management, address, *, expected_mask, expected_program):
        self.calls.append((management, address, expected_mask, expected_program))
        if self.fail is not None:
            raise self.fail
        return {**observation(address, self.serial), **self.changes}


def post_read(site, path=f'{BASE}/configuration/read', **options):
    return site.client.post(path, json={'fingerprint': site.fingerprint()}, **options)


def history(site):
    """The logged snapshots that are not the replaced state of a promoted reading."""
    folder = site.web.configuration.profile_store.log_folder
    return sorted(path for path in folder.glob('*.json') if '-previous-' not in path.name)


def current_reading(site, device_id=DEVICE):
    return site.web.configuration.reading(device_id)['snapshot']


def finish_refresh(site):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        state = site.client.get('/api/refresh').json()
        if state['state'] != 'running':
            return state
        time.sleep(.005)
    raise AssertionError('the refresh did not end')


class TestGuards:
    BUS_ROUTES = ('configuration/download-preflight', 'configuration/read', 'identity/read')

    @pytest.fixture
    def site(self, make):
        return make(readings=(), product=False)  # every guard answers before product data is needed

    def send(self, site, route, headers=None, device=DEVICE):
        if route == 'refresh':
            return site.client.post('/api/refresh', json={'device_ids': [device]}, headers=headers)
        return site.client.post(f'/api/devices/{device}/{route}', json={'fingerprint': 'x'}, headers=headers)

    @pytest.mark.parametrize('route', [*BUS_ROUTES, 'refresh'])
    @pytest.mark.parametrize('headers', (FOREIGN, CROSS), ids=('origin', 'cross-site'))
    def test_a_request_of_another_site_never_reaches_the_bus(self, site, route, headers):
        before = site.files()

        answer = self.send(site, route, headers)

        site.refusal(answer, 403)
        assert site.connects == [] and site.files() == before

    @pytest.mark.parametrize('route', [*BUS_ROUTES, 'refresh'])
    def test_a_pending_job_blocks_every_bus_route(self, site, route, monkeypatch):
        monkeypatch.setattr(site.web.programming, 'pending', lambda: [{'job_id': '1'}])

        answer = self.send(site, route)

        site.refusal(answer, 409)
        assert site.connects == []

    @pytest.mark.parametrize('route', [*BUS_ROUTES, 'refresh'])
    def test_a_read_only_project_is_never_read(self, make, route):
        site = make(read_only=True)

        answer = self.send(site, route)

        site.refusal(answer, 409)
        assert site.connects == []

    @pytest.mark.parametrize('route', [*BUS_ROUTES, 'refresh'])
    def test_a_dummy_device_is_refused_before_the_bus_is_asked(self, make, route):
        site = make(prepare=add_dummy_row)

        answer = self.send(site, route, device=DUMMY)

        site.refusal(answer, 422)
        assert site.connects == []

    @pytest.mark.parametrize('route', [*BUS_ROUTES, 'refresh'])
    def test_without_a_gateway_the_bus_is_not_connected(self, make, route):
        site = make(bus=False)

        answer = self.send(site, route)

        assert site.refusal(answer, 409) == t('The bus is not connected.')

    @pytest.mark.parametrize('route', [*BUS_ROUTES, 'refresh'])
    def test_a_running_dry_run_keeps_the_bus_for_itself(self, site, route, monkeypatch):
        monkeypatch.setattr(site.web.programming, 'batch_running', True)
        reader = Reader(site, monkeypatch)
        before = site.files()

        answer = self.send(site, route)

        site.refusal(answer, 409)
        assert reader.calls == [] and site.files() == before

    @pytest.mark.parametrize('route', [*BUS_ROUTES, 'refresh'])
    def test_a_running_refresh_keeps_the_bus_for_itself(self, site, route):
        site.web.refresh['state'] = 'running'

        answer = self.send(site, route)

        site.refusal(answer, 409)


class TestDescribe:
    def test_the_configuration_names_the_age_of_the_reading(self, site):
        answer = site.client.get(f'{BASE}/configuration').json()

        assert answer['device'] == DEVICE and answer['reading_age']['state'] == 'fresh'
        assert answer['fingerprint'] == site.fingerprint()

    @pytest.mark.parametrize('device, status', [(UNKNOWN, 404), (DUMMY, 422)])
    def test_a_device_that_cannot_be_described_is_refused(self, make, device, status):
        site = make(prepare=add_dummy_row)

        answer = site.client.get(f'/api/devices/{device}/configuration')

        site.refusal(answer, status)

    def test_a_running_job_blocks_the_description(self, site, monkeypatch):
        monkeypatch.setattr(site.web.programming, 'busy', True)

        answer = site.client.get(f'{BASE}/configuration')

        site.refusal(answer, 409)

    def test_the_preview_shows_the_proposed_values_and_saves_nothing(self, site):
        before = site.files()
        body = {'fingerprint': site.fingerprint(), 'parameters': {DELAY: '7'}}

        answer = site.client.post(f'{BASE}/configuration/preview', json=body)

        assert answer.status_code == 200
        assert [edit['id'] for edit in answer.json()['plan']['edits']] == [DELAY]
        assert site.files() == before

    def test_a_preview_on_an_old_fingerprint_is_refused(self, site):
        answer = site.client.post(f'{BASE}/configuration/preview',
                                  json={'fingerprint': 'old', 'parameters': {DELAY: '7'}})

        site.refusal(answer, 422)

    def test_the_download_options_reach_the_preview(self, site, monkeypatch):
        seen = []
        monkeypatch.setattr(site.web.configuration, 'describe', lambda *args: seen.append(args) or {})

        site.client.post(f'{BASE}/configuration/preview',
                         json={'fingerprint': 'f', 'parameters': {DELAY: '7'}, 'download_options': {'a': '1'}})

        assert seen == [(DEVICE, {DELAY: '7'}, 'f', {'a': '1'})]


class TestParameterQueries:
    @pytest.mark.parametrize('query, found', [('q=Mode', [MODE]), ('q=Delay', [DELAY]), ('q=nothing', [])])
    def test_the_search_uses_the_query(self, site, query, found):
        answer = site.client.get(f'{BASE}/parameters/search?{query}').json()

        assert [hit['id'] for hit in answer['hits']] == found

    def test_the_search_forwards_every_filter_and_has_defaults(self, site, monkeypatch):
        seen = []
        monkeypatch.setattr(routes, 'device_parameter_search', lambda *args: seen.append(args[1:]) or {})

        site.client.get(f'{BASE}/parameters/search')
        site.client.get(f'{BASE}/parameters/search?q=x&changed=true&relevant=false&group=a&group=b')

        assert seen == [(DEVICE, '', False, True, []), (DEVICE, 'x', True, False, ['a', 'b'])]

    @pytest.mark.parametrize('path, function', [('intents', 'device_intent_options'),
                                                ('objects', 'device_channel_objects')])
    def test_a_channel_is_given_as_repeated_path_parts(self, site, monkeypatch, path, function):
        seen = []
        monkeypatch.setattr(routes, function, lambda *args: seen.append(args) or {'ok': path})

        answer = site.client.get(f'{BASE}/parameters/{path}?channel=a&channel=b')

        assert answer.json() == {'ok': path}
        assert seen == [(site.web.configuration, DEVICE, ['a', 'b'])]

    def test_an_intent_proposal_forwards_the_request(self, site, monkeypatch):
        seen = []
        monkeypatch.setattr(routes, 'device_intent', lambda *args: seen.append(args) or {'set': 1})

        answer = site.client.post(f'{BASE}/parameters/intent',
                                  json={'channel': ['c'], 'parameter_id': 'p', 'value': '1'})

        assert answer.json() == {'set': 1}
        assert seen == [(site.web.configuration, DEVICE, ['c'], 'p', '1')]

    @pytest.mark.parametrize('extra, delays', [({}, False), ({'include_delays': True}, True)])
    def test_a_copy_proposal_forwards_the_request(self, site, monkeypatch, extra, delays):
        seen = []
        monkeypatch.setattr(routes, 'device_channel_copy', lambda *args: seen.append(args) or {'copy': 1})

        answer = site.client.post(f'{BASE}/parameters/copy', json={'source': ['a'], 'targets': [['b']], **extra})

        assert answer.json() == {'copy': 1}
        assert seen == [(site.web.configuration, DEVICE, ['a'], [['b']], delays)]

    def test_a_proposal_for_an_unknown_device_is_refused(self, site):
        answer = site.client.post(f'/api/devices/{UNKNOWN}/parameters/intent',
                                  json={'channel': ['c'], 'parameter_id': 'p', 'value': '1'})

        site.refusal(answer, 404)


GERMAN = (f'<Languages><Language Identifier="de-DE"><TranslationUnit RefId="{APP}">'
          f'<TranslationElement RefId="{MODE}"><Translation AttributeName="Text" Text="Betriebsart"/>'
          '</TranslationElement></TranslationUnit></Language></Languages>')


class TestParameterHelp:
    def manual(self, site, pages, applications=(APP,), digit='1'):
        folder = site.store.manuals_folder
        folder.mkdir(exist_ok=True)
        entry = {'sha256': digit * 64, 'name': f'manual {digit}', 'pages': pages,
                 'application_ids': list(applications)}
        (folder / f'{digit * 64}.json').write_text(json.dumps(entry))

    def help(self, site, parameter=MODE, device=DEVICE):
        return site.client.get(f'/api/devices/{device}/parameters/help', params={'id': parameter})

    def test_the_passages_of_the_assigned_manual_name_it(self, site):
        self.manual(site, ['nothing', 'The Mode selects the behaviour.'])
        self.manual(site, ['The Mode of another product.'], applications=('other',), digit='2')

        answer = self.help(site).json()

        assert (answer['text'], answer['text_de'], answer['info_texts'], answer['manuals']) == ('Mode', None, [], 1)
        assert [(p['manual_id'], p['manual'], p['page']) for p in answer['passages']] == [('1' * 64, 'manual 1', 2)]
        assert 'Mode selects' in answer['passages'][0]['text']

    def test_a_german_manual_is_searched_with_the_german_text(self, site):
        write_product(site.store.product_data_folder,
                      xml=product_xml().replace('</Manufacturer>', f'{GERMAN}</Manufacturer>'))
        self.manual(site, ['Die Betriebsart legt das Verhalten fest.'])

        answer = self.help(site).json()

        assert answer['text_de'] == 'Betriebsart'
        assert [p['page'] for p in answer['passages']] == [1]

    def test_the_info_texts_of_the_parameter_are_returned(self, site, monkeypatch):
        seen = []
        monkeypatch.setattr(routes, 'info_texts', lambda app, key: seen.append((app.id, key)) or ['hint'])

        assert self.help(site).json()['info_texts'] == ['hint']
        assert seen == [(APP, MODE)]

    def test_a_read_only_project_has_no_manuals(self, make):
        site = make(read_only=True)
        self.manual(site, ['The Mode selects the behaviour.'])

        answer = self.help(site).json()

        assert (answer['manuals'], answer['passages'], answer['text']) == (0, [], 'Mode')

    def test_an_unknown_parameter_is_refused(self, site):
        answer = self.help(site, parameter='nothing')

        assert site.refusal(answer, 422) == t('This device has no such parameter.')


class TestOfflineFiles:
    def body(self, site):
        return {'fingerprint': site.fingerprint(), 'parameters': {DELAY: '7'}}

    def test_the_image_is_an_attachment_as_readable_json(self, site):
        answer = site.client.post(f'{BASE}/configuration/offline-image', json=self.body(site))

        assert answer.headers['content-type'] == 'application/json'
        assert answer.headers['content-disposition'] == (
            f'attachment; filename="knxplain-{DEVICE}-offline-kandidat.json"')
        assert answer.text.startswith('{\n  "format": "knxplain-offline-image-candidate"')
        assert answer.text.endswith('}\n') and answer.json()['address'] == '1.1.4'

    def test_the_archive_is_a_zip_attachment(self, site):
        answer = site.client.post(f'{BASE}/configuration/offline-archive', json=self.body(site))

        assert answer.headers['content-type'] == 'application/zip'
        assert answer.headers['content-disposition'] == (
            f'attachment; filename="knxplain-{DEVICE}-offline-kandidat.zip"')
        assert zipfile.ZipFile(io.BytesIO(answer.content)).namelist()

    @pytest.mark.parametrize('path', ('offline-image', 'offline-archive'))
    def test_the_values_fingerprint_and_options_reach_the_builder_under_the_edit_lock(self, site, monkeypatch, path):
        seen = []
        method = path.replace('-', '_')
        answer_of = {'offline_image': {'a': 'ü'}, 'offline_archive': b'zip'}[method]
        monkeypatch.setattr(site.web.configuration, method,
                            lambda *args: seen.append((args, site.web.edit_lock.locked())) or answer_of)

        answer = site.client.post(f'{BASE}/configuration/{path}', json={
            'fingerprint': 'f', 'parameters': {DELAY: '7'}, 'download_options': {'o': '1'}})

        assert seen == [((DEVICE, {DELAY: '7'}, 'f', {'o': '1'}), True)]
        assert answer.content in ('{\n  "a": "ü"\n}\n'.encode(), b'zip')

    @pytest.mark.parametrize('path', ('offline-image', 'offline-archive'))
    def test_a_refused_build_leaves_the_lock_free(self, site, path):
        answer = site.client.post(f'{BASE}/configuration/{path}', json={'fingerprint': 'old', 'parameters': {}})

        site.refusal(answer, 422)


class Inspect:
    """Stands for `inspect_archive`."""

    def __init__(self, monkeypatch, *, fail=None, during=None):
        self.calls, self.fail, self.during = [], fail, during
        monkeypatch.setattr(routes, 'inspect_archive', self)

    async def __call__(self, raw, management, **options):
        self.calls.append((raw, management, options))
        if self.fail is not None:
            raise self.fail
        if self.during is not None:
            self.during()
        return {'complete': True, 'path_capacity': {'octets': 15}}


class TestPreflight:
    def post(self, site, fingerprint=None):
        return site.client.post(f'{BASE}/configuration/download-preflight',
                                json={'fingerprint': fingerprint or site.fingerprint()})

    def test_the_archive_is_inspected_and_the_path_is_kept_as_evidence(self, site, monkeypatch):
        inspect = Inspect(monkeypatch)
        before = site.files()

        answer = self.post(site)

        assert answer.json() == {'complete': True, 'path_capacity': {'octets': 15}}
        assert site.web.programming.observed_paths == {DEVICE: {'octets': 15}}
        (raw, management, options), = inspect.calls
        assert zipfile.ZipFile(io.BytesIO(raw)).namelist()
        assert management is site.bus.management
        assert options['bus_lock'] is site.web.bus_lock and options['address'] == '1.1.4'
        assert options['tunnel_address']() == '1.1.255'
        assert [options[name] for name in ('local_management_factory', 'gateway_endpoint', 'connection_epoch',
                                           'description_reader')] == [None] * 4
        assert site.files() == before

    def test_a_tunnel_with_local_management_gets_the_gateway_facts(self, site, monkeypatch):
        inspect = Inspect(monkeypatch)
        asked = []

        async def describe(host, port, *, timeout):
            asked.append((host, port, timeout))
            return {'ok': True}

        monkeypatch.setattr(routes, 'read_gateway_description', describe)
        site.bus.local_management = 'factory'

        self.post(site)

        options = inspect.calls[0][2]
        assert options['local_management_factory'] == 'factory'
        assert options['gateway_endpoint'] == site.bus.gateway_endpoint
        assert options['connection_epoch']() == 'epoch-1'
        assert asyncio.run(options['description_reader'](2.5)) == {'ok': True}
        assert asked == [(GATEWAY, 3671, 2.5)]

    def test_a_refused_inspection_is_a_refusal_and_keeps_no_path(self, site, monkeypatch):
        Inspect(monkeypatch, fail=ValueError('technical'))

        answer = self.post(site)

        assert answer.status_code == 422 and answer.json() == {'detail': 'technical'}
        assert site.web.programming.observed_paths == {} and not site.web.edit_lock.locked()

    def test_an_old_fingerprint_stops_before_the_inspection(self, site, monkeypatch):
        inspect = Inspect(monkeypatch)

        answer = self.post(site, 'old')

        site.refusal(answer, 422)
        assert inspect.calls == []

    def test_a_change_during_the_inspection_keeps_no_path(self, site, monkeypatch):
        def change():
            write_product(site.store.product_data_folder, xml=product_xml(extra=' '))

        Inspect(monkeypatch, during=change)

        answer = self.post(site)

        site.refusal(answer, 422)
        assert site.web.programming.observed_paths == {}


class TestRead:
    def test_a_reading_is_stored_and_described(self, site, monkeypatch):
        reader = Reader(site, monkeypatch, delay=11)
        Serial(monkeypatch)
        fingerprint = site.fingerprint()

        answer = post_read(site).json()

        assert (answer['saved'], answer['written'], answer['dropped_plans']) == (True, False, [])
        assert answer['configuration']['device'] == DEVICE
        assert answer['snapshot'] == history(site)[0].name
        assert current_reading(site)['segments'][0]['data_hex'][:4] == '000b'
        (management, address, application, checksum, locked), = reader.calls
        assert (management, address, application, locked) == (site.bus.management, '1.1.4', APP, True)
        assert checksum == current_reading(site)['source_sha256']
        assert fingerprint != site.fingerprint() and not site.web.bus_lock.locked()

    def test_the_serial_number_is_read_once_and_saved(self, site, monkeypatch):
        Reader(site, monkeypatch)
        serial = Serial(monkeypatch)

        answer = post_read(site).json()

        assert serial.calls == [(site.bus.management, '1.1.4', 0x0705,
                                 {'manufacturer': 0x83, 'number': 176, 'version': 50})]
        assert site.device()['knx_serial_number'] == SERIAL
        assert t('Serial number {serial} read and saved in the project.', serial=SERIAL.upper()) in (
            answer['object_changes'])

    def test_a_known_serial_number_is_not_read_again(self, make, monkeypatch):
        site = make(prepare=lambda raw: raw['devices'][DEVICE].update(knx_serial_number=SERIAL))
        Reader(site, monkeypatch)
        serial = Serial(monkeypatch)

        answer = post_read(site)

        assert answer.status_code == 200 and serial.calls == []

    @pytest.mark.parametrize('error', (ValueError('v'), XKNXException('x'), TimeoutError('t')),
                             ids=('value', 'xknx', 'timeout'))
    def test_a_failed_serial_read_never_stops_the_reading(self, site, monkeypatch, error):
        Reader(site, monkeypatch)
        Serial(monkeypatch, fail=error)

        answer = post_read(site).json()

        assert answer['saved']
        assert t('Serial number not read: {error}', error=error) in answer['object_changes']
        assert 'knx_serial_number' not in site.device()

    def test_an_unproven_serial_number_is_reported_and_not_saved(self, site, monkeypatch):
        Reader(site, monkeypatch)
        Serial(monkeypatch, complete=False)

        answer = post_read(site).json()

        error = t('The serial number is not proven by a stable read recording.')
        assert t('The serial number was read but not taken over. {error}', error=error) in answer['object_changes']
        assert 'knx_serial_number' not in site.device()

    def test_a_serial_that_cannot_be_saved_is_reported(self, site, monkeypatch):
        Reader(site, monkeypatch)
        Serial(monkeypatch)
        original = site.web.change

        def change(action, *args):
            if action == 'read_serial_identity':
                raise routes.HTTPException(status_code=409, detail='job')
            return original(action, *args)

        monkeypatch.setattr(site.web, 'change', change)

        answer = post_read(site).json()

        assert t('The serial number was read but not taken over. {error}', error='job') in answer['object_changes']

    def test_the_objects_follow_the_device(self, make, monkeypatch):
        site = make()
        Reader(site, monkeypatch, links=[[1, '1/1/1'], [1, '2/2/2']])
        Serial(monkeypatch)

        answer = post_read(site).json()

        object_1 = site.store.data['communication_objects'][f'{DEVICE}/O-1_R-1']
        assert object_1['group_address_links'] == ['1/1/1', '2/2/2']
        assert answer['object_changes']
        assert 'derive_objects' in [entry['action'] for entry in site.store.meta['history']]

    def test_a_job_that_blocks_the_change_is_a_note(self, site, monkeypatch):
        Reader(site, monkeypatch, links=[[1, '2/2/2']])
        Serial(monkeypatch)
        original = site.web.change

        def change(action, *args):
            if action == 'derive_objects':
                raise routes.HTTPException(status_code=409, detail='job')
            return original(action, *args)

        monkeypatch.setattr(site.web, 'change', change)

        answer = post_read(site).json()

        assert t('The objects of the device could not be adjusted: {error}', error='job') in answer['object_changes']

    @pytest.mark.parametrize('error', (ValueError('bad'), KeyError('gone')), ids=('value', 'key'))
    def test_objects_that_cannot_be_derived_are_a_note(self, site, monkeypatch, error):
        Reader(site, monkeypatch)
        Serial(monkeypatch)

        def fail(*args):
            raise error

        monkeypatch.setattr(routes, 'reconcile_project_with_reading', fail)

        answer = post_read(site).json()

        note = t('The objects of the device could not be derived from the parameters: {error}', error=error)
        assert answer['saved'] and note in answer['object_changes']

    def test_nothing_to_adjust_saves_no_project_change(self, site, monkeypatch):
        Reader(site, monkeypatch)
        Serial(monkeypatch, fail=ValueError('none'))
        monkeypatch.setattr(routes, 'reconcile_project_with_reading', lambda raw, *args: (raw, []))
        before = site.store.path.read_bytes()

        post_read(site)

        assert site.store.path.read_bytes() == before

    def test_a_draft_that_arrived_in_the_device_ends(self, site, monkeypatch):
        site.web.configuration.save(DEVICE, {DELAY: '11'}, site.fingerprint())
        Reader(site, monkeypatch, mode=1, delay=11)
        Serial(monkeypatch)

        answer = post_read(site).json()

        assert [o['kind'] for o in answer['draft_outcomes']] == ['fulfilled']
        assert answer['draft_outcomes'][0]['text'] in answer['object_changes']
        assert site.web.configuration.entries() == {}

    def test_old_notes_and_dropped_plans_are_not_reported_again(self, site, monkeypatch):
        Reader(site, monkeypatch)
        Serial(monkeypatch, fail=ValueError('none'))
        site.web.dropped_plans.append('old-plan')
        site.web.draft.notes.append('old note')
        site.web.configuration._note('dropped', 'old outcome')

        answer = post_read(site).json()

        assert answer['dropped_plans'] == [] and answer['draft_outcomes'] == []
        assert not {'old note', 'old outcome'} & set(answer['object_changes'])

    def test_dropped_plans_are_reported_once_and_notes_of_the_links_too(self, site, monkeypatch):
        Reader(site, monkeypatch)
        Serial(monkeypatch, fail=ValueError('none'))
        monkeypatch.setattr(site.web.configuration, 'rebase', lambda: ['a', 'b'])

        def rebase(model):
            site.web.draft.notes.append('link note')
            return ['b', 'c']

        monkeypatch.setattr(site.web.draft, 'rebase', rebase)

        answer = post_read(site).json()

        assert sorted(answer['dropped_plans']) == ['a', 'b', 'c']
        assert answer['object_changes'][-1] == 'link note'

    @pytest.mark.parametrize('error', (ValueError('bad'), XKNXException('lost')), ids=('value', 'xknx'))
    def test_a_failed_read_keeps_the_previous_reading(self, site, monkeypatch, error):
        Reader(site, monkeypatch, fail=error)
        Serial(monkeypatch)
        before = site.files()

        answer = post_read(site)

        assert site.refusal(answer, 422) == t('Reading failed; the previous reading stays. {error}', error=error)
        assert site.files() == before and not site.web.bus_lock.locked()

    def test_a_partial_reading_goes_into_the_history_only(self, site, monkeypatch):
        partial = snapshot(site.product, delay=77)
        Reader(site, monkeypatch, fail=ConfigurationReadError(t('Reading aborted.'), partial))
        Serial(monkeypatch)
        before = current_reading(site)

        answer = post_read(site)

        site.refusal(answer, 422)
        assert json.loads(history(site)[0].read_text())['snapshot'] == partial
        assert current_reading(site) == before

    def test_an_old_fingerprint_never_reaches_the_device(self, site, monkeypatch):
        reader = Reader(site, monkeypatch)

        answer = site.client.post(f'{BASE}/configuration/read', json={'fingerprint': 'old'})

        site.refusal(answer, 422)
        assert reader.calls == [] and not site.web.bus_lock.locked()

    def test_a_change_during_the_read_keeps_the_snapshot_in_the_history_only(self, site, monkeypatch):
        def change():
            write_product(site.store.product_data_folder, xml=product_xml(extra=' '))

        Reader(site, monkeypatch, during=change)
        Serial(monkeypatch)
        before = current_reading(site)

        answer = post_read(site)

        assert site.refusal(answer, 409) == t(
            'Project, product file or reading changed during the read. The new snapshot is only in the history; '
            'please reload.')
        assert len(history(site)) == 1 and current_reading(site) == before

    def test_a_snapshot_that_cannot_be_taken_over_goes_into_the_history(self, site, monkeypatch):
        Reader(site, monkeypatch, change=lambda shot: shot['segments'][0].update(sha256='0' * 64))
        Serial(monkeypatch)
        before = current_reading(site)

        answer = post_read(site)

        site.refusal(answer, 422)
        assert len(history(site)) == 1 and current_reading(site) == before


class TestReadOfAReaddressedDevice:
    """A pending address change: the device must answer with the stored serial number before and after the read."""

    def pending(self, make, monkeypatch, serial_on_device=SERIAL, **observed):
        identity = observation('1.1.4')
        site = make(prepare=lambda raw: raw['devices'][DEVICE].update(knx_serial_number=SERIAL,
                                                                      knx_identity=identity))
        site.web.configuration._set({DEVICE: {'readdress_pending': True, 'parameters': {}, 'fingerprint': 'f'}})
        reader = Reader(site, monkeypatch)
        serial = Serial(monkeypatch, serial=serial_on_device, **observed)
        return site, reader, serial

    def test_the_identity_is_checked_before_and_after_the_read(self, make, monkeypatch):
        site, reader, serial = self.pending(make, monkeypatch)

        answer = post_read(site)

        assert answer.status_code == 200, answer.text
        assert serial.calls == [(site.bus.management, '1.1.4', 0x0705,
                                 {'manufacturer': 0x83, 'number': 0xB0, 'version': 0x32})] * 2
        assert len(reader.calls) == 1

    @pytest.mark.parametrize('serial, observed', [
        ('008300999999', {}),
        (SERIAL, {'serial_address_read': {'status': 'no_response'}}),
    ], ids=('other-serial', 'unconfirmed-address'))
    def test_another_device_is_not_read(self, make, monkeypatch, serial, observed):
        site, reader, _ = self.pending(make, monkeypatch, serial, **observed)
        before = current_reading(site)

        answer = post_read(site)

        site.refusal(answer, 422)
        assert reader.calls == [] and current_reading(site) == before

    def test_a_device_that_changes_during_the_read_goes_into_the_history(self, make, monkeypatch):
        site, reader, serial = self.pending(make, monkeypatch)
        reader.during = lambda: setattr(serial, 'serial', '008300999999')
        before = current_reading(site)

        answer = post_read(site)

        site.refusal(answer, 422)
        assert len(history(site)) == 1 and current_reading(site) == before


class TestIdentity:
    def test_the_serial_number_is_stored_in_the_project(self, site, monkeypatch):
        serial = Serial(monkeypatch)

        answer = post_read(site, f'{BASE}/identity/read').json()

        assert (answer['serial_number'], answer['address_status'], answer['written']) == (
            SERIAL, 'confirmed_at_expected_address', False)
        assert answer['messages'] == [t('Serial number {serial} read.', serial=SERIAL.upper())]
        assert serial.calls == [(site.bus.management, '1.1.4', 0x0705,
                                 {'manufacturer': 0x83, 'number': 176, 'version': 50})]
        assert site.device()['knx_serial_number'] == SERIAL
        assert not site.web.edit_lock.locked() and not site.web.bus_lock.locked()

    @pytest.mark.parametrize('error', (ValueError('v'), XKNXException('x'), TimeoutError('t')),
                             ids=('value', 'xknx', 'timeout'))
    def test_a_failed_read_leaves_the_project(self, site, monkeypatch, error):
        Serial(monkeypatch, fail=error)
        before = site.files()

        answer = post_read(site, f'{BASE}/identity/read')

        assert site.refusal(answer, 422) == t(
            'Reading the serial number failed. The project stays unchanged. {error}', error=error)
        assert site.files() == before and not site.web.bus_lock.locked()

    def test_an_unproven_serial_number_is_not_taken_over(self, site, monkeypatch):
        Serial(monkeypatch, complete=False)
        before = site.files()

        answer = post_read(site, f'{BASE}/identity/read')

        site.refusal(answer, 409)
        assert site.files() == before

    def test_an_old_fingerprint_never_reaches_the_device(self, site, monkeypatch):
        serial = Serial(monkeypatch)

        answer = site.client.post(f'{BASE}/identity/read', json={'fingerprint': 'old'})

        site.refusal(answer, 422)
        assert serial.calls == []


class TestRefresh:
    def start(self, site, **body):
        return site.client.post('/api/refresh', json=body)

    def test_an_idle_refresh_tells_the_bus_state(self, site):
        state = site.client.get('/api/refresh').json()

        assert (state['state'], state['results'], state['bus_available'], state['bus_connected']) == (
            'idle', [], True, False)

    def test_all_real_devices_are_read_one_after_the_other(self, make, monkeypatch):
        site = make(prepare=add_dummy_row)
        reader = Reader(site, monkeypatch)
        Serial(monkeypatch, fail=ValueError('none'))

        answer = self.start(site)
        state = finish_refresh(site)

        assert answer.status_code == 202 and answer.json()['state'] == 'running'
        assert (answer.json()['total'], answer.json()['done']) == (2, 0)
        assert answer.json()['bus_connected'] and answer.json()['started']
        assert (state['state'], state['done'], state['total'], state['current']) == ('finished', 2, 2, None)
        assert state['finished'] >= state['started']
        assert [(row['device_id'], row['name'], row['status']) for row in state['results']] == [
            (DEVICE, 'Actuator 1.1.4', 'read'), (OTHER, 'Actuator 1.1.5', 'read')]
        assert state['results'][0]['detail'] == 'Read. 2 parameters decoded.'
        assert [call[1] for call in reader.calls] == ['1.1.4', '1.1.5']
        assert not site.web.refresh_tasks

    def test_only_the_chosen_devices_are_read(self, site, monkeypatch):
        reader = Reader(site, monkeypatch)
        Serial(monkeypatch, fail=ValueError('none'))

        self.start(site, device_ids=[OTHER])
        state = finish_refresh(site)

        assert [row['device_id'] for row in state['results']] == [OTHER] and len(reader.calls) == 1

    def test_one_decoded_parameter_is_named_in_the_singular(self, site, monkeypatch):
        Reader(site, monkeypatch)
        Serial(monkeypatch, fail=ValueError('none'))
        original = site.web.configuration.describe

        def describe(*args):
            described = original(*args)
            return {**described, 'reading': {**described['reading'], 'decoded_count': 1}}

        monkeypatch.setattr(site.web.configuration, 'describe', describe)

        self.start(site, device_ids=[DEVICE])
        state = finish_refresh(site)

        assert state['results'][0]['detail'] == 'Read. 1 parameter decoded.'

    def test_a_device_without_read_support_is_skipped(self, site, monkeypatch):
        reader = Reader(site, monkeypatch)
        monkeypatch.setattr(site.web.configuration, 'describe',
                            lambda *args: {'read_support': {'supported': False, 'reason': 'no ranges'}})

        self.start(site)
        state = finish_refresh(site)

        assert [(row['status'], row['detail']) for row in state['results']] == [('skipped', 'no ranges')] * 2
        assert reader.calls == []

    @pytest.mark.parametrize('error, detail', [
        (ValueError('bad'), 'bad'), (KeyError('gone'), 'gone'), (OSError(5, 'disk'), '5'),
        (TimeoutError(), ''), (XKNXException('lost'), 'lost'),
    ], ids=('value', 'key', 'os', 'timeout', 'xknx'))
    def test_a_device_that_cannot_be_described_never_stops_the_others(self, site, monkeypatch, error, detail):
        def describe(device_id):
            raise error

        monkeypatch.setattr(site.web.configuration, 'describe', describe)

        self.start(site)
        state = finish_refresh(site)

        assert [(row['status'], row['detail']) for row in state['results']] == [('skipped', detail)] * 2
        assert state['done'] == 2

    def test_a_failed_read_is_reported_with_its_text(self, site, monkeypatch):
        error = ValueError('bad')
        Reader(site, monkeypatch, fail=error)

        self.start(site, device_ids=[DEVICE])
        state = finish_refresh(site)

        assert state['results'][0]['status'] == 'failed'
        assert state['results'][0]['detail'] == str(
            t('Reading failed; the previous reading stays. {error}', error=error))

    def test_a_device_that_left_the_project_is_named_by_its_id(self, site, monkeypatch):
        monkeypatch.setattr(site.web.ctx.model, 'has_device', lambda device_id: False)
        monkeypatch.setattr(site.web.configuration, 'describe',
                            lambda *args: {'read_support': {'supported': False, 'reason': 'r'}})

        self.start(site, device_ids=[DEVICE])
        state = finish_refresh(site)

        assert state['results'][0]['name'] == DEVICE

    def test_a_crash_still_ends_the_refresh(self, site, monkeypatch):
        def describe(*args):
            raise RuntimeError('crash')

        monkeypatch.setattr(site.web.configuration, 'describe', describe)

        self.start(site)
        state = finish_refresh(site)

        assert (state['state'], state['current'], state['done']) == ('finished', None, 0)
        assert state['finished']

    @pytest.mark.parametrize('chosen, message', [
        (['unknown'], 'Unknown device id.'), ([DEVICE, 'unknown'], 'Unknown device id.'),
        ([], 'No devices are chosen.'),
    ], ids=('unknown', 'partly', 'none'))
    def test_a_bad_choice_starts_nothing(self, site, chosen, message):
        answer = self.start(site, device_ids=chosen)

        assert site.refusal(answer, 422) == t(message)
        assert site.web.refresh['state'] == 'idle'


class TestReadingDownload:
    def test_the_stored_reading_is_an_attachment(self, site):
        answer = site.client.get(f'{BASE}/configuration/reading')

        assert answer.headers['content-type'] == 'application/json'
        assert answer.headers['content-disposition'] == f'attachment; filename="knxplain-{DEVICE}-auslesung.json"'
        assert answer.content == site.web.configuration.reading_bytes(DEVICE)

    @pytest.mark.parametrize('device', (UNKNOWN, OTHER), ids=('unknown', 'never-read'))
    def test_without_a_reading_there_is_nothing_to_download(self, site, device):
        answer = site.client.get(f'/api/devices/{device}/configuration/reading')

        site.refusal(answer, 404)


class TestConfigurationDraft:
    def save(self, site, headers=None, **body):
        body = {'fingerprint': site.fingerprint(), 'parameters': {DELAY: '7'}, **body}
        return site.client.put(f'{BASE}/configuration', json=body, headers=headers)

    def test_a_draft_is_saved_listed_and_discarded(self, site):
        assert self.save(site).status_code == 200

        assert site.web.configuration.entries()[DEVICE]['parameters'] == {DELAY: '7'}
        assert [row['device'] for row in site.client.get('/api/configuration-draft').json()] == [DEVICE]
        summary = site.client.get('/api/configuration-draft/summary').json()
        assert [(row['device'], row['edits']) for row in summary] == [(DEVICE, 1)]
        assert site.client.delete(f'/api/configuration-draft/{DEVICE}').status_code == 204
        assert site.web.configuration.entries() == {}

    def test_all_drafts_are_discarded(self, site):
        self.save(site)

        answer = site.client.delete('/api/configuration-draft')

        assert answer.status_code == 204 and site.web.configuration.entries() == {}

    def test_discarding_one_draft_keeps_the_others(self, site):
        site.web.configuration._set({DEVICE: {'parameters': {}}, OTHER: {'parameters': {}}})

        site.client.delete(f'/api/configuration-draft/{OTHER}')

        assert list(site.web.configuration.entries()) == [DEVICE]

    def test_the_download_options_are_saved(self, site, monkeypatch):
        seen = []
        monkeypatch.setattr(site.web.configuration, 'save',
                            lambda *args: seen.append((args, site.web.edit_lock.locked())) or {})

        self.save(site, fingerprint='f', download_options={'o': '1'})

        assert seen == [((DEVICE, {DELAY: '7'}, 'f', {'o': '1'}), True)]

    @pytest.mark.parametrize('headers', (FOREIGN, CROSS), ids=('origin', 'cross-site'))
    @pytest.mark.parametrize('method, path', [
        ('put', f'{BASE}/configuration'), ('delete', f'/api/configuration-draft/{DEVICE}'),
        ('delete', '/api/configuration-draft'),
    ])
    def test_another_site_changes_no_draft(self, site, method, path, headers):
        self.save(site)
        before = site.files()
        body = {'json': {'fingerprint': site.fingerprint(), 'parameters': {}}} if method == 'put' else {}

        answer = site.client.request(method, path, headers=headers, **body)

        site.refusal(answer, 403)
        assert site.files() == before

    @pytest.mark.parametrize('method, path', [
        ('put', f'{BASE}/configuration'), ('delete', f'/api/configuration-draft/{DEVICE}'),
        ('delete', '/api/configuration-draft'),
    ])
    def test_a_job_that_starts_while_waiting_for_the_lock_still_blocks(self, site, monkeypatch, method, path):
        self.save(site)
        before = site.files()
        answers = iter(([], [{'job_id': '1'}]))
        monkeypatch.setattr(site.web.programming, 'pending', lambda: next(answers))
        body = {'json': {'fingerprint': site.fingerprint(), 'parameters': {}}} if method == 'put' else {}

        answer = site.client.request(method, path, **body)

        site.refusal(answer, 409)
        assert site.files() == before

    def test_the_overall_draft_is_a_review_document_only(self, site):
        self.save(site)

        answer = site.client.get('/api/draft/download-plan').json()

        assert (answer['download_ready'], answer['written'], answer['basis']) == (
            False, False, 'project_and_manufacturer_defaults')
        assert [row['device'] for row in answer['configurations']] == [DEVICE]
        assert answer['links'] == [] and len(answer['blockers']) == 2

    def test_the_link_plans_are_part_of_the_overall_draft(self, site, monkeypatch):
        monkeypatch.setattr(site.web.draft, 'plans', lambda: [{'id': 'p'}])

        assert site.client.get('/api/draft/download-plan').json()['links'] == [{'id': 'p'}]


class TestDeviceViews:
    def test_every_device_has_its_reading_age_and_product_state(self, make):
        site = make(reading={'finished': recent(hours=30)})

        rows = site.client.get('/api/devices').json()

        assert [(row['id'], row['reading'], row['product_data']['state']) for row in rows] == [
            (DEVICE, 'stale', 'exact'), (OTHER, 'missing', 'exact')]

    def test_a_detail_carries_objects_product_data_and_fixed_flags(self, site, monkeypatch):
        monkeypatch.setattr(site.web.configuration, 'fixed_flags', lambda address: {'write', 'read'})

        answer = site.client.get(BASE).json()

        assert answer['id'] == DEVICE and answer['fixed_flags'] == ['read', 'write']
        assert answer['product_data']['state'] == 'exact'
        assert [o['number'] for o in answer['objects']] == [1, 2]

    def test_object_texts_take_the_text_parameter(self, make, monkeypatch):
        site = make(prepare=lambda raw: raw['communication_objects'][f'{DEVICE}/O-1_R-1'].update(text='In {{0:x}}'))
        monkeypatch.setattr(routes, 'object_text_values',
                            lambda configuration, model, address: {f'{address}/O-1_R-1': 'Hall'})

        assert site.client.get(BASE).json()['objects'][0]['text'] == 'In Hall'

    def test_an_unknown_device_is_not_found(self, site):
        answer = site.client.get(f'/api/devices/{UNKNOWN}')

        site.refusal(answer, 404)


MASTER = (('knx_master.xml', '<KNX><MasterData><Manufacturers><Manufacturer Id="M-0083" Name="MDT"/>'
           '</Manufacturers></MasterData></KNX>'),)


def taken_over(raw):
    raw['devices'][DEVICE].update(product_source='device', adopted_from_device={
        'application_number': 176, 'application_version': 50, 'mask': '0x0705', 'order_info': ''})


class TestAdoptProductData:
    def post(self, site, device=DEVICE, **options):
        return site.client.post(f'/api/devices/{device}/product-data/adopt', **options)

    def test_the_product_data_is_added_from_the_stored_reading(self, make):
        site = make(prepare=taken_over, reading={'links': [[1, '2/2/2']]}, extra_files=MASTER)

        answer = self.post(site)

        assert answer.status_code == 200, answer.text
        assert answer.json()['messages'] and answer.json()['dropped_plans'] == []
        assert answer.json()['device']['id'] == DEVICE
        assert answer.json()['device']['product_data']['state'] == 'exact'
        assert site.device()['product_source'] != 'device'
        assert 'adopt_product_data' == site.store.meta['history'][-1]['action']

    def test_without_a_reading_the_defaults_decide(self, make, monkeypatch):
        site = make(prepare=taken_over, readings=(), extra_files=MASTER)
        seen = []
        original = routes.adoption_from_stored
        monkeypatch.setattr(routes, 'adoption_from_stored',
                            lambda *args: seen.append(args[1:]) or original(*args))

        answer = self.post(site)

        assert answer.status_code == 200, answer.text
        assert seen == [(DEVICE, [site.store.product_data_folder], None)]

    def test_a_device_with_product_data_is_refused(self, site):
        before = site.files()

        answer = self.post(site)

        assert answer.status_code == 422 and answer.json()['detail']
        assert site.files() == before and not site.web.edit_lock.locked()

    @pytest.mark.parametrize('options, device, status', [
        ({'headers': FOREIGN}, DEVICE, 403), ({}, UNKNOWN, 404),
    ], ids=('origin', 'unknown'))
    def test_a_refused_adoption_changes_nothing(self, make, options, device, status):
        site = make(prepare=taken_over)
        before = site.files()

        answer = self.post(site, device, **options)

        site.refusal(answer, status)
        assert site.files() == before

    def test_a_read_only_project_is_refused(self, make):
        site = make(read_only=True, prepare=taken_over)

        answer = self.post(site)

        assert site.refusal(answer, 409) == t('This project is read-only.')


class TestObjectFlags:
    FLAGS = {'communication': True, 'read': False, 'write': True, 'transmit': False, 'update': False,
             'read_on_init': False}
    OBJECT = f'{DEVICE}/O-1_R-1'

    def patch(self, site, expected=None, headers=None, **changes):
        return site.client.patch(f'{BASE}/object-flags', headers=headers, json={
            'object_id': self.OBJECT, 'flags': {**self.FLAGS, **changes}, 'expected': expected or self.FLAGS})

    def test_a_flag_change_is_saved_with_its_base(self, site):
        answer = self.patch(site, transmit=True)

        assert answer.status_code == 200, answer.text
        assert site.store.data['communication_objects'][self.OBJECT]['flags']['transmit']
        assert self.OBJECT in site.store.settings['communication_flag_changes']
        assert answer.json()['device']['id'] == DEVICE and 'fixed_flags' in answer.json()['device']
        assert site.store.meta['history'][-1]['action'] == 'edit_object_flags'

    def test_outdated_expected_flags_are_a_conflict(self, site):
        before = site.files()

        answer = self.patch(site, expected={**self.FLAGS, 'read': True})

        assert answer.status_code == 409
        assert site.files() == before and not site.web.edit_lock.locked()

    def test_a_flag_that_the_mask_does_not_store_is_refused(self, site, monkeypatch):
        monkeypatch.setattr(site.web.configuration, 'fixed_flags', lambda address: frozenset({'transmit'}))
        before = site.files()

        answer = self.patch(site, transmit=True)

        assert answer.status_code == 422 and site.files() == before

    @pytest.mark.parametrize('headers', (FOREIGN, CROSS), ids=('origin', 'cross-site'))
    def test_another_site_changes_no_flag(self, site, headers):
        before = site.files()

        answer = self.patch(site, headers=headers, transmit=True)

        site.refusal(answer, 403)
        assert site.files() == before

    def test_a_job_that_starts_while_waiting_for_the_lock_still_blocks(self, site, monkeypatch):
        answers = iter(([], [{'job_id': '1'}]))
        monkeypatch.setattr(site.web.programming, 'pending', lambda: next(answers))
        before = site.files()

        answer = self.patch(site, transmit=True)

        site.refusal(answer, 409)
        assert site.files() == before


class TestEditDevice:
    ROOM = 'r' * 32

    def rooms(self, raw):
        raw['locations'] = {'Hall': {'type': 'Room', 'identifier': self.ROOM, 'name': 'Hall', 'devices': [],
                                     'spaces': {}}}

    def test_a_device_is_renamed_and_moved_in_one_change(self, make):
        site = make(prepare=self.rooms)

        answer = site.client.patch(BASE, json={'name': 'Lamp', 'space_id': self.ROOM})

        assert answer.status_code == 200, answer.text
        assert len(answer.json()['messages']) == 2
        assert answer.json()['device']['name'] == 'Lamp' and answer.json()['device']['space_id'] == self.ROOM
        assert site.store.meta['history'][-1]['action'] == 'edit_device'

    def test_only_the_given_field_changes(self, make):
        site = make(prepare=self.rooms)
        site.client.patch(BASE, json={'space_id': self.ROOM})

        answer = site.client.patch(BASE, json={'name': 'Lamp'})

        assert answer.json()['device']['space_id'] == self.ROOM and len(answer.json()['messages']) == 1

    def test_a_null_room_removes_the_device_from_the_room(self, make):
        site = make(prepare=self.rooms)
        site.client.patch(BASE, json={'space_id': self.ROOM})

        answer = site.client.patch(BASE, json={'space_id': None})

        assert answer.json()['device']['space_id'] is None
        assert answer.json()['device']['name'] == 'Actuator 1.1.4'

    @pytest.mark.parametrize('body', ({}, {'other': 1}), ids=('empty', 'foreign-field'))
    def test_a_patch_without_a_change_is_refused(self, site, body):
        before = site.files()

        answer = site.client.patch(BASE, json=body)

        assert site.refusal(answer, 422) == t('There is nothing to change.')
        assert site.files() == before

    def test_an_empty_name_is_refused(self, site):
        before = site.files()

        answer = site.client.patch(BASE, json={'name': None})

        assert answer.status_code == 422 and site.files() == before

    def test_a_device_is_removed(self, site):
        answer = site.client.delete(BASE)

        assert answer.status_code == 200 and answer.json()['messages']
        assert DEVICE not in site.store.data['devices']
        assert site.store.meta['history'][-1]['action'] == 'remove_device'

    def test_removing_an_unknown_device_is_not_found(self, site):
        answer = site.client.delete(f'/api/devices/{UNKNOWN}')

        assert answer.status_code == 404 and not site.web.edit_lock.locked()

    def test_the_devices_of_a_read_only_project_stay(self, make):
        site = make(read_only=True)

        answer = site.client.delete(BASE)

        site.refusal(answer, 409)


LETTERS = '0083aabbccdd'


def history_entry(site, action='read_serial_identity'):
    entry, = [row for row in site.store.meta['history'] if row['action'] == action]
    return entry['detail']


class TestSerialNumberTexts:
    def test_a_reading_names_the_serial_number_in_capitals(self, site, monkeypatch):
        Reader(site, monkeypatch)
        Serial(monkeypatch, serial=LETTERS)

        answer = post_read(site).json()

        saved = t('Serial number {serial} read and saved in the project.', serial=LETTERS.upper())
        assert saved in answer['object_changes']
        assert history_entry(site) == t('Serial number {serial} read.', serial=LETTERS.upper())

    def test_an_identity_read_logs_its_action(self, site, monkeypatch):
        Serial(monkeypatch, serial=LETTERS)

        answer = post_read(site, f'{BASE}/identity/read').json()

        text = t('Serial number {serial} read.', serial=LETTERS.upper())
        assert answer['messages'] == [text] and history_entry(site) == text

    def test_a_stored_identity_without_a_pending_change_is_not_checked(self, make, monkeypatch):
        site = make(prepare=lambda raw: raw['devices'][DEVICE].update(knx_serial_number=SERIAL,
                                                                      knx_identity=observation('1.1.4')))
        Reader(site, monkeypatch)
        serial = Serial(monkeypatch)

        answer = post_read(site)

        assert answer.status_code == 200 and serial.calls == []

    def test_a_mismatch_of_a_readdressed_device_is_named(self, make, monkeypatch):
        site, _, _ = TestReadOfAReaddressedDevice().pending(make, monkeypatch, '008300999999')

        answer = post_read(site)

        error = t('The serial number does not match the readdressed device.')
        assert site.refusal(answer, 422) == t('Reading failed; the previous reading stays. {error}', error=error)


class TestFlagChangesFollowAReading:
    def test_the_flag_changes_of_the_new_project_are_stored(self, site, monkeypatch):
        changes = {f'{DEVICE}/O-1_R-1': {'communication': True, 'read': True, 'write': True, 'transmit': False,
                                         'update': False, 'read_on_init': False}}

        def reconcile(raw, *args):
            settings = {**raw['knxplain'].get('settings', {}), 'communication_flag_changes': changes}
            return {**raw, 'knxplain': {**raw['knxplain'], 'settings': settings}}, [t('Reading aborted.')]

        Reader(site, monkeypatch)
        Serial(monkeypatch, fail=ValueError('none'))
        monkeypatch.setattr(routes, 'reconcile_project_with_reading', reconcile)

        post_read(site)

        assert site.store.settings['communication_flag_changes'] == changes


class TestReadForTheAdoption:
    """`web.read_device_configuration` is the reader that the bus adoption reuses."""

    def test_the_device_is_described_and_read(self, site, monkeypatch):
        reader = Reader(site, monkeypatch, delay=12)
        Serial(monkeypatch)

        done = asyncio.run(site.web.read_device_configuration(DEVICE))

        assert done['saved'] and len(reader.calls) == 1
        assert current_reading(site)['segments'][0]['data_hex'][:4] == '000c'

    def test_the_fingerprint_of_the_description_guards_the_read(self, site, monkeypatch):
        Reader(site, monkeypatch)
        Serial(monkeypatch)
        seen = []
        original = site.web.configuration.read_target
        monkeypatch.setattr(site.web.configuration, 'read_target',
                            lambda *args: seen.append(args) or original(*args))
        fingerprint = site.fingerprint()

        asyncio.run(site.web.read_device_configuration(DEVICE))

        assert seen[0] == (DEVICE, fingerprint)

    def test_a_device_without_read_support_is_refused(self, site, monkeypatch):
        reader = Reader(site, monkeypatch)
        monkeypatch.setattr(site.web.configuration, 'describe',
                            lambda *args: {'read_support': {'supported': False, 'reason': 'no ranges'}})

        with pytest.raises(routes.HTTPException) as caught:
            asyncio.run(site.web.read_device_configuration(DEVICE))

        assert (caught.value.status_code, caught.value.detail) == (422, 'no ranges')
        assert reader.calls == []


class TestRefreshProgress:
    def test_the_running_device_is_named_and_its_fingerprint_guards_the_read(self, site, monkeypatch):
        names, targets = [], []
        Reader(site, monkeypatch, during=lambda: names.append(site.web.refresh['current']))
        Serial(monkeypatch, fail=ValueError('none'))
        original = site.web.configuration.read_target
        monkeypatch.setattr(site.web.configuration, 'read_target',
                            lambda *args: targets.append(args) or original(*args))
        fingerprint = site.fingerprint()

        site.client.post('/api/refresh', json={'device_ids': [DEVICE]})
        finish_refresh(site)

        assert names == ['Actuator 1.1.4'] and targets[0] == (DEVICE, fingerprint)

    def test_a_new_refresh_starts_without_the_results_of_the_last(self, site, monkeypatch):
        monkeypatch.setattr(site.web.configuration, 'describe',
                            lambda *args: {'read_support': {'supported': False, 'reason': 'r'}})
        site.client.post('/api/refresh', json={'device_ids': [DEVICE]})
        finish_refresh(site)

        started = site.client.post('/api/refresh', json={'device_ids': [OTHER]}).json()
        state = finish_refresh(site)

        assert started['finished'] is None
        assert [row['device_id'] for row in state['results']] == [OTHER]


class TestContractFields:
    """The fields that the frontend reads, as `static/api-contract.json` names them."""

    @pytest.mark.parametrize('endpoint, path', [
        ('devices.list', '/api/devices'),
        ('configuration.get', f'{BASE}/configuration'),
        ('parameters.search', f'{BASE}/parameters/search?q=Mode'),
        ('parameters.help', f'{BASE}/parameters/help?id={MODE}'),
        ('refresh.get', '/api/refresh'),
        ('configuration-draft.list', '/api/configuration-draft'),
        ('configuration-draft.summary', '/api/configuration-draft/summary'),
        ('draft.download-plan', '/api/draft/download-plan'),
    ])
    def test_a_read_answers_with_the_fields_of_the_contract(self, site, endpoint, path):
        site.web.configuration.save(DEVICE, {DELAY: '7'}, site.fingerprint())

        answer = site.client.get(path)

        assert missing_fields(endpoint, answer.json()) == []

    def test_the_writes_and_reads_of_a_device_answer_with_the_fields_of_the_contract(self, site, monkeypatch):
        Reader(site, monkeypatch)
        Serial(monkeypatch)
        saved = site.client.put(f'{BASE}/configuration',
                                json={'fingerprint': site.fingerprint(), 'parameters': {DELAY: '7'}})
        identity = post_read(site, f'{BASE}/identity/read')
        read = post_read(site)
        patched = site.client.patch(BASE, json={'name': 'Lamp'})
        started = site.client.post('/api/refresh', json={'device_ids': [DEVICE]})
        finish_refresh(site)

        for endpoint, answer in (('configuration.put', saved), ('devices.identity-read', identity),
                                 ('configuration.read', read), ('devices.update', patched),
                                 ('refresh.start', started)):
            assert missing_fields(endpoint, answer.json()) == [], endpoint


class TestPreflightIgnoresTheSavedDraft:
    def test_an_outdated_draft_does_not_block_the_inspection_of_the_device(self, site, monkeypatch):
        fingerprint = site.fingerprint()
        site.web.configuration._set({DEVICE: {'fingerprint': 'old', 'parameters': {DELAY: '7'}}})
        Inspect(monkeypatch)

        answer = site.client.post(f'{BASE}/configuration/download-preflight', json={'fingerprint': fingerprint})

        assert answer.status_code == 200, answer.text
        assert site.web.programming.observed_paths == {DEVICE: {'octets': 15}}


class TestRefreshStartAndEnd:
    def test_a_new_refresh_counts_from_zero_and_names_its_times_with_a_zone(self, site, monkeypatch):
        monkeypatch.setattr(site.web.configuration, 'describe',
                            lambda *args: {'read_support': {'supported': False, 'reason': 'r'}})
        site.client.post('/api/refresh', json={'device_ids': [DEVICE]})
        finish_refresh(site)

        started = site.client.post('/api/refresh', json={'device_ids': [OTHER]}).json()
        state = finish_refresh(site)

        assert started['done'] == 0
        assert state['started'].endswith('+00:00') and state['finished'].endswith('+00:00')


class TestRefusalTexts:
    @pytest.mark.parametrize('method, path, text', [
        ('get', f'/api/devices/{UNKNOWN}/configuration/reading', 'No saved reading exists.'),
        ('get', f'/api/devices/{UNKNOWN}', 'Unknown device'),
        ('post', f'/api/devices/{UNKNOWN}/product-data/adopt', 'Unknown device'),
    ])
    def test_a_missing_thing_is_named(self, site, method, path, text):
        answer = site.client.request(method, path)

        assert site.refusal(answer, 404) == t(text)

    def test_every_blocker_of_the_overall_draft_has_a_german_text(self, site):
        blockers = site.client.get('/api/draft/download-plan').json()['blockers']

        assert all(text in i18n.catalog('de') and text != 'None' for text in blockers)


class TestDeviceArguments:
    def test_the_fixed_flags_and_object_texts_are_those_of_the_device(self, site, monkeypatch):
        seen = []
        monkeypatch.setattr(site.web.configuration, 'fixed_flags', lambda address: seen.append(address) or set())
        monkeypatch.setattr(routes, 'object_text_values', lambda *args: seen.append(args) or {})

        site.client.get(BASE)

        assert seen == [(site.web.configuration, site.web.ctx.model, DEVICE), DEVICE]

    def test_a_flag_change_is_checked_against_the_mask_of_the_device(self, site, monkeypatch):
        monkeypatch.setattr(site.web.configuration, 'fixed_flags',
                            lambda address: frozenset({'transmit'} if address == DEVICE else ()))

        answer = TestObjectFlags().patch(site, transmit=True)

        assert answer.status_code == 422


class TestAdoptionFromAReading:
    def adopt(self, site):
        return site.client.post(f'{BASE}/product-data/adopt')

    def test_the_links_of_the_stored_reading_reach_the_project(self, make):
        site = make(prepare=taken_over, reading={'links': [[1, '2/2/2']]}, extra_files=MASTER)

        self.adopt(site)

        assert '2/2/2' in site.store.data['group_addresses']

    def test_the_reason_of_a_refused_adoption_is_given(self, site):
        answer = self.adopt(site)

        reason = t('This device has its manufacturer data already or was not taken over from the bus.')
        assert answer.json() == {'detail': reason}

    def test_the_flag_changes_of_the_adoption_are_stored(self, make, monkeypatch):
        site = make(prepare=taken_over)
        changes = {f'{DEVICE}/O-1_R-1': {'communication': True, 'read': True, 'write': True, 'transmit': False,
                                         'update': False, 'read_on_init': False}}

        def adopt(raw, *args):
            settings = {**raw['knxplain'].get('settings', {}), 'communication_flag_changes': changes}
            return {**raw, 'knxplain': {**raw['knxplain'], 'settings': settings}}, [t('Reading aborted.')]

        monkeypatch.setattr(routes, 'adoption_from_stored', adopt)

        self.adopt(site)

        assert site.store.settings['communication_flag_changes'] == changes
