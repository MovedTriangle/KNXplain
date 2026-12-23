"""Bus routes: status, switch controls, bus test, scan, dry run, discovery, adoption and the live stream."""
import asyncio
import time

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from devices.adoption_fakes import APP, PRODUCT, no_mask_store, write_product  # noqa: F401  (fixture)
from knxplain.devices.acquisition import DeviceReport, IdentityReport
from knxplain.devices.adoption import adopt_identity_device
from knxplain.devices.controls import control_id
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.reader import ProgramVersion
from knxplain.devices.tables import DeviceTables
from knxplain.i18n import t, t_plural
from knxplain.projects.linking import plan_link
from knxplain.storage import locks
from knxplain.transport.test_send import refusal_text
from knxplain.web.routes import bus as bus_routes
from web.bus_data import (
    ACTUATOR, CROSS_SITE, FOREIGN, GATEWAY, SAME_ORIGIN, SENSOR, FakeBus, refusal, rig, user_text, with_fakes,
)

SWITCH = control_id(f'{ACTUATOR}/O-1')
STATUS = control_id(f'{ACTUATOR}/O-2')


@pytest.fixture(autouse=True)
def bus_lock_file(tmp_path, monkeypatch):
    monkeypatch.setattr(locks, 'BUS_LOCK_PATH', str(tmp_path / 'bus.lock'))


def built(tmp_path, **options):
    return with_fakes(rig(tmp_path, bus_routes.register, **options))


BUSY = {
    'scan': lambda b: setattr(b.web.scan, '_task', _Running()),
    'discovery': lambda b: setattr(b.web.discovery, '_task', _Running()),
    'programming': lambda b: setattr(b.programming, 'busy', True),
    'batch': lambda b: setattr(b.programming, 'batch_running', True),
    'refresh': lambda b: b.web.refresh.update(state='running'),
}


class _Running:
    def done(self):
        return False

    def cancel(self):
        pass


class TestReadOnlyViews:
    def test_the_datapoint_catalog_marks_the_codec_support(self, tmp_path):
        answer = built(tmp_path).client.get('/api/datapoint-types')

        assert answer.status_code == 200
        assert answer.json()

    def test_the_datapoint_source_is_an_inline_pdf(self, tmp_path):
        answer = built(tmp_path).client.get('/api/datapoint-types/source')

        assert answer.headers['content-type'] == 'application/pdf'
        assert answer.headers['content-disposition'] == 'inline; filename="knx-datapoint-types-v02.02.01.pdf"'
        assert answer.content.startswith(b'%PDF')

    @pytest.mark.parametrize('gateway, connected, expected', [
        (None, False, (None, False, False)), (GATEWAY, False, (GATEWAY, True, False)),
        (GATEWAY, True, (GATEWAY, True, True)),
    ], ids=['no gateway', 'not connected', 'connected'])
    def test_the_status_tells_the_gateway_and_never_connects(self, tmp_path, gateway, connected, expected):
        b = built(tmp_path, gateway=gateway, bus=FakeBus() if connected else None)

        answer = b.client.get('/api/status').json()

        assert answer == dict(zip(('gateway', 'available', 'connected'), expected))
        assert b.started == []

    @pytest.mark.parametrize('connected', [True, False], ids=['connected', 'not connected'])
    def test_the_controls_list_carries_the_bus_state(self, tmp_path, connected):
        b = built(tmp_path, gateway=GATEWAY, bus=FakeBus() if connected else None)

        answer = b.client.get('/api/controls').json()

        assert (answer['available'], answer['connected']) == (True, connected)
        assert [c['id'] for c in answer['controls']] == [SWITCH]
        assert b.started == []


class TestSwitchControls:
    @pytest.mark.parametrize('value', [True, False], ids=['on', 'off'])
    def test_a_switch_command_writes_the_value_once(self, tmp_path, value):
        bus = FakeBus()
        b = built(tmp_path, bus=bus)

        answer = b.client.post(f'/api/controls/{SWITCH}/switch', json={'value': value}, headers=SAME_ORIGIN)

        assert answer.status_code == 200, answer.text
        assert answer.json()['last_command']['value'] is value
        assert bus.writes == [('1/1/1', value)] and bus.reads == []
        assert not b.web.bus_lock.locked()

    def test_a_read_asks_only_the_status_address(self, tmp_path):
        bus = FakeBus()
        b = built(tmp_path, bus=bus)

        answer = b.client.post(f'/api/controls/{SWITCH}/read')

        assert answer.status_code == 200 and answer.json()['id'] == SWITCH
        assert bus.reads == ['1/1/2'] and bus.writes == []

    def test_the_first_command_connects_the_configured_gateway(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)
        b.next_bus = FakeBus()

        answer = b.client.post(f'/api/controls/{SWITCH}/read')

        assert answer.status_code == 200 and b.started == [GATEWAY]

    @pytest.mark.parametrize('headers', [
        lambda: FOREIGN, lambda: CROSS_SITE, lambda: {'origin': 'http://testserver:81'},
    ], ids=['foreign origin', 'cross site', 'other port'])
    @pytest.mark.parametrize('path, body', [('switch', '{"value": true}'), ('read', '')], ids=['switch', 'read'])
    def test_another_website_is_refused_before_the_gateway_is_asked(self, tmp_path, headers, path, body):
        b = built(tmp_path, gateway=GATEWAY)
        b.next_bus = bus = FakeBus()

        answer = b.client.post(f'/api/controls/{SWITCH}/{path}', content=body,
                               headers={**headers(), 'content-type': 'application/json'})

        refusal(answer, 403)
        assert b.started == [] and bus.writes == [] and bus.reads == []

    def test_without_a_bus_nothing_is_controlled(self, tmp_path):
        answer = built(tmp_path).client.post(f'/api/controls/{SWITCH}/read')

        refusal(answer, 409)

    @pytest.mark.parametrize('busy', list(BUSY))
    def test_a_busy_bus_refuses_the_command(self, tmp_path, busy):
        bus = FakeBus()
        b = built(tmp_path, bus=bus)
        BUSY[busy](b)

        answer = b.client.post(f'/api/controls/{SWITCH}/switch', json={'value': True})

        refusal(answer, 409)
        assert bus.writes == []

    def test_an_unknown_control_is_not_found(self, tmp_path):
        bus = FakeBus()

        answer = built(tmp_path, bus=bus).client.post('/api/controls/switch-nothing/switch', json={'value': True})

        refusal(answer, 404)
        assert bus.writes == []

    def test_a_status_object_offers_no_control(self, tmp_path):
        answer = built(tmp_path, bus=FakeBus()).client.post(f'/api/controls/{STATUS}/read')

        refusal(answer, 404)

    def test_a_control_without_a_target_is_refused_with_its_reason(self, tmp_path):
        bus = FakeBus()
        b = built(tmp_path, bus=bus)
        b.web.ctx.model.objects.pop(f'{ACTUATOR}/O-2')

        answer = b.client.post(f'/api/controls/{SWITCH}/read')

        refusal(answer, 409)
        assert bus.reads == []

    @pytest.mark.parametrize('path, body', [('switch', '{"value": true}'), ('read', '')], ids=['switch', 'read'])
    def test_a_failed_telegram_is_a_gateway_error_and_is_not_repeated(self, tmp_path, path, body):
        bus = FakeBus()
        bus.error = OSError('line down')
        b = built(tmp_path, bus=bus)

        answer = b.client.post(f'/api/controls/{SWITCH}/{path}', content=body,
                               headers={'content-type': 'application/json'})

        refusal(answer, 502)
        assert bus.writes == [] and not b.web.bus_lock.locked()

    def test_a_failed_switch_and_a_failed_read_are_told_apart(self, tmp_path):
        bus = FakeBus()
        bus.error = OSError('line down')
        client = built(tmp_path, bus=bus).client

        switched = client.post(f'/api/controls/{SWITCH}/switch', json={'value': True})
        read = client.post(f'/api/controls/{SWITCH}/read')

        assert switched.json()['detail'] != read.json()['detail']
        # Only the read may say that nothing was sent: a switch telegram may have arrived.
        assert read.json()['detail'] == t('The status request could not be sent.')


def message(**changes):
    return {'gateway': GATEWAY, 'group_address': '1/1/1', 'value': 'Ein', 'confirmed_address': '1/1/1', **changes}


def test_rig(tmp_path, reachable=True, **options):
    options.setdefault('bus', FakeBus())
    b = built(tmp_path, **options)
    b.probed = []
    b.app.state.gateway_reachable = lambda host: b.probed.append(host) or reachable
    return b


test_rig.__test__ = False


class TestBusTest:
    @pytest.mark.parametrize('value, sent', [('Ein', True), ('Aus', False)], ids=['on', 'off'])
    def test_one_telegram_is_sent_and_reported_with_its_type(self, tmp_path, value, sent):
        b = test_rig(tmp_path)

        answer = b.client.post('/api/bus-test/send', json=message(value=value), headers=SAME_ORIGIN)

        assert answer.json() == {'sent': True, 'ga': '1/1/1', 'value': value, 'dpt': '1.001'}
        assert b.bus.writes == [('1/1/1', sent)]
        assert b.probed == [GATEWAY]

    def test_the_probe_of_the_app_is_the_real_one_by_default(self, tmp_path):
        from knxplain.transport.test_send import gateway_reachable

        assert built(tmp_path).app.state.gateway_reachable is gateway_reachable

    @pytest.mark.parametrize('headers', [
        lambda: FOREIGN, lambda: CROSS_SITE,
    ], ids=['foreign origin', 'cross site'])
    def test_another_website_cannot_send(self, tmp_path, headers):
        b = test_rig(tmp_path)

        answer = b.client.post('/api/bus-test/send', json=message(), headers=headers())

        refusal(answer, 403)
        assert b.bus.writes == [] and b.probed == []

    def test_without_a_bus_nothing_is_sent(self, tmp_path):
        answer = built(tmp_path).client.post('/api/bus-test/send', json=message())

        refusal(answer, 409)

    @pytest.mark.parametrize('busy', [
        *BUSY,
        'address job', 'open address job', 'open programming job',
    ])
    def test_a_busy_bus_or_an_open_job_refuses_the_test(self, tmp_path, busy):
        b = test_rig(tmp_path)
        others = {
            'address job': lambda: setattr(b.commissioning, 'busy', True),
            'open address job': lambda: b.commissioning.open_jobs.append({}),
            'open programming job': lambda: b.programming.open_jobs.append({}),
        }
        BUSY[busy](b) if busy in BUSY else others[busy]()

        answer = b.client.post('/api/bus-test/send', json=message())

        refusal(answer, 409)
        assert b.bus.writes == [] and b.probed == []

    @pytest.mark.parametrize('named, connected', [('10.10.1.1', GATEWAY), (GATEWAY, '10.10.1.1')],
                             ids=['body differs from server', 'connection differs from body'])
    def test_only_the_connected_gateway_can_be_named(self, tmp_path, named, connected):
        bus = FakeBus(connected)
        b = test_rig(tmp_path, gateway=GATEWAY, bus=bus)

        answer = b.client.post('/api/bus-test/send', json=message(gateway=named))

        assert refusal(answer, 409) != refusal_text('gateway_not_selected')  # one is chosen, only not this one
        assert bus.writes == [] and b.probed == []

    def test_a_gateway_outside_the_released_network_is_refused(self, tmp_path):
        b = test_rig(tmp_path, bus=FakeBus('192.0.2.1'))

        answer = b.client.post('/api/bus-test/send', json=message(gateway='192.0.2.1'))

        refusal(answer, 409)
        assert b.bus.writes == [] and b.probed == []

    def test_a_gateway_that_does_not_answer_is_refused(self, tmp_path):
        b = test_rig(tmp_path, reachable=False)

        answer = b.client.post('/api/bus-test/send', json=message())

        refusal(answer, 409)
        assert b.bus.writes == []

    @pytest.mark.parametrize('changes', [
        lambda: {'group_address': '1/1/9', 'confirmed_address': '1/1/9'},
        lambda: {'group_address': '1/1/3', 'confirmed_address': '1/1/3'},
        lambda: {'group_address': '1/1/4', 'confirmed_address': '1/1/4'},
        lambda: {'confirmed_address': '1/1/2'}, lambda: {'value': 'maybe'},
    ], ids=['unknown address', 'secure address', 'unreleased type', 'not confirmed', 'bad value'])
    def test_a_wrong_target_or_value_is_a_refusal_of_the_input(self, tmp_path, changes):
        b = test_rig(tmp_path)

        answer = b.client.post('/api/bus-test/send', json=message(**changes()))

        refusal(answer, 422)
        assert b.bus.writes == []

    def test_a_failed_write_says_that_it_might_have_arrived(self, tmp_path):
        b = test_rig(tmp_path)
        b.bus.error = OSError('line down')

        answer = b.client.post('/api/bus-test/send', json=message())

        refusal(answer, 502)
        assert not b.web.bus_lock.locked()

    def test_an_error_before_the_write_is_reported_as_not_sent(self, tmp_path):
        b = test_rig(tmp_path)
        b.bus.gateway_endpoint = {}

        answer = b.client.post('/api/bus-test/send', json=message())

        refusal(answer, 500)
        assert b.bus.writes == [] and not b.web.bus_lock.locked()


def finished(client, path):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        answer = client.get(path).json()
        if answer['state'] == 'idle':
            return answer
        time.sleep(.005)
    raise AssertionError('the task did not end')


class TestScan:
    @pytest.mark.parametrize('connected', [True, False], ids=['connected', 'not connected'])
    def test_the_snapshot_carries_the_bus_state(self, tmp_path, connected):
        b = built(tmp_path, gateway=GATEWAY, bus=FakeBus() if connected else None)

        answer = b.client.get('/api/scan').json()

        assert (answer['state'], answer['bus_available'], answer['bus_connected']) == ('idle', True, connected)

    @pytest.mark.parametrize('body, asked', [
        (None, ['1.1.4', '1.1.5']), ({'devices': None}, ['1.1.4', '1.1.5']), ({'devices': ['b' * 32]}, ['1.1.5']),
    ], ids=['no body', 'all', 'one device'])
    def test_a_scan_asks_the_chosen_devices(self, tmp_path, body, asked):
        bus = FakeBus()
        b = built(tmp_path, bus=bus)

        with TestClient(b.app) as client:
            answer = client.post('/api/scan', json=body) if body else client.post('/api/scan')
            done = finished(client, '/api/scan')

        assert answer.status_code == 202 and answer.json()['state'] == 'running'
        assert (answer.json()['bus_available'], answer.json()['bus_connected']) == (True, True)
        assert bus.management.connections == asked
        assert done['progress']['done'] == len(asked)

    def test_without_a_bus_no_scan_starts(self, tmp_path):
        b = built(tmp_path)

        answer = b.client.post('/api/scan')

        refusal(answer, 409)
        assert not b.web.scan.running

    @pytest.mark.parametrize('busy', ['discovery', 'bus lock'])
    def test_a_search_or_a_locked_bus_refuses_the_scan(self, tmp_path, busy):
        bus = FakeBus()
        b = built(tmp_path, bus=bus)
        if busy == 'discovery':
            BUSY['discovery'](b)
        else:
            asyncio.run(b.web.bus_lock.acquire())

        answer = b.client.post('/api/scan')

        refusal(answer, 409)
        assert bus.management.connections == [] and not b.web.scan.running

    def test_a_second_scan_is_refused_with_its_own_text(self, tmp_path):
        bus = FakeBus()
        b = built(tmp_path, bus=bus)
        BUSY['scan'](b)

        answer = b.client.post('/api/scan')

        refusal(answer, 409)
        assert bus.management.connections == []

    def test_an_unknown_device_is_refused(self, tmp_path):
        bus = FakeBus()

        answer = built(tmp_path, bus=bus).client.post('/api/scan', json={'devices': ['d' * 32]})

        refusal(answer, 422)
        assert bus.management.connections == []

    @pytest.mark.parametrize('busy', ['refresh', 'batch', 'programming'])
    def test_a_running_refresh_or_job_refuses_the_scan(self, tmp_path, busy):
        bus = FakeBus()
        b = built(tmp_path, bus=bus)
        BUSY[busy](b)

        with TestClient(b.app) as client:
            answer = client.post('/api/scan')

        assert answer.status_code == 409


class TestDryRun:
    def test_without_planned_changes_no_bus_is_asked(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)

        answer = b.client.post('/api/draft/dry-run')

        refusal(answer, 422)
        assert b.started == []

    def test_the_planned_changes_are_checked_and_nothing_is_written(self, tmp_path):
        bus = FakeBus()
        b = planned(built(tmp_path, bus=bus))

        answer = b.client.post('/api/draft/dry-run')

        assert answer.status_code == 200, answer.text
        assert answer.json()['written'] is False
        assert [d['device'] for d in answer.json()['devices']] == [ACTUATOR]
        assert bus.management.connections == ['1.1.4'] and bus.writes == []
        assert not b.web.bus_lock.locked()

    def test_planned_changes_without_a_bus_are_refused(self, tmp_path):
        answer = planned(built(tmp_path)).client.post('/api/draft/dry-run')

        refusal(answer, 409)

    def test_a_busy_bus_refuses_the_dry_run(self, tmp_path):
        bus = FakeBus()
        b = planned(built(tmp_path, bus=bus))
        BUSY['refresh'](b)

        answer = b.client.post('/api/draft/dry-run')

        refusal(answer, 409)
        assert bus.management.connections == []


def planned(b):
    """One planned link: the status address of the actuator is also linked to its switch object."""
    b.web.draft.add(plan_link(b.web.draft.model, f'{ACTUATOR}/O-2', f'{ACTUATOR}/O-1'))
    return b


class TestDiscovery:
    @pytest.mark.parametrize('connected', [True, False], ids=['connected', 'not connected'])
    def test_the_snapshot_carries_the_bus_state(self, tmp_path, connected):
        b = built(tmp_path, gateway=GATEWAY, bus=FakeBus() if connected else None)

        answer = b.client.get('/api/discovery').json()

        assert (answer['state'], answer['bus_available'], answer['bus_connected']) == ('idle', True, connected)

    @pytest.mark.parametrize('body, wanted', [
        (None, ('1.1', 1, 254)), ({'line': '1.2', 'first': 3, 'last': 7}, ('1.2', 3, 7)),
    ], ids=['defaults', 'chosen'])
    def test_a_search_starts_on_the_chosen_range(self, tmp_path, body, wanted):
        bus = FakeBus()
        b = built(tmp_path, bus=bus)
        calls = []
        b.web.discovery.start = lambda *args: calls.append(args)

        answer = b.client.post('/api/discovery', json=body) if body else b.client.post('/api/discovery')

        assert answer.status_code == 202, answer.text
        assert (answer.json()['bus_available'], answer.json()['bus_connected']) == (True, True)
        assert calls == [(bus.management, *wanted)]

    def test_an_invalid_range_is_refused(self, tmp_path):
        bus = FakeBus()
        b = built(tmp_path, bus=bus)

        answer = b.client.post('/api/discovery', json={'line': 'x'})

        refusal(answer, 422)
        assert bus.management.connections == [] and not b.web.discovery.running

    def test_without_a_bus_no_search_starts(self, tmp_path):
        answer = built(tmp_path).client.post('/api/discovery')

        refusal(answer, 409)

    def test_a_busy_bus_refuses_the_search(self, tmp_path):
        bus = FakeBus()
        b = built(tmp_path, bus=bus)
        BUSY['refresh'](b)

        answer = b.client.post('/api/discovery')

        refusal(answer, 409)
        assert bus.management.connections == []


class FakeSocket:
    def __init__(self, headers):
        self.headers, self.events = headers, []

    async def close(self, code):
        self.events.append(('close', code))

    async def accept(self):
        self.events.append(('accept',))

    async def send_json(self, message):
        from fastapi import WebSocketDisconnect
        self.events.append(('send', message))
        raise WebSocketDisconnect()


class TestLiveStream:
    def stream(self, tmp_path, **options):
        return rig(tmp_path, bus_routes.register_stream, **options)

    @pytest.mark.parametrize('headers', [
        lambda: {}, lambda: {'origin': 'http://testserver'},
    ], ids=['no origin', 'same origin'])
    def test_a_client_receives_the_published_messages_and_leaves_the_hub(self, tmp_path, headers):
        b = self.stream(tmp_path, gateway=GATEWAY)

        with b.client.websocket_connect('/ws/bus', headers=headers()) as socket:
            wait_for(lambda: b.web.hub._clients)
            socket.portal.call(b.web.hub.publish, {'value': 'On'})
            received = socket.receive_json()

        assert received == {'value': 'On'}
        assert b.started == [GATEWAY]

    @pytest.mark.parametrize('headers', [
        lambda: {'origin': 'http://evil.example', 'host': 'testserver'}, lambda: {'origin': 'null'},
    ], ids=['foreign', 'null origin'])
    def test_a_foreign_origin_is_closed_without_a_subscription(self, tmp_path, headers):
        b = self.stream(tmp_path, gateway=GATEWAY)
        socket = FakeSocket({'host': 'testserver', **headers()})

        asyncio.run(asyncio.wait_for(endpoint(b)(socket), 1))

        assert socket.events == [('close', 1008)]
        assert b.started == [] and not b.web.hub._clients

    def test_an_unreachable_gateway_still_opens_the_stream_and_unsubscribes(self, tmp_path):
        b = self.stream(tmp_path, gateway=GATEWAY)
        socket = FakeSocket({'host': 'testserver'})

        async def run():
            task = asyncio.create_task(endpoint(b)(socket))
            await asyncio.wait_for(subscribed(b), 1)
            b.web.hub.publish({'value': 'Off'})
            await asyncio.wait_for(task, 1)

        asyncio.run(run())

        assert socket.events == [('accept',), ('send', {'value': 'Off'})]
        assert not b.web.hub._clients


def endpoint(b):
    return next(route.endpoint for route in b.app.routes if getattr(route, 'path', None) == '/ws/bus')


async def subscribed(b):
    while not b.web.hub._clients:
        await asyncio.sleep(0)


def wait_for(ready):
    deadline = time.monotonic() + 2
    while not ready():
        assert time.monotonic() < deadline
        time.sleep(.002)


SERIAL = '0001112233aa'  # manufacturer 1
NEW_ADDRESS = '1.1.9'
OBSERVATION = 'c' * 32
CHOICE = {'file': 'db.knxprod', 'application_id': APP, 'order_number': 'ORD1'}


def observed(**changes):
    """A device without a loaded application, as the bus search keeps it."""
    return {'observation_id': OBSERVATION, 'address': NEW_ADDRESS, 'mask': '0x07b0',
            'program': {'manufacturer': 0xFFFF, 'number': 0xFFFF, 'version': 0xFF}, 'serial_number': SERIAL,
            'order_info': '', 'device_id': None, **changes}


LOADED = {'manufacturer': 1, 'number': 311, 'version': 32}


def searched(tmp_path, observation, *, products=(PRODUCT,), **options):
    """The context after a bus search that found `observation`, with a product file in the project."""
    options.setdefault('bus', FakeBus())
    b = built(tmp_path, **options)
    if b.web.ctx.editable:
        write_product(b.web.ctx.store.product_data_folder, products=products)
    b.web.discovery._result = {'devices': [observation]}
    return b


def reading_identity(monkeypatch, mask=0x07B0, serial=SERIAL, error=None):
    asked = []

    async def read(management, address):
        asked.append((management, address))
        if error:
            raise error
        return mask, serial

    monkeypatch.setattr(bus_routes, 'read_factory_identity', read)
    return asked


def adopt(b, **body):
    return b.client.post('/api/discovery/adopt', json={'observation_id': OBSERVATION, **body})


def not_adopted(b):
    assert b.files() == b.before
    assert not b.web.edit_lock.locked() and not b.web.bus_lock.locked()


@pytest.mark.usefixtures('no_mask_store')
class TestFactoryProducts:
    def products(self, b, observation_id=OBSERVATION):
        return b.client.get(f'/api/discovery/{observation_id}/products')

    def test_the_only_fitting_product_is_preselected(self, tmp_path):
        b = searched(tmp_path, observed())

        answer = self.products(b).json()

        assert [c['order_number'] for c in answer['candidates']] == ['ORD1']
        assert answer['preselected'] == answer['candidates'][0]
        assert answer['preselected']['file'] == 'db.knxprod'

    @pytest.mark.parametrize('order_info, chosen', [(None, None), ('ORD2Y', 'ORD2Y')], ids=['unknown', 'named'])
    def test_of_several_products_only_a_named_one_is_preselected(self, tmp_path, order_info, chosen):
        b = searched(tmp_path, observed(order_info=order_info),
                     products=(('Hw One', 'Product One', 'ORD1X'), ('Hw Two', 'Product Two', 'ORD2Y')))

        answer = self.products(b).json()

        assert len(answer['candidates']) == 2
        assert (answer['preselected'] and answer['preselected']['order_number']) == chosen

    def test_a_project_without_product_folder_offers_nothing(self, tmp_path):
        b = searched(tmp_path, observed(), editable=False)

        assert self.products(b).json() == {'candidates': [], 'preselected': None}

    def test_a_device_without_search_result_from_the_reason_counts_as_new(self, tmp_path):
        b = searched(tmp_path, observed(program=None, reason='not_loaded'))

        assert self.products(b).status_code == 200

    @pytest.mark.parametrize('observation_id, status', [('nonsense', 422), ('f' * 32, 404)],
                             ids=['invalid id', 'unknown id'])
    def test_only_a_known_observation_is_answered(self, tmp_path, observation_id, status):
        answer = self.products(searched(tmp_path, observed()), observation_id)

        assert answer.status_code == status
        assert user_text(answer.json()['detail'])

    def test_a_device_with_an_application_has_no_product_choice(self, tmp_path):
        answer = self.products(searched(tmp_path, observed(program=LOADED)))

        refusal(answer, 409)

    def test_an_unknown_observation_is_told_in_plain_words(self, tmp_path):
        answer = self.products(searched(tmp_path, observed()), 'f' * 32)

        refusal(answer, 404)


@pytest.mark.usefixtures('no_mask_store')
class TestAdoptionGuards:
    def test_an_invalid_id_is_refused_first(self, tmp_path):
        b = searched(tmp_path, observed(), editable=False)

        answer = b.client.post('/api/discovery/adopt', json={'observation_id': 'x'})

        assert answer.status_code == 422
        not_adopted(b)

    def test_a_read_only_project_adopts_nothing(self, tmp_path):
        b = searched(tmp_path, observed(), editable=False)

        refusal(adopt(b), 409)
        assert b.bus.management.connections == []

    @pytest.mark.parametrize('busy', ['no bus', 'refresh'])
    def test_without_a_free_bus_nothing_is_adopted(self, tmp_path, busy):
        b = searched(tmp_path, observed(), bus=None if busy == 'no bus' else FakeBus())
        if busy == 'refresh':
            BUSY['refresh'](b)

        refusal(adopt(b), 409)
        not_adopted(b)

    def test_an_unknown_observation_is_not_adopted(self, tmp_path):
        b = searched(tmp_path, observed())

        answer = b.client.post('/api/discovery/adopt', json={'observation_id': 'f' * 32})

        assert answer.status_code == 404
        not_adopted(b)

    def test_a_loaded_device_takes_no_product_choice(self, tmp_path):
        b = searched(tmp_path, observed(program=LOADED))

        refusal(adopt(b, product=CHOICE), 409)
        assert b.bus.management.connections == []
        not_adopted(b)

    @pytest.mark.parametrize('field', list(CHOICE))
    def test_a_product_that_does_not_fit_is_refused_before_the_bus_is_read(self, tmp_path, monkeypatch, field):
        b = searched(tmp_path, observed())
        reading_identity(monkeypatch, error=AssertionError('the bus was read'))

        answer = adopt(b, product={**CHOICE, field: 'other'})

        refusal(answer, 422)
        not_adopted(b)


@pytest.mark.usefixtures('no_mask_store')
class TestAdoptionOfAFactoryDevice:
    @pytest.mark.parametrize('found', [
        {'mask': 0x0705}, {'serial': '000100000000'}, {'serial': None}, {'error': ValueError('refused')},
        {'error': TimeoutError()}, {'error': OSError()},
    ], ids=['other mask', 'other serial', 'no serial', 'value', 'timeout', 'os'])
    def test_a_device_that_changed_or_does_not_answer_is_not_adopted(self, tmp_path, monkeypatch, found):
        b = searched(tmp_path, observed())
        reading_identity(monkeypatch, **found)

        answer = adopt(b, product=CHOICE)

        assert answer.status_code == 422, answer.text
        assert answer.json()['detail'] == 'refused' if 'error' in found and str(found['error']) else user_text(
            answer.json()['detail'])
        not_adopted(b)

    def test_a_silent_device_and_another_device_are_told_apart(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed())
        reading_identity(monkeypatch, error=TimeoutError('raw'))
        silent = adopt(b, product=CHOICE).json()['detail']
        reading_identity(monkeypatch, serial='000100000000')

        assert adopt(b, product=CHOICE).json()['detail'] != silent

    def test_a_timeout_and_another_read_error_are_told_apart(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed())
        reading_identity(monkeypatch, error=TimeoutError())
        silent = adopt(b, product=CHOICE).json()['detail']
        reading_identity(monkeypatch, error=OSError())

        assert adopt(b, product=CHOICE).json()['detail'] != silent

    def test_without_an_order_info_none_is_recorded(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(order_info=None))
        asked = reading_identity(monkeypatch)

        device = adopt(b, product=CHOICE).json()['device']

        assert asked == [(b.bus.management, NEW_ADDRESS)]
        assert b.web.ctx.store.data['devices'][device['id']]['adopted_from_device']['order_info'] == ''

    def test_the_chosen_product_is_saved_and_the_device_returned(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(order_info='ORD1'))
        reading_identity(monkeypatch)

        answer = adopt(b, product=CHOICE)

        assert answer.status_code == 200, answer.text
        device = answer.json()['device']
        assert (device['address'], device['order_number']) == (NEW_ADDRESS, 'ORD1')
        assert answer.json()['messages'] and answer.json()['dropped_plans'] == []
        stored = b.web.ctx.store.data['devices'][device['id']]
        assert stored['adopted_from_device']['order_info'] == 'ORD1'
        assert stored['adopted_from_device']['application_loaded'] is False
        assert b.web.ctx.store.meta['history'][-1]['action'] == 'adopt_device'
        assert b.bus.writes == [] and not b.web.edit_lock.locked()

    def test_a_known_device_keeps_its_id_and_loses_its_pending_flag_changes(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(address='1.1.5', device_id=SENSOR))
        b.web.ctx.store.save('seed', [], meta_update={'settings': {
            'communication_flag_changes': {f'{SENSOR}/O-1': {'communication': False}}}})
        reading_identity(monkeypatch)

        answer = adopt(b, product=CHOICE)

        assert answer.status_code == 200, answer.text
        assert answer.json()['device']['id'] == SENSOR
        assert 'communication_flag_changes' not in b.web.ctx.store.settings

    def test_an_address_held_by_a_dummy_is_refused(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(address='0.0.1'))
        reading_identity(monkeypatch)

        answer = adopt(b, product=CHOICE)

        refusal(answer, 422)
        not_adopted(b)

    def test_an_unresolved_job_blocks_the_save(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed())
        b.programming.open_jobs.append({})
        reading_identity(monkeypatch)

        refusal(adopt(b, product=CHOICE), 409)
        not_adopted(b)


def reading_report(monkeypatch, report=None, error=None):
    calls = []

    async def read(management, address, *, catalog=None):
        calls.append((management, address, catalog))
        if error:
            raise error
        return report or DeviceReport(0x07B0, ProgramVersion(1, 311, 32), '', DeviceTables(None, (), frozenset()))

    monkeypatch.setattr(bus_routes, 'read_device_report', read)
    return calls


def parameters_reader(b, result=None, error=None):
    asked = []

    async def read(device_id):
        asked.append(device_id)
        if error:
            raise error
        return result

    b.web.read_device_configuration = read
    return asked


def read_result(count=None, **extra):
    return {'configuration': {'reading': {} if count is None else {'decoded_count': count}}, **extra}


@pytest.mark.usefixtures('no_mask_store')
class TestAdoptionOfALoadedDevice:
    def test_the_reading_is_saved_without_a_parameter_read(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(program=LOADED))
        calls = reading_report(monkeypatch)
        catalog, files = object(), []
        monkeypatch.setattr(MaskCatalog, 'from_products', lambda paths: files.append(paths) or catalog)

        answer = adopt(b)

        assert answer.status_code == 200, answer.text
        assert answer.json()['device']['address'] == NEW_ADDRESS
        assert calls == [(b.bus.management, NEW_ADDRESS, catalog)]
        assert [[path.name for path in paths] for paths in files] == [['db.knxprod']]
        assert b.web.ctx.store.meta['history'][-1]['action'] == 'adopt_device'
        assert b.bus.writes == [] and not b.web.edit_lock.locked() and not b.web.bus_lock.locked()

    def test_a_known_device_keeps_its_id(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(program=LOADED, address='1.1.5', device_id=SENSOR))
        reading_report(monkeypatch)

        assert adopt(b).json()['device']['id'] == SENSOR

    def test_the_pending_flag_changes_of_a_replaced_device_are_dropped(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(program=LOADED, address='1.1.5', device_id=SENSOR))
        b.web.ctx.store.save('seed', [], meta_update={'settings': {
            'communication_flag_changes': {f'{SENSOR}/O-1': {'communication': False}}}})
        reading_report(monkeypatch)

        answer = adopt(b)

        assert answer.status_code == 200, answer.text
        assert 'communication_flag_changes' not in b.web.ctx.store.settings

    def test_a_timeout_and_another_read_error_are_told_apart(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(program=LOADED))
        reading_report(monkeypatch, error=TimeoutError())
        silent = adopt(b).json()['detail']
        reading_report(monkeypatch, error=OSError())

        assert adopt(b).json()['detail'] != silent

    def test_a_failed_read_adopts_nothing(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(program=LOADED))
        reading_report(monkeypatch, error=TimeoutError())

        refusal(adopt(b), 422)
        not_adopted(b)

    def test_a_report_that_cannot_be_described_adopts_nothing(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(program=LOADED))
        reading_report(monkeypatch, DeviceReport(0x07B0, None, '', DeviceTables(None, (), frozenset())))

        refusal(adopt(b), 422)
        not_adopted(b)

    def test_the_parameters_are_read_once_after_the_adoption(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(program=LOADED))
        reading_report(monkeypatch)
        asked = parameters_reader(b, read_result(2, object_changes=['one change']))

        answer = adopt(b).json()

        assert asked == [answer['device']['id']]
        assert answer['messages'][-1] == 'one change'
        assert user_text(answer['messages'][-2]) and user_text(answer['messages'][0])

    @pytest.mark.parametrize('count, shown', [(None, 0), (0, 0), (1, 1), (2, 2)],
                             ids=['none', 'zero', 'one', 'two'])
    def test_the_count_of_decoded_parameters_is_told(self, tmp_path, monkeypatch, count, shown):
        b = searched(tmp_path, observed(program=LOADED))
        reading_report(monkeypatch)
        parameters_reader(b, read_result(count))

        answer = adopt(b).json()

        assert answer['messages'][-1] == t_plural('Parameters read: {count} parameter decoded.',
                                                  'Parameters read: {count} parameters decoded.', shown)

    @pytest.mark.parametrize('error', [
        lambda: HTTPException(409, detail='why'), lambda: ValueError('why'), lambda: KeyError('why'),
        lambda: OSError('why'), lambda: TimeoutError('why'),
    ], ids=['http', 'value', 'key', 'os', 'timeout'])
    def test_a_failed_parameter_read_keeps_the_adopted_device(self, tmp_path, monkeypatch, error):
        b = searched(tmp_path, observed(program=LOADED))
        reading_report(monkeypatch)
        parameters_reader(b, error=error())

        answer = adopt(b)

        assert answer.status_code == 200, answer.text
        assert 'why' in answer.json()['messages'][-1] and user_text(answer.json()['messages'][-1])
        assert answer.json()['device']['address'] == NEW_ADDRESS

    def test_a_device_without_product_data_is_not_read_for_parameters(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(program=LOADED))
        reading_report(monkeypatch, DeviceReport(0x07B0, ProgramVersion(2, 5, 1), '',
                                                 DeviceTables(None, (), frozenset())))
        asked = parameters_reader(b, read_result(1))

        assert adopt(b).status_code == 200
        assert asked == []

    def test_a_coupler_is_not_read_for_parameters(self, tmp_path, monkeypatch):
        b = searched(tmp_path, observed(program=None))
        report = IdentityReport(0x0912, '00c5112233aa', {}, '', None, None)
        reading_report(monkeypatch, report)

        def adoption(raw, address, found, directories, *, device_id=None):
            assert found is report
            return adopt_identity_device(raw, address, manufacturer_name='M-00C5', hardware_name='Coupler')

        monkeypatch.setattr(bus_routes, 'adoption_for_report', adoption)
        asked = parameters_reader(b, read_result(1))

        answer = adopt(b)

        assert answer.status_code == 200, answer.text
        assert asked == []
