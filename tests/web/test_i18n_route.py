"""/i18n.js, the language of the programming requests of the command line and the 422 of an invalid body."""
import json

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from pydantic import BaseModel

from knxplain import i18n
from knxplain.web import i18n_route


@pytest.fixture(autouse=True)
def german(monkeypatch):
    monkeypatch.setitem(i18n._state, 'language', 'de')


class Body(BaseModel):
    name: str


def client():
    """The routes of the module and probes that answer with the language of their request."""
    app = FastAPI()
    i18n_route.register(app)

    @app.get('/{path:path}')
    def probe(path: str):
        return {'language': i18n.language()}

    @app.post('/api/body')
    def body(wanted: Body):
        return {}

    @app.post('/api/programming/echo')
    def echo(wanted: Body):
        return {'name': wanted.name, 'language': i18n.language()}

    @app.websocket('/api/programming/socket')
    async def socket(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_json({'language': i18n.language()})
        await websocket.close()

    return TestClient(app)


def asked(path):
    return client().get(path).json()['language']


class TestProgrammingLanguage:
    @pytest.mark.parametrize('path', [
        '/api/programming', '/api/programming/job-1', '/api/programming/batch/preview',
        '/api/devices/abc/configuration', '/api/devices/abc/programming/preview',
    ], ids=['list', 'job', 'batch', 'configuration', 'device preview'])
    def test_a_programming_path_answers_in_english_on_request(self, path):
        assert asked(path + '?language=en') == 'en'
        assert asked(path) == 'de'

    @pytest.mark.parametrize('path', [
        '/api/status', '/api/programmingx', '/x/api/programming', '/api/devices/abc/configuration/x',
        '/api/devices/a/b/configuration', '/api/devices/abc/parameters',
    ], ids=['status', 'longer name', 'prefix', 'below configuration', 'two parts', 'other device path'])
    def test_every_other_path_keeps_the_language_of_knxplain(self, path):
        assert asked(path + '?language=en') == 'de'

    @pytest.mark.parametrize('query', ['language=de', 'language=fr', 'lang=en'], ids=['german', 'other', 'other name'])
    def test_only_english_can_be_asked_for(self, query):
        assert asked(f'/api/programming?{query}') == 'de'

    def test_an_english_request_keeps_its_body(self):
        answer = client().post('/api/programming/echo?language=en', json={'name': 'x'})

        assert answer.json() == {'name': 'x', 'language': 'en'}

    def test_the_language_ends_with_the_request(self):
        asked('/api/programming?language=en')

        assert i18n.language() == 'de'

    def test_a_socket_is_not_changed(self):
        with client().websocket_connect('/api/programming/socket?language=en') as socket:
            assert socket.receive_json() == {'language': 'de'}

    def test_the_start_of_the_app_passes_through(self):
        with client() as running:
            assert running.get('/api/status').status_code == 200


def script_data(text):
    first, second, rest = text.split('\n')
    prefix = 'globalThis.KNXPLAIN_I18N = '
    assert first.startswith(prefix) and first.endswith(';') and rest == ''
    return json.loads(first[len(prefix):-1]), second


class TestScript:
    def test_the_script_holds_language_locale_and_catalog(self):
        answer = client().get('/i18n.js')

        data, page = script_data(answer.text)
        assert data == {'language': 'de', 'locale': 'de-DE', 'catalog': i18n.catalog('de')}
        assert page == 'if (typeof document !== "undefined") document.documentElement.lang = "de";'
        assert answer.headers['content-type'].startswith('text/javascript')
        assert answer.headers['cache-control'] == 'no-cache'

    def test_umlauts_are_sent_as_they_are(self):
        assert 'ü' in i18n_route.i18n_javascript()

    def test_english_has_an_empty_catalog(self, monkeypatch):
        monkeypatch.setitem(i18n._state, 'language', 'en')

        data, page = script_data(i18n_route.i18n_javascript())

        assert data == {'language': 'en', 'locale': 'en-US', 'catalog': {}}
        assert page.endswith('lang = "en";')


class TestInvalidRequest:
    def test_an_invalid_body_is_answered_with_the_texts_of_knxplain(self):
        answer = client().post('/api/body', json={})

        assert answer.status_code == 422
        detail, = answer.json()['detail']
        assert (detail['type'], detail['loc']) == ('missing', ['body', 'name'])
        assert detail['msg'] == i18n.catalog('de')['This field is required.']
