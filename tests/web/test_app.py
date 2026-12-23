"""The FastAPI app of one project: its middlewares, the event stream of the bus, the lifespan and the static files."""
import asyncio
import logging
from contextlib import AsyncExitStack
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from configuration.service_fixtures import DEVICE
from knxplain.devices.discovery import DiscoveryService
from knxplain.devices.scan import ScanService
from knxplain.projects.model import ProjectModel
from knxplain.web import app as app_module
from knxplain.web.app import (API_VERSION, PLAIN_FIELDS, ApiVersionHeader, HtmlNoCache, create_app, enrich,
                              enrich_plain)
from web.app_data import GATEWAY, FakeBus, bus_event, isolation, store_in  # noqa: F401


@pytest.fixture
def model(tmp_path):
    return ProjectModel(store_in(tmp_path / 'model').data)


def frontend(tmp_path, monkeypatch, present=True):
    folder = tmp_path / 'frontend'
    folder.mkdir()
    if present:
        (folder / 'index.html').write_text('<p>v2</p>')
        (folder / 'app.js').write_text('1')
    monkeypatch.setattr(app_module, 'FRONTEND_V2', folder)
    return folder


def run_middleware(middleware, scope, messages):
    """The messages that reach the client, and the objects the wrapped app got."""
    sent, seen = [], []

    async def inner(scope, receive, send):
        seen.append((scope, receive, send))
        for message in messages:
            await send(message)

    async def send(message):
        sent.append(message)

    async def receive():
        return {}

    asyncio.run(middleware(inner)(scope, receive, send))
    return sent, seen, send, receive


def start(*headers):
    return {'type': 'http.response.start', 'status': 200, 'headers': list(headers)}


HTML = (b'content-type', b'text/html; charset=utf-8')
BODY = {'type': 'http.response.body', 'body': b'x'}


class TestHtmlNoCache:
    @pytest.mark.parametrize('name', [b'content-type', b'Content-Type'], ids=['lower', 'capital'])
    def test_an_html_answer_gets_exactly_one_no_cache_header(self, name):
        message = start((name, b'text/html'), (b'Cache-Control', b'max-age=60'), (b'x-other', b'1'))

        sent, *_ = run_middleware(HtmlNoCache, {'type': 'http'}, [message, BODY])

        assert sent == [{'type': 'http.response.start', 'status': 200, 'headers': [
            (name, b'text/html'), (b'x-other', b'1'), (b'cache-control', b'no-cache')]}, BODY]

    @pytest.mark.parametrize('headers', [
        ((b'content-type', b'application/json'),),
        ((b'x-kind', b'text/html'),),
        (),
    ], ids=['json', 'other header', 'none'])
    def test_any_other_answer_stays_as_it_is(self, headers):
        sent, *_ = run_middleware(HtmlNoCache, {'type': 'http'}, [start(*headers), BODY])

        assert sent == [start(*headers), BODY]

    def test_a_start_without_headers_passes(self):
        message = {'type': 'http.response.start', 'status': 204}

        sent, *_ = run_middleware(HtmlNoCache, {'type': 'http'}, [message])

        assert sent == [message]

    def test_only_the_start_message_is_changed(self):
        message = {'type': 'http.response.debug', 'headers': [HTML]}

        sent, *_ = run_middleware(HtmlNoCache, {'type': 'http'}, [message])

        assert sent == [message]

    @pytest.mark.parametrize('kind', ['websocket', 'lifespan'])
    def test_other_scopes_go_to_the_app_untouched(self, kind):
        scope = {'type': kind}

        _, seen, send, receive = run_middleware(HtmlNoCache, scope, [])

        assert len(seen) == 1 and seen[0][0] is scope
        assert seen[0][1] is receive and seen[0][2] is send


class TestApiVersionHeader:
    def test_every_answer_carries_the_version_after_its_own_headers(self):
        version = (b'x-knxplain-api', str(API_VERSION).encode())

        sent, *_ = run_middleware(ApiVersionHeader, {'type': 'http'}, [start(HTML), BODY])

        assert sent == [{'type': 'http.response.start', 'status': 200, 'headers': [HTML, version]}, BODY]

    def test_a_start_without_headers_gets_the_version(self):
        sent, *_ = run_middleware(ApiVersionHeader, {'type': 'http'},
                                  [{'type': 'http.response.start', 'status': 204}])

        assert sent == [{'type': 'http.response.start', 'status': 204,
                         'headers': [(b'x-knxplain-api', str(API_VERSION).encode())]}]

    @pytest.mark.parametrize('kind', ['websocket', 'lifespan'])
    def test_other_scopes_go_to_the_app_untouched(self, kind):
        scope = {'type': kind}

        _, seen, send, receive = run_middleware(ApiVersionHeader, scope, [])

        assert len(seen) == 1 and seen[0][0] is scope
        assert seen[0][1] is receive and seen[0][2] is send


class TestEnrich:
    def test_a_write_of_a_known_device_describes_both_ends(self, model):
        message = enrich(model, bus_event())

        assert message == {
            'time': '2026-01-02T03:04:05.678+00:00', 'source': '1.1.4', 'source_device_id': DEVICE,
            'source_name': 'Actuator 1.1.4', 'destination': '1/1/1', 'destination_name': '1/1/1',
            'service': 'Write', 'value': 'On', 'unit': 'u', 'raw': '0x01', 'reactions': []}

    def test_a_write_of_another_sender_lists_the_receivers(self, model):
        message = enrich(model, bus_event(source='1.1.9'))

        assert [row['device'] for row in message['reactions']] == [DEVICE]
        assert message['source_device_id'] is None and message['source_name'] == ''

    @pytest.mark.parametrize('service', ['GroupValueRead', 'GroupValueResponse'], ids=['read', 'response'])
    def test_only_a_write_has_reactions(self, model, service):
        message = enrich(model, bus_event(source='1.1.9', service=service))

        assert message['reactions'] == [] and message['service'] == service.removeprefix('GroupValue')

    def test_an_unknown_group_address_has_no_name(self, model):
        assert enrich(model, bus_event(destination='9/7/7'))['destination_name'] == ''


class TestEnrichPlain:
    def test_the_plain_text_fields_are_added(self, model):
        event = bus_event()

        message = enrich_plain(model, event)

        assert {key: message[key] for key in enrich(model, event)} == enrich(model, event)
        assert set(message) - set(enrich(model, event)) == set(PLAIN_FIELDS) - {'source_name'}
        assert message['plain']

    def test_a_failing_description_gives_empty_fields_and_is_logged(self, model, monkeypatch, caplog):
        def fail(*args):
            raise RuntimeError('boom')

        monkeypatch.setattr(app_module, 'describe_telegram', fail)

        with caplog.at_level(logging.ERROR, 'knxplain'):
            message = enrich_plain(model, bus_event())

        assert {field: message[field] for field in PLAIN_FIELDS} == dict.fromkeys(PLAIN_FIELDS)
        assert message['source'] == '1.1.4'
        record, = caplog.records
        assert '1.1.4' in record.getMessage() and '1/1/1' in record.getMessage() and record.exc_info


class TestPump:
    def test_each_event_reaches_the_controls_and_the_subscribers_with_the_current_model(self, model):
        events = [bus_event(), bus_event(destination='9/7/7')]
        observed, published, asked = [], [], []

        def current():
            asked.append(1)
            return model

        asyncio.run(app_module._pump(FakeBus(events), current, SimpleNamespace(publish=published.append),
                                     SimpleNamespace(observe=observed.append)))

        assert observed == events and len(asked) == 2
        assert published == [enrich_plain(model, event) for event in events]


class Monitor(FakeBus):
    made = None

    def __init__(self, gateway, **options):
        later = datetime.now(timezone.utc) + timedelta(seconds=1)
        super().__init__([bus_event(timestamp=later)])
        self.gateway, self.options = gateway, options

    async def events(self):
        async for event in super().events():
            yield event
        await asyncio.Event().wait()


def monitors(monkeypatch, fails=False):
    made = []

    def create(gateway, **options):
        if fails:
            raise OSError('unreachable')
        made.append(Monitor(gateway, **options))
        return made[-1]

    monkeypatch.setattr(app_module, 'BusMonitor', create)
    return made


class TestStartBus:
    def test_the_monitor_is_entered_and_its_events_are_published_until_the_stack_closes(self, model, monkeypatch):
        made = monitors(monkeypatch)
        published, observed, state = [], [], {'bus': None}
        ctx = SimpleNamespace(model=model)

        async def scenario():
            before = asyncio.all_tasks()
            async with AsyncExitStack() as stack:
                await app_module._start_bus(stack, GATEWAY, ctx, SimpleNamespace(publish=published.append), state,
                                            SimpleNamespace(observe=observed.append))
                pump, = asyncio.all_tasks() - before
                for _ in range(100):
                    if published:
                        break
                    await asyncio.sleep(0)
                running = not pump.done()
            await asyncio.sleep(0)
            return running, pump.cancelled()

        assert asyncio.run(scenario()) == (True, True)
        monitor, = made
        assert monitor.gateway == GATEWAY and monitor.options == {'group_address_dpts': model.dpt_mapping}
        assert state['bus'] is monitor and monitor.entered and monitor.closed
        assert published == [enrich_plain(model, monitor.queued[0])] and observed == monitor.queued

    def test_an_unreachable_gateway_leaves_the_app_without_bus(self, model, monkeypatch, caplog):
        monitors(monkeypatch, fails=True)
        state = {'bus': None}

        async def scenario():
            before = asyncio.all_tasks()
            async with AsyncExitStack() as stack:
                await app_module._start_bus(stack, GATEWAY, SimpleNamespace(model=model), None, state, None)
                return asyncio.all_tasks() - before

        with caplog.at_level(logging.ERROR, 'knxplain'):
            assert asyncio.run(scenario()) == set()

        assert state == {'bus': None}
        record, = caplog.records
        assert GATEWAY in record.getMessage() and record.exc_info


class TestCreateApp:
    def test_every_argument_reaches_the_context(self, tmp_path, monkeypatch):
        calls = []
        real = app_module.WebContext.create

        def spy(**options):
            calls.append(options)
            return real(**options)

        monkeypatch.setattr(app_module.WebContext, 'create', spy)
        store = store_in(tmp_path / 'p')
        given = dict(model=ProjectModel(store.data), gateway_ip=GATEWAY, draft_path=tmp_path / 'd.json',
                     scan_path=tmp_path / 's.json', products=[tmp_path], discovery_path=tmp_path / 'f.json',
                     store=store, configuration_path=tmp_path / 'c.json', profiles_directory=tmp_path / 'pr',
                     project_application_source=lambda address: None, bus=False)

        create_app(**given)
        create_app(store=store)

        assert {key: calls[0][key] for key in given} == given
        assert calls[1]['bus'] is True

    def test_the_app_offers_the_services_of_its_context(self, tmp_path):
        app = create_app(store=store_in(tmp_path), gateway_ip=GATEWAY)

        assert app.title == 'knxplain'
        assert app.state.address_commissioning.ctx is app.state.programming.ctx
        assert app.state.ensure_bus.__self__.commissioning is app.state.address_commissioning
        assert app.state.ensure_bus.__self__.programming is app.state.programming

    def test_the_routes_are_registered_in_their_fixed_order(self, tmp_path, monkeypatch):
        order = []
        names = ['bus', 'project', 'commissioning', 'programming', 'devices', 'building', 'dummies', 'logic',
                 'functions', 'links', 'jobs']
        for name in names:
            module = getattr(app_module, f'{name}_routes')
            monkeypatch.setattr(module, 'register', lambda app, web, name=name: order.append((name, app, web)))
        monkeypatch.setattr(app_module.bus_routes, 'register_stream',
                            lambda app, web: order.append(('stream', app, web)))

        app = create_app(store=store_in(tmp_path))

        web = app.state.ensure_bus.__self__
        assert [row[0] for row in order] == [*names, 'stream']
        assert all(row[1] is app and row[2] is web for row in order)

    def test_the_pages_are_served_with_the_version_and_without_a_cached_html(self, tmp_path, monkeypatch):
        frontend(tmp_path, monkeypatch, present=False)
        client = TestClient(create_app(store=store_in(tmp_path / 'p')))

        page = client.get('/')
        language = client.get('/i18n.js')

        assert page.status_code == 200 and page.content == (app_module.STATIC / 'index.html').read_bytes()
        assert page.headers['cache-control'] == 'no-cache'
        assert page.headers['x-knxplain-api'] == str(API_VERSION)
        assert language.status_code == 200 and b'KNXPLAIN_I18N' in language.content
        assert client.get('/v2/').status_code == 404

    def test_a_published_event_reaches_the_subscribers_with_its_plain_text(self, tmp_path):
        app = create_app(store=store_in(tmp_path))
        web = app.state.ensure_bus.__self__
        published = []
        web.hub.publish = published.append

        app.state.publish_bus_event(bus_event())

        assert published == [enrich_plain(web.ctx.model, bus_event())]

    @pytest.mark.parametrize('source', ['bus', 'commissioning', 'address job', 'pending', None],
                             ids=['bus', 'commissioning', 'address job', 'pending', 'idle'])
    def test_busy_covers_the_bus_and_every_open_job(self, tmp_path, source):
        app = create_app(store=store_in(tmp_path))
        web = app.state.ensure_bus.__self__
        web.bus_busy = lambda: source == 'bus'
        web.commissioning.busy = source == 'commissioning'
        web.commissioning.jobs = lambda: ['job'] if source == 'address job' else []
        web.programming.pending = lambda: ['job'] if source == 'pending' else []

        assert app.state.busy() is (source is not None)

    def test_the_bus_is_started_by_the_function_of_the_module_at_that_time(self, tmp_path, monkeypatch):
        app = create_app(store=store_in(tmp_path), gateway_ip=GATEWAY)
        calls = []

        async def later(stack, host, ctx, hub, state, controls):
            calls.append(host)
            state['bus'] = FakeBus()

        monkeypatch.setattr(app_module, '_start_bus', later)

        asyncio.run(app.state.ensure_bus())

        assert calls == [GATEWAY]


def closing_app(tmp_path, monkeypatch):
    """An app that records what its lifespan closes, with a connected fake bus."""
    closed = []
    monkeypatch.setattr(ScanService, 'cancel', lambda self: closed.append('scan'))
    monkeypatch.setattr(DiscoveryService, 'cancel', lambda self: closed.append('discovery'))

    async def start_bus(stack, host, ctx, hub, state, controls):
        state['bus'] = FakeBus()
        stack.callback(closed.append, 'bus')

    monkeypatch.setattr(app_module, '_start_bus', start_bus)
    app = create_app(store=store_in(tmp_path), gateway_ip=GATEWAY)

    async def close():
        closed.append('programming')

    app.state.programming.close = close
    return app, closed


class TestLifespan:
    def test_the_shutdown_closes_programming_the_bus_and_the_searches(self, tmp_path, monkeypatch):
        app, closed = closing_app(tmp_path, monkeypatch)

        async def scenario():
            async with app.router.lifespan_context(app):
                await app.state.ensure_bus()
                assert closed == []

        asyncio.run(scenario())

        assert closed == ['programming', 'bus', 'discovery', 'scan']

    def test_an_error_while_running_still_closes_everything(self, tmp_path, monkeypatch):
        app, closed = closing_app(tmp_path, monkeypatch)

        async def scenario():
            async with app.router.lifespan_context(app):
                raise KeyError('crash')

        with pytest.raises(KeyError):
            asyncio.run(scenario())

        assert closed == ['programming', 'discovery', 'scan']


class TestInterfaceV2:
    def test_the_root_leads_to_v2_which_is_always_asked_again(self, tmp_path, monkeypatch):
        frontend(tmp_path, monkeypatch)
        app = create_app(store=store_in(tmp_path / 'p'))
        client = TestClient(app, follow_redirects=False)

        root, bare = client.get('/'), client.get('/v2')
        page, script = client.get('/v2/'), client.get('/v2/app.js')

        assert (root.status_code, root.headers['location']) == (307, '/v2/')
        assert (bare.status_code, bare.headers['location']) == (307, '/v2/')
        assert page.status_code == 200 and page.text == '<p>v2</p>'
        assert script.text == '1' and script.headers['cache-control'] == 'no-cache'
        assert {'/', '/v2'}.isdisjoint(app.openapi()['paths'])
        assert client.get('/index.html').status_code == 200
        assert [route.name for route in app.routes if getattr(route, 'path', None) == '/v2'
                and not hasattr(route, 'methods')] == ['v2']

    def test_without_the_folder_there_is_no_v2(self, tmp_path, monkeypatch):
        frontend(tmp_path, monkeypatch, present=False)
        app = FastAPI()

        app_module._mount_v2(app)

        assert not any(getattr(route, 'path', None) in ('/', '/v2') for route in app.routes)
