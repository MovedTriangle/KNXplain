"""The launcher: the landing page, the project list and the one open project."""
import asyncio
import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from configuration.conftest import translated
from knxplain import i18n
from knxplain.projects.editing import EditError
from knxplain.web import launcher as launcher_module
from knxplain.web.app import STATIC
from knxplain.web.launcher import (LANDING_FILES, Launcher, OpenProject, build_project_app, busy_text,
                                   product_directories)
from web.app_data import GATEWAY, isolation, store_in  # noqa: F401

FOREIGN = [(('origin', 'http://evil.invalid'),), (('origin', 'null'),), (('sec-fetch-site', 'cross-site'),),
           (('origin', 'http://testserver'), ('sec-fetch-site', 'cross-site'))]
FOREIGN_IDS = ['foreign origin', 'null origin', 'cross site', 'own origin cross site']


class Apps:
    """A fake build. Each app records its lifespan and answers /ping with its project."""

    def __init__(self):
        self.built, self.log, self.entered, self.busy = [], [], [], False

    def __call__(self, path):
        name = path.parent.name
        self.built.append(path)

        @asynccontextmanager
        async def lifespan(app):
            self.log.append(f'open {name}')
            self.entered.append(app)
            yield
            self.log.append(f'close {name}')

        app = FastAPI(lifespan=lifespan)
        app.state.busy = lambda: self.busy

        @app.get('/{rest:path}')
        def answer(rest: str):
            return {'project': name, 'path': '/' + rest}

        return app


@pytest.fixture
def projects(tmp_path):
    for name in ('first', 'second'):
        store_in(tmp_path / 'projects' / name)
    return tmp_path / 'projects'


@pytest.fixture
def apps():
    return Apps()


@pytest.fixture
def launcher(projects, apps):
    return Launcher(projects, build=apps)


@pytest.fixture
def client(launcher):
    with TestClient(launcher) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def german(monkeypatch):
    monkeypatch.setitem(i18n._state, 'language', 'de')


async def post(app, path):
    """The status of a POST without a body, sent inside the running event loop (TestClient has a loop of its own)."""
    sent = []

    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    async def send(message):
        sent.append(message)

    await app({'type': 'http', 'http_version': '1.1', 'method': 'POST', 'scheme': 'http', 'path': path,
               'raw_path': path.encode(), 'query_string': b'', 'root_path': '', 'headers': [(b'host', b'testserver')],
               'server': ('testserver', 80), 'client': ('test', 1)}, receive, send)
    return sent[0]['status']


def refused_answer(answer, status):
    assert answer.status_code == status, answer.text
    return answer.json()['detail']


def in_german(detail, **placeholders):
    """The answer is a German catalogue text. `placeholders` name the values that the text holds."""
    for name, value in placeholders.items():
        detail = detail.replace(value, '{%s}' % name)
    return detail in i18n.catalog('de').values()


class TestBuildProjectApp:
    def arguments(self, tmp_path, monkeypatch):
        calls = []
        monkeypatch.setattr(launcher_module, 'create_app',
                            lambda *args, **kwargs: calls.append((args, kwargs)) or 'app')
        store = store_in(tmp_path / 'p')

        assert build_project_app(store.path) == 'app'

        (args, kwargs), = calls
        return store, args, kwargs

    def test_without_variables_every_file_lies_in_the_project_folder(self, tmp_path, monkeypatch):
        store, args, kwargs = self.arguments(tmp_path, monkeypatch)

        model, gateway, draft, scan, products, discovery = args
        assert model.project_data()['info'] == {'name': 'House'}
        assert gateway is None
        assert (draft, scan, discovery) == tuple(
            store.folder / name for name in ('draft.json', 'scan.json', 'discovery.json'))
        assert products == [store.product_data_folder]
        assert set(kwargs) == {'store', 'configuration_path'}
        assert kwargs['store'].path == store.path
        assert kwargs['configuration_path'] == store.folder / 'configuration-draft.json'

    def test_the_variables_override_the_paths_and_the_gateway(self, tmp_path, monkeypatch):
        names = ['DRAFT', 'SCAN', 'DISCOVERY', 'CONFIGURATION_DRAFT']
        for name in names:
            monkeypatch.setenv(f'KNXPLAIN_{name}', str(tmp_path / name.lower()))
        monkeypatch.setenv('KNXPLAIN_GATEWAY', GATEWAY)

        _, args, kwargs = self.arguments(tmp_path, monkeypatch)

        assert args[1] == GATEWAY
        assert [args[2], args[3], args[5], kwargs['configuration_path']] == [tmp_path / n.lower() for n in names]

    def test_an_empty_gateway_variable_means_none(self, tmp_path, monkeypatch):
        monkeypatch.setenv('KNXPLAIN_GATEWAY', '')

        _, args, _ = self.arguments(tmp_path, monkeypatch)

        assert args[1] is None

    def test_the_product_folders_are_those_of_the_project(self, tmp_path):
        store = store_in(tmp_path)

        assert product_directories(store) == [store.product_data_folder]

    def test_the_launcher_builds_real_project_apps_by_default(self, tmp_path):
        assert Launcher(tmp_path)._build is build_project_app


def routed(launcher, path):
    """Where the launcher sends a request: ('api' or 'project', path, raw path)."""
    seen = []

    def target(name):
        async def app(scope, receive, send):
            seen.append((name, scope['path'], scope.get('raw_path')))

        return app

    launcher.api = target('api')
    if launcher.active is not None:
        launcher.active.app = target('project')
    asyncio.run(launcher({'type': 'http', 'path': path, 'raw_path': path.encode()}, None, None))
    return seen[0]


class TestRouting:
    @pytest.mark.parametrize('path', ['/', '/index.html', '/v2', '/v2/', '/v2/index.html'])
    def test_without_a_project_the_start_pages_show_the_project_list(self, tmp_path, path):
        assert routed(Launcher(tmp_path), path) == ('api', '/projects', b'/projects')

    def test_without_a_project_every_path_stays_with_the_launcher(self, tmp_path):
        assert routed(Launcher(tmp_path), '/api/status') == ('api', '/api/status', b'/api/status')

    @pytest.mark.parametrize('path', [*LANDING_FILES, '/i18n.js', '/api/projects', '/api/projects/close',
                                      '/api/projects/x/open'])
    def test_the_landing_paths_stay_with_the_launcher(self, tmp_path, path):
        launcher = Launcher(tmp_path)
        launcher.active = OpenProject('x', None, None)

        assert routed(launcher, path)[:2] == ('api', path)

    @pytest.mark.parametrize('path', ['/', '/index.html', '/v2/', '/api/status', '/api/projectsX', '/api/project'])
    def test_with_a_project_every_other_path_goes_to_it(self, tmp_path, path):
        launcher = Launcher(tmp_path)
        launcher.active = OpenProject('x', None, None)

        assert routed(launcher, path)[:2] == ('project', path)


def lifespan(launcher, *types):
    queue, sent = [{'type': kind} for kind in types], []

    async def receive():
        return queue.pop(0)

    async def send(message):
        sent.append(message)

    asyncio.run(launcher({'type': 'lifespan'}, receive, send))
    return sent


class TestLifespan:
    def test_without_a_start_project_nothing_is_opened(self, projects, apps):
        sent = lifespan(Launcher(projects, build=apps), 'lifespan.startup', 'lifespan.shutdown')

        assert sent == [{'type': 'lifespan.startup.complete'}, {'type': 'lifespan.shutdown.complete'}]
        assert apps.log == []

    def test_the_start_project_is_open_until_the_shutdown(self, projects, apps):
        launcher = Launcher(projects, projects / 'first' / 'project.json', apps)

        lifespan(launcher, 'lifespan.startup', 'other', 'lifespan.shutdown')

        assert apps.log == ['open first', 'close first'] and launcher.active is None

    def test_a_start_project_that_cannot_be_opened_fails_the_start(self, projects, apps, caplog):
        launcher = Launcher(projects, projects / 'missing' / 'project.json', apps)

        with caplog.at_level(logging.ERROR, 'knxplain'):
            sent = lifespan(launcher, 'lifespan.startup')

        message, = sent
        assert message['type'] == 'lifespan.startup.failed' and message['message']
        assert message['message'] != 'None'
        record, = caplog.records
        assert record.exc_info and record.getMessage()
        assert apps.built == []


class TestOpen:
    def path(self, projects, name):
        return projects / name / 'project.json'

    def test_opening_another_project_closes_the_open_one_first(self, projects, apps, launcher):
        async def scenario():
            first = await launcher._open(self.path(projects, 'first'))
            second = await launcher._open(self.path(projects, 'second'))
            return first, second

        assert asyncio.run(scenario()) == ('first', 'second')
        assert apps.log == ['open first', 'close first', 'open second']
        assert launcher.active.slug == 'second'

    def test_the_open_project_is_not_built_again(self, projects, apps, launcher):
        async def scenario():
            await launcher._open(self.path(projects, 'first'))
            apps.busy = True
            return await launcher._open(self.path(projects, 'first'))

        assert asyncio.run(scenario()) == 'first'
        assert apps.built == [self.path(projects, 'first')]

    def test_an_unreadable_project_leaves_the_open_one(self, projects, apps, launcher):
        self.path(projects, 'second').write_text('{')

        async def scenario():
            await launcher._open(self.path(projects, 'first'))
            with pytest.raises(ValueError):
                await launcher._open(self.path(projects, 'second'))

        asyncio.run(scenario())

        assert launcher.active.slug == 'first' and apps.log == ['open first']

    def test_a_running_job_keeps_the_open_project(self, projects, apps, launcher):
        async def scenario():
            await launcher._open(self.path(projects, 'first'))
            apps.busy = True
            with pytest.raises(EditError) as caught:
                await launcher._open(self.path(projects, 'second'))
            return caught.value

        error = asyncio.run(scenario())

        assert translated(error.args[0])
        assert launcher.active.slug == 'first' and apps.built == [self.path(projects, 'first')]

    @pytest.fixture
    def slow_to_close(self, apps, launcher):
        def build(path):
            app = apps(path)
            inner = app.router.lifespan_context

            @asynccontextmanager
            async def lifespan(started):
                async with inner(started):
                    yield
                    await asyncio.sleep(0)  # as a bus disconnect does

            app.router.lifespan_context = lifespan
            return app

        launcher._build = build

    @pytest.mark.usefixtures('slow_to_close')
    def test_a_close_during_a_switch_waits_and_closes_the_new_project(self, projects, launcher):
        async def scenario():
            await launcher._open(self.path(projects, 'first'))
            switch = asyncio.create_task(launcher._open(self.path(projects, 'second')))
            await asyncio.sleep(0)  # the switch closes the first project now
            status = await post(launcher, '/api/projects/close')
            await switch
            return status

        assert asyncio.run(scenario()) == 200
        assert launcher.active is None

    @pytest.mark.usefixtures('slow_to_close')
    def test_two_opens_at_once_leave_no_app_behind(self, projects, apps, launcher):
        store_in(projects / 'third')

        async def scenario():
            await launcher._open(self.path(projects, 'first'))
            await asyncio.gather(launcher._open(self.path(projects, 'second')),
                                 launcher._open(self.path(projects, 'third')))
            await launcher._close()

        asyncio.run(scenario())

        opened = sorted(entry.split()[1] for entry in apps.log if entry.startswith('open'))
        closed = sorted(entry.split()[1] for entry in apps.log if entry.startswith('close'))
        assert closed == opened

    def test_closing_twice_closes_once(self, projects, apps, launcher):
        async def scenario():
            await launcher._open(self.path(projects, 'first'))
            await launcher._close()
            await launcher._close()

        asyncio.run(scenario())

        assert apps.log == ['open first', 'close first']


class TestLandingPage:
    @pytest.mark.parametrize('path, name', sorted(LANDING_FILES.items()), ids=sorted(LANDING_FILES))
    def test_each_landing_file_is_served_from_the_package(self, client, path, name):
        answer = client.get(path)

        assert answer.status_code == 200 and answer.content == (STATIC / name).read_bytes()

    def test_html_is_never_cached_and_the_language_script_is_served(self, client):
        assert client.get('/').headers['cache-control'] == 'no-cache'
        assert b'KNXPLAIN_I18N' in client.get('/i18n.js').content

    def test_the_api_is_named(self, launcher):
        assert launcher.api.title == 'knxplain projects'

    @pytest.mark.parametrize('method', ['get', 'post', 'put', 'patch', 'delete'])
    def test_without_a_project_every_other_request_is_refused(self, client, method):
        detail = refused_answer(client.request(method, '/api/status'), 409)

        assert in_german(detail)


class TestProjectList:
    def test_the_list_names_the_open_project(self, client):
        before = client.get('/api/projects').json()
        client.post('/api/projects/second/open')
        after = client.get('/api/projects').json()

        assert [row['slug'] for row in before['projects']] == ['first', 'second']
        assert before['active'] is None and after['active'] == 'second'

    def test_a_new_project_is_created(self, client, projects):
        answer = client.post('/api/projects', json={'name': 'New House'})

        assert answer.status_code == 201 and answer.json() == {'slug': 'new-house'}
        assert (projects / 'new-house' / 'project.json').is_file()

    def test_a_project_file_is_imported(self, client, projects):
        content = (projects / 'first' / 'project.json').read_bytes()

        answer = client.post('/api/projects/import/file', content=content)

        assert answer.status_code == 201
        assert (projects / answer.json()['slug'] / 'project.json').is_file()

    def test_a_project_folder_is_imported(self, client, projects, tmp_path):
        source = store_in(tmp_path / 'elsewhere').folder

        answer = client.post('/api/projects/import/folder', json={'path': str(source)})

        assert answer.status_code == 201
        assert (projects / answer.json()['slug'] / 'project.json').is_file()

    def test_a_refused_import_is_a_422(self, client):
        detail = refused_answer(client.post('/api/projects/import/file', content=b'{'), 422)

        assert detail

    @pytest.mark.parametrize('path, body', [('/api/projects', {'name': 'x', 'other': 1}),
                                            ('/api/projects/import/folder', {'path': 'x', 'other': 1})],
                             ids=['create', 'folder'])
    def test_unknown_fields_are_refused(self, client, projects, path, body):
        assert client.post(path, json=body).status_code == 422
        assert sorted(p.name for p in projects.iterdir()) == ['first', 'second']

    @pytest.mark.parametrize('headers', FOREIGN, ids=FOREIGN_IDS)
    @pytest.mark.parametrize('path', ['/api/projects', '/api/projects/import/file', '/api/projects/import/folder',
                                      '/api/projects/close', '/api/projects/second/open'])
    def test_another_website_changes_nothing(self, client, projects, apps, path, headers):
        client.post('/api/projects/first/open')
        source = store_in(projects.parent / 'elsewhere').folder
        body = {'/api/projects': {'name': 'New'}, '/api/projects/import/folder': {'path': str(source)}}.get(path)
        content = (projects / 'first' / 'project.json').read_bytes() if path.endswith('file') else None

        answer = client.post(path, headers=dict(headers), json=body, content=content)

        detail = refused_answer(answer, 403)
        assert in_german(detail)
        assert sorted(p.name for p in projects.iterdir()) == ['first', 'second']
        assert apps.log == ['open first']

    def test_the_own_page_may_change(self, client):
        answer = client.post('/api/projects/first/open',
                             headers={'origin': 'http://testserver', 'sec-fetch-site': 'same-origin'})

        assert answer.json() == {'active': 'first'}


class TestOpenAndClose:
    def test_the_open_project_answers_until_it_is_closed(self, client, apps):
        client.post('/api/projects/first/open')
        inside = client.get('/api/status').json()

        closed = client.post('/api/projects/close')

        assert inside == {'project': 'first', 'path': '/api/status'}
        assert closed.json() == {'active': None}
        assert apps.log == ['open first', 'close first']
        assert client.get('/api/status').status_code == 409

    def test_closing_without_a_project_is_fine(self, client):
        assert client.post('/api/projects/close').json() == {'active': None}

    def test_a_running_job_refuses_close_and_switch(self, client, apps):
        client.post('/api/projects/first/open')
        apps.busy = True

        details = [refused_answer(client.post(path), 422)
                   for path in ('/api/projects/close', '/api/projects/second/open')]

        assert details[0] == details[1] and apps.log == ['open first']
        assert client.get('/api/projects').json()['active'] == 'first'

    def test_an_unknown_project_is_a_404(self, client, apps):
        detail = refused_answer(client.post('/api/projects/missing/open'), 404)

        assert detail and apps.built == []

    @pytest.mark.parametrize('failure', [ValueError, OSError], ids=['value', 'os'])
    def test_a_project_that_cannot_be_built_is_a_422_with_the_reason(self, client, launcher, failure):
        def build(path):
            raise failure('broken')

        launcher._build = build

        answer = client.post('/api/projects/first/open')

        reason = refused_answer(answer, 422)
        assert 'broken' in reason and in_german(reason, error='broken')
        assert launcher.active is None

    def test_a_refusal_while_building_keeps_its_own_text(self, client, launcher):
        def build(path):
            raise EditError('own text')

        launcher._build = build

        answer = client.post('/api/projects/first/open')

        assert answer.status_code == 422 and answer.json() == {'detail': 'own text'}

    def test_the_texts_for_the_user_are_translated(self):
        assert translated(busy_text())

    @pytest.mark.parametrize('headers', FOREIGN, ids=FOREIGN_IDS)
    def test_the_refusal_of_another_website_is_translated(self, headers):
        request = SimpleNamespace(headers={'host': 'testserver', **dict(headers)})

        with pytest.raises(HTTPException) as caught:
            launcher_module._same_origin_only(request)

        assert caught.value.status_code == 403 and translated(caught.value.detail)

    def test_the_lifespan_of_a_project_gets_its_app(self, client, apps):
        client.post('/api/projects/first/open')

        assert apps.entered == [client.app.active.app]
