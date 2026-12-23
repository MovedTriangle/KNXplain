"""WebContext: the state that all routes share, its guards and its bus connection."""
import asyncio
import json
import threading
from contextlib import AsyncExitStack
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from configuration.conftest import translated
from configuration.service_fixtures import DEVICE
from knxplain.i18n import language, set_language, using_language
from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.function_groups import GroupConflict
from knxplain.projects.model import ProjectModel
from knxplain.projects.object_flags import FlagConflict
from knxplain.web import context as context_module
from knxplain.web.context import CLIENT_QUEUE_SIZE, Hub, bus_busy_text, lock_off_loop
from web.app_data import GATEWAY, STORED_GATEWAY, FakeBus, build, isolation, store_in  # noqa: F401

GUARD_S = 5


def status_of(call):
    with using_language('de'), pytest.raises(HTTPException) as caught:
        call()
    return caught.value


class TestHub:
    def test_every_subscriber_gets_the_message_and_an_unsubscribed_one_not(self):
        async def scenario():
            hub = Hub()
            first, second = hub.subscribe(), hub.subscribe()
            hub.publish({'n': 1})
            hub.unsubscribe(second)
            hub.publish({'n': 2})
            return first.qsize(), second.qsize(), first.get_nowait()

        assert asyncio.run(scenario()) == (2, 1, {'n': 1})

    def test_a_full_queue_drops_the_message_and_serves_the_others(self):
        async def scenario():
            hub = Hub()
            slow = hub.subscribe()
            for number in range(CLIENT_QUEUE_SIZE):
                hub.publish({'n': number})
            fresh = hub.subscribe()
            hub.publish({'n': 'last'})
            return slow.qsize(), fresh.get_nowait()

        assert asyncio.run(scenario()) == (CLIENT_QUEUE_SIZE, {'n': 'last'})

    def test_unsubscribing_twice_is_no_error(self):
        async def scenario():
            hub = Hub()
            queue = hub.subscribe()
            hub.unsubscribe(queue)
            hub.unsubscribe(queue)

        asyncio.run(scenario())


class TestLockOffLoop:
    def test_waiting_for_a_held_lock_keeps_the_loop_running(self):
        lock = threading.Lock()
        lock.acquire()
        safety = threading.Timer(GUARD_S, lambda: lock.locked() and lock.release())
        safety.start()

        async def scenario():
            async def release_from_the_loop():
                await asyncio.sleep(0)
                released_here.append(True)
                lock.release()

            task = asyncio.create_task(release_from_the_loop())
            async with lock_off_loop(lock):
                held = lock.locked()
            await task
            return held

        released_here = []
        held = asyncio.run(scenario())
        safety.cancel()

        assert held and released_here and not lock.locked()

    def test_a_cancelled_waiter_hands_the_lock_back(self):
        class Observed:
            def __init__(self):
                self.inner, self.waiting, self.releases = threading.Lock(), threading.Event(), []
                self.inner.acquire()

            def acquire(self):
                self.waiting.set()
                return self.inner.acquire(timeout=GUARD_S)

            def release(self):
                self.releases.append(True)
                self.inner.release()

        lock = Observed()

        async def enter():
            async with lock_off_loop(lock):
                raise AssertionError('a cancelled waiter must not enter')

        async def scenario():
            waiter = asyncio.create_task(enter())
            await asyncio.to_thread(lock.waiting.wait, GUARD_S)
            waiter.cancel()
            cancelled = await asyncio.gather(waiter, return_exceptions=True)
            lock.inner.release()  # the waiting thread takes it now and must give it back
            for _ in range(500):
                if lock.releases:
                    break
                await asyncio.sleep(.005)
            return cancelled[0]

        outcome = asyncio.run(scenario())

        assert isinstance(outcome, asyncio.CancelledError)
        assert lock.releases == [True] and not lock.inner.locked()

    def test_an_error_inside_the_block_releases_the_lock(self):
        lock = threading.Lock()

        async def scenario():
            with pytest.raises(KeyError):
                async with lock_off_loop(lock):
                    raise KeyError('x')

        asyncio.run(scenario())

        assert not lock.locked()

    def test_the_context_lends_its_edit_lock(self, tmp_path):
        web = build(store_in(tmp_path))

        async def scenario():
            async with web.edit_lock_off_loop():
                return web.edit_lock.locked()

        assert asyncio.run(scenario()) is True
        assert not web.edit_lock.locked()


class TestCreate:
    def test_without_a_model_and_a_store_it_refuses(self):
        with pytest.raises(ValueError):
            build()

    def test_a_model_without_a_store_gives_a_read_only_context(self, tmp_path):
        model = ProjectModel(store_in(tmp_path).data)

        web = build(model=model, products=[tmp_path / 'p'])

        assert web.ctx.model is model and web.draft.model.project_data() == model.project_data()
        assert not web.ctx.editable
        assert web.products == [tmp_path / 'p'] and web.configuration.products == [tmp_path / 'p']
        assert web.configuration.path is None and web.configuration.profiles_directory is None
        assert web.link == {'stack': None, 'locked': False, 'host': None}
        assert web.state == {'bus': None} and web.dropped_plans == []

    def test_no_products_give_an_empty_list_to_the_configuration(self, tmp_path):
        web = build(model=ProjectModel(store_in(tmp_path).data))

        assert web.products is None and web.configuration.products == []

    def test_a_store_brings_its_model_its_products_and_its_profiles(self, tmp_path):
        store = store_in(tmp_path)

        web = build(store, products=[tmp_path / 'ignored'])

        assert web.ctx.model.real_devices() == [DEVICE] and web.ctx.editable
        assert web.products == [store.product_data_folder]
        assert web.configuration.products == [store.product_data_folder]
        assert web.configuration.profiles_directory == store.device_profiles_folder

    def test_given_folders_and_paths_are_used(self, tmp_path):
        store = store_in(tmp_path / 'p')

        web = build(store, draft_path=tmp_path / 'draft.json', configuration_path=tmp_path / 'c.json',
                    profiles_directory=tmp_path / 'profiles', scan_path=tmp_path / 'scan.json',
                    discovery_path=tmp_path / 'discovery.json')

        assert web.configuration.path == tmp_path / 'c.json'
        assert web.configuration.profiles_directory == tmp_path / 'profiles'
        assert web.draft._path == tmp_path / 'draft.json'
        assert web.scan._path == tmp_path / 'scan.json'
        assert web.discovery._path == tmp_path / 'discovery.json'
        assert web.discovery._products == [store.product_data_folder]

    def test_the_configuration_draft_lies_next_to_the_link_draft_by_default(self, tmp_path):
        web = build(store_in(tmp_path / 'p'), draft_path=tmp_path / 'drafts' / 'draft.json')

        assert web.configuration.path == tmp_path / 'drafts' / 'configuration-draft.json'

    def test_the_configuration_follows_the_project_and_the_link_draft(self, tmp_path):
        def source(address):
            return b'application'

        web = build(store_in(tmp_path), project_application_source=source)
        planned = object()

        web.draft._model = planned

        assert web.configuration.model() is web.ctx.model
        assert web.configuration.effective_model() is planned
        assert web.configuration.project_application_source is source

    @pytest.mark.parametrize('setup, rewrites', [
        ({'state': 'running', 'start_mode': 'fresh'}, True),
        ({'state': 'done', 'start_mode': 'relink'}, True),
        ({'state': 'done', 'start_mode': 'adopt'}, False),
        ({'state': 'done'}, False),
    ], ids=['fresh', 'relink', 'adopt', 'none'])
    def test_stale_links_are_rewritten_only_after_a_start_with_new_links(self, tmp_path, setup, rewrites):
        web = build(store_in(tmp_path, settings={'setup': setup}))

        assert web.configuration.rewrite_stale_links() is rewrites

    def test_a_project_without_a_store_never_rewrites_links(self, tmp_path):
        web = build(model=ProjectModel(store_in(tmp_path).data))

        assert web.configuration.rewrite_stale_links() is False

    @pytest.mark.parametrize('stored, given, bus, locked, host', [
        (STORED_GATEWAY, None, True, False, STORED_GATEWAY),
        (STORED_GATEWAY, GATEWAY, True, True, GATEWAY),
        (None, None, True, False, None),
        (None, GATEWAY, True, True, GATEWAY),
        (STORED_GATEWAY, GATEWAY, False, True, None),
        (STORED_GATEWAY, None, False, True, None),
        (STORED_GATEWAY, '', True, False, STORED_GATEWAY),
    ], ids=['stored', 'given wins', 'none', 'given only', 'no bus given', 'no bus stored', 'empty given'])
    def test_the_gateway_of_the_link(self, tmp_path, stored, given, bus, locked, host):
        store = store_in(tmp_path, gateway=stored)

        web = build(store, gateway_ip=given, bus=bus)

        assert web.link == {'stack': None, 'locked': locked, 'host': host}

    def test_the_bus_is_allowed_by_default(self, tmp_path):
        assert build(store_in(tmp_path), gateway_ip=GATEWAY).link['host'] == GATEWAY

    def test_the_services_share_the_bus_the_locks_and_the_draft(self, tmp_path):
        web = build(store_in(tmp_path), draft_path=tmp_path / 'draft.json', gateway_ip=GATEWAY)
        bus = FakeBus()
        web.state['bus'] = bus
        commissioning, programming = web.commissioning, web.programming

        assert commissioning.ctx is web.ctx and programming.ctx is web.ctx
        assert commissioning.configuration is web.configuration and programming.configuration is web.configuration
        assert commissioning.draft is web.draft
        assert commissioning.draft_path == tmp_path / 'draft.json'
        assert commissioning.connected_bus() is bus and programming.connected_bus() is bus
        assert commissioning.publication_lock is web.edit_lock
        assert commissioning.bus_available() is True and programming.bus_available() is True
        assert web.controls._bus() is bus and web.controls._model() is web.ctx.model
        assert web.scan._model is web.ctx.model and web.discovery._model is web.ctx.model

    def test_a_set_gateway_allows_bus_jobs_before_the_first_connection(self, tmp_path):
        web = build(store_in(tmp_path), gateway_ip=GATEWAY)

        assert web.connected_bus() is None
        assert web.commissioning.bus_available() is True and web.programming.bus_available() is True
        assert isinstance(web.hub, Hub)

    def test_the_programming_service_gets_the_locks_the_draft_and_the_draft_path(self, tmp_path, monkeypatch):
        calls = []
        real = context_module.Programming

        def spy(*args, **kwargs):
            calls.append((args, kwargs))
            return real(*args, **kwargs)

        monkeypatch.setattr(context_module, 'Programming', spy)

        web = build(store_in(tmp_path), draft_path=tmp_path / 'draft.json')

        (args, kwargs), = calls
        assert args[2] == tmp_path / 'draft.json'
        assert args[4] is web.bus_lock and args[5] is web.edit_lock and args[6] is web.draft
        assert kwargs['bus_available'] == web.bus_available

    def test_a_finished_publication_is_loaded_again_before_the_drafts(self, tmp_path, monkeypatch):
        store = store_in(tmp_path / 'p')
        stale = ProjectModel(store.data)
        calls = []
        monkeypatch.setattr(context_module, 'recover_local_files', lambda *args: calls.append(args) or True)

        web = build(store, model=stale, draft_path=tmp_path / 'draft.json')

        assert web.ctx.model is not stale
        assert calls == [(store, tmp_path / 'configuration-draft.json', tmp_path / 'draft.json')]

    def test_without_a_recovery_the_given_model_stays(self, tmp_path):
        store = store_in(tmp_path)
        model = ProjectModel(store.data)

        assert build(store, model=model).ctx.model is model

    def test_a_project_change_reaches_the_context(self, tmp_path):
        web = build(store_in(tmp_path))
        bus = FakeBus()
        web.state['bus'] = bus

        web.ctx.apply('edit', ['x'], web.ctx.store.data)

        assert bus.mappings == [web.ctx.model.dpt_mapping]


class TestBusState:
    def test_a_context_without_a_bus_has_no_connected_bus(self, tmp_path):
        assert build(store_in(tmp_path)).connected_bus() is None

    def test_only_a_connected_bus_counts(self, tmp_path):
        web = build(store_in(tmp_path))
        web.state['bus'] = bus = FakeBus()
        assert web.connected_bus() is bus

        bus.connected = False

        assert web.connected_bus() is None

    @pytest.mark.parametrize('host, available', [(GATEWAY, True), (None, False), ('', False)],
                             ids=['set', 'none', 'empty'])
    def test_the_bus_is_available_with_a_gateway(self, tmp_path, host, available):
        web = build(store_in(tmp_path))
        web.link['host'] = host

        assert web.bus_available() is available

    @pytest.mark.parametrize('running', ['scan', 'discovery', 'lock', 'programming', 'batch', 'refresh'])
    def test_each_owner_of_the_bus_makes_it_busy(self, tmp_path, running):
        web = build(store_in(tmp_path))
        web.scan = SimpleNamespace(running=running == 'scan')
        web.discovery = SimpleNamespace(running=running == 'discovery')
        web.bus_lock = SimpleNamespace(locked=lambda: running == 'lock')
        web.programming = SimpleNamespace(busy=running == 'programming', batch_running=running == 'batch')
        if running == 'refresh':
            web.refresh['state'] = 'running'

        assert web.bus_busy() is True
        assert web.bus_busy_without_refresh() is (running != 'refresh')

    def test_an_idle_context_is_not_busy(self, tmp_path):
        web = build(store_in(tmp_path))

        assert web.bus_busy() is False and web.bus_busy_without_refresh() is False
        assert web.refresh == {'state': 'idle', 'total': 0, 'done': 0, 'current': None, 'results': [],
                               'started': None, 'finished': None}

    def test_the_busy_text_is_translated(self):
        with using_language('de'):
            assert translated(bus_busy_text())


class Starter:
    """A fake start_bus. It sets `bus` unless `fails` counts down."""

    def __init__(self, fails=0):
        self.calls, self.fails, self.closed, self.languages = [], fails, [], []

    async def __call__(self, stack, host, ctx, hub, state, controls):
        self.calls.append((host, ctx, hub, state, controls))
        self.languages.append(language())
        stack.callback(self.closed.append, host)
        await asyncio.sleep(0)
        if self.fails:
            self.fails -= 1
            return
        state['bus'] = FakeBus()


def connecting(tmp_path, starter, host=GATEWAY):
    return build(store_in(tmp_path), gateway_ip=host, start_bus=starter)


class TestEnsureBus:
    def test_without_a_gateway_there_is_no_bus_and_no_start(self, tmp_path):
        starter = Starter()
        web = connecting(tmp_path, starter, host=None)

        assert asyncio.run(web.ensure_bus()) is None
        assert starter.calls == []

    def test_a_connected_bus_without_a_gateway_is_returned(self, tmp_path):
        web = connecting(tmp_path, Starter(), host=None)
        web.state['bus'] = bus = FakeBus()

        assert asyncio.run(web.ensure_bus()) is bus

    def test_two_actions_at_once_connect_once(self, tmp_path):
        starter = Starter()
        web = connecting(tmp_path, starter)

        async def twice():
            return await asyncio.gather(web.ensure_bus(), web.ensure_bus())

        first, second = asyncio.run(twice())

        assert first is second is web.state['bus']
        assert starter.calls == [(GATEWAY, web.ctx, web.hub, web.state, web.controls)]
        assert web.link['stack'] is not None and starter.closed == []

    def test_the_bus_starts_in_the_language_of_the_settings_not_of_the_request(self, tmp_path):
        starter = Starter()
        web = connecting(tmp_path, starter)
        set_language('en')

        async def scenario():
            with using_language('de'):
                await web.ensure_bus()

        asyncio.run(scenario())

        assert starter.languages == ['en']

    def test_a_gateway_that_does_not_answer_is_a_409_and_the_next_action_tries_again(self, tmp_path):
        starter = Starter(fails=1)
        web = connecting(tmp_path, starter)

        refusal = status_of(lambda: asyncio.run(web.ensure_bus()))

        assert refusal.status_code == 409 and translated(refusal.detail) and GATEWAY in refusal.detail
        assert web.link['stack'] is None and starter.closed == [GATEWAY]
        assert not web.connect_lock.locked()
        assert asyncio.run(web.ensure_bus()) is web.state['bus']
        assert len(starter.calls) == 2

    def test_a_dead_connection_is_closed_before_the_new_one(self, tmp_path):
        starter = Starter()
        web = connecting(tmp_path, starter)

        async def scenario():
            first = await web.ensure_bus()
            first.connected = False
            return first, await web.ensure_bus()

        first, second = asyncio.run(scenario())

        assert first is not second and len(starter.calls) == 2 and starter.closed == [GATEWAY]


class TestSetGateway:
    def test_the_old_connection_ends_and_the_new_host_is_kept(self, tmp_path):
        starter = Starter()
        web = connecting(tmp_path, starter)

        async def scenario():
            await web.ensure_bus()
            await web.set_gateway('other.invalid')

        asyncio.run(scenario())

        assert starter.closed == [GATEWAY]
        assert web.state['bus'] is None and web.link['stack'] is None and web.link['host'] == 'other.invalid'

    def test_disconnecting_without_a_connection_clears_the_bus(self, tmp_path):
        web = connecting(tmp_path, Starter())
        web.state['bus'] = FakeBus()

        asyncio.run(web.disconnect_bus())

        assert web.state['bus'] is None and web.link['stack'] is None

    def test_disconnect_closes_the_stack_once(self, tmp_path):
        web = connecting(tmp_path, Starter())
        closed = []

        async def scenario():
            web.link['stack'] = stack = AsyncExitStack()
            stack.callback(closed.append, 1)
            await web.disconnect_bus()
            await web.disconnect_bus()

        asyncio.run(scenario())

        assert closed == [1]


def jobs(*, address_busy=False, address_jobs=(), busy=False, pending=()):
    return (SimpleNamespace(busy=address_busy, jobs=lambda: list(address_jobs)),
            SimpleNamespace(busy=busy, pending=lambda: list(pending), batch_running=False))


JOB_STATES = ['address busy', 'address job', 'programming busy', 'pending']


def with_jobs(web, state):
    web.commissioning, web.programming = jobs(
        address_busy=state == 'address busy', address_jobs=[1] if state == 'address job' else [],
        busy=state == 'programming busy', pending=[1] if state == 'pending' else [])


class TestChange:
    def test_a_change_is_saved_and_reports_the_dropped_plans(self, tmp_path):
        web = build(store_in(tmp_path))
        web.draft.rebase = lambda model: ['plan a']
        web.configuration.rebase = lambda: ['plan b']
        web.dropped_plans.append('old')
        raw = json.loads(json.dumps(web.ctx.store.data))
        raw['info']['name'] = 'Villa'

        report = web.change('rename', ['renamed'], raw, {'settings': {'x': 1}})

        assert report == {'messages': ['renamed'], 'dropped_plans': ['plan a', 'plan b']}
        assert web.ctx.store.data['info']['name'] == 'Villa'
        assert web.ctx.store.settings == {'x': 1}
        assert web.ctx.store.meta['history'][-1]['action'] == 'rename'
        web.dropped_plans.clear()
        assert report['dropped_plans'] == ['plan a', 'plan b']

    @pytest.mark.parametrize('state', JOB_STATES)
    def test_an_open_device_job_refuses_every_change(self, tmp_path, state):
        web = build(store_in(tmp_path))
        with_jobs(web, state)
        before = web.ctx.store.path.read_bytes()
        web.dropped_plans.append('old')

        refusal = status_of(lambda: web.change('rename', ['x'], web.ctx.store.data))

        assert refusal.status_code == 409 and translated(refusal.detail)
        assert web.ctx.store.path.read_bytes() == before and web.dropped_plans == ['old']

    def test_a_project_that_cannot_be_saved_is_a_422(self, tmp_path, monkeypatch):
        web = build(store_in(tmp_path))

        def refuse(*args):
            raise ValueError('broken project')

        monkeypatch.setattr(web.ctx, 'apply', refuse)

        refusal = status_of(lambda: web.change('rename', ['x'], {}))

        assert refusal.status_code == 422 and refusal.detail == 'broken project'
        assert isinstance(refusal.__cause__, ValueError)


def failing(error):
    def operation(raw):
        raise error

    return operation


class TestEdit:
    @pytest.mark.parametrize('error, status', [
        (NotFound, 404), (FlagConflict, 409), (GroupConflict, 409), (EditError, 422),
    ], ids=['not found', 'flags', 'group', 'invalid'])
    def test_each_refusal_of_the_operation_has_its_status(self, tmp_path, error, status):
        web = build(store_in(tmp_path))
        before = web.ctx.store.path.read_bytes()

        refusal = status_of(lambda: web.edit('x', failing(error('why'))))

        assert (refusal.status_code, refusal.detail) == (status, 'why')
        assert isinstance(refusal.__cause__, error)
        assert web.ctx.store.path.read_bytes() == before and not web.edit_lock.locked()

    def test_the_operation_works_on_the_stored_data_under_the_edit_lock(self, tmp_path):
        web = build(store_in(tmp_path))
        seen = []

        def operation(raw):
            seen.append((raw is web.ctx.store.data, web.edit_lock.locked()))
            changed = json.loads(json.dumps(raw))
            changed['info']['name'] = 'Villa'
            changed['knxplain']['settings'] = {'ignored': True}
            return changed, ['renamed']

        report = web.edit('rename', operation)

        assert seen == [(True, True)] and not web.edit_lock.locked()
        assert report == {'messages': ['renamed'], 'dropped_plans': []}
        assert web.ctx.store.data['info']['name'] == 'Villa' and web.ctx.store.settings == {}

    def test_settings_are_saved_only_on_request(self, tmp_path):
        web = build(store_in(tmp_path))

        def operation(raw):
            changed = json.loads(json.dumps(raw))
            changed['knxplain']['settings'] = {'kept': True}
            return changed, ['settings']

        web.edit('settings', operation, save_settings=True)

        assert web.ctx.store.settings == {'kept': True}

    def test_a_read_only_project_is_not_edited(self, tmp_path):
        web = build(model=ProjectModel(store_in(tmp_path).data))

        refusal = status_of(lambda: web.edit('x', failing(AssertionError('not reached'))))

        assert refusal.status_code == 409 and translated(refusal.detail)


class TestRefuseDummy:
    def test_a_real_device_passes_and_any_dummy_refuses(self, tmp_path):
        web = build(store_in(tmp_path))
        web.ctx.model._raw['devices']['dummy'] = {'hardware_name': 'Dummy'}

        web.refuse_dummy(DEVICE)
        refusal = status_of(lambda: web.refuse_dummy(DEVICE, 'dummy'))

        assert refusal.status_code == 422 and translated(refusal.detail)


class TestConfigurationCall:
    def test_the_answer_of_the_operation_is_returned(self, tmp_path):
        assert build(store_in(tmp_path)).configuration_call(lambda: {'a': 1}) == {'a': 1}

    @pytest.mark.parametrize('busy', ['commissioning', 'programming'])
    def test_a_running_job_refuses_before_the_operation(self, tmp_path, busy):
        web = build(store_in(tmp_path))
        web.commissioning, web.programming = jobs(address_busy=busy == 'commissioning', busy=busy == 'programming')
        called = []

        refusal = status_of(lambda: web.configuration_call(lambda: called.append(1)))

        assert refusal.status_code == 409 and translated(refusal.detail) and called == []

    def test_an_unknown_device_is_a_404(self, tmp_path):
        web = build(store_in(tmp_path))

        refusal = status_of(lambda: web.configuration_call(lambda: {}['missing']))

        assert refusal.status_code == 404 and translated(refusal.detail)
        assert isinstance(refusal.__cause__, KeyError)

    @pytest.mark.parametrize('error', [ValueError, OSError], ids=['value', 'os'])
    def test_an_invalid_request_is_a_422_with_the_text_of_the_error(self, tmp_path, error):
        web = build(store_in(tmp_path))

        def operation():
            raise error('bad')

        refusal = status_of(lambda: web.configuration_call(operation))

        assert (refusal.status_code, refusal.detail) == (422, 'bad')
        assert isinstance(refusal.__cause__, error)


def request(**headers):
    return SimpleNamespace(headers={'host': 'testserver', **{k.replace('_', '-'): v for k, v in headers.items()}})


def allowed(web, sent=None, **options):
    web.configuration_write_allowed(sent or request(), **options)


class TestConfigurationWriteAllowed:
    @pytest.mark.parametrize('headers', [
        (), (('origin', 'http://testserver'),), (('sec_fetch_site', 'same-origin'),),
    ], ids=['bare', 'own origin', 'same site'])
    def test_the_own_page_may_write(self, tmp_path, headers):
        allowed(build(store_in(tmp_path)), request(**dict(headers)))

    @pytest.mark.parametrize('headers', [
        (('origin', 'http://evil.invalid'),), (('origin', 'null'),), (('origin', ''),),
        (('sec_fetch_site', 'cross-site'),),
        (('origin', 'http://testserver'), ('sec_fetch_site', 'cross-site')),
    ], ids=['foreign', 'null', 'empty', 'cross site', 'own origin cross site'])
    def test_another_website_may_not_write(self, tmp_path, headers):
        web = build(store_in(tmp_path))

        refusal = status_of(lambda: allowed(web, request(**dict(headers))))

        assert refusal.status_code == 403 and translated(refusal.detail)

    def test_a_read_only_project_answers_first(self, tmp_path):
        web = build(model=ProjectModel(store_in(tmp_path).data))

        refusal = status_of(lambda: allowed(web, request(origin='http://evil.invalid')))

        assert refusal.status_code == 409 and translated(refusal.detail)

    @pytest.mark.parametrize('state', JOB_STATES)
    def test_a_running_or_open_job_refuses(self, tmp_path, state):
        web = build(store_in(tmp_path))
        with_jobs(web, state)

        refusal = status_of(lambda: allowed(web))

        assert refusal.status_code == 409 and translated(refusal.detail)

    @pytest.mark.parametrize('state', ['address job', 'pending'])
    def test_recovery_is_allowed_with_an_unresolved_job(self, tmp_path, state):
        web = build(store_in(tmp_path))
        with_jobs(web, state)

        allowed(web, recovery=True)

    @pytest.mark.parametrize('state', ['address busy', 'programming busy'])
    def test_recovery_still_waits_for_a_running_job(self, tmp_path, state):
        web = build(store_in(tmp_path))
        with_jobs(web, state)

        assert status_of(lambda: allowed(web, recovery=True)).status_code == 409


class TestProjectChanged:
    def test_controls_draft_configuration_scan_and_discovery_follow_the_new_model(self, tmp_path):
        web = build(store_in(tmp_path))
        calls, new = [], SimpleNamespace(dpt_mapping={'1/1/1': 'x'})
        web.controls = SimpleNamespace(reset=lambda: calls.append('controls'))
        web.draft = SimpleNamespace(rebase=lambda model: [('draft', model)])
        web.configuration = SimpleNamespace(rebase=lambda: ['configuration'])
        web.scan = SimpleNamespace(rebind=lambda model: calls.append(('scan', model)))
        web.discovery = SimpleNamespace(rebind=lambda model: calls.append(('discovery', model)))

        web.project_changed(new)

        assert calls == ['controls', ('scan', new), ('discovery', new)]
        assert web.dropped_plans == [('draft', new), 'configuration']

    def test_without_a_bus_nothing_else_happens(self, tmp_path):
        web = build(store_in(tmp_path))

        web.project_changed(web.ctx.model)

        assert web.state['bus'] is None
